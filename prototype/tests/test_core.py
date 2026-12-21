import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_core as jc  # noqa: E402


def orch():
    jc.BUS.online.clear()
    return jc.Orchestrator(jc.build_registry())


def test_time_fast_path_no_llm():
    o = orch().handle("u", "what time is it?")
    assert o.status == "done" and "time" in o.result.data


def test_unknown_goes_to_llm():
    assert orch().handle("u", "write me a poem").status == "to_llm"


def test_calculator_rejects_code():
    r = jc.build_registry()
    out = r.invoke("u", "calc", {"expression": "__import__('os').system('ls')"})
    assert out.status == "failed"


def test_unknown_tool_denied():
    assert jc.build_registry().invoke("u", "shell.exec", {"cmd": "rm -rf /"}).status == "denied"


def test_extra_args_rejected():
    out = jc.build_registry().invoke("u", "time.now", {"cmd": "x"})
    assert out.status == "denied"


def test_led_without_ack_is_not_success():
    o = orch().handle("u", "turn on the demo led")
    assert o.status == "failed" and "acknowledgement" in o.message


def test_led_with_ack():
    o = orch()
    jc.BUS.online.add("demo")
    assert o.handle("u", "turn on the demo led").status == "done"


def test_sensitive_requires_confirmation_and_same_user():
    o = orch()
    out = o.handle("alice", "restart jarvis-voice")
    assert out.status == "needs_confirmation"
    assert o.registry.confirm("mallory", out.confirmation_id).status == "denied"


def test_service_not_on_allowlist_denied():
    r = jc.build_registry()
    assert r.invoke("u", "service.restart", {"service": "sshd"}).status == "denied"


def test_audit_records_everything():
    o = orch()
    o.handle("u", "what time is it")
    o.registry.invoke("u", "nope", {})
    assert [a.decision for a in o.registry.audit] == ["allowed", "denied:unknown_tool"]
