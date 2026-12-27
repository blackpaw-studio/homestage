"""The splicer's pure playlist model: monotonic sequences, one discontinuity + MAP per cut, a
correct sliding window and delayed deletion. No files, no clock."""

import re

from director.remuxer import SEGMENT_S
from director.splice_model import (
    SPLICE_TARGET_DURATION,
    Delete,
    Link,
    SourcePlaylist,
    SourceSegment,
    advance,
    cut_to,
    open_state,
    parse_source_playlist,
    render,
)

WINDOW = 6
MAX_LAG_S = 6  # a song change or a doorbell seen later than this looks broken


def source(first: int, count: int, duration: float = 1.0, target: int | None = 1) -> SourcePlaylist:
    segs = tuple(SourceSegment(i, f"index{i}.m4s", duration) for i in range(first, first + count))
    return SourcePlaylist("init.mp4", first, target, segs)


def ffmpeg_text(first: int, count: int, duration: float = 1.0) -> str:
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{first}",
             '#EXT-X-MAP:URI="init.mp4"']
    for i in range(first, first + count):
        lines += [f"#EXTINF:{duration:.6f},", f"index{i}.m4s"]
    return "\n".join(lines) + "\n"


def tags(text: str) -> dict[str, int]:
    return {k: int(v) for k, v in re.findall(r"#EXT-X-(MEDIA-SEQUENCE|DISCONTINUITY-SEQUENCE|TARGETDURATION):(\d+)",
                                             text)}


def uris(text: str) -> list[str]:
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def maps(text: str) -> list[str]:
    return re.findall(r'#EXT-X-MAP:URI="([^"]+)"', text)


class Run:
    """Drives the model and checks file-op invariants as it goes."""

    def __init__(self) -> None:
        self.state = open_state(window=WINDOW)
        self.linked: set[str] = set()
        self.deleted: set[str] = set()
        self.renders: list[str] = []
        self.left_at: dict[str, int] = {}  # out name -> appended-count when it left the playlist
        self.appended = 0

    def apply(self, result) -> str:
        before = set(uris(self.renders[-1])) if self.renders else set()
        self.state, ops = result
        for op in ops:
            if isinstance(op, Link):
                self.linked.add(op.out_name)
            else:
                self.deleted.add(op.out_name)
        text = render(self.state)
        listed = set(uris(text))
        self.appended = self.state.next_seq
        for name in before - listed:
            self.left_at.setdefault(name, self.appended)
        for op in ops:
            if isinstance(op, Delete) and not op.out_name.endswith("init.mp4"):
                assert self.appended - self.left_at[op.out_name] >= WINDOW, op.out_name
        assert listed <= self.linked, "every listed URI was linked first"
        assert not listed & self.deleted, "no URI is both deleted and listed"
        assert not set(maps(text)) & self.deleted, "no MAP points at a deleted init"
        self.renders.append(text)
        return text


def test_the_first_cut_has_no_discontinuity_and_starts_with_its_map():
    run = Run()
    text = run.apply(cut_to(run.state, 0, source(0, 2)))
    body = text.split("#EXT-X-DISCONTINUITY-SEQUENCE:0\n", 1)[1]
    assert "#EXT-X-DISCONTINUITY\n" not in text
    assert body.splitlines()[0] == '#EXT-X-MAP:URI="s0-init.mp4"'
    assert uris(text) == ["s0-index0.m4s", "s0-index1.m4s"]
    assert "#EXT-X-ENDLIST" not in text


def test_a_cut_takes_only_the_newest_ready_segments_of_the_new_source():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2)))
    text = run.apply(cut_to(run.state, 1, source(0, 5)))
    assert [u for u in uris(text) if u.startswith("s1-")] == ["s1-index2.m4s", "s1-index3.m4s", "s1-index4.m4s"]


def test_five_switches_keep_sequences_monotonic_and_mark_every_cut_once():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2)))
    for src in range(1, 6):
        for n in range(3, 6):  # the live source grows a few segments
            run.apply(advance(run.state, source(0, n)))
        run.apply(cut_to(run.state, src, source(10, 2)))
        text = run.renders[-1]
        assert text.count("#EXT-X-DISCONTINUITY\n") == sum(1 for e in run.state.window if e.discontinuity)
    seqs = [tags(t)["MEDIA-SEQUENCE"] for t in run.renders]
    assert seqs == sorted(seqs)
    assert all(len(uris(t)) <= WINDOW for t in run.renders)
    total_discs = 5
    in_window = sum(1 for e in run.state.window if e.discontinuity)
    assert tags(run.renders[-1])["DISCONTINUITY-SEQUENCE"] == total_discs - in_window


def test_every_discontinuity_is_followed_by_the_new_sources_map():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2)))
    text = run.apply(cut_to(run.state, 1, source(0, 2)))
    lines = text.splitlines()
    i = lines.index("#EXT-X-DISCONTINUITY")
    assert lines[i + 1] == '#EXT-X-MAP:URI="s1-init.mp4"'
    assert lines[i + 3] == "s1-index0.m4s"


def test_discontinuity_sequence_counts_discontinuities_that_slid_out():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2)))
    run.apply(cut_to(run.state, 1, source(0, 2)))
    assert tags(run.renders[-1])["DISCONTINUITY-SEQUENCE"] == 0
    for n in range(3, 3 + WINDOW):
        run.apply(advance(run.state, source(0, n)))
    assert "#EXT-X-DISCONTINUITY\n" not in run.renders[-1]
    assert tags(run.renders[-1])["DISCONTINUITY-SEQUENCE"] == 1


def test_the_first_entry_keeps_a_map_after_its_discontinuity_slides_out():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2)))
    run.apply(cut_to(run.state, 1, source(0, 2)))
    for n in range(3, 3 + WINDOW):
        text = run.apply(advance(run.state, source(0, n)))
        body = text.split("\n", 5)[5]
        assert body.startswith("#EXT-X-DISCONTINUITY\n#EXT-X-MAP") or body.startswith("#EXT-X-MAP")


def test_evicted_segments_are_deleted_only_a_full_window_later():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2)))
    for n in range(3, 30):
        run.apply(advance(run.state, source(max(0, n - 6), min(n, 6))))
    assert "s0-index0.m4s" in run.deleted  # the Run helper asserted the full-window lag on each delete
    assert "s0-index20.m4s" not in run.deleted
    assert "s0-init.mp4" not in run.deleted  # the live source still uses it


def test_an_old_sources_init_goes_once_nothing_kept_uses_it():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2)))
    run.apply(cut_to(run.state, 1, source(0, 2)))
    for n in range(3, 3 + 3 * WINDOW):
        run.apply(advance(run.state, source(0, n)))
    assert "s0-init.mp4" in run.deleted
    assert "s1-init.mp4" not in run.deleted


def test_advance_after_the_source_drops_segments_never_reorders_or_duplicates():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2)))
    run.apply(advance(run.state, source(4, 3)))  # 2 and 3 slid out of the source before we saw them
    run.apply(advance(run.state, source(4, 3)))  # nothing new
    run.apply(advance(run.state, source(5, 3)))
    assert uris(run.renders[-1]) == ["s0-index0.m4s", "s0-index1.m4s", "s0-index4.m4s", "s0-index5.m4s",
                                     "s0-index6.m4s", "s0-index7.m4s"]


def test_target_duration_is_the_encoders_segment_length():
    """Players start three target durations behind the live edge, so a target above the real segment length
    (it was once 6 over 2 s segments) puts viewers at the back of the whole window."""
    assert SPLICE_TARGET_DURATION == SEGMENT_S
    run = Run()
    text = run.apply(cut_to(run.state, 0, source(0, 3, duration=SEGMENT_S)))
    assert tags(text)["TARGETDURATION"] == SEGMENT_S


def test_a_receiver_that_fell_behind_is_never_more_than_a_few_seconds_late():
    """One that resumes after a network stall keeps its delay for as long as its next segment is still listed."""
    run = Run()
    run.state = open_state()
    run.apply(cut_to(run.state, 0, source(0, 3)))
    for n in range(4, 30):
        text = run.apply(advance(run.state, source(0, n)))
    listed_s = sum(float(d) for d in re.findall(r"#EXTINF:([0-9.]+),", text))
    assert 3 * tags(text)["TARGETDURATION"] < listed_s <= MAX_LAG_S


def test_target_duration_is_fixed_for_the_whole_session_across_card_and_stream_segments():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2, duration=1.0)))  # a card
    run.apply(cut_to(run.state, 1, source(0, 2, duration=1.04)))  # a composited stream's forced keyframes
    for n in range(3, 10):
        run.apply(advance(run.state, source(0, n, duration=1.04)))
    run.apply(cut_to(run.state, 2, source(0, 2, duration=1.16)))  # back to a card (HEVC tail rounds to 1)
    targets = {tags(t)["TARGETDURATION"] for t in run.renders}
    assert targets == {SPLICE_TARGET_DURATION}
    for text in run.renders:
        durs = [float(d) for d in re.findall(r"#EXTINF:([0-9.]+),", text)]
        assert all(round(d) <= SPLICE_TARGET_DURATION for d in durs)


def test_a_segment_longer_than_the_ceiling_is_never_under_declared():
    run = Run()
    run.apply(cut_to(run.state, 0, source(0, 2, duration=1.0)))
    text = run.apply(cut_to(run.state, 1, source(0, 2, duration=7.4, target=8)))
    assert tags(text)["TARGETDURATION"] >= 7


def test_parse_reads_ffmpeg_output():
    playlist = parse_source_playlist(ffmpeg_text(4, 3))
    assert playlist == SourcePlaylist("init.mp4", 4, 2, (SourceSegment(4, "index4.m4s", 1.0),
                                                         SourceSegment(5, "index5.m4s", 1.0),
                                                         SourceSegment(6, "index6.m4s", 1.0)))


def test_partial_garbage_or_unsafe_playlists_are_ignored():
    full = ffmpeg_text(0, 3)
    partial = full.rsplit("\n", 2)[0] + "\n"  # ends on an EXTINF whose URI is not written yet
    assert parse_source_playlist(partial) is None
    assert parse_source_playlist("") is None
    assert parse_source_playlist("not a playlist") is None
    assert parse_source_playlist(full.replace('URI="init.mp4"', 'URI="../init.mp4"')) is None
    assert parse_source_playlist(full.replace("index1.m4s", "../../etc/passwd")) is None
    assert parse_source_playlist(full.replace("#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-MEDIA-SEQUENCE:x")) is None
    state = open_state()
    assert advance(state, None) == (state, ())
