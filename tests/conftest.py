"""Shared fixtures: an in-process fake Jellyfin server and a controllable monotonic clock.

Tests never talk to a real Jellyfin server. The fake implements only the four routes the
companion uses, records every request and rejects any other Authorization header.
"""

import json
import re
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from companion.config import Config
from companion.jellyfin import JellyfinClient
from companion.tracker import Tracker

API_KEY = "test-api-key-0123456789abcdef"
AUTH_HEADER = f'MediaBrowser Token="{API_KEY}"'

ITEM_ID = "a" * 32
SOURCE_ID = "b" * 32
SESSION_ID = "c" * 32
USER_ID = "d" * 32


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    raw_path: str


@dataclass
class FakeJellyfin:
    """State the routes answer from; tests mutate it directly between polls."""

    sessions: list[dict[str, Any]] = field(default_factory=list)
    # item id -> MediaSources
    media_sources: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # (item id, media source id, stream index) -> TrackEvents
    events: dict[tuple[str, str, int], list[dict[str, Any]]] = field(default_factory=dict)
    requests: list[Request] = field(default_factory=list)
    fail_status: int | None = None  # answer every request with this status when set
    url: str = ""

    def paths(self, method: str = "GET") -> list[str]:
        return [r.path for r in self.requests if r.method == method]


# --- fake routes: each takes the fake and the path match, returns (status, JSON payload) ---

Reply = tuple[int, Any]
NOT_FOUND: Reply = (404, {"error": "not found"})


def _sessions(fake: FakeJellyfin, _match: re.Match) -> Reply:
    return 200, fake.sessions


def _playback_info(fake: FakeJellyfin, match: re.Match) -> Reply:
    sources = fake.media_sources.get(match["item"])
    return NOT_FOUND if sources is None else (200, {"MediaSources": sources})


def _subtitle_stream(fake: FakeJellyfin, match: re.Match) -> Reply:
    events = fake.events.get((match["item"], match["source"], int(match["index"])))
    return NOT_FOUND if events is None else (200, {"TrackEvents": events})


def _playstate(_fake: FakeJellyfin, _match: re.Match) -> Reply:
    return 204, None


ROUTES = [
    ("GET", re.compile(r"/Sessions"), _sessions),
    ("GET", re.compile(r"/Items/(?P<item>[^/]+)/PlaybackInfo"), _playback_info),
    (
        "GET",
        re.compile(
            r"/Videos/(?P<item>[^/]+)/(?P<source>[^/]+)/Subtitles/(?P<index>\d+)/Stream\.js"
        ),
        _subtitle_stream,
    ),
    ("POST", re.compile(r"/Sessions/[^/]+/Playing/[^/]+"), _playstate),
]


def _answer(fake: FakeJellyfin, method: str, path: str, auth: str | None) -> Reply:
    if auth != AUTH_HEADER:
        return 401, {"error": "bad token"}
    if fake.fail_status is not None:
        return fake.fail_status, {"error": "induced failure"}
    for route_method, pattern, route in ROUTES:
        match = pattern.fullmatch(path)
        if route_method == method and match:
            return route(fake, match)
    return NOT_FOUND


def _handler(fake: FakeJellyfin) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def _handle(self, method: str) -> None:
            url = urlsplit(self.path)
            fake.requests.append(
                Request(method, url.path, parse_qs(url.query), dict(self.headers), self.path)
            )
            auth = self.headers.get("Authorization")
            self._reply(*_answer(fake, method, url.path, auth))

        def _reply(self, status: int, payload: Any) -> None:
            body = b"" if payload is None else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

    return Handler


@pytest.fixture
def jellyfin():
    fake = FakeJellyfin()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
    server.daemon_threads = True
    fake.url = f"http://127.0.0.1:{server.server_address[1]}"
    # A short poll interval keeps shutdown() fast (the default 0.5 s adds up over many tests).
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield fake
    server.shutdown()
    server.server_close()


class FakeTime:
    """Stands in for time.monotonic: moves only when a test says so."""

    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


def make_config(url: str, **overrides: Any) -> Config:
    return Config(jellyfin_url=url, api_key=API_KEY, **overrides)


@pytest.fixture
def client(jellyfin: FakeJellyfin) -> JellyfinClient:
    return JellyfinClient(jellyfin.url, API_KEY, timeout_s=2.0)


@pytest.fixture
def tracker(jellyfin: FakeJellyfin, client: JellyfinClient, fake_time: FakeTime) -> Tracker:
    return Tracker(client, make_config(jellyfin.url), now=fake_time)


# --- payload builders -------------------------------------------------------------------


def session(
    *,
    session_id: str = SESSION_ID,
    item_id: str = ITEM_ID,
    source_id: str | None = SOURCE_ID,
    position_ms: int = 0,
    paused: bool = False,
    user: str = "alice",
    device: str = "LG OLED",
    client_name: str = "Moonfin",
    last_activity: str = "2026-11-21T20:00:00.0000000Z",
    remote_control: bool = True,
    subtitle_index: int | None = None,
    item: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A SessionInfoDto as GET /Sessions returns it for a client that is playing."""
    play_state: dict[str, Any] = {"PositionTicks": position_ms * 10_000, "IsPaused": paused}
    if source_id is not None:
        play_state["MediaSourceId"] = source_id
    if subtitle_index is not None:
        play_state["SubtitleStreamIndex"] = subtitle_index
    return {
        "Id": session_id,
        "UserId": USER_ID,
        "UserName": user,
        "DeviceName": device,
        "Client": client_name,
        "LastActivityDate": last_activity,
        "SupportsRemoteControl": remote_control,
        "NowPlayingItem": item or {"Id": item_id, "Name": "Episode name"},
        "PlayState": play_state,
    }


def idle_session(**kwargs: Any) -> dict[str, Any]:
    """A connected client that is not playing anything."""
    s = session(**kwargs)
    s["NowPlayingItem"] = None
    s["PlayState"] = {}
    return s


def stream(
    index: int,
    *,
    type_: str = "Subtitle",
    language: str | None = "jpn",
    codec: str = "subrip",
    text: bool = True,
    forced: bool = False,
    hearing_impaired: bool = False,
    external: bool = False,
    title: str | None = None,
) -> dict[str, Any]:
    """One MediaStream from PlaybackInfo."""
    return {
        "Index": index,
        "Type": type_,
        "Language": language,
        "Codec": codec,
        "DisplayTitle": title or f"Track {index}",
        "IsTextSubtitleStream": text,
        "IsForced": forced,
        "IsHearingImpaired": hearing_impaired,
        "IsExternal": external,
    }


def event(start_ms: int, end_ms: int, text: str, event_id: str = "1") -> dict[str, Any]:
    """One TrackEvent from Stream.js."""
    return {
        "Id": event_id,
        "Text": text,
        "StartPositionTicks": start_ms * 10_000,
        "EndPositionTicks": end_ms * 10_000,
    }
