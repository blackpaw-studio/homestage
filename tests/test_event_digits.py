"""The lantern numbers: every age reads as its digits, inside the clear band of sky above the greeting."""

from __future__ import annotations

import math

import pytest

from director.card.event.digits import LANTERN_H, MAX_LANTERNS, SPACING, Point, digit_rows, digit_slots

AGES = range(1, 121)
BOB = 3.0  # how far a lantern drifts about its slot once it is there
HALF_W, HALF_H = LANTERN_H * .4 + BOB, LANTERN_H / 2 + BOB
SKY = (100, 110, 988, 430)  # clear of the header's pills, the greeting and the frame's edges


def nearest(point: Point, others: tuple[Point, ...]) -> float:
    return min(math.dist(point, o) for o in others if o is not point)


@pytest.mark.parametrize("age", AGES)
def test_every_lantern_stays_in_the_clear_sky(age: int) -> None:
    x0, y0, x1, y1 = SKY
    for p in digit_slots(age):
        assert x0 <= p.x - HALF_W and p.x + HALF_W <= x1
        assert y0 <= p.y - HALF_H and p.y + HALF_H <= y1


@pytest.mark.parametrize("age", AGES)
def test_never_more_lanterns_than_can_gather(age: int) -> None:
    assert 0 < len(digit_slots(age)) <= MAX_LANTERNS


@pytest.mark.parametrize("age", range(10, 121))
def test_digits_stand_further_apart_than_their_own_lanterns(age: int) -> None:
    rows = digit_rows(age)
    assert len(rows) == len(str(age))
    within = max(nearest(p, row) for row in rows for p in row)
    for left, right in zip(rows, rows[1:]):
        assert min(math.dist(a, b) for a in left for b in right) > within * 1.4


@pytest.mark.parametrize("digit", range(10))
def test_a_digit_has_no_lantern_on_another_and_no_hole(digit: int) -> None:
    row = digit_rows(10 + digit)[1]
    gaps = [nearest(p, row) for p in row]
    assert min(gaps) > SPACING * .6
    assert max(gaps) < SPACING * 1.3


@pytest.mark.parametrize("age", AGES)
def test_the_number_is_centred(age: int) -> None:
    xs = [p.x for p in digit_slots(age)]
    assert abs((min(xs) + max(xs)) / 2 - 544) < 5
