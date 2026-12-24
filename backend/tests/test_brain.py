"""Brain: fast-path router, tool permissions, confirmations, honesty guard, memory, store."""

import asyncio

import pytest

from app.brain import router
from app.brain.llm import LLMEvent, ToolCall


class ScriptedLLM:
    """Stands in for the model: each chat() call plays back the next scripted list of events."""

    def __init__(self, *rounds):
        self.rounds = list(rounds)
        self.calls = []

    async def chat(self, messages, tools=None):
        self.calls.append({"messages": messages, "tools": [t["function"]["name"] for t in tools or []]})
        for ev in self.rounds.pop(0):
            yield ev
        yield LLMEvent("done", stats={"tokens": 5})


def say(text):
    return [LLMEvent("text", text)]


def call(name, **args):
    return [LLMEvent("tool_calls", tool_calls=[ToolCall(name, args, "c1")])]


def make_brain(tmp_path, llm=None):
    from app.brain.brain import Brain
    from app.brain.builtin import Services
    from app.brain.timers import TimerService
    from app.core.config import Settings
    from app.db.store import Store

    s = Settings(_env_file=None, jarvis_user_name="Sam")
    svc = Services(settings=s, store=Store(f"sqlite:///{tmp_path / 'b.db'}"), timers=TimerService())
    return Brain(svc, llm), svc


def ask(brain, text, conv="c"):
    from app.brain.tools import ToolContext

    async def run():
        evs = [ev async for ev in brain.handle(text, ToolContext("test", conv))]
        return "".join(e.text for e in evs if e.type == "text"), evs

    return asyncio.run(run())


# ---------------- router ----------------
@pytest.mark.parametrize("text,seconds", [
    ("10 minutes", 600), ("half an hour", 1800), ("an hour and a half", 5400),
    ("1 hour 30 minutes", 5400), ("ninety seconds", 90), ("two and a half minutes", 150),
])
def test_parse_duration(text, seconds):
    assert router.parse_duration(text) == seconds


@pytest.mark.parametrize("text,tool,args", [
    ("Hey Jarvis, set a timer for 5 minutes for the pasta", "set_timer", {"seconds": 300, "label": "pasta"}),
    ("10 minute timer", "set_timer", {"seconds": 600}),
    ("what time is it?", "get_time", {}),
    ("remember that the wifi password is on the fridge", "remember", {"fact": "the wifi password is on the fridge"}),
    ("delete note 3", "forget_note", {"note_id": 3}),
    ("what is 12 times 7", "calculate", {"expression": "12*7"}),
])
def test_fast_path(text, tool, args):
    m = router.match(text, ["panel"])
    assert m is not None and m.tool == tool
    for k, v in args.items():
        assert m.args.get(k) == v


def test_lights_only_fast_when_unambiguous():
    assert router.match("turn on the lights", ["panel"]).tool == "device_command"
    assert router.match("turn on the lights", ["a", "b"]) is None  # two lights: let the model ask which
    assert router.match("tell me a story about lights", ["panel"]) is None


# ---------------- brain ----------------
def test_fast_timer_needs_no_model(tmp_path):
    brain, svc = make_brain(tmp_path, llm=None)
    reply, evs = ask(brain, "set a timer for 2 minutes")
    assert reply == "Timer set for 2 minutes." and evs[-1].data["route"] == "fast"
    assert len(svc.timers.list()) == 1
    svc.timers.shutdown()


def test_confirmation_flow(tmp_path):
    brain, svc = make_brain(tmp_path)
    note = svc.store.add_note("buy milk")
    reply, _ = ask(brain, f"delete note {note.id}")
    assert "?" in reply and svc.store.notes("")  # asked, not deleted yet
    reply, _ = ask(brain, "no")
    assert svc.store.notes("")
    ask(brain, f"delete note {note.id}")
    reply, _ = ask(brain, "yes")
    assert reply.startswith("Done") and svc.store.notes("") == []
    log = [(a.tool, a.decision, a.ok) for a in svc.store.audit_log(10)]
    assert log[0][0] == "forget_note" and log[0][2] is True and ("forget_note", "declined", False) in log


def test_model_uses_tool_and_reports_result(tmp_path):
    llm = ScriptedLLM(call("calculate", expression="0.15 * 240"), say("15% of 240 is 36."))
    brain, _ = make_brain(tmp_path, llm)
    reply, evs = ask(brain, "could you work out fifteen percent of two hundred and forty for me")
    assert reply == "15% of 240 is 36."
    assert "calculate" in llm.calls[0]["tools"]
    assert llm.calls[1]["messages"][-1]["content"].startswith("OK")  # the model saw the real tool result


def test_claim_without_tool_is_corrected(tmp_path):
    # first false claim is held back and the model asked to really act; the second one is corrected
    llm = ScriptedLLM(say("I've turned off the kitchen lights."), say("I've turned off the kitchen lights."))
    brain, _ = make_brain(tmp_path, llm)
    reply, _ = ask(brain, "the kitchen is too bright, sort it out please")
    assert reply.count("turned off") == 1 and "didn't actually do that" in reply


def test_empty_reply_retries_without_tools(tmp_path):
    llm = ScriptedLLM([], [], say("It is 36."))  # nothing usable twice: nudge with tools, then without
    brain, _ = make_brain(tmp_path, llm)
    reply, _ = ask(brain, "what is 15% of 240 roughly speaking")
    assert reply == "It is 36." and llm.calls[1]["tools"] and llm.calls[2]["tools"] == []


def test_failed_device_is_reported_honestly(tmp_path):
    llm = ScriptedLLM(call("device_command", device="panel", command="led.set", args={"on": True}), [])
    brain, _ = make_brain(tmp_path, llm)  # no device hub at all
    reply, evs = ask(brain, "switch the panel light on now please")
    tool = next(e for e in evs if e.type == "tool")
    assert tool.data["status"] == "failed"
    assert reply.startswith("Sorry, that didn't work")


def test_plain_question_sends_no_tools(tmp_path):
    llm = ScriptedLLM(say("Paris."))
    brain, _ = make_brain(tmp_path, llm)
    ask(brain, "what is the capital of France")
    assert llm.calls[0]["tools"] == []


def test_notes_reach_the_model(tmp_path):
    llm = ScriptedLLM(say("Ana."))
    brain, svc = make_brain(tmp_path, llm)
    svc.store.add_note("my wife is called Ana")
    ask(brain, "what's my wife called")
    assert any("my wife is called Ana" in m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system")


def test_unknown_and_invalid_tool_calls_are_refused(tmp_path):
    from app.brain.tools import ToolContext

    brain, _ = make_brain(tmp_path)
    ctx = ToolContext("test", "c")
    out = asyncio.run(brain.registry.invoke("run_shell", {"cmd": "rm -rf /"}, ctx))
    assert out.status == "denied"
    out = asyncio.run(brain.registry.invoke("set_timer", {"seconds": -5}, ctx))
    assert not out.ok


def test_calculator_is_safe(tmp_path):
    from app.brain.tools import ToolContext

    brain, _ = make_brain(tmp_path)
    ctx = ToolContext("test", "c")
    assert asyncio.run(brain.registry.invoke("calculate", {"expression": "2**10 + 3*4"}, ctx)).message.endswith("1,036")
    for bad in ["__import__('os').system('id')", "9**9**9**9", "open('/etc/passwd')"]:
        assert not asyncio.run(brain.registry.invoke("calculate", {"expression": bad}, ctx)).ok


# ---------------- store ----------------
def test_store_users(tmp_path):
    from app.db.store import Store

    s = Store(f"sqlite:///{tmp_path / 's.db'}")
    with pytest.raises(ValueError):
        s.create_user("sam", "short")
    s.create_user("Sam", "a long enough password")
    assert s.authenticate("SAM", "a long enough password") is not None
    assert s.authenticate("sam", "wrong password!") is None
    assert s.authenticate("nobody", "a long enough password") is None
    assert "a long enough password" not in (tmp_path / "s.db").read_bytes().decode("latin-1")
