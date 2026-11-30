"""Configuration from environment variables (documented in the README)."""

import os
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    jellyfin_url: str
    api_key: str
    user: str = ""
    device: str = ""
    sub_langs: tuple[str, ...] = ("jpn", "ja")
    poll_interval_s: float = 1.0
    host: str = "0.0.0.0"
    port: int = 8099
    log_level: str = "INFO"

    def __repr__(self) -> str:
        # Never let the API key end up in logs or tracebacks.
        return f"Config(jellyfin_url={self.jellyfin_url!r}, user={self.user!r}, ...)"


def _langs(raw: str) -> tuple[str, ...]:
    return tuple(code.strip().lower() for code in raw.split(",") if code.strip())


def load(env: Mapping[str, str] = os.environ) -> Config:
    url = env.get("JELLYFIN_URL", "").strip().rstrip("/")
    key = env.get("JELLYFIN_API_KEY", "").strip()
    if not url or not key:
        raise SystemExit("JELLYFIN_URL and JELLYFIN_API_KEY are required (see README)")
    interval = float(env.get("POLL_INTERVAL_S", "1"))
    if interval < 0.2:
        raise SystemExit("POLL_INTERVAL_S must be >= 0.2 (do not hammer the Jellyfin server)")
    return Config(
        jellyfin_url=url,
        api_key=key,
        user=env.get("JELLYFIN_USER", "").strip(),
        device=env.get("JELLYFIN_DEVICE", "").strip(),
        sub_langs=_langs(env.get("SUB_LANGS", "jpn,ja")),
        poll_interval_s=interval,
        host=env.get("HOST", "0.0.0.0"),
        port=int(env.get("PORT", "8099")),
        log_level=env.get("LOG_LEVEL", "INFO").upper(),
    )
