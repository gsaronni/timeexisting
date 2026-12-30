"""The projected end (phase 4 step 6). Every case is a synthetic ledger replayed with the packaged defaults, on Tuesday 13 October 2026 with a start at 08:30 and so a nominal end at 16:24 unless told otherwise. Times are Copenhagen local time."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

from tests.timeline_helpers import _CPH, _HOST, INF, _t, lock, start, stop, unlock
from timeexisting.domain.credit import NO_ANSWERS, Answer, Answers, credit_day, day_timeline
from timeexisting.domain.day_end import projected_end
from timeexisting.domain.schedule import DayFlag, DayOff, build_day
from timeexisting.ledger.events import Event
from timeexisting.ledger.replay import replay

_TUESDAY = date(2026, 10, 13)
_NONE: frozenset[DayFlag] = frozenset()


@pytest.fixture
def day(cfg):
    """The stretches and the plan of the Tuesday from its events, as seen at `now`."""

    def of(
        *events: Event,
        now: datetime,
        begun: time = time(8, 30),
        flags: frozenset[DayFlag] = _NONE,
        off: DayOff | None = None,
        observed_until: datetime | None = None,
    ):
        timeline = replay(
            [start(_t(13, 0, 0)), *events], micro_max=cfg.absence.micro_max, tick=cfg.collector.tick
        )
        stretches = day_timeline(timeline, _HOST, _TUESDAY, _CPH, now, observed_until=observed_until)
        return stretches, build_day(_TUESDAY, begun, flags, cfg, off)

    return of


@pytest.fixture
def end(cfg, day):
    """The projected end as `HH:MM:SS`."""

    def of(*events: Event, now: datetime, answers: Answers = NO_ANSWERS, **rest) -> str:
        stretches, plan = day(*events, now=now, **rest)
        found = projected_end(stretches, plan, now, cfg, answers)
        assert found.tzinfo is UTC
        return f"{found.astimezone(_CPH):%H:%M:%S}"

    return of


def _down(begin: tuple[int, int], back: tuple[int, int]) -> list[Event]:
    """The collector gone from `begin` to `back`, the session unlocked throughout."""
    return [stop(_t(13, *begin), "unclean", INF), start(_t(13, *back)), unlock(_t(13, *back))]


_IN = unlock(_t(13, 8, 30))
_DOWN_29 = _down((14, 2), (14, 31))
_WORK = Answers(downtime={_t(13, 14, 2): Answer.WORK})
_AWAY = Answers(downtime={_t(13, 14, 2): Answer.AWAY})


@pytest.mark.parametrize("clock", [(8, 30), (10, 0), (11, 0), (11, 15), (11, 30), (14, 0), (16, 24), (18, 0)])
def test_a_day_that_follows_the_schedule_ends_at_the_nominal_end(end, clock):
    assert end(_IN, now=_t(13, *clock)) == "16:24:00"


@pytest.mark.parametrize("clock", [(14, 31), (15, 0), (16, 24), (16, 40), (16, 53), (18, 0)])
def test_withheld_downtime_moves_the_end_by_its_length_and_working_on_does_not_move_it_back(end, clock):
    assert end(_IN, *_DOWN_29, now=_t(13, *clock)) == "16:53:00"


@pytest.mark.parametrize("clock", [(14, 31), (16, 24), (16, 40), (18, 0)])
def test_only_the_answer_work_brings_the_end_back(end, clock):
    assert end(_IN, *_DOWN_29, now=_t(13, *clock), answers=_WORK) == "16:24:00"
    assert end(_IN, *_DOWN_29, now=_t(13, *clock), answers=_AWAY) == "16:53:00"


@pytest.mark.parametrize("answers", [NO_ANSWERS, Answers(downtime={_t(13, 10, 30): Answer.AWAY})])
def test_downtime_across_the_lunch_counts_in_full(end, answers):
    # The deduction is still to come out of the afternoon.
    seen = [_IN, *_down((10, 30), (12, 0))]
    for clock in ((12, 0), (12, 10), (15, 0)):
        assert end(*seen, now=_t(13, *clock), answers=answers) == "17:54:00"


def test_downtime_still_open_counts_as_it_grows_lunch_included(end):
    events = [_IN, stop(_t(13, 10, 30), "unclean", INF)]
    assert end(*events, now=_t(13, 10, 45)) == "16:39:00"
    assert end(*events, now=_t(13, 11, 15)) == "17:09:00"


def test_downtime_after_the_target_was_reached_moves_nothing(end):
    assert end(_IN, *_down((16, 30), (17, 0)), now=_t(13, 17, 30)) == "16:24:00"


def test_downtime_after_the_nominal_end_counts_while_the_target_is_still_open(end):
    events = [_IN, *_DOWN_29, *_down((16, 30), (17, 0))]
    assert end(*events, now=_t(13, 17, 10)) == "17:23:00"


def test_an_absence_drifts_until_the_user_is_back(end):
    away = [_IN, lock(_t(13, 9, 30))]
    assert end(*away, now=_t(13, 10, 0)) == "16:54:00"
    assert end(*away, unlock(_t(13, 10, 0)), now=_t(13, 10, 1)) == "16:24:00"


def test_an_absence_over_the_lunch_window_does_not_drift_for_the_lunch(end):
    away = [_IN, lock(_t(13, 11, 0))]
    assert end(*away, now=_t(13, 11, 30)) == "16:24:00"
    assert end(*away, now=_t(13, 11, 45)) == "16:39:00"


@pytest.mark.parametrize("clock", [(16, 24), (17, 30), (22, 0), (23, 59)])
def test_leaving_early_leaves_a_fixed_shortfall(end, clock):
    # Gone at 15:24, an hour short.
    assert end(_IN, lock(_t(13, 15, 24)), now=_t(13, *clock)) == "17:24:00"


def test_a_start_typed_before_the_first_presence_is_a_shortfall(end):
    assert end(unlock(_t(13, 8, 40)), now=_t(13, 9, 0), begun=time(8, 0)) == "16:34:00"
    assert end(now=_t(13, 8, 20), begun=time(8, 0)) == "16:14:00"


def test_credit_from_before_a_typed_start_makes_up_for_lost_time(end):
    # Nominal end 16:54. Present from 08:30, so 30m are in hand; the downtime takes 29m of them.
    assert end(_IN, *_DOWN_29, now=_t(13, 15, 0), begun=time(9, 0)) == "16:54:00"
    assert end(_IN, *_down((14, 0), (14, 45)), now=_t(13, 15, 0), begun=time(9, 0)) == "17:09:00"
    # Gone at 16:00: 54m of the schedule missed, 30m of them in hand.
    assert end(_IN, lock(_t(13, 16, 0)), now=_t(13, 23, 0), begun=time(9, 0)) == "17:18:00"
    # Present 08:00 to 08:30, then nothing until 09:30: only the half hour after the start is lost.
    early = [unlock(_t(13, 8, 0)), *_down((8, 30), (9, 30))]
    assert end(*early, now=_t(13, 10, 0), begun=time(9, 0)) == "16:54:00"


@pytest.mark.parametrize("clock", [(16, 24), (22, 0)])
def test_leaving_early_after_downtime_adds_the_two(end, clock):
    # 29m withheld, and gone 24m before the nominal end.
    assert end(_IN, *_DOWN_29, lock(_t(13, 16, 0)), now=_t(13, *clock)) == "17:17:00"


def test_a_killed_collector_leaves_the_rest_of_the_schedule_short(end):
    # Last checkpoint at 14:00; it is 15:00.
    assert end(_IN, now=_t(13, 15, 0), observed_until=_t(13, 14, 0)) == "17:24:00"


def test_flags_and_partial_leave_move_the_nominal_end_only(end):
    events = [_IN, *_down((9, 0), (9, 15))]
    now = _t(13, 9, 30)
    assert end(*events, now=now, flags=frozenset({DayFlag.NO_LUNCH})) == "16:09:00"
    assert end(*events, now=now, flags=frozenset({DayFlag.HALF_DAY})) == "12:57:00"
    assert end(*events, now=now, off=DayOff("ferie", timedelta(hours=2))) == "14:39:00"


@pytest.mark.parametrize(
    "holes",
    [
        [],
        [((9, 0), (9, 20))],
        [((10, 50), (11, 10))],
        [((11, 5), (11, 25))],
        [((10, 0), (12, 0)), ((14, 2), (14, 31))],
        [((9, 0), (9, 30)), ((16, 0), (17, 10))],
    ],
)
@pytest.mark.parametrize("flags", [_NONE, frozenset({DayFlag.NO_LUNCH})], ids=["lunch", "no lunch"])
def test_the_end_is_when_the_credit_reaches_the_target(cfg, day, holes, flags):
    """Checked against the credit itself: present from the last event on, the credit first reaches the target at the projected end, whenever it is asked."""
    events = [_IN, *(event for hole in holes for event in _down(*hole))]
    moments = [_t(13, 8, 30) + timedelta(minutes=n) for n in range(10 * 60 + 30)]

    def seen(now: datetime):
        return day(*events, now=now, flags=flags)

    reached = next(
        now for now in moments if credit_day(*(found := seen(now)), cfg).credited >= found[1].target
    )
    last = holes[-1][1] if holes else (8, 30)
    for now in moments[::7]:
        if now >= _t(13, *last):
            assert projected_end(*seen(now), now, cfg) == reached
