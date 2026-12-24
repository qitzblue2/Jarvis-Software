"""Web API: first-time setup, login, auth on every endpoint, cross-site protection, chat stream."""

import json

import pytest
from fastapi.testclient import TestClient

SECRET = "x" * 40


@pytest.fixture
def client(jarvis_env, monkeypatch):
    from app.api import auth
    from app.api.app import create_app
    from app.core.config import Settings

    auth._attempts.clear()
    s = Settings(_env_file=None, jarvis_secret_key=SECRET, ollama_url="http://127.0.0.1:9",
                 database_url=f"sqlite:///{jarvis_env / 'api.db'}")
    with TestClient(create_app(s, satellites=False, voice=False), base_url="http://127.0.0.1:8000") as c:
        yield c


def local(c, monkeypatch):
    """Pretend requests come from the server itself (TestClient's address is 'testclient')."""
    from app.api import auth

    monkeypatch.setattr(auth, "is_local", lambda request: True)


def test_refuses_to_start_without_secret(jarvis_env):
    from app.api.app import create_app
    from app.core.config import Settings

    with pytest.raises(RuntimeError, match="JARVIS_SECRET_KEY"):
        create_app(Settings(_env_file=None, jarvis_secret_key=""), satellites=False, voice=False)


def test_setup_only_from_the_server_itself(client, monkeypatch):
    assert client.get("/api/setup").json() == {"needs_setup": True, "allowed_here": False}
    r = client.post("/api/setup", json={"username": "sam", "password": "correct horse battery"})
    assert r.status_code == 403
    local(client, monkeypatch)
    assert client.post("/api/setup", json={"username": "sam", "password": "short"}).status_code == 400
    assert client.post("/api/setup", json={"username": "sam", "password": "correct horse battery"}).status_code == 200
    assert client.get("/api/me").json() == {"username": "sam"}
    assert client.post("/api/setup", json={"username": "eve", "password": "another long one"}).status_code == 409


def test_endpoints_need_login(client):
    for path in ("/api/status", "/api/me", "/api/tools", "/api/audit", "/api/notes"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/chat", json={"text": "hi"}).status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer forged"}).status_code == 401
    assert client.get("/api/health").status_code == 200


def test_login_rate_limit_and_tokens(client, monkeypatch):
    local(client, monkeypatch)
    client.post("/api/setup", json={"username": "sam", "password": "correct horse battery"})
    client.cookies.clear()
    token = client.post("/api/login", json={"username": "sam", "password": "correct horse battery"}).json()["token"]
    client.cookies.clear()
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    from app.api.auth import make_token

    expired = make_token(1, SECRET, ttl_s=-5)
    assert client.get("/api/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    codes = [client.post("/api/login", json={"username": "sam", "password": "wrong"}).status_code for _ in range(10)]
    assert codes[0] == 401 and codes[-1] == 429


def test_cross_site_post_refused_and_chat_streams(client, monkeypatch):
    local(client, monkeypatch)
    client.post("/api/setup", json={"username": "sam", "password": "correct horse battery"})
    r = client.post("/api/chat", json={"text": "what time is it"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/chat", json={"text": "remember that the spare key is in the shed"})
    events = [json.loads(line) for line in r.text.splitlines() if line]
    assert events[0]["type"] == "start" and events[-1]["type"] == "done"
    assert any(e["type"] == "tool" and e["data"]["status"] == "done" for e in events)
    assert client.get("/api/notes").json()[0]["text"] == "the spare key is in the shed"
    assert client.get("/api/audit").json()[0]["tool"] == "remember"


def test_status_is_honest_when_things_are_down(client, monkeypatch):
    local(client, monkeypatch)
    client.post("/api/setup", json={"username": "sam", "password": "correct horse battery"})
    st = client.get("/api/status").json()
    assert st["llm"]["ok"] is False  # nothing listens on port 9
    assert st["mqtt"]["configured"] is False and st["satellite_server"]["listening"] is False
    assert st["database"] == {"kind": "sqlite", "ok": True}


def test_security_headers(client):
    r = client.get("/")
    assert r.headers["x-frame-options"] == "DENY" and "default-src 'self'" in r.headers["content-security-policy"]
    assert "J.A.R.V.I.S." in r.text


def test_conversations_are_private_per_user(client, monkeypatch):
    local(client, monkeypatch)
    client.post("/api/setup", json={"username": "sam", "password": "correct horse battery"})
    client.post("/api/chat", json={"text": "remember that the cat is called Max", "conversation_id": "c-sam"})
    convs = client.get("/api/conversations").json()
    assert convs[0]["id"] == "c-sam" and convs[0]["title"] == "remember that the cat is called Max"
    assert [m["role"] for m in client.get("/api/conversations/c-sam").json()] == ["user", "assistant"]
    # another user's conversation (or a made-up id) is invisible
    rt = client.app.state.rt
    rt.store.add_message("c-other", "user", "secret", "web:999")
    assert client.get("/api/conversations/c-other").status_code == 404
    assert client.delete("/api/conversations/c-other").status_code == 404
    assert client.delete("/api/conversations/c-sam").json()["deleted"] == 2


def test_selftests_and_voice_without_voice(client, monkeypatch):
    local(client, monkeypatch)
    client.post("/api/setup", json={"username": "sam", "password": "correct horse battery"})
    names = [t["name"] for t in client.get("/api/tests").json()]
    assert {"model", "voice", "tools", "devices", "speakers"} <= set(names)
    assert client.post("/api/tests/database").json()["status"] == "pass"
    assert client.post("/api/tests/memory").json()["status"] == "pass"
    assert client.post("/api/tests/model").json()["status"] == "fail"  # no model server in tests: honest
    assert client.post("/api/tests/voice").json()["status"] == "fail"
    assert client.post("/api/tests/nope").status_code == 404
    assert client.post("/api/voice/speak", json={"text": "hi"}).status_code == 503
    assert client.get("/api/notes").json() == []  # self-tests cleaned up after themselves


def test_connection_code_roundtrip():
    from app.api.appcli import make_code, read_code

    fp = "sha256:" + "ab" * 32
    code = make_code("https://51.79.124.195:8000", fp)
    assert code.startswith("JARVIS1-") and read_code(code) == {"u": "https://51.79.124.195:8000", "f": fp}


def test_read_audio_accepts_wav_and_raw():
    import io
    import wave

    from app.api.app import _read_audio, _wav

    pcm = b"\x01\x00" * 16000
    assert _read_audio(_wav(pcm, 22050)) == (pcm, 22050)
    assert _read_audio(pcm + b"\x00") == (pcm, 16000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00\x02\x00" * 100)
    assert _read_audio(buf.getvalue()) == (b"\x01\x00" * 100, 16000)
