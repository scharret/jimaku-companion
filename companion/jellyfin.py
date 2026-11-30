"""Minimal Jellyfin API client: only the four calls the companion needs."""

from typing import Any
from urllib.parse import quote

import requests

TICKS_PER_MS = 10_000


class JellyfinError(RuntimeError):
    """Jellyfin is unreachable or answered with an error."""


def _seg(value: str) -> str:
    # Ids come from Jellyfin or from our API callers: escape them so they stay one path segment.
    return quote(str(value), safe="")


class JellyfinClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout_s: float = 5.0,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.http = session or requests.Session()
        # API key in a header, never in URLs or logs. "MediaBrowser" is the non-legacy scheme:
        # X-Emby-Token and ?api_key= only work when legacy authorization is enabled.
        self.http.headers["Authorization"] = f'MediaBrowser Token="{api_key}"'
        self.http.headers["Accept"] = "application/json"

    def _request(self, method: str, path: str, **params: Any) -> requests.Response:
        try:
            resp = self.http.request(
                method, f"{self.base_url}{path}", params=params or None, timeout=self.timeout_s
            )
        except requests.RequestException as exc:
            raise JellyfinError(f"{method} {path}: {exc.__class__.__name__}") from exc
        if resp.status_code >= 400:
            raise JellyfinError(f"{method} {path}: HTTP {resp.status_code}")
        return resp

    def sessions(self, active_within_s: int = 600) -> list[dict[str, Any]]:
        return self._request("GET", "/Sessions", activeWithinSeconds=active_within_s).json()

    def media_sources(self, item_id: str, user_id: str) -> list[dict[str, Any]]:
        path = f"/Items/{_seg(item_id)}/PlaybackInfo"
        return self._request("GET", path, userId=user_id).json().get("MediaSources") or []

    def subtitle_events(self, item_id: str, media_source_id: str, index: int) -> list[dict]:
        # Stream.js is Jellyfin's JSON subtitle format (the one jellyfin-web renders itself):
        # the server converts any text track (SRT, ASS, embedded...) so we never parse files.
        path = f"/Videos/{_seg(item_id)}/{_seg(media_source_id)}/Subtitles/{int(index)}/Stream.js"
        return self._request("GET", path).json().get("TrackEvents") or []

    def playstate(self, session_id: str, command: str, seek_ms: int | None = None) -> None:
        params = {} if seek_ms is None else {"seekPositionTicks": seek_ms * TICKS_PER_MS}
        self._request("POST", f"/Sessions/{_seg(session_id)}/Playing/{_seg(command)}", **params)
