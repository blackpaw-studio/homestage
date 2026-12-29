"""How many short-lived sessions in a row may be restarted for free after a release."""

from director.release_limit import MAX_SHORT_RELEASES, MIN_PLAY_S, Releases


def session(r: Releases, start: float, *stretches: float) -> Releases:
    """A session that plays for each of `stretches`, with a hold after each, and is then released."""
    now = start
    r = r.opened(now)
    for i, played in enumerate(stretches):
        r = r.resumed(now) if i else r
        now += played
        r = r.stopped_playing(now)
    return r.released()


def run(*sessions: tuple[float, ...]) -> Releases:
    r = Releases()
    for i, stretches in enumerate(sessions):
        r = session(r, i * 10_000, *stretches)
    return r


SHORT = (MIN_PLAY_S - 1,)
STEADY = (MIN_PLAY_S,)


def test_only_a_release_too_many_in_a_row_exceeds_the_limit():
    assert not run(*[SHORT] * MAX_SHORT_RELEASES).exceeded
    assert run(*[SHORT] * (MAX_SHORT_RELEASES + 1)).exceeded
    assert run(*[SHORT] * (MAX_SHORT_RELEASES + 2)).exceeded


def test_a_steady_session_starts_the_count_again():
    assert not run(*[SHORT] * MAX_SHORT_RELEASES, STEADY).exceeded
    assert not run(*[SHORT] * MAX_SHORT_RELEASES, STEADY, *[SHORT] * MAX_SHORT_RELEASES).exceeded


def test_a_session_that_played_steadily_before_a_later_short_stretch_is_not_short():
    assert not run(*[SHORT] * MAX_SHORT_RELEASES, (MIN_PLAY_S, 5)).exceeded


def test_short_stretches_do_not_add_up_to_steady_play():
    assert run(*[(MIN_PLAY_S / 2,) * 3] * (MAX_SHORT_RELEASES + 1)).exceeded


def test_steady_play_counts_however_the_session_ended():
    r = run(*[SHORT] * MAX_SHORT_RELEASES).opened(90_000).stopped_playing(90_000 + MIN_PLAY_S)  # never released
    assert not session(r, 95_000, *SHORT).exceeded


def test_forgetting_keeps_what_the_open_session_has_played():
    r = run(*[SHORT] * MAX_SHORT_RELEASES).opened(90_000).forgotten()
    assert not r.stopped_playing(90_005).released().exceeded
    assert r.stopped_playing(90_000 + MIN_PLAY_S).steady
