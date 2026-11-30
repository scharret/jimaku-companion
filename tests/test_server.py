import http.client
import json
import threading

import pytest
from conftest import ITEM_ID, SOURCE_ID, event, session, stream

from companion.server import MAX_BODY, SECURITY_HEADERS, make_server

OTHER_ITEM = "e" * 32


@pytest.fixture
def app(tracker):
    server = make_server(tracker, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def playing(jellyfin, tracker):
    jellyfin.media_sources[ITEM_ID] = [{"Id": SOURCE_ID, "MediaStreams": [stream(3)]}]
    jellyfin.events[(ITEM_ID, SOURCE_ID, 3)] = [event(1_000, 2_000, "日本語の字幕")]
    jellyfin.sessions = [session()]
    tracker.poll_once()
    return tracker


def request(port, method, path, body=None, headers=None):
    """Raw http.client request: full control over headers and body, 5 s timeout."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, dict(resp.getheaders()), resp.read()
    finally:
        conn.close()


def get_json(port, path):
    status, headers, body = request(port, "GET", path)
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert headers["Cache-Control"] == "no-store"
    return status, json.loads(body)


def post_command(port, payload, content_type="application/json"):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    status, _, raw = request(
        port, "POST", "/api/command", body=body, headers={"Content-Type": content_type}
    )
    return status, json.loads(raw)


# --- static files -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "content_type", "marker"),
    [
        ("/", "text/html; charset=utf-8", b'<main id="transcript"'),
        ("/?from=bookmark", "text/html; charset=utf-8", b"<!doctype html>"),
        ("/app.js", "text/javascript; charset=utf-8", b"/api/state"),
        ("/style.css", "text/css; charset=utf-8", b"{"),
    ],
)
def test_static_files(app, path, content_type, marker):
    status, headers, body = request(app, "GET", path)
    assert status == 200
    assert headers["Content-Type"] == content_type
    assert headers["Cache-Control"] == "no-cache"
    assert int(headers["Content-Length"]) == len(body)
    assert marker in body


@pytest.mark.parametrize("path", ["/", "/api/state", "/nope"])
def test_security_headers_everywhere(app, path):
    _, headers, _ = request(app, "GET", path)
    for name, value in SECURITY_HEADERS.items():
        assert headers[name] == value
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


@pytest.mark.parametrize(
    "path",
    [
        "/index.html",
        "/static/app.js",
        "/../server.py",
        "/%2e%2e/server.py",
        "/..%2fserver.py",
        "/app.js/../server.py",
        "//etc/passwd",
        "/server.py",
    ],
)
def test_no_path_traversal(app, path):
    status, _, body = request(app, "GET", path)
    assert status == 404
    assert json.loads(body) == {"error": "not found"}
    assert b"import" not in body


# --- /api/state, health ---------------------------------------------------------------


def test_state_idle(app):
    status, payload = get_json(app, "/api/state")
    assert status == 200
    assert payload["status"] == "idle"


def test_state_playing(app, playing):
    status, payload = get_json(app, "/api/state")
    assert status == 200
    assert payload["status"] == "playing"
    assert payload["item"]["id"] == ITEM_ID
    assert payload["default_track"] == 3


def test_healthz_is_always_ok(app, jellyfin):
    jellyfin.fail_status = 500
    assert get_json(app, "/healthz") == (200, {"ok": True})


def test_readyz(app, tracker):
    assert get_json(app, "/readyz") == (503, {"ready": False})
    tracker.poll_once()
    assert get_json(app, "/readyz") == (200, {"ready": True})


# --- /api/cues ------------------------------------------------------------------------


def test_cues_ok(app, playing):
    status, payload = get_json(app, f"/api/cues?item={ITEM_ID}&index=3")
    assert status == 200
    assert payload == {
        "item": ITEM_ID,
        "index": 3,
        "cues": [{"start_ms": 1_000, "end_ms": 2_000, "text": "日本語の字幕"}],
    }


def test_cues_text_is_utf8_not_escaped(app, playing):
    _, _, body = request(app, "GET", f"/api/cues?item={ITEM_ID}&index=3")
    assert "日本語の字幕".encode() in body


@pytest.mark.parametrize(
    "query",
    [
        "",
        f"?item={ITEM_ID}",
        "?index=3",
        "?item=not-an-id&index=3",
        f"?item={ITEM_ID[:-1]}&index=3",
        f"?item={ITEM_ID}x&index=3",
        f"?item=../../{ITEM_ID}&index=3",
        f"?item={ITEM_ID}&index=-1",
        f"?item={ITEM_ID}&index=3.0",
        f"?item={ITEM_ID}&index=abc",
        f"?item={ITEM_ID}&index=",
    ],
)
def test_cues_bad_request(app, playing, query):
    status, payload = get_json(app, f"/api/cues{query}")
    assert status == 400
    assert "expected" in payload["error"]


def test_cues_accepts_dashed_guid(app, playing):
    dashed = f"{ITEM_ID[:8]}-{ITEM_ID[8:12]}-{ITEM_ID[12:16]}-{ITEM_ID[16:20]}-{ITEM_ID[20:]}"
    status, _ = get_json(app, f"/api/cues?item={dashed}&index=3")
    assert status == 409  # valid syntax, but not the id Jellyfin reported as playing


def test_cues_other_item_conflict(app, playing):
    status, payload = get_json(app, f"/api/cues?item={OTHER_ITEM}&index=3")
    assert status == 409
    assert "not playing" in payload["error"]


def test_cues_unknown_track_conflict(app, playing):
    status, _ = get_json(app, f"/api/cues?item={ITEM_ID}&index=8")
    assert status == 409


def test_cues_jellyfin_error(app, playing, jellyfin):
    jellyfin.fail_status = 500
    status, payload = get_json(app, f"/api/cues?item={ITEM_ID}&index=3")
    assert status == 502
    assert "HTTP 500" in payload["error"]


# --- /api/command ---------------------------------------------------------------------


def test_command_ok(app, playing, jellyfin):
    assert post_command(app, {"command": "Seek", "position_ms": 1_500}) == (200, {"ok": True})
    post = next(r for r in jellyfin.requests if r.method == "POST")
    assert post.query == {"seekPositionTicks": ["15000000"]}


def test_command_json_with_charset(app, playing):
    status, _ = post_command(app, {"command": "Pause"}, "application/json; charset=utf-8")
    assert status == 200


@pytest.mark.parametrize(
    "content_type", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data"]
)
def test_command_requires_json(app, playing, jellyfin, content_type):
    status, payload = post_command(app, {"command": "Pause"}, content_type)
    assert status == 415
    assert payload == {"error": "expected application/json"}
    assert not [r for r in jellyfin.requests if r.method == "POST"]


def test_command_without_content_type(app, playing):
    status, _, _ = request(app, "POST", "/api/command", body=b'{"command": "Pause"}')
    assert status == 415


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"\xff\xfe",
        b"[]",
        b"null",
        b'"Pause"',
        b"{}",
        b'{"command": 1}',
        b'{"command": "Seek", "position_ms": "100"}',
        b'{"command": "Seek", "position_ms": 1.5}',
        b'{"command": "Seek", "position_ms": true}',
    ],
)
def test_command_malformed_body(app, playing, body):
    status, payload = post_command(app, body)
    assert status == 400
    assert "expected" in payload["error"]


@pytest.mark.parametrize(
    "payload",
    [{"command": "Stop"}, {"command": "Seek"}, {"command": "Seek", "position_ms": -5}],
)
def test_command_rejected_by_tracker(app, playing, payload):
    status, body = post_command(app, payload)
    assert status == 400
    assert body["error"]


def test_command_body_too_large(app, playing):
    body = json.dumps({"command": "Pause", "pad": "x" * MAX_BODY}).encode()
    status, payload = post_command(app, body)
    assert status == 413
    assert payload == {"error": "body too large"}


def test_command_negative_content_length(app, playing):
    # A negative length must not make the handler read until EOF (it would hang forever).
    status, _, _ = request(
        app,
        "POST",
        "/api/command",
        body=b'{"command": "Pause"}',
        headers={"Content-Type": "application/json", "Content-Length": "-1"},
    )
    assert status == 400


def test_command_when_idle(app):
    status, payload = post_command(app, {"command": "Pause"})
    assert status == 409
    assert payload == {"error": "nothing is playing"}


def test_command_jellyfin_error(app, playing, jellyfin):
    jellyfin.fail_status = 500
    status, payload = post_command(app, {"command": "Pause"})
    assert status == 502
    assert "HTTP 500" in payload["error"]


def test_post_unknown_path(app):
    status, _, body = request(app, "POST", "/api/state", body=b"{}")
    assert status == 404
    assert json.loads(body) == {"error": "not found"}
