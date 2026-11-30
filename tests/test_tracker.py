import threading

import pytest
from conftest import (
    API_KEY,
    ITEM_ID,
    SESSION_ID,
    SOURCE_ID,
    USER_ID,
    event,
    idle_session,
    make_config,
    session,
    stream,
)

from companion.jellyfin import JellyfinClient, JellyfinError
from companion.subtitles import Cue
from companion.tracker import (
    CUE_CACHE_SIZE,
    ConflictError,
    Tracker,
    item_title,
    pick_session,
    playing_key,
)

OTHER_ITEM = "e" * 32


def setup_item(jellyfin, item_id=ITEM_ID, source_id=SOURCE_ID, streams=None):
    if streams is None:
        streams = [stream(2, codec="ass"), stream(3, codec="subrip"), stream(4, language="eng")]
    jellyfin.media_sources[item_id] = [{"Id": source_id, "MediaStreams": streams}]


# --- pure helpers -----------------------------------------------------------------------


def test_pick_session_most_recent_playing():
    old = session(session_id="old", last_activity="2026-11-21T19:00:00.0000000Z")
    new = session(session_id="new", last_activity="2026-11-21T20:00:00.0000000Z")
    idle = idle_session(session_id="idle", last_activity="2026-11-21T21:00:00.0000000Z")
    assert pick_session([old, idle, new], "", "")["Id"] == "new"


def test_pick_session_none_when_nothing_plays():
    assert pick_session([], "", "") is None
    assert pick_session([idle_session()], "", "") is None


def test_pick_session_user_filter_is_exact_and_case_insensitive():
    alice = session(session_id="a", user="Alice", last_activity="2026-11-21T19:00:00Z")
    bob = session(session_id="b", user="bob", last_activity="2026-11-21T20:00:00Z")
    alicia = session(session_id="c", user="Alicia", last_activity="2026-11-21T21:00:00Z")
    assert pick_session([alice, bob, alicia], "alice", "")["Id"] == "a"
    assert pick_session([alice, bob], "carol", "") is None


def test_pick_session_device_filter_is_a_case_insensitive_substring():
    tv = session(session_id="tv", device="LG OLED55", last_activity="2026-11-21T19:00:00Z")
    phone = session(session_id="phone", device="Pixel", last_activity="2026-11-21T20:00:00Z")
    assert pick_session([tv, phone], "", "oled")["Id"] == "tv"
    assert pick_session([tv, phone], "", "")["Id"] == "phone"


def test_playing_key_falls_back_to_item_id():
    assert playing_key(session()) == (ITEM_ID, SOURCE_ID)
    assert playing_key(session(source_id=None)) == (ITEM_ID, ITEM_ID)


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"Name": "Spirited Away"}, "Spirited Away"),
        (
            {"Name": "Ep", "SeriesName": "Show", "ParentIndexNumber": 1, "IndexNumber": 5},
            "Show S01E05 · Ep",
        ),
        (
            {"Name": "Ep", "SeriesName": "Show", "ParentIndexNumber": 0, "IndexNumber": 112},
            "Show S00E112 · Ep",
        ),
        ({"Name": "Ep", "SeriesName": "Show", "IndexNumber": 5}, "Show · Ep"),
        ({}, ""),
    ],
)
def test_item_title(item, expected):
    assert item_title(item) == expected


# --- polling --------------------------------------------------------------------------


def test_idle_state(jellyfin, tracker):
    jellyfin.sessions = [idle_session()]
    tracker.poll_once()
    assert tracker.state() == {
        "status": "idle",
        "error": None,
        "session": None,
        "item": None,
        "position_ms": None,
        "tracks": [],
        "default_track": None,
    }
    assert tracker.ready()


def test_state_payload(jellyfin, tracker):
    setup_item(jellyfin)
    item = {
        "Id": ITEM_ID,
        "Name": "The Beginning",
        "SeriesName": "Some Show",
        "ParentIndexNumber": 1,
        "IndexNumber": 5,
    }
    jellyfin.sessions = [session(item=item, position_ms=61_000, subtitle_index=4)]
    tracker.poll_once()
    state = tracker.state()
    assert state["status"] == "playing"
    assert state["error"] is None
    assert state["session"] == {
        "device": "LG OLED",
        "client": "Moonfin",
        "user": "alice",
        "remote_control": True,
    }
    assert state["item"] == {"id": ITEM_ID, "title": "Some Show S01E05 · The Beginning"}
    assert state["position_ms"] == 61_000
    assert [t["index"] for t in state["tracks"]] == [2, 3, 4]
    assert state["tracks"][1]["codec"] == "subrip"
    # Japanese SRT wins over the Japanese ASS layout and over the English track shown on the TV.
    assert state["default_track"] == 3


def test_state_paused(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.sessions = [session(position_ms=5_000, paused=True)]
    tracker.poll_once()
    assert tracker.state()["status"] == "paused"


def test_default_track_falls_back_to_the_tv_track(jellyfin, tracker):
    setup_item(jellyfin, streams=[stream(2, language="eng"), stream(3, language="fre")])
    jellyfin.sessions = [session(subtitle_index=3)]
    tracker.poll_once()
    assert tracker.state()["default_track"] == 3


def test_position_is_extrapolated_between_polls(jellyfin, tracker, fake_time):
    setup_item(jellyfin)
    jellyfin.sessions = [session(position_ms=10_000)]
    tracker.poll_once()
    fake_time.advance(2.5)
    assert tracker.state()["position_ms"] == 12_500
    tracker.poll_once()  # same PositionTicks: the client has not reported yet
    fake_time.advance(0.5)
    assert tracker.state()["position_ms"] == 13_000


def test_tracks_loaded_once_per_item(jellyfin, tracker):
    setup_item(jellyfin)
    setup_item(jellyfin, item_id=OTHER_ITEM, source_id=OTHER_ITEM, streams=[stream(7)])
    jellyfin.sessions = [session()]
    for _ in range(3):
        tracker.poll_once()
    assert jellyfin.paths().count(f"/Items/{ITEM_ID}/PlaybackInfo") == 1

    jellyfin.sessions = [session(item_id=OTHER_ITEM, source_id=OTHER_ITEM)]
    tracker.poll_once()
    tracker.poll_once()
    assert jellyfin.paths().count(f"/Items/{OTHER_ITEM}/PlaybackInfo") == 1
    state = tracker.state()
    assert state["item"]["id"] == OTHER_ITEM
    assert [t["index"] for t in state["tracks"]] == [7]


def test_playback_info_is_asked_for_the_session_user(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.sessions = [session()]
    tracker.poll_once()
    info = next(r for r in jellyfin.requests if r.path.endswith("/PlaybackInfo"))
    assert info.query == {"userId": [USER_ID]}


def test_uses_the_media_source_being_played(jellyfin, tracker):
    jellyfin.media_sources[ITEM_ID] = [
        {"Id": "f" * 32, "MediaStreams": [stream(9)]},
        {"Id": SOURCE_ID, "MediaStreams": [stream(5)]},
    ]
    jellyfin.sessions = [session()]
    tracker.poll_once()
    assert tracker.state()["default_track"] == 5


def test_unknown_media_source_falls_back_to_the_first(jellyfin, tracker):
    jellyfin.media_sources[ITEM_ID] = [{"Id": "f" * 32, "MediaStreams": [stream(9)]}]
    jellyfin.sessions = [session()]
    tracker.poll_once()
    assert tracker.state()["default_track"] == 9


def test_no_media_source_means_no_tracks(jellyfin, tracker):
    jellyfin.media_sources[ITEM_ID] = []
    jellyfin.sessions = [session()]
    tracker.poll_once()
    state = tracker.state()
    assert state["status"] == "playing"
    assert state["tracks"] == []
    assert state["default_track"] is None


def test_new_item_resets_the_clock(jellyfin, tracker, fake_time):
    setup_item(jellyfin)
    setup_item(jellyfin, item_id=OTHER_ITEM, source_id=OTHER_ITEM)
    jellyfin.sessions = [session(position_ms=600_000)]
    tracker.poll_once()
    # Next episode starts at the same reported position as a fresh anchor, not a stale one.
    jellyfin.sessions = [session(item_id=OTHER_ITEM, source_id=OTHER_ITEM, position_ms=0)]
    fake_time.advance(1)
    tracker.poll_once()
    fake_time.advance(1)
    assert tracker.state()["position_ms"] == 1_000


def test_playback_stops(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.sessions = [session()]
    tracker.poll_once()
    jellyfin.sessions = [idle_session()]
    tracker.poll_once()
    assert tracker.state()["status"] == "idle"
    with pytest.raises(ConflictError):
        tracker.cues(ITEM_ID, 3)


def test_session_filters_from_config(jellyfin, client, fake_time):
    setup_item(jellyfin)
    jellyfin.sessions = [
        session(session_id="tv", device="LG OLED", last_activity="2026-11-21T19:00:00Z"),
        session(session_id="pc", device="Firefox", last_activity="2026-11-21T20:00:00Z"),
    ]
    tracker = Tracker(client, make_config(jellyfin.url, device="lg"), now=fake_time)
    tracker.poll_once()
    assert tracker.state()["session"]["device"] == "LG OLED"


# --- errors and readiness ---------------------------------------------------------------


def test_not_ready_before_first_poll(tracker):
    assert not tracker.ready()


def test_error_is_reported_and_readiness_expires(jellyfin, tracker, fake_time):
    setup_item(jellyfin)
    jellyfin.sessions = [session()]
    tracker.poll_once()
    assert tracker.ready()

    jellyfin.fail_status = 500
    tracker.poll_once()
    state = tracker.state()
    assert state["error"] == "GET /Sessions: HTTP 500"
    assert state["status"] == "playing"  # last known session is kept while Jellyfin hiccups
    fake_time.advance(4.9)
    assert tracker.ready()
    fake_time.advance(0.2)
    assert not tracker.ready()

    jellyfin.fail_status = None
    tracker.poll_once()
    assert tracker.state()["error"] is None
    assert tracker.ready()


def test_readiness_window_scales_with_poll_interval(jellyfin, client, fake_time):
    tracker = Tracker(client, make_config(jellyfin.url, poll_interval_s=3.0), now=fake_time)
    tracker.poll_once()
    fake_time.advance(8.9)
    assert tracker.ready()
    fake_time.advance(0.2)
    assert not tracker.ready()


def test_unreachable_jellyfin(fake_time):
    # Port 9 (discard) on localhost: connection refused, no real server involved.
    client = JellyfinClient("http://127.0.0.1:9", API_KEY, timeout_s=0.5)
    tracker = Tracker(client, make_config("http://127.0.0.1:9"), now=fake_time)
    tracker.poll_once()
    assert tracker.state()["error"] == "GET /Sessions: ConnectionError"
    assert not tracker.ready()


def test_wrong_api_key_is_an_error(jellyfin, fake_time):
    client = JellyfinClient(jellyfin.url, "wrong-key", timeout_s=2.0)
    tracker = Tracker(client, make_config(jellyfin.url), now=fake_time)
    tracker.poll_once()
    assert tracker.state()["error"] == "GET /Sessions: HTTP 401"


def test_playback_info_failure_is_retried(jellyfin, tracker):
    jellyfin.sessions = [session()]  # no media sources registered: PlaybackInfo answers 404
    tracker.poll_once()
    assert tracker.state()["error"] == f"GET /Items/{ITEM_ID}/PlaybackInfo: HTTP 404"
    setup_item(jellyfin)
    tracker.poll_once()
    state = tracker.state()
    assert state["error"] is None
    assert state["default_track"] == 3


def test_run_survives_unexpected_errors(tracker, monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("bug")

    monkeypatch.setattr(tracker, "poll_once", boom)
    stop = threading.Event()
    stop.set()
    tracker.run(stop)  # returns after one poll instead of raising
    assert calls == [1]


# --- cues -------------------------------------------------------------------------------


def test_cues_for_the_current_item(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.events[(ITEM_ID, SOURCE_ID, 3)] = [
        event(2_000, 3_000, "二番目", "2"),
        event(1_000, 2_000, "<i>最初</i>", "1"),
    ]
    jellyfin.sessions = [session()]
    tracker.poll_once()
    assert tracker.cues(ITEM_ID, 3) == [Cue(1_000, 2_000, "最初"), Cue(2_000, 3_000, "二番目")]


def test_cues_are_cached(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.events[(ITEM_ID, SOURCE_ID, 3)] = [event(0, 1_000, "a")]
    jellyfin.sessions = [session()]
    tracker.poll_once()
    first = tracker.cues(ITEM_ID, 3)
    assert tracker.cues(ITEM_ID, 3) == first
    stream_path = f"/Videos/{ITEM_ID}/{SOURCE_ID}/Subtitles/3/Stream.js"
    assert jellyfin.paths().count(stream_path) == 1


def test_cue_cache_is_bounded(jellyfin, tracker):
    streams = [stream(i) for i in range(CUE_CACHE_SIZE + 1)]
    setup_item(jellyfin, streams=streams)
    for i in range(CUE_CACHE_SIZE + 1):
        jellyfin.events[(ITEM_ID, SOURCE_ID, i)] = [event(0, 1_000, f"track {i}")]
    jellyfin.sessions = [session()]
    tracker.poll_once()
    for i in range(CUE_CACHE_SIZE + 1):
        tracker.cues(ITEM_ID, i)
    tracker.cues(ITEM_ID, CUE_CACHE_SIZE)  # most recent: still cached
    tracker.cues(ITEM_ID, 0)  # oldest: evicted, fetched again
    streams_fetched = [p for p in jellyfin.paths() if p.endswith("Stream.js")]
    assert len(streams_fetched) == CUE_CACHE_SIZE + 2


def test_cues_refused_for_another_item(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.sessions = [session()]
    tracker.poll_once()
    with pytest.raises(ConflictError, match="not playing"):
        tracker.cues(OTHER_ITEM, 3)
    assert not [p for p in jellyfin.paths() if p.endswith("Stream.js")]


def test_cues_refused_for_an_unknown_track(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.sessions = [session()]
    tracker.poll_once()
    with pytest.raises(ConflictError, match="no text subtitle track 9"):
        tracker.cues(ITEM_ID, 9)


def test_cues_refused_when_idle(tracker):
    with pytest.raises(ConflictError):
        tracker.cues(ITEM_ID, 3)


def test_cues_jellyfin_error_propagates(jellyfin, tracker):
    setup_item(jellyfin)  # no events registered: Stream.js answers 404
    jellyfin.sessions = [session()]
    tracker.poll_once()
    with pytest.raises(JellyfinError, match="HTTP 404"):
        tracker.cues(ITEM_ID, 3)


# --- remote commands --------------------------------------------------------------------


@pytest.fixture
def playing(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.sessions = [session()]
    tracker.poll_once()
    return tracker


@pytest.mark.parametrize("command", ["PlayPause", "Pause", "Unpause"])
def test_simple_commands(jellyfin, playing, command):
    playing.command(command)
    post = [r for r in jellyfin.requests if r.method == "POST"]
    assert [(r.path, r.query) for r in post] == [(f"/Sessions/{SESSION_ID}/Playing/{command}", {})]


def test_seek_converts_ms_to_ticks(jellyfin, playing):
    playing.command("Seek", 83_250)
    post = next(r for r in jellyfin.requests if r.method == "POST")
    assert post.path == f"/Sessions/{SESSION_ID}/Playing/Seek"
    assert post.query == {"seekPositionTicks": ["832500000"]}


def test_position_ignored_for_non_seek_commands(jellyfin, playing):
    playing.command("Pause", 5_000)
    post = next(r for r in jellyfin.requests if r.method == "POST")
    assert post.query == {}


@pytest.mark.parametrize(
    ("command", "position"),
    [("Stop", None), ("playpause", None), ("Seek", None), ("Seek", -1), ("", None)],
)
def test_invalid_commands(jellyfin, playing, command, position):
    with pytest.raises(ValueError):
        playing.command(command, position)
    assert not [r for r in jellyfin.requests if r.method == "POST"]


def test_command_when_idle(tracker):
    with pytest.raises(ConflictError, match="nothing is playing"):
        tracker.command("Pause")


def test_command_without_remote_control(jellyfin, tracker):
    setup_item(jellyfin)
    jellyfin.sessions = [session(remote_control=False, client_name="Roku")]
    tracker.poll_once()
    with pytest.raises(ConflictError, match="Roku does not accept remote control"):
        tracker.command("Pause")
    assert not [r for r in jellyfin.requests if r.method == "POST"]


# --- API key hygiene --------------------------------------------------------------------


def test_api_key_only_in_the_authorization_header(jellyfin, playing):
    jellyfin.events[(ITEM_ID, SOURCE_ID, 3)] = [event(0, 1_000, "a")]
    playing.cues(ITEM_ID, 3)
    playing.command("Seek", 1_000)
    assert {r.method for r in jellyfin.requests} == {"GET", "POST"}
    for request in jellyfin.requests:
        assert API_KEY not in request.raw_path
        assert request.headers["Authorization"] == f'MediaBrowser Token="{API_KEY}"'
        assert "X-Emby-Token" not in request.headers


def test_api_key_not_in_error_messages(jellyfin, tracker):
    jellyfin.fail_status = 500
    tracker.poll_once()
    assert API_KEY not in tracker.state()["error"]
