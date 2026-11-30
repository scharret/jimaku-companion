"""Follows one Jellyfin playback session and keeps its subtitle tracks and cues at hand."""

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from companion.clock import PlaybackClock
from companion.config import Config
from companion.jellyfin import TICKS_PER_MS, JellyfinClient, JellyfinError
from companion.subtitles import Cue, Track, cues_from_events, pick_track, subtitle_tracks

log = logging.getLogger(__name__)

COMMANDS = {"PlayPause", "Pause", "Unpause", "Seek"}
CUE_CACHE_SIZE = 8


class ConflictError(Exception):
    """The request does not match what is playing (stale page, no remote control...)."""


def pick_session(sessions: list[dict], user: str, device: str) -> dict | None:
    """Most recently active session that is playing something and matches the filters."""
    playing = [
        s
        for s in sessions
        if s.get("NowPlayingItem")
        and (not user or (s.get("UserName") or "").lower() == user.lower())
        and (not device or device.lower() in (s.get("DeviceName") or "").lower())
    ]
    # ISO 8601 timestamps from the same server compare correctly as strings.
    return max(playing, key=lambda s: s.get("LastActivityDate") or "", default=None)


def playing_key(session: dict) -> tuple[str, str]:
    item_id = session["NowPlayingItem"]["Id"]
    return item_id, (session.get("PlayState") or {}).get("MediaSourceId") or item_id


def item_title(item: dict) -> str:
    name = item.get("Name") or ""
    series = item.get("SeriesName")
    if not series:
        return name
    season, episode = item.get("ParentIndexNumber"), item.get("IndexNumber")
    code = f" S{season:02d}E{episode:02d}" if season is not None and episode is not None else ""
    return f"{series}{code} · {name}"


class Tracker:
    def __init__(
        self, client: JellyfinClient, cfg: Config, now: Callable[[], float] = time.monotonic
    ) -> None:
        self._client = client
        self._cfg = cfg
        self._now = now
        self._lock = threading.Lock()
        self._clock = PlaybackClock()
        self._session: dict | None = None
        self._key: tuple[str, str] | None = None  # (item id, media source id) of loaded tracks
        self._tracks: list[Track] = []
        self._default_track: int | None = None
        self._error: str | None = None
        self._last_ok: float | None = None
        self._cues: OrderedDict[tuple[str, str, int], list[Cue]] = OrderedDict()

    # --- polling (single background thread) ---------------------------------------------

    def run(self, stop: threading.Event) -> None:
        while True:
            try:
                self.poll_once()
            except Exception:  # keep following playback whatever happens in one poll
                log.exception("unexpected error while polling Jellyfin")
            if stop.wait(self._cfg.poll_interval_s):
                return

    def poll_once(self) -> None:
        try:
            session = pick_session(self._client.sessions(), self._cfg.user, self._cfg.device)
            loaded = self._tracks_if_new_item(session)
        except JellyfinError as exc:
            log.warning("Jellyfin poll failed: %s", exc)
            with self._lock:
                self._error = str(exc)
            return
        now = self._now()
        with self._lock:
            self._error, self._last_ok, self._session = None, now, session
            if session is None:
                self._key, self._tracks, self._default_track = None, [], None
                self._clock.reset()
                return
            if loaded is not None:
                self._key, self._tracks = loaded
                active = (session.get("PlayState") or {}).get("SubtitleStreamIndex")
                self._default_track = pick_track(self._tracks, self._cfg.sub_langs, active)
                self._clock.reset()
                log.info(
                    "now following %r on %s (%d text tracks, default %s)",
                    item_title(session["NowPlayingItem"]),
                    session.get("DeviceName"),
                    len(self._tracks),
                    self._default_track,
                )
            play = session.get("PlayState") or {}
            position_ms = int(play.get("PositionTicks") or 0) // TICKS_PER_MS
            self._clock.observe(position_ms, bool(play.get("IsPaused")), now)

    def _tracks_if_new_item(self, session: dict | None) -> tuple[tuple[str, str], list] | None:
        if session is None:
            return None
        key = playing_key(session)
        if key == self._key:  # only this thread writes _key: no lock needed to read it here
            return None
        sources = self._client.media_sources(key[0], session.get("UserId") or "")
        source = next((s for s in sources if s.get("Id") == key[1]), sources[0] if sources else {})
        return key, subtitle_tracks(source)

    # --- queries from HTTP handler threads ---------------------------------------------

    def ready(self) -> bool:
        """Jellyfin answered recently (readiness, not liveness)."""
        with self._lock:
            last_ok = self._last_ok
        return last_ok is not None and self._now() - last_ok < max(
            5.0, 3 * self._cfg.poll_interval_s
        )

    def state(self) -> dict[str, Any]:
        with self._lock:
            payload: dict[str, Any] = {
                "status": "idle",
                "error": self._error,
                "session": None,
                "item": None,
                "position_ms": None,
                "tracks": [],
                "default_track": None,
            }
            session, key = self._session, self._key
            if session is None or key is None:
                return payload
            item = session["NowPlayingItem"]
            payload.update(
                status="paused" if self._clock.paused else "playing",
                session={
                    "device": session.get("DeviceName") or "",
                    "client": session.get("Client") or "",
                    "user": session.get("UserName") or "",
                    "remote_control": bool(session.get("SupportsRemoteControl")),
                },
                item={"id": key[0], "title": item_title(item)},
                position_ms=self._clock.position_ms(self._now()),
                tracks=[t.to_dict() for t in self._tracks],
                default_track=self._default_track,
            )
            return payload

    def cues(self, item_id: str, index: int) -> list[Cue]:
        with self._lock:
            # Only the item being played: the page cannot use our API key to read anything else.
            if self._key is None or self._key[0] != item_id:
                raise ConflictError("this item is not playing anymore")
            if all(t.index != index for t in self._tracks):
                raise ConflictError(f"no text subtitle track {index} on this item")
            cache_key = (*self._key, index)
            if cache_key in self._cues:
                self._cues.move_to_end(cache_key)
                return self._cues[cache_key]
        cues = cues_from_events(self._client.subtitle_events(*cache_key))  # network: no lock
        with self._lock:
            self._cues[cache_key] = cues
            while len(self._cues) > CUE_CACHE_SIZE:
                self._cues.popitem(last=False)
        return cues

    def command(self, command: str, position_ms: int | None = None) -> None:
        if command not in COMMANDS:
            raise ValueError(f"unknown command {command!r}")
        if command == "Seek" and (position_ms is None or position_ms < 0):
            raise ValueError("Seek needs position_ms >= 0")
        with self._lock:
            session = self._session
        if session is None:
            raise ConflictError("nothing is playing")
        if not session.get("SupportsRemoteControl"):
            raise ConflictError(
                f"{session.get('Client') or 'this client'} does not accept remote control"
            )
        seek_ms = position_ms if command == "Seek" else None
        self._client.playstate(session["Id"], command, seek_ms)
