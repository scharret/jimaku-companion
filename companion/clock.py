"""Playback position estimate between two client progress reports.

Jellyfin only knows the position a client last reported, and clients report every few seconds
(how often depends on the client). We anchor on each new report and extrapolate with a monotonic
clock while playing, so the transcript keeps moving smoothly between reports.
"""


class PlaybackClock:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._reported: int | None = None
        self._anchor_ms = 0
        self._anchor_t = 0.0
        self._paused = True

    @property
    def paused(self) -> bool:
        return self._paused

    def observe(self, position_ms: int, paused: bool, now: float) -> None:
        if position_ms != self._reported:
            # A fresh report from the client (playing, pause, seek): the best truth we have.
            self._reported = position_ms
            self._anchor_ms, self._anchor_t = position_ms, now
        elif paused != self._paused:
            # Play/pause toggled without a new position: freeze or resume from our estimate,
            # not from the stale report (that would jump back by up to one report interval).
            self._anchor_ms, self._anchor_t = self.position_ms(now), now
        self._paused = paused

    def position_ms(self, now: float) -> int:
        if self._paused:
            return self._anchor_ms
        return self._anchor_ms + int((now - self._anchor_t) * 1000)
