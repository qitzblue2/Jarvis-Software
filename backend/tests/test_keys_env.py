import stat

from app.core.envfile import EnvFile, init_local_secrets, mask
from app.core.logging import redact
from app.keys import providers
from app.keys.providers import BY_ID, looks_valid


def test_envfile_preserves_comments_and_permissions(jarvis_env):
    f = jarvis_env / ".env"
    f.write_text("# my comment\nFOO=bar\nOTHER='quoted value'\n")
    env = EnvFile(f)
    env.update({"OPENAI_API_KEY": "sk-abc", "FOO": None})
    text = f.read_text()
    assert "# my comment" in text and "FOO=" not in text and "OPENAI_API_KEY=sk-abc" in text
    assert env.read()["OTHER"] == "quoted value"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_envfile_quotes_special_values_roundtrip(jarvis_env):
    env = EnvFile(jarvis_env / ".env")
    tricky = 'a b#c"d\\e'
    env.update({"X": tricky})
    assert env.read()["X"] == tricky


def test_envfile_rejects_newlines_and_bad_names(jarvis_env):
    env = EnvFile(jarvis_env / ".env")
    import pytest

    with pytest.raises(ValueError):
        env.update({"X": "line1\nINJECTED=1"})
    with pytest.raises(ValueError):
        env.update({"bad-name": "x"})


def test_envfile_keeps_limited_backups(jarvis_env):
    env = EnvFile(jarvis_env / ".env")
    for i in range(9):
        env.update({"N": str(i)})
    backups = list((jarvis_env / "data" / "backups" / "env").glob("env-*"))
    assert 1 <= len(backups) <= 5


def test_local_secrets_never_overwritten(jarvis_env):
    env = EnvFile(jarvis_env / ".env")
    env.update({"POSTGRES_PASSWORD": "mine"})
    created = init_local_secrets(env)
    assert "POSTGRES_PASSWORD" not in created
    assert env.read()["POSTGRES_PASSWORD"] == "mine"
    assert len(env.read()["JARVIS_SECRET_KEY"]) >= 32
    assert init_local_secrets(env) == []


def test_mask_never_reveals_key():
    assert mask("sk-1234567890abcdef") == "sk-…cdef"
    assert "1234" not in mask("12345678")
    assert mask(None) == "not set"


def test_redaction():
    line = 'calling with Authorization: Bearer abc.def-123 key=sk-ABCDEFGHIJKLMNOP password="hunter2"'
    out = redact(line)
    assert "abc.def-123" not in out and "sk-ABCDEFGHIJKLMNOP" not in out and "hunter2" not in out


def test_key_patterns():
    assert looks_valid(BY_ID["openai"], "sk-" + "a" * 40)
    assert not looks_valid(BY_ID["groq"], "nope")


def test_key_test_maps_http_status(monkeypatch):
    class R:
        def __init__(self, code):
            self.status_code = code

    seen = {}

    def fake_get(url, headers, params, timeout, follow_redirects):
        seen["headers"], seen["params"] = headers, params
        return R(401)

    monkeypatch.setattr(providers.httpx, "get", fake_get)
    res = providers.test_key(BY_ID["anthropic"], "sk-ant-x")
    assert not res.ok and "rejected" in res.message
    assert seen["headers"]["x-api-key"] == "sk-ant-x" and "anthropic-version" in seen["headers"]
    monkeypatch.setattr(providers.httpx, "get", lambda *a, **k: R(200))
    assert providers.test_key(BY_ID["openai"], "sk-x").ok


def test_home_assistant_needs_url():
    assert not providers.test_key(BY_ID["home_assistant"], "t" * 50, base_url=None).ok


def test_inline_comment_means_empty(jarvis_env):
    f = jarvis_env / ".env"
    f.write_text("A=                  # [generated] note\nB=value # note\nC='x # not a comment'\n")
    env = EnvFile(f).read()
    assert env["A"] == "" and env["B"] == "value" and env["C"] == "x # not a comment"


def test_secrets_generated_when_example_has_comments(jarvis_env):
    f = jarvis_env / ".env"
    f.write_text("JARVIS_SECRET_KEY=   # [generated]\nPOSTGRES_PASSWORD=  # [generated]\nMQTT_PASSWORD= # x\n")
    assert init_local_secrets(EnvFile(f)) == ["JARVIS_SECRET_KEY", "MQTT_PASSWORD", "POSTGRES_PASSWORD"]


def test_settings_accept_uppercase_choices(jarvis_env, monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("STT_DEVICE", "CPU")
    monkeypatch.setenv("JARVIS_MODE", " Home ")
    s = Settings()
    assert s.stt_device == "cpu"
    assert s.jarvis_mode == "home"


def test_cli_explains_bad_setting(jarvis_env, monkeypatch, capsys):
    from app import cli
    from app.core.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("STT_DEVICE", "gpu")
    try:
        rc = cli.main(["devices", "list"])
    finally:
        get_settings.cache_clear()
    err = capsys.readouterr().err
    assert rc == 1
    assert "STT_DEVICE=gpu" in err
    assert "nano .env" in err
