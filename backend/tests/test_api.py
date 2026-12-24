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
