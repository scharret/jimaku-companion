from companion.clock import PlaybackClock


def test_starts_paused_at_zero():
    clock = PlaybackClock()
    assert clock.paused
    assert clock.position_ms(now=50.0) == 0


def test_extrapolates_while_playing():
    clock = PlaybackClock()
    clock.observe(10_000, paused=False, now=100.0)
    assert clock.position_ms(100.0) == 10_000
    assert clock.position_ms(101.5) == 11_500


def test_new_report_reanchors():
    clock = PlaybackClock()
    clock.observe(10_000, paused=False, now=100.0)
    # The client reports a position slightly behind our estimate: trust the report.
    clock.observe(12_800, paused=False, now=103.0)
    assert clock.position_ms(103.0) == 12_800
    assert clock.position_ms(104.0) == 13_800


def test_seek_backwards_reanchors():
    clock = PlaybackClock()
    clock.observe(60_000, paused=False, now=100.0)
    clock.observe(5_000, paused=False, now=101.0)
    assert clock.position_ms(102.0) == 6_000


def test_stale_report_keeps_extrapolating():
    clock = PlaybackClock()
    clock.observe(10_000, paused=False, now=100.0)
    # Polls between two client reports return the same PositionTicks.
    clock.observe(10_000, paused=False, now=101.0)
    clock.observe(10_000, paused=False, now=102.0)
    assert clock.position_ms(102.0) == 12_000


def test_paused_report_freezes():
    clock = PlaybackClock()
    clock.observe(10_000, paused=True, now=100.0)
    assert clock.paused
    assert clock.position_ms(130.0) == 10_000


def test_pause_without_new_report_freezes_at_estimate():
    clock = PlaybackClock()
    clock.observe(10_000, paused=False, now=100.0)
    clock.observe(10_000, paused=True, now=102.0)
    # Frozen at the estimate (12 s), not jumped back to the stale report (10 s).
    assert clock.position_ms(102.0) == 12_000
    assert clock.position_ms(110.0) == 12_000


def test_resume_without_new_report_continues_from_estimate():
    clock = PlaybackClock()
    clock.observe(10_000, paused=False, now=100.0)
    clock.observe(10_000, paused=True, now=102.0)
    clock.observe(10_000, paused=False, now=110.0)
    assert not clock.paused
    assert clock.position_ms(111.0) == 13_000


def test_reset_forgets_everything():
    clock = PlaybackClock()
    clock.observe(10_000, paused=False, now=100.0)
    clock.reset()
    assert clock.paused
    assert clock.position_ms(200.0) == 0
    # The same position after a reset is a fresh report, not a stale one.
    clock.observe(10_000, paused=False, now=200.0)
    assert clock.position_ms(201.0) == 11_000
