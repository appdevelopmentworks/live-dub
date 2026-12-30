import pytest

from livedub.pipeline.pacing import FASTER, NORMAL, SKIP, SUMMARY, Pacer


@pytest.fixture
def pacer(config):
    return Pacer(config["pacing"], 1.25, 1.5)


@pytest.mark.parametrize("backlog,lag,level,speed", [
    (0, 2, NORMAL, 1.25), (3, 2, NORMAL, 1.25), (4, 2, FASTER, 1.33), (6, 5, FASTER, 1.49), (7, 5, FASTER, 1.5),
    (8.1, 5, SUMMARY, 1.5), (0, 6.1, SUMMARY, 1.5), (0, 12.1, SKIP, 1.5)])
def test_levels(pacer, backlog, lag, level, speed):
    assert pacer.update(backlog, lag) == pytest.approx(speed)
    assert pacer.level == level


def test_recovers_one_level_after_two_calm_sentences(pacer):
    pacer.update(0, 13)
    levels = []
    for _ in range(7):
        pacer.update(0, 1)
        levels.append(pacer.level)
    assert levels == [3, 2, 2, 1, 1, 0, 0]


def test_one_busy_sentence_resets_the_calm_count(pacer):
    pacer.update(4, 1)
    for backlog in (0, 4, 0):
        pacer.update(backlog, 1)
    assert pacer.level == FASTER


def test_skips_until_lag_is_small_enough(pacer):
    assert [pacer.should_skip(x) for x in (11, 13, 9, 7, 5, 9)] == [False, True, True, True, False, False]
    assert pacer.level == SKIP


def test_skip_can_be_disabled(config):
    p = Pacer({**config["pacing"], "skip_enabled": False}, 1.25, 1.5)
    assert not p.should_skip(100)
    p.update(0, 100)
    assert p.level == SUMMARY


def test_speeds_can_be_changed_on_the_way(pacer):
    pacer.set_speeds(1.0, 2.0)
    assert pacer.update(0, 1) == 1.0
    assert pacer.update(0, 7) == 2.0


def test_maximum_below_the_base_speed_never_slows_reading_down(config):
    p = Pacer(config["pacing"], 1.6, 1.5)
    assert p.update(0, 1) == p.update(4, 1) == p.update(0, 7) == 1.6
