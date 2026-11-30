"""Subtitle tracks and cues: pick the right track, turn Jellyfin events into clean text."""

import html
import re
from dataclasses import asdict, dataclass
from typing import Any

from companion.jellyfin import TICKS_PER_MS

# jimaku-llm writes X.ja.ass as a furigana *layout* (one positioned event per reading): unreadable
# as a transcript. Prefer any other text format, and fall back to ASS only when it is all we have.
LAYOUT_CODECS = {"ass", "ssa"}

_ASS_OVERRIDE = re.compile(r"\{\\[^}]*\}")
_ASS_BREAK = re.compile(r"\\[Nn]")
_HTML_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"</?[a-zA-Z][^>]*>")


@dataclass(frozen=True)
class Track:
    index: int
    language: str
    title: str
    codec: str
    forced: bool
    hearing_impaired: bool
    external: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Cue:
    start_ms: int
    end_ms: int
    text: str


def clean_text(text: str) -> str:
    """Plain text a popup dictionary can scan: no ASS overrides, no HTML tags, no entities."""
    text = _ASS_OVERRIDE.sub("", text)
    text = _ASS_BREAK.sub("\n", text).replace("\\h", " ")
    text = _HTML_BREAK.sub("\n", text)
    text = html.unescape(_TAG.sub("", text))
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def cues_from_events(events: list[dict[str, Any]]) -> list[Cue]:
    cues = []
    for event in events:
        text = clean_text(event.get("Text") or "")
        if text:
            start = int(event.get("StartPositionTicks") or 0) // TICKS_PER_MS
            end = int(event.get("EndPositionTicks") or 0) // TICKS_PER_MS
            cues.append(Cue(start, max(start, end), text))
    cues.sort(key=lambda cue: (cue.start_ms, cue.end_ms))
    return cues


def subtitle_tracks(media_source: dict[str, Any]) -> list[Track]:
    """Text subtitle tracks only: image tracks (PGS, VobSub) have no text to look up."""
    return [
        Track(
            index=int(stream["Index"]),
            language=(stream.get("Language") or "").lower(),
            title=stream.get("DisplayTitle") or stream.get("Title") or "",
            codec=(stream.get("Codec") or "").lower(),
            forced=bool(stream.get("IsForced")),
            hearing_impaired=bool(stream.get("IsHearingImpaired")),
            external=bool(stream.get("IsExternal")),
        )
        for stream in media_source.get("MediaStreams") or []
        if stream.get("Type") == "Subtitle" and stream.get("IsTextSubtitleStream")
    ]


def pick_track(
    tracks: list[Track], langs: tuple[str, ...], active_index: int | None
) -> int | None:
    """Default track: wanted language first, else what the TV shows, else the first text track."""
    wanted = [t for t in tracks if t.language in langs]
    if wanted:
        best = min(
            wanted,
            key=lambda t: (
                langs.index(t.language),
                t.forced,  # forced tracks only cover signs and foreign lines
                t.codec in LAYOUT_CODECS,
                t.hearing_impaired,
                t.index,
            ),
        )
        return best.index
    if any(t.index == active_index for t in tracks):
        return active_index
    return tracks[0].index if tracks else None
