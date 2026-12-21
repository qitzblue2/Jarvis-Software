"""The test panel only answers with the right token and a local Host header."""

import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest


@pytest.fixture
def panel(jarvis_env):
    from app import testpanel

    srv = ThreadingHTTPServer(("127.0.0.1", 0), testpanel.make_handler("tok", 0))
    port = srv.server_address[1]
    srv.RequestHandlerClass = testpanel.make_handler("tok", port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()
    srv.server_close()


def _code(url, method="GET", headers=None):
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:  # noqa: S310
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_page_needs_token(panel):
    assert _code(panel + "/") == 403
    assert _code(panel + "/?t=wrong") == 403
    assert _code(panel + "/?t=tok") == 200


def test_foreign_host_rejected(panel):
    assert _code(panel + "/?t=tok", headers={"Host": "evil.example:80"}) == 403


def test_post_needs_token_and_known_test(panel):
    assert _code(panel + "/api/run/keys", "POST") == 403
    assert _code(panel + "/api/run/rm-rf", "POST", {"X-Token": "tok"}) == 404
    assert _code(panel + "/files/../../.env?t=tok") == 404
