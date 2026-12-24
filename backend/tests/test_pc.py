"""Access to the user's computer: the server only forwards requests to the desktop app."""

import asyncio

from app.brain.pc import PcInfo, PcLink, PcResultIn
from app.brain.tools import ToolContext
from tests.test_api import client  # noqa: F401  (fixture)
from tests.test_brain import ScriptedLLM, call, make_brain, say

INFO = PcInfo(os="windows", os_name="Windows 11", home="C:\\Users\\sam",
              folders={"desktop": "C:\\Users\\sam\\Desktop"}, allow=["files", "apps", "controls", "commands"])


def run_with_pc(brain, text, answer, info=INFO):
    """Plays the desktop app: answers every pc_request the way `answer(tool, args)` says."""
    seen = []

    async def go():
        link = None

        def emit(ev):
            seen.append(ev["data"])
            ok, msg = answer(ev["data"]["tool"], ev["data"]["args"])
            asyncio.get_running_loop().call_soon(link.resolve, PcResultIn(link=link.id, id=ev["data"]["id"], ok=ok,
                                                                          message=msg))

        link = PcLink(1, info, emit)
        evs = [e async for e in brain.handle(text, ToolContext("web:1/pc", "c", pc=link))]
        return "".join(e.text for e in evs if e.type == "text"), evs

    reply, evs = asyncio.run(go())
    return reply, evs, seen


def test_pc_tool_goes_to_the_app_and_reports_its_result(tmp_path):
    llm = ScriptedLLM(call("pc_open", target="spotify"), say("Spotify is open."))
    brain, _ = make_brain(tmp_path, llm)
    reply, evs, seen = run_with_pc(brain, "open spotify", lambda t, a: (True, "started Spotify"))
    assert seen[0]["tool"] == "pc_open" and seen[0]["args"] == {"target": "spotify"}
    assert "pc_open" in llm.calls[0]["tools"]
    context = next(m["content"] for m in llm.calls[0]["messages"] if m["content"].startswith("Current context"))
    assert "Home folder: C:\\Users\\sam" in context
    tool_ev = next(e for e in evs if e.type == "tool")
    assert tool_ev.data["status"] == "done" and tool_ev.text == "started Spotify"
    assert reply == "Spotify is open."


def test_declined_on_the_computer_is_reported_as_failed(tmp_path):
    llm = ScriptedLLM(call("pc_delete", path="Desktop\\old.txt"), [], [], [])
    brain, svc = make_brain(tmp_path, llm)
    reply, _evs, _ = run_with_pc(brain, "delete old.txt from my desktop",
                                 lambda t, a: (False, "the user declined this on their computer (nothing was done)"))
    assert "didn't work" in reply and "declined" in reply
    assert svc.store.audit_log(5)[0].ok is False


def test_no_pc_tools_without_the_app(tmp_path):
    llm = ScriptedLLM(say("I can't."))
    brain, _ = make_brain(tmp_path, llm)
    from tests.test_brain import ask
    ask(brain, "open spotify and delete the file on my desktop")
    assert not [t for t in llm.calls[0]["tools"] if t.startswith("pc_")]


def test_pc_tool_called_anyway_without_the_app_fails(tmp_path):
    brain, _ = make_brain(tmp_path)

    async def go():
        return await brain.registry.invoke("pc_run_command", {"command": "dir"}, ToolContext("satellite:kitchen", "c"))

    out = asyncio.run(go())
    assert out.status == "failed" and "desktop app" in out.message


def test_categories_turned_off_in_the_app_are_not_offered(tmp_path):
    llm = ScriptedLLM(say("ok"))
    brain, _ = make_brain(tmp_path, llm)
    info = INFO.model_copy(update={"allow": ["files"]})
    run_with_pc(brain, "open the file and run a command in powershell", lambda t, a: (True, ""), info)
    offered = [t for t in llm.calls[0]["tools"] if t.startswith("pc_")]
    assert offered and all(t in ("pc_list_folder", "pc_find_files", "pc_read_file") for t in offered)


def test_unanswered_request_times_out_honestly():
    link = PcLink(1, INFO, lambda ev: None)
    res = asyncio.run(link.call("pc_open", {"target": "x"}, timeout=0.05))
    assert not res.ok and "didn't answer" in res.message


def test_result_endpoint_checks_the_owner(client, monkeypatch):  # noqa: F811
    from app.brain import pc
    from tests.test_api import local

    local(client, monkeypatch)
    client.post("/api/setup", json={"username": "sam", "password": "correct horse battery"})
    link = PcLink(999, INFO, lambda ev: None)  # belongs to another user
    pc.LINKS[link.id] = link
    try:
        r = client.post("/api/pc/result", json={"link": link.id, "id": "x", "ok": True, "message": "hi"})
        assert r.status_code == 404
    finally:
        pc.LINKS.pop(link.id, None)


def test_tool_call_written_as_text_is_run_not_shown(tmp_path):
    from app.brain.llm import LLMEvent
    text_call = '<tool_call> {"name": "pc_write_file", "arguments": {"path": "Desktop\\\\a.txt", "content": "hi"}} </tool_call>'
    llm = ScriptedLLM([LLMEvent("text", text_call[:20]), LLMEvent("text", text_call[20:])], say("Created a.txt."))
    brain, _ = make_brain(tmp_path, llm)
    reply, _evs, seen = run_with_pc(brain, "write hi into a.txt on my desktop", lambda t, a: (True, "created a.txt"))
    assert seen[0]["tool"] == "pc_write_file" and seen[0]["args"]["content"] == "hi"
    assert "<tool_call>" not in reply and reply == "Created a.txt."


def test_text_tool_call_for_a_tool_not_offered_is_ignored(tmp_path):
    llm = ScriptedLLM(say('<tool_call>{"name": "pc_run_command", "arguments": {"command": "dir"}}</tool_call>'))
    brain, _ = make_brain(tmp_path, llm)
    reply, _evs, seen = run_with_pc(brain, "hello there", lambda t, a: (True, ""))
    assert seen == [] and "<tool_call>" not in reply


def test_ok_deleted_without_a_tool_is_corrected(tmp_path):
    llm = ScriptedLLM(say("OK, deleted shopping.txt from the desktop."), say("OK, deleted it."))
    brain, _ = make_brain(tmp_path, llm)
    reply, _evs, seen = run_with_pc(brain, "delete shopping.txt from my desktop", lambda t, a: (True, ""))
    assert seen == [] and "didn't actually do that" in reply


def test_false_claim_is_held_back_and_the_model_asked_to_really_act(tmp_path):
    llm = ScriptedLLM(say("OK, deleted shopping.txt."), call("pc_delete", path="Desktop\\shopping.txt"),
                      say("Moved shopping.txt to the Recycle Bin."))
    brain, _ = make_brain(tmp_path, llm)
    reply, _evs, seen = run_with_pc(brain, "delete shopping.txt from my desktop",
                                    lambda t, a: (True, "moved shopping.txt to the Recycle Bin"))
    assert seen[0]["tool"] == "pc_delete"
    assert "OK, deleted" not in reply and reply == "Moved shopping.txt to the Recycle Bin."
