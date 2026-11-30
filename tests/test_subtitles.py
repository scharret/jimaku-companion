import pytest
from conftest import event, stream

from companion.subtitles import (
    Cue,
    Track,
    clean_text,
    cues_from_events,
    pick_track,
    subtitle_tracks,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("plain line", "plain line"),
        (r"{\an8}{\pos(10,20)}上の行", "上の行"),
        (r"{\i1}斜体{\i0}です", "斜体です"),
        (r"一行目\N二行目", "一行目\n二行目"),
        (r"一行目\n二行目", "一行目\n二行目"),
        (r"左\h右", "左 右"),
        ("<i>italic</i> text", "italic text"),
        ('<font color="#ff0000">赤</font>', "赤"),
        ("line one<br/>line two<BR>three", "line one\nline two\nthree"),
        ("Tom &amp; Jerry &lt;3 &quot;hi&quot;", 'Tom & Jerry <3 "hi"'),
        ("  spaced    out  ", "spaced out"),
        ("first\n\n   \nsecond", "first\nsecond"),
        ("", ""),
        (r"{\an8}", ""),
        ("<i></i>", ""),
    ],
)
def test_clean_text(raw, expected):
    assert clean_text(raw) == expected


def test_clean_text_keeps_literal_angle_brackets_from_entities():
    # Entities are decoded after tags are stripped: an encoded "<b>" stays visible text.
    assert clean_text("&lt;b&gt;not a tag&lt;/b&gt;") == "<b>not a tag</b>"


def test_cues_from_events_converts_ticks_and_sorts():
    events = [
        event(5_000, 6_500, "second", "2"),
        event(1_000, 2_000, "first", "1"),
        event(5_000, 6_000, "also second, ends earlier", "3"),
    ]
    assert cues_from_events(events) == [
        Cue(1_000, 2_000, "first"),
        Cue(5_000, 6_000, "also second, ends earlier"),
        Cue(5_000, 6_500, "second"),
    ]


def test_cues_from_events_drops_blank_and_tag_only_events():
    events = [
        event(0, 1_000, "   "),
        event(1_000, 2_000, r"{\an8}"),
        {"Id": "x", "Text": None, "StartPositionTicks": 0, "EndPositionTicks": 10},
        event(2_000, 3_000, "kept"),
    ]
    assert cues_from_events(events) == [Cue(2_000, 3_000, "kept")]


def test_cues_from_events_never_ends_before_it_starts():
    bad = {"Text": "x", "StartPositionTicks": 50_000_000, "EndPositionTicks": 10_000_000}
    assert cues_from_events([bad]) == [Cue(5_000, 5_000, "x")]


def test_cues_from_events_tolerates_missing_ticks():
    assert cues_from_events([{"Text": "x"}]) == [Cue(0, 0, "x")]


def test_subtitle_tracks_keeps_text_subtitles_only():
    source = {
        "MediaStreams": [
            stream(0, type_="Video", text=False),
            stream(1, type_="Audio", text=False),
            stream(2, language="JPN", codec="SubRip", external=True, title="Japanese"),
            stream(3, codec="PGSSUB", text=False),
            stream(4, language=None, codec="ass", forced=True, hearing_impaired=True),
        ]
    }
    assert subtitle_tracks(source) == [
        Track(2, "jpn", "Japanese", "subrip", False, False, True),
        Track(4, "", "Track 4", "ass", True, True, False),
    ]


def test_subtitle_tracks_handles_missing_streams():
    assert subtitle_tracks({}) == []
    assert subtitle_tracks({"MediaStreams": None}) == []


def test_track_to_dict():
    track = Track(2, "jpn", "Japanese", "subrip", False, False, True)
    assert track.to_dict() == {
        "index": 2,
        "language": "jpn",
        "title": "Japanese",
        "codec": "subrip",
        "forced": False,
        "hearing_impaired": False,
        "external": True,
    }


def _t(index, language="jpn", codec="subrip", forced=False, hi=False):
    return Track(index, language, f"T{index}", codec, forced, hi, False)


LANGS = ("jpn", "ja")


def test_pick_track_prefers_srt_over_ass_layout():
    tracks = [_t(2, codec="ass"), _t(3, codec="subrip")]
    assert pick_track(tracks, LANGS, None) == 3


def test_pick_track_treats_ssa_as_layout_too():
    tracks = [_t(2, codec="ssa"), _t(3, codec="webvtt")]
    assert pick_track(tracks, LANGS, None) == 3


def test_pick_track_falls_back_to_ass_when_alone():
    assert pick_track([_t(2, codec="ass"), _t(3, language="eng")], LANGS, 3) == 2


def test_pick_track_prefers_non_forced():
    tracks = [_t(2, forced=True), _t(3, codec="ass")]
    # Non-forced beats non-ASS: a forced track only covers signs.
    assert pick_track(tracks, LANGS, None) == 3


def test_pick_track_prefers_non_hearing_impaired():
    assert pick_track([_t(2, hi=True), _t(3)], LANGS, None) == 3


def test_pick_track_follows_language_order():
    tracks = [_t(2, language="ja"), _t(3, language="jpn", codec="ass")]
    # Language order comes first, even before the format preference.
    assert pick_track(tracks, LANGS, None) == 3
    assert pick_track(tracks, ("ja", "jpn"), None) == 2


def test_pick_track_lowest_index_breaks_ties():
    assert pick_track([_t(5), _t(3), _t(4)], LANGS, None) == 3


def test_pick_track_falls_back_to_active_track():
    tracks = [_t(2, language="eng"), _t(3, language="fre")]
    assert pick_track(tracks, LANGS, 3) == 3


def test_pick_track_ignores_unknown_active_track():
    # The TV may show an image track (PGS) we dropped: use the first text track instead.
    tracks = [_t(2, language="eng"), _t(3, language="fre")]
    assert pick_track(tracks, LANGS, 7) == 2
    assert pick_track(tracks, LANGS, None) == 2


def test_pick_track_none_without_tracks():
    assert pick_track([], LANGS, 3) is None
