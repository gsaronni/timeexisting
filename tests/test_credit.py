"""Credited time of a day (phase 4 step 4). Every case is a synthetic ledger replayed with the packaged defaults; times are Copenhagen local time and the figures are `h:mm:ss`, to be checked by hand against the events above them."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

from tests.timeline_helpers import (
    _CPH,
    _HOST,
    INF,
    _t,
    boot,
    covered,
    lock,
    resume,
    start,
    stop,
    suspend,
    unlock,
)
from timeexisting.calendar.days import DayClass
from timeexisting.domain.credit import Answer, Answers, DayCredit, credit_day, day_timeline
from timeexisting.domain.schedule import DayFlag, DayOff, build_day
from timeexisting.ledger.events import Event, Source
from timeexisting.ledger.replay import replay

_TUESDAY = date(2026, 10, 13)
_SATURDAY = date(2026, 10, 17)
_NONE: frozenset[DayFlag] = frozenset()


@pytest.fixture
def credit(cfg):
    """The credit of a day from its events, as seen at `now` (the end of the day unless given), through the real replay and the real plan."""

    def of(
        *events: Event,
        day: date = _TUESDAY,
        flags: frozenset[DayFlag] = _NONE,
        off: DayOff | None = None,
        now: datetime | None = None,
        observed_until: datetime | None = None,
        **answers,
    ) -> DayCredit:
        timeline = replay(events, micro_max=cfg.absence.micro_max, tick=cfg.collector.tick)
        seen_at = now or datetime.combine(day + timedelta(days=1), time(), tzinfo=_CPH).astimezone(UTC)
        stretches = day_timeline(timeline, _HOST, day, _CPH, seen_at, observed_until=observed_until)
        plan = build_day(day, cfg.credit.default_start, flags, cfg, off)
        return credit_day(stretches, plan, cfg, Answers(**answers))

    return of


def _figures(credit: DayCredit) -> tuple[str, str, str, str]:
    """`(credited, withheld, off_hours, inferred)`."""
    return tuple(str(v) for v in (credit.credited, credit.withheld, credit.off_hours, credit.inferred))


def _worked(begin: datetime, end: datetime) -> list[Event]:
    """A collector running from `begin`, unlocked then and locked at `end`."""
    return [start(begin), unlock(begin), lock(end)]


# The named cases of phase 4 step 4.


def test_the_plain_working_day_of_phase_3_step_3(credit):
    # 08:00:05 to 16:30 is 8:29:55; the locked lunch is an absence, paid, and the deduction takes 30m.
    day = [
        unlock(_t(13, 7, 59, 40), Source.LOGON),
        start(_t(13, 8, 0, 5)),
        lock(_t(13, 11, 0)),
        unlock(_t(13, 11, 30)),
        lock(_t(13, 16, 30)),
        suspend(_t(13, 16, 35)),
    ]
    assert _figures(credit(*day)) == ("7:59:55", "0:00:00", "0:00:00", "0:00:00")


_CRASH = _t(13, 14, 2)


def _day_with_downtime() -> list[Event]:
    """08:30 to 16:24, unlocked throughout, with the collector gone from 14:02 to 14:31."""
    return [
        start(_t(13, 8, 30)),
        unlock(_t(13, 8, 30)),
        stop(_CRASH, "unclean", INF),
        start(_t(13, 14, 31)),
        unlock(_t(13, 14, 31)),
        lock(_t(13, 16, 24)),
    ]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (None, ("6:55:00", "0:29:00", "0:00:00", "0:00:00")),
        (Answer.WORK, ("7:24:00", "0:00:00", "0:00:00", "0:00:00")),
        (Answer.AWAY, ("6:55:00", "0:00:00", "0:00:00", "0:00:00")),
        (Answer.REBOOT, ("6:55:00", "0:00:00", "0:00:00", "0:00:00")),
        (Answer.FORGOTTEN, ("6:55:00", "0:00:00", "0:00:00", "0:00:00")),
    ],
)
def test_29m_of_downtime_while_unlocked_waits_for_an_answer(credit, answer, expected):
    downtime = {} if answer is None else {_CRASH: answer}
    assert _figures(credit(*_day_with_downtime(), downtime=downtime)) == expected


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (None, ("7:24:00", "0:00:00", "2:00:00", "0:00:00")),
        (Answer.NOT_WORK, ("7:24:00", "0:00:00", "2:00:00", "0:00:00")),
        (Answer.WORK, ("9:24:00", "0:00:00", "0:00:00", "0:00:00")),
    ],
)
def test_presence_from_19_to_21_waits_for_an_answer(credit, answer, expected):
    """08:30 to 16:24, then 19:00 to 21:00. The evening lies outside the credit window, so it does not make the 2h36m before it an absence, whatever the answer."""
    day = [*_worked(_t(13, 8, 30), _t(13, 16, 24)), unlock(_t(13, 19, 0)), lock(_t(13, 21, 0))]
    assert _figures(credit(*day, off_hours=answer)) == expected


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (None, ("7:24:00", "0:00:00", "0:30:00", "0:00:00")),
        (Answer.WORK, ("7:54:00", "0:00:00", "0:00:00", "0:00:00")),
    ],
)
def test_presence_before_7_opens_no_absence(credit, answer, expected):
    # 06:00 to 06:30, then 08:30 to 16:24: 07:00 to 08:30 is not paid.
    day = [*_worked(_t(13, 6, 0), _t(13, 6, 30)), unlock(_t(13, 8, 30)), lock(_t(13, 16, 24))]
    assert _figures(credit(*day, off_hours=answer)) == expected


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (None, ("10:00:00", "0:00:00", "0:30:00", "0:00:00")),
        (Answer.WORK, ("10:30:00", "0:00:00", "0:00:00", "0:00:00")),
    ],
)
def test_presence_running_across_19_closes_the_absence_before_it(credit, answer, expected):
    # 08:30 to 16:24, then 18:30 to 19:30: its half hour up to 19:00 is inside the window, so 16:24 to 18:30 is paid.
    day = [*_worked(_t(13, 8, 30), _t(13, 16, 24)), unlock(_t(13, 18, 30)), lock(_t(13, 19, 30))]
    assert _figures(credit(*day, off_hours=answer)) == expected


def test_presence_running_across_7_opens_the_absence_after_it(credit):
    # 06:30 to 07:30, then 08:30 to 16:24: its half hour from 07:00 is inside the window, so 07:30 to 08:30 is paid.
    day = [*_worked(_t(13, 6, 30), _t(13, 7, 30)), unlock(_t(13, 8, 30)), lock(_t(13, 16, 24))]
    assert _figures(credit(*day)) == ("8:54:00", "0:00:00", "0:30:00", "0:00:00")


def test_a_half_day(credit):
    # 08:30 to 12:42 is 4:12, less the lunch.
    day = _worked(_t(13, 8, 30), _t(13, 12, 42))
    assert _figures(credit(*day, flags=frozenset({DayFlag.HALF_DAY}))) == (
        "3:42:00",
        "0:00:00",
        "0:00:00",
        "0:00:00",
    )


def test_a_sick_flag_set_at_10_replaces_the_morning(credit):
    # Before the flag, 08:30 to 10:00 credits as worked. After it the day credits 7:24 and not 8:54.
    day = _worked(_t(13, 8, 30), _t(13, 16, 0))
    at_ten = _t(13, 10, 0)
    assert _figures(credit(*day[:2], now=at_ten)) == ("1:30:00", "0:00:00", "0:00:00", "0:00:00")
    assert _figures(credit(*day[:2], now=at_ten, flags=frozenset({DayFlag.SICK}))) == (
        "7:24:00",
        "0:00:00",
        "1:30:00",
        "0:00:00",
    )


@pytest.mark.parametrize(("worked_until", "expected"), [((12, 42), "7:24:00"), ((12, 0), "6:42:00")])
def test_a_partial_ferie_of_3h42m_adds_its_hours_to_the_work(credit, worked_until, expected):
    day = _worked(_t(13, 8, 30), _t(13, *worked_until))
    off = DayOff("ferie", timedelta(hours=3, minutes=42))
    assert credit(*day, off=off).credited == _duration(expected)


@pytest.mark.parametrize(
    ("day", "begin", "end", "elapsed"),
    [
        (date(2026, 10, 25), _t(25, 1, 30), _t(25, 4, 0), "3:30:00"),
        (date(2026, 3, 29), _t(29, 1, 30, month=3), _t(29, 4, 0, month=3), "1:30:00"),
    ],
    ids=["25-hour Sunday", "23-hour Sunday"],
)
def test_a_day_crossing_dst_counts_the_time_that_passed(credit, day, begin, end, elapsed):
    # 01:30 to 04:00 on the clock is 2:30; one hour more passed in October, one less in March.
    assert _figures(credit(*_worked(begin, end), day=day)) == ("0:00:00", "0:00:00", elapsed, "0:00:00")


@pytest.mark.parametrize("day", [23, 26])
def test_the_working_days_around_the_dst_change_credit_alike(credit, day):
    # The Friday in summer time and the Monday in winter time, both 08:30 to 16:24.
    worked = _worked(_t(day, 8, 30), _t(day, 16, 24))
    assert credit(*worked, day=date(2026, 10, day)).credited == timedelta(hours=7, minutes=24)


@pytest.mark.parametrize("answer", [None, Answer.WORK])
def test_a_weekend_with_presence_credits_nothing_and_shows_it(credit, answer):
    day = _worked(_t(17, 10, 0), _t(17, 12, 0))
    assert _figures(credit(*day, day=_SATURDAY, off_hours=answer)) == (
        "0:00:00",
        "0:00:00",
        "2:00:00",
        "0:00:00",
    )


def _duration(text: str) -> timedelta:
    hours, minutes, seconds = (int(part) for part in text.split(":"))
    return timedelta(hours=hours, minutes=minutes, seconds=seconds)


# Absences and downtime.


def test_an_absence_is_paid_only_once_there_is_presence_after_it(credit):
    day = [*_worked(_t(13, 8, 30), _t(13, 9, 0)), suspend(_t(13, 9, 1)), resume(_t(13, 9, 44))]
    assert credit(*day, now=_t(13, 9, 45)).credited == timedelta(minutes=30)
    assert credit(*day, unlock(_t(13, 9, 45)), now=_t(13, 10, 0)).credited == timedelta(hours=1, minutes=30)


def test_downtime_while_locked_is_paid_with_its_absence(credit):
    day = [
        *_worked(_t(13, 8, 30), _t(13, 14, 0)),
        stop(_t(13, 14, 2), "unclean", INF),
        start(_t(13, 14, 31)),
        unlock(_t(13, 14, 35)),
        lock(_t(13, 16, 24)),
    ]
    assert _figures(credit(*day))[:2] == ("7:24:00", "0:00:00")


def test_time_away_after_downtime_while_unlocked_is_an_absence_of_its_own(credit):
    # Unlocked at the stop, found locked at the start: 14:02 to 14:31 is withheld, 14:31 to 14:40 is paid.
    day = [
        *_worked(_t(13, 8, 30), _t(13, 14, 31))[:2],
        stop(_CRASH, "unclean", INF),
        start(_t(13, 14, 31)),
        lock(_t(13, 14, 31)),
        unlock(_t(13, 14, 40)),
        lock(_t(13, 16, 24)),
    ]
    assert _figures(credit(*day))[:2] == ("6:55:00", "0:29:00")


def test_downtime_after_a_boot_start_is_downtime_while_locked(credit):
    # The machine restarted at 14:00 and nobody logged on before the collector was stopped.
    day = [
        *_worked(_t(13, 8, 30), _t(13, 14, 31))[:2],
        stop(_t(13, 13, 50), "session_end"),
        boot(_t(13, 13, 51), "stop"),
        boot(_t(13, 14, 0), "start"),
        covered(_t(13, 13, 50), _t(13, 14, 1)),
        start(_t(13, 14, 1)),
        stop(_t(13, 14, 5), "stop_file"),
        start(_t(13, 14, 30)),
        unlock(_t(13, 14, 30)),
        lock(_t(13, 16, 24)),
    ]
    assert _figures(credit(*day))[:2] == ("7:24:00", "0:00:00")


def test_downtime_with_no_session_event_before_it_is_withheld(credit):
    day = [start(_t(13, 8, 0)), stop(_t(13, 8, 10), "stop_file"), *_worked(_t(13, 8, 30), _t(13, 10, 0))]
    assert _figures(credit(*day))[:2] == ("1:30:00", "0:20:00")


def test_downtime_is_withheld_and_credited_only_inside_the_credit_window(credit):
    # Stopped at 18:30 while unlocked, back at 20:00: 30m of it lie before 19:00.
    day = [
        *_worked(_t(13, 8, 30), _t(13, 20, 0))[:2],
        stop(_t(13, 18, 30), "stop_file"),
        start(_t(13, 20, 0)),
    ]
    assert _figures(credit(*day))[:2] == ("9:30:00", "0:30:00")
    answered = credit(*day, downtime={_t(13, 18, 30): Answer.WORK})
    assert _figures(answered)[:2] == ("10:00:00", "0:00:00")


def test_an_answer_reaches_downtime_that_began_the_day_before(credit):
    # The answer names the interval's own start, on Monday, not the midnight the day view cuts it at.
    day = [
        *_worked(_t(12, 16, 0), _t(12, 17, 0))[:2],
        stop(_t(12, 17, 0), "stop_file"),
        *_worked(_t(13, 8, 0), _t(13, 10, 0)),
    ]
    assert _figures(credit(*day))[:2] == ("2:00:00", "1:00:00")
    answered = credit(*day, downtime={_t(12, 17, 0): Answer.WORK})
    assert _figures(answered)[:2] == ("3:00:00", "0:00:00")


# The credit window and the lunch.


def test_presence_before_7_and_in_the_night_follows_the_same_rule(credit):
    # 00:00 to 00:30 and 06:40 to 07:00 lie outside the window: 50m. 07:00 to 10:00 credits.
    day = [
        *_worked(_t(12, 23, 0), _t(13, 0, 30)),
        unlock(_t(13, 6, 40)),
        lock(_t(13, 10, 0)),
    ]
    assert _figures(credit(*day)) == ("3:00:00", "0:00:00", "0:50:00", "0:00:00")
    assert _figures(credit(*day, off_hours=Answer.WORK)) == ("3:50:00", "0:00:00", "0:00:00", "0:00:00")


@pytest.mark.parametrize(
    ("begin", "end", "expected"),
    [
        ((8, 30), (11, 0), "2:30:00"),  # Never past the window's opening: no deduction.
        ((8, 30), (11, 10), "2:30:00"),  # The deduction has grown to 10m, what lies after 11:00.
        ((8, 30), (11, 30), "2:30:00"),  # All 30m of it.
        ((8, 30), (11, 45), "2:45:00"),
        ((15, 21), (18, 21), "2:30:00"),  # A start after the window keeps the deduction.
        ((11, 0), (11, 20), "0:00:00"),  # And it never takes the day below zero.
    ],
)
def test_the_lunch_is_deducted_from_what_lies_after_its_window_opens(credit, begin, end, expected):
    day = _worked(_t(13, *begin), _t(13, *end))
    assert credit(*day).credited == _duration(expected)


def test_the_credit_stands_still_through_the_lunch_and_never_drops(credit):
    day = _worked(_t(13, 8, 30), _t(13, 16, 24))[:2]
    seen = [credit(*day, now=_t(13, 10, 50) + timedelta(minutes=step)).credited for step in range(60)]
    assert seen == sorted(seen)
    assert seen[10] == seen[40] == _duration("2:30:00")  # 11:00 and 11:30
    assert seen[41] == _duration("2:31:00")


def test_an_absence_across_the_lunch_catches_up_without_a_drop(credit):
    # Locked from 10:50 to 11:40: 50m paid at the unlock, less the 30m.
    day = [*_worked(_t(13, 8, 30), _t(13, 10, 50)), unlock(_t(13, 11, 40))]
    assert credit(*day[:3], now=_t(13, 11, 39)).credited == _duration("2:20:00")
    assert credit(*day, now=_t(13, 11, 41)).credited == _duration("2:41:00")


def test_a_day_that_ends_just_after_11_loses_only_what_lies_after_it(credit):
    # A half day from 07:00 to 11:12: 12m after 11:00, so 4:00 credit and not 3:42.
    day = _worked(_t(13, 7, 0), _t(13, 11, 12))
    assert credit(*day, flags=frozenset({DayFlag.HALF_DAY})).credited == _duration("4:00:00")


def test_an_open_interval_counts_only_as_far_as_it_was_observed(credit):
    # No collector since 10:00, and nothing on record says so: the presence is not carried on to 15:00.
    day = _worked(_t(13, 8, 30), _t(13, 16, 24))[:2]
    seen = credit(*day, now=_t(13, 15, 0), observed_until=_t(13, 10, 0))
    assert _figures(seen) == ("1:30:00", "0:00:00", "0:00:00", "0:00:00")


def test_downtime_runs_on_past_the_last_observation(credit):
    # A stop on record is itself the fact that nobody watched since.
    day = [*_worked(_t(13, 8, 30), _t(13, 16, 24))[:2], stop(_t(13, 10, 0), "stop_file")]
    seen = credit(*day, now=_t(13, 15, 0), observed_until=_t(13, 10, 0))
    assert _figures(seen)[:2] == ("1:30:00", "5:00:00")


def test_a_day_of_evening_work_only_keeps_the_deduction(credit):
    day = _worked(_t(13, 19, 30), _t(13, 21, 30))
    assert credit(*day).credited == timedelta(0)
    assert credit(*day, off_hours=Answer.WORK).credited == _duration("1:30:00")


def test_no_lunch_deducts_nothing(credit):
    day = _worked(_t(13, 8, 30), _t(13, 15, 54))
    assert credit(*day, flags=frozenset({DayFlag.NO_LUNCH})).credited == _duration("7:24:00")


def test_inferred_presence_credits_and_is_reported(credit):
    # A restart too short to be downtime: the hour after it rests on a session nobody has seen since.
    day = [
        *_worked(_t(13, 8, 30), _t(13, 10, 0))[:2],
        stop(_t(13, 9, 0), "unclean", INF),
        start(_t(13, 9, 5)),
        lock(_t(13, 10, 0)),
    ]
    assert _figures(credit(*day)) == ("1:30:00", "0:00:00", "0:00:00", "1:00:00")


# Days off.


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("helligdag", "7:24:00"),
        ("ferie", "7:24:00"),
        ("sygdom", "7:24:00"),
        ("afspadsering", "7:24:00"),
        ("fri", "0:00:00"),
    ],
)
def test_a_full_leave_day_credits_by_its_class_with_an_empty_ledger(credit, label, expected):
    assert _figures(credit(off=DayOff(label))) == (expected, "0:00:00", "0:00:00", "0:00:00")


def test_every_calendar_class_and_whole_day_flag_has_a_credit(credit):
    for label in DayClass:
        if label is not DayClass.WORKING:
            credit(off=DayOff(label.value))
    for flag in DayFlag:
        credit(flags=frozenset({flag}))


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        (DayFlag.SICK, "7:24:00"),
        (DayFlag.OFFSITE, "7:24:00"),
        (DayFlag.AFSPADSERING, "7:24:00"),
        (DayFlag.FRI, "0:00:00"),
    ],
)
def test_a_flag_for_the_whole_day_credits_on_a_weekday_and_never_on_a_weekend(credit, flag, expected):
    assert credit(flags=frozenset({flag})).credited == _duration(expected)
    assert credit(day=_SATURDAY, flags=frozenset({flag})).credited == timedelta(0)


def test_partial_leave_credits_its_hours_unless_unpaid_or_replaced_by_half_day(credit):
    day = _worked(_t(13, 8, 30), _t(13, 10, 30))
    hours = timedelta(hours=2)
    assert credit(*day, off=DayOff("afspadsering", hours)).credited == timedelta(hours=4)
    assert credit(*day, off=DayOff("fri", hours)).credited == timedelta(hours=2)
    half = frozenset({DayFlag.HALF_DAY})
    assert credit(*day, off=DayOff("ferie", hours), flags=half).credited == timedelta(hours=2)
