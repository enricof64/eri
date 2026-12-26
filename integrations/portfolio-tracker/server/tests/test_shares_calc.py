# SPDX-License-Identifier: MPL-2.0
"""Shared ownership, the maths: exact cents, largest remainder, property tests with seeded random inputs (no extra dependency). Invented numbers only."""
import random
from fractions import Fraction as F

import pytest

from finance_agent.shares import calc


def rnd_weights(rng, n):
    """n positive weights with at most 4 decimals whose sum is at most 100."""
    cuts = sorted(rng.sample(range(1, 1_000_000), n))
    steps = [b - a for a, b in zip([0] + cuts[:-1], cuts)]
    total = rng.choice([1_000_000, 1_000_000, 900_000, 333_333])
    scaled = [max(1, s * total // cuts[-1]) for s in steps]
    while sum(scaled) > 1_000_000:
        scaled[scaled.index(max(scaled))] -= 1
    return [("k%02d" % i, F(w, 10_000)) for i, w in enumerate(scaled)]


def test_parts_always_add_up_to_the_total_and_nobody_is_a_cent_off():
    rng = random.Random(960)
    for _ in range(3000):
        w = rnd_weights(rng, rng.randint(1, 7))
        cents = rng.choice([0, 1, 2, 3, 99, 100, 101, 33333, rng.randint(0, 10 ** 11)])
        got = calc.allocate(cents, w)
        assert sum(got.values()) == cents
        assert all(v >= 0 for v in got.values())
        assert calc.within_one_cent(cents, w, got)
        rest = calc.HUNDRED - sum(x for _, x in w)
        assert (calc.UNLISTED in got) == (rest > 0)


def test_the_result_does_not_depend_on_the_order_of_the_holders():
    rng = random.Random(7)
    for _ in range(500):
        w = rnd_weights(rng, rng.randint(2, 6))
        cents = rng.randint(1, 10 ** 8)
        a = calc.allocate(cents, w)
        rng.shuffle(w)
        assert calc.allocate(cents, w) == a


def test_a_third_each_of_a_hundred_euros_and_of_one_cent():
    w = [("a", calc.quota_percent(F(1), F(3))), ("b", calc.quota_percent(F(1), F(3))), ("c", calc.quota_percent(F(1), F(3)))]
    assert calc.allocate(10000, w) == {"a": 3334, "b": 3333, "c": 3333}          # the odd cent goes to the smaller key, always
    assert sum(calc.allocate(1, w).values()) == 1
    assert calc.allocate(1, w) == {"a": 1, "b": 0, "c": 0}
    # a quota survives the round trip: 1/3 of the item is 33.3333...% and three of them are exactly 100
    assert sum(x for _, x in w) == 100 and calc.total_ok(x for _, x in w)


def test_the_unclaimed_part_is_reported_never_rescaled():
    got = calc.allocate(1000, [("a", F(50)), ("b", F(30))])
    assert got == {"a": 500, "b": 300, "unlisted": 200}
    assert calc.total_ok([F(50), F(50)]) and not calc.total_ok([F(60), F(40) + F(1, 10000)])
    assert calc.unlisted([F(50), F(30)]) == 20 and calc.unlisted([F(60), F(60)]) == 0


def test_a_whole_item_split_is_the_same_for_every_reader():
    # the same total and the same holders give the same cents whoever asks: 333.33 over 50/50 is 166.67 and 166.66, the extra cent goes to the smaller key
    assert calc.allocate(33333, [("p:alice", F(50)), ("p:bob", F(50))]) == {"p:alice": 16667, "p:bob": 16666}


@pytest.mark.parametrize("bad", ["-1", "abc", "nan", "inf", "1e30", "", None])
def test_amounts_are_refused_not_guessed(bad):
    with pytest.raises(ValueError):
        calc.cents_of(bad)


def test_amounts_round_half_even_to_the_cent():
    assert (calc.cents_of("0.005"), calc.cents_of("0.015"), calc.cents_of("12.345"), calc.cents_of(7)) == (0, 2, 1234, 700)


@pytest.mark.parametrize("bad", ["0", "-5", "100.0001", "12.34567", "x"])
def test_percents_are_between_zero_and_a_hundred_with_four_decimals(bad):
    with pytest.raises(ValueError):
        calc.percent_of(bad)


def test_percent_text_round_trips_exactly():
    for t in ("33.3333", "0.0001", "100", "12.5"):
        assert calc.percent_of(t) == F(calc.fraction_text(calc.percent_of(t)))
