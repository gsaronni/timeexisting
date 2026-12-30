"""The week and lifetime balances and the remaining week (phase 4 step 5). Every case is a synthetic ledger replayed with the packaged defaults; times are Copenhagen local time and the figures can be checked by hand against the events.

The week used throughout is ISO week 42 of 2026, Monday 12 to Sunday 18 October. The plain day, `_full`, is 08:30 to 16:24: 7h54m less the lunch, exactly the daily target.
"""

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta

import pytest

from tests.timeline_helpers import _CPH, _HOST, _t, lock, start, stop, unlock
from timeexisting.calendar.days import Calendar, DayClass, Entry
from timeexisting.domain.balance import (
    Books,
    DayBalance,
    day_balances,
    in_week_of,
    lifetime_balance,
    outlook,
    recovery,
    remaining_week,
    week_balance,
)
from timeexisting.domain.schedule import DayFlag
from timeexisting.ledger.events import Event
from timeexisting.ledger.replay import replay

_MONDAY = date(2026, 10, 12)
_FRIDAY = date(2026, 10, 16)
_DAY = timedelta(hours=7, minutes=24)
_ZERO = timedelta(0)


def _hm(hours: int, minutes: int = 0) -> timedelta:
    return timedelta(hours=hours, minutes=minutes)


def _full(day: int, *, month: int = 10) -> list[Event]:
    return [unlock(_t(day, 8, 30, month=month)), lock(_t(day, 16, 24, month=month))]


def _leave(
    day_class: DayClass, first: date, last: date | None = None, hours: timedelta | None = None
) -> Entry:
    return Entry(f"test.{day_class}", day_class, first, last or first, hours)


@pytest.fixture
def books(cfg):
    """`Books` from events, as seen at `now`. The collector starts at midnight on the Monday unless told otherwise."""

    def of(
        *events: Event,
        now: datetime,
        since: datetime | None = None,
        flags: dict[date, frozenset[DayFlag]] | None = None,
        leave: tuple[Entry, ...] = (),
        begun: time | None = time(8, 30),
        observed_until: datetime | None = None,
    ) -> Books:
        timeline = replay(
            [start(since or _t(12, 0, 0)), *events],
            micro_max=cfg.absence.micro_max,
            tick=cfg.collector.tick,
        )
        return Books(
            timeline=timeline,
            host=_HOST,
            now=now,
            flags=flags or {},
            day_off=Calendar(leave=leave).day_off,
            start=begun,
            observed_until=observed_until,
        )

    return of


@pytest.fixture
def opened(cfg):
    """The packaged config with `[balance]` replaced."""

    def of(day: date, opening: timedelta = _ZERO):
        return replace(cfg, balance=replace(cfg.balance, opening_date=day, opening=opening))

    return of


def _by_day(days: tuple[DayBalance, ...]) -> dict[int, DayBalance]:
    return {entry.day.day: entry for entry in days}


# The week balance


def test_a_week_of_plain_days_is_level_on_the_whole_second(books, cfg):
    events = [event for day in range(12, 17) for event in _full(day)]
    days = day_balances(books(*events, now=_t(16, 20, 0)), _MONDAY, cfg)
    assert [entry.day for entry in days] == [_MONDAY + timedelta(days=offset) for offset in range(5)]
    assert [entry.balance for entry in days] == [_ZERO] * 5
    assert week_balance(days) == _ZERO


def test_the_week_balance_adds_surplus_and_deficit(books, cfg):
    # Monday 45m longer, Tuesday 1h15m shorter, Wednesday plain.
    events = [
        *_full(12)[:1],
        lock(_t(12, 17, 9)),
        *_full(13)[:1],
        lock(_t(13, 15, 9)),
        *_full(14),
    ]
    days = _by_day(day_balances(books(*events, now=_t(14, 18, 0)), _MONDAY, cfg))
    assert [days[day].balance for day in (12, 13, 14)] == [_hm(0, 45), -_hm(1, 15), _ZERO]
    assert week_balance(tuple(days.values())) == -_hm(0, 30)


def test_monday_before_the_first_unlock_is_level(books, cfg):
    for minute in (_t(12, 7, 0), _t(12, 9, 45)):
        assert week_balance(day_balances(books(now=minute, begun=None), _MONDAY, cfg)) == _ZERO


def test_a_past_day_without_presence_owes_its_whole_target(books, cfg):
    days = day_balances(books(now=_t(13, 7, 0), begun=None), _MONDAY, cfg)
    assert [entry.balance for entry in days] == [-_DAY, _ZERO]


@pytest.mark.parametrize("clock", [(9, 0), (10, 59), (11, 0), (11, 10), (11, 30), (13, 0), (16, 24)])
def test_today_is_level_all_day_while_the_schedule_is_followed(books, cfg, clock):
    """Target and credit both stop from 11:00 to 11:30, so the balance shows no passing deficit at the lunch."""
    today = day_balances(books(*_full(12)[:1], now=_t(12, *clock)), _MONDAY, cfg)
    assert week_balance(today) == _ZERO


def test_todays_target_stops_at_the_nominal_end(books, cfg):
    (today,) = day_balances(books(*_full(12)[:1], now=_t(12, 17, 0)), _MONDAY, cfg)
    assert (today.target, today.balance) == (_DAY, _hm(0, 36))


def test_today_stands_still_while_away_and_catches_up_at_the_unlock(books, cfg):
    events = [unlock(_t(12, 8, 30)), lock(_t(12, 9, 30))]
    (away,) = day_balances(books(*events, now=_t(12, 10, 0)), _MONDAY, cfg)
    assert (away.credited, away.balance) == (_hm(1), -_hm(0, 30))
    (back,) = day_balances(books(*events, unlock(_t(12, 10, 0)), now=_t(12, 10, 1)), _MONDAY, cfg)
    assert (back.credited, back.balance) == (_hm(1, 31), _ZERO)


def test_presence_nobody_observed_is_not_credited(books, cfg):
    # The collector died at 10:00 on Monday without a word, and it is Tuesday.
    seen = books(*_full(12)[:1], now=_t(13, 8, 0), begun=None, observed_until=_t(12, 10, 0))
    monday, tuesday = day_balances(seen, _MONDAY, cfg)
    assert monday.credited == _hm(1, 30)
    assert tuesday.credited == _ZERO


def test_a_collector_stopped_while_unlocked_withholds_every_day_it_spans(books, cfg):
    """Stopped on Thursday at 15:00, still down on Monday at 09:00. Each working day withholds up to 19:00 and stays a deficit until answered; the weekend asks nothing."""
    events = [*_full(15)[:1], stop(_t(15, 15, 0), "stop_file")]
    days = _by_day(day_balances(books(*events, now=_t(19, 9, 0), begun=None), date(2026, 10, 15), cfg))
    assert {day: entry.withheld for day, entry in days.items()} == {
        15: _hm(4),
        16: _hm(12),
        17: _ZERO,
        18: _ZERO,
        19: _hm(2),
    }
    assert [days[day].balance for day in (15, 16, 17, 18, 19)] == [
        _hm(6) - _DAY,
        -_DAY,
        _ZERO,
        _ZERO,
        _ZERO,
    ]


def test_weekend_presence_moves_no_balance_and_shows(books, cfg):
    events = [unlock(_t(17, 10, 0)), lock(_t(17, 12, 0))]
    (saturday,) = day_balances(books(*events, now=_t(17, 13, 0)), date(2026, 10, 17), cfg)
    assert (saturday.off, saturday.balance, saturday.off_hours) == ("weekend", _ZERO, _hm(2))


def test_a_weekday_outside_the_contract_is_a_weekend(books, cfg):
    four_days = replace(cfg, contract=replace(cfg.contract, working_days=("mon", "tue", "wed", "thu")))
    flags = {_FRIDAY: frozenset({DayFlag.AFSPADSERING})}
    (friday,) = day_balances(books(*_full(16), now=_t(16, 18, 0), flags=flags), _FRIDAY, four_days)
    assert (friday.credited, friday.target, friday.debit) == (_ZERO, _ZERO, _ZERO)


# Leave


@pytest.mark.parametrize(
    ("day_class", "credited", "debit"),
    [
        (DayClass.HELLIGDAG, _DAY, _ZERO),
        (DayClass.FERIE, _DAY, _ZERO),
        (DayClass.SYGDOM, _DAY, _ZERO),
        (DayClass.AFSPADSERING, _DAY, _DAY),
        (DayClass.FRI, _ZERO, _ZERO),
    ],
)
@pytest.mark.parametrize("now", [_t(12, 0, 5), _t(12, 12, 0), _t(13, 7, 0)], ids=["midnight", "noon", "past"])
def test_a_leave_day_is_neutral_in_the_week_at_any_hour(books, cfg, day_class, credited, debit, now):
    seen = books(now=now, begun=None, leave=(_leave(day_class, _MONDAY),))
    monday = day_balances(seen, _MONDAY, cfg)[0]
    assert (monday.credited, monday.balance, monday.debit) == (credited, _ZERO, debit)


def test_a_partial_leave_day_is_neutral_from_the_morning_on(books, cfg):
    # 3h42m of leave, then 08:30 to 12:42 worked.
    leave = (_leave(DayClass.AFSPADSERING, _MONDAY, hours=_hm(3, 42)),)
    before = books(now=_t(12, 7, 0), begun=None, leave=leave)
    (morning,) = day_balances(before, _MONDAY, cfg)
    assert (morning.credited, morning.balance, morning.debit) == (_hm(3, 42), _ZERO, _hm(3, 42))
    worked = [unlock(_t(12, 8, 30)), lock(_t(12, 12, 42))]
    (evening,) = day_balances(books(*worked, now=_t(12, 18, 0), leave=leave), _MONDAY, cfg)
    assert (evening.credited, evening.target, evening.balance) == (_DAY, _DAY, _ZERO)


def test_a_partial_fri_lowers_the_target_and_a_half_day_halves_it(books, cfg):
    worked = [unlock(_t(12, 8, 30)), lock(_t(12, 12, 42))]
    leave = (_leave(DayClass.FRI, _MONDAY, hours=_hm(3, 42)),)
    flags = {_MONDAY: frozenset({DayFlag.HALF_DAY})}
    for seen in (
        books(*worked, now=_t(12, 18, 0), leave=leave),
        books(*worked, now=_t(12, 18, 0), flags=flags),
    ):
        (monday,) = day_balances(seen, _MONDAY, cfg)
        assert (monday.credited, monday.target) == (_hm(3, 42), _hm(3, 42))


# The lifetime balance


def test_the_lifetime_balance_is_the_opening_plus_every_daily_line(books, opened):
    """Live check 8, across a weekend and a day of afspadsering, with seconds and microseconds in the ledger."""
    odd = timedelta(seconds=13, microseconds=654321)
    events = [
        *_full(12),
        unlock(_t(13, 8, 30) + odd),
        lock(_t(13, 17, 0) + odd / 2),
        *_full(14),
        unlock(_t(19, 8, 31) + odd / 3),
        lock(_t(19, 16, 0) + odd),
    ]
    leave = (_leave(DayClass.AFSPADSERING, date(2026, 10, 15)), _leave(DayClass.FERIE, _FRIDAY))
    config = opened(_MONDAY, -_hm(1, 30))
    days = day_balances(books(*events, now=_t(19, 18, 0), leave=leave), _MONDAY, config)
    assert len(days) == 8
    for entry in days:
        assert entry.balance.microseconds == entry.credited.microseconds == 0
    assert _by_day(days)[15].debit == _DAY
    printed = sum((entry.balance - entry.debit for entry in days), _ZERO)
    assert lifetime_balance(days, config) == -_hm(1, 30) + printed
    # Tuesday 8:29:53 less the lunch, Monday the 19th 7:29:09 less the lunch, less the afspadsering.
    assert printed == timedelta(minutes=35, seconds=53) - timedelta(minutes=24, seconds=51) - _DAY


def test_afspadsering_debits_the_lifetime_and_not_the_week(books, opened):
    config = opened(_MONDAY)
    seen = books(now=_t(12, 12, 0), leave=(_leave(DayClass.AFSPADSERING, _MONDAY),))
    days = day_balances(seen, _MONDAY, config)
    assert week_balance(days) == _ZERO
    assert lifetime_balance(days, config) == -_DAY


def test_days_before_the_opening_are_never_derived(books, opened):
    config = opened(date(2026, 10, 14), _hm(1))
    seen = books(*_full(14), now=_t(14, 18, 0))
    days = day_balances(seen, _MONDAY, config)
    assert [entry.day.day for entry in days] == [14]
    assert week_balance(days) == _ZERO
    assert lifetime_balance(days, config) == _hm(1)


def test_an_opening_still_to_come_is_the_whole_balance(books, opened):
    config = opened(date(2026, 11, 2), _hm(1))
    days = day_balances(books(*_full(12), now=_t(12, 18, 0)), _MONDAY, config)
    assert days == ()
    assert lifetime_balance(days, config) == _hm(1)


def test_the_week_is_the_iso_week_of_today(books, opened):
    config = opened(date(2026, 10, 5))
    seen = books(*_full(12), now=_t(12, 18, 0), since=_t(5, 0, 0))
    days = day_balances(seen, config.balance.opening_date, config)
    assert [entry.day for entry in in_week_of(days, date(2026, 10, 12))] == [_MONDAY]
    assert len(in_week_of(days, date(2026, 10, 11))) == 7
    assert lifetime_balance(days, config) == -5 * _DAY


@pytest.mark.parametrize(
    ("first", "last"),
    [(date(2026, 10, 19), date(2026, 10, 30)), (date(2026, 3, 23), date(2026, 4, 1))],
    ids=["25 October", "29 March"],
)
def test_a_dst_change_moves_no_balance(books, opened, first, last):
    """Plain days on both sides of the Sunday the clock changes."""
    config = opened(first)
    count = (last - first).days + 1
    weekdays = [day for n in range(count) if (day := first + timedelta(days=n)).weekday() < 5]
    events = [event for day in weekdays for event in _full(day.day, month=day.month)]
    now = datetime.combine(last, time(18), tzinfo=_CPH).astimezone(UTC)
    since = datetime.combine(first, time(), tzinfo=_CPH).astimezone(UTC)
    days = day_balances(books(*events, now=now, since=since), first, config)
    assert len(days) == count
    assert lifetime_balance(days, config) == _ZERO


# The remaining week


def test_before_monday_starts_the_whole_week_remains(books, cfg):
    assert remaining_week(books(now=_t(12, 7, 0), begun=None), cfg) == cfg.contract.weekly_target


def test_the_remaining_week_is_the_target_less_what_was_credited(books, cfg):
    # Monday plain, Tuesday nothing: the missed day stays to be worked. Wednesday 08:30 to 10:00.
    events = [*_full(12), unlock(_t(14, 8, 30))]
    assert remaining_week(books(*events, now=_t(14, 10, 0)), cfg) == _hm(37) - _DAY - _hm(1, 30)


def test_the_remaining_week_never_goes_below_zero(books, cfg):
    events = [event for day in range(12, 17) for event in (unlock(_t(day, 7, 0)), lock(_t(day, 18, 0)))]
    assert remaining_week(books(*events, now=_t(16, 20, 0)), cfg) == _ZERO


def test_leave_still_to_come_counts_as_credited_a_partial_day_by_its_hours(books, cfg):
    leave = (
        _leave(DayClass.FERIE, date(2026, 10, 14)),
        _leave(DayClass.AFSPADSERING, date(2026, 10, 15), hours=_hm(2)),
    )
    seen = books(now=_t(12, 7, 0), begun=None, leave=leave)
    assert remaining_week(seen, cfg) == _hm(37) - _DAY - _hm(2)


def test_a_holiday_still_to_come_counts_as_credited(books, cfg):
    # Week 53 of 2026 holds Friday 1 January 2027.
    seen = books(now=_t(28, 7, 0, month=12), begun=None)
    assert remaining_week(seen, cfg) == _hm(37) - _DAY


@pytest.mark.parametrize("day", [12, 14, 16], ids=["past", "today", "to come"])
def test_fri_and_half_day_lower_the_weekly_target(books, cfg, day):
    now = _t(14, 7, 0)
    fri = books(now=now, begun=None, leave=(_leave(DayClass.FRI, date(2026, 10, day)),))
    assert remaining_week(fri, cfg) == _hm(37) - _DAY
    part = books(now=now, begun=None, leave=(_leave(DayClass.FRI, date(2026, 10, day), hours=_hm(2)),))
    assert remaining_week(part, cfg) == _hm(35)
    half = books(now=now, begun=None, flags={date(2026, 10, day): frozenset({DayFlag.HALF_DAY})})
    assert remaining_week(half, cfg) == _hm(37) - _DAY / 2


def test_a_sick_day_is_credited_and_not_left_to_do(books, cfg):
    seen = books(now=_t(12, 7, 0), begun=None, flags={_MONDAY: frozenset({DayFlag.SICK})})
    assert remaining_week(seen, cfg) == 4 * _DAY


def test_days_before_the_opening_are_not_work_left_to_do(books, opened):
    seen = books(now=_t(14, 7, 0), begun=None)
    assert remaining_week(seen, opened(date(2026, 10, 14))) == 3 * _DAY


# Today's outlook


def test_the_outlook_has_both_ends_the_drift_and_the_lunch(books, cfg):
    # Lunch of 48m, then 29m of downtime while unlocked.
    events = [
        *_full(12)[:1],
        lock(_t(12, 11, 4)),
        unlock(_t(12, 11, 52)),
        stop(_t(12, 14, 2), "unclean"),
        start(_t(12, 14, 31)),
        unlock(_t(12, 14, 31)),
    ]
    seen = outlook(books(*events, now=_t(12, 15, 0)), cfg)
    assert f"{seen.nominal_end:%H:%M} {seen.projected_end:%H:%M}" == "16:24 16:53"
    assert (seen.drift, seen.lunch.duration, seen.deduction) == (_hm(0, 29), _hm(0, 48), _hm(0, 30))


def test_the_drift_is_in_whole_seconds(books, cfg):
    late = unlock(_t(12, 8, 30) + timedelta(seconds=45, microseconds=600000))
    assert outlook(books(late, now=_t(12, 9, 0)), cfg).drift == timedelta(seconds=45)


def _down(day: int, begin: tuple[int, int], back: tuple[int, int]) -> list[Event]:
    """The collector gone from `begin` to `back`, the session unlocked throughout."""
    return [stop(_t(day, *begin), "unclean"), start(_t(day, *back)), unlock(_t(day, *back))]


def test_a_day_left_early_is_short_once_its_projected_end_has_passed(books, cfg):
    # Gone at 15:24, an hour short: projected 17:24.
    left = [*_full(12)[:1], lock(_t(12, 15, 24))]
    for clock, short in (((17, 0), None), ((17, 24), None), ((17, 25), _hm(1)), ((23, 0), _hm(1))):
        seen = outlook(books(*left, now=_t(12, *clock)), cfg)
        assert (seen.short, seen.drift) == (short, _hm(1))


def test_a_day_whose_target_is_reached_is_never_short(books, cfg):
    # Present until 17:30 with 29m of downtime: the target is reached at 16:53.
    events = [*_full(12)[:1], *_down(12, (14, 2), (14, 31)), lock(_t(12, 17, 30))]
    for clock in ((16, 52), (16, 53), (17, 0), (22, 0)):
        assert outlook(books(*events, now=_t(12, *clock)), cfg).short is None


def test_the_shortfall_is_what_the_days_line_owes(books, cfg):
    # 29m of downtime, gone at 16:00: 6h31m credited. With 2h of leave the target is 2h less and so is the end.
    events = [*_full(12)[:1], *_down(12, (14, 2), (14, 31)), lock(_t(12, 16, 0))]
    seen = books(*events, now=_t(12, 22, 0))
    (monday,) = day_balances(seen, _MONDAY, cfg)
    assert outlook(seen, cfg).short == -monday.balance == _hm(0, 53)
    leave = (_leave(DayClass.FERIE, _MONDAY, hours=_hm(2)),)
    partial = books(*_full(12)[:1], lock(_t(12, 14, 0)), now=_t(12, 22, 0), leave=leave)
    (monday,) = day_balances(partial, _MONDAY, cfg)
    assert outlook(partial, cfg).short == -monday.balance == _hm(0, 24)


def test_an_end_after_the_credit_window_is_marked_while_it_is_ahead(books, cfg):
    # 3h of downtime put the end at 19:24; 2h36m put it at 19:00 exactly.
    late = [*_full(12)[:1], *_down(12, (12, 0), (15, 0))]
    for clock in ((15, 0), (19, 10)):
        seen = outlook(books(*late, now=_t(12, *clock)), cfg)
        assert (f"{seen.projected_end:%H:%M}", seen.past_latest, seen.short) == ("19:24", True, None)
    over = outlook(books(*late, now=_t(12, 19, 30)), cfg)
    assert (over.past_latest, over.short) == (False, _hm(0, 24))
    exact = [*_full(12)[:1], *_down(12, (12, 0), (14, 36))]
    seen = outlook(books(*exact, now=_t(12, 15, 0)), cfg)
    assert (f"{seen.projected_end:%H:%M}", seen.past_latest) == ("19:00", False)


def test_a_late_nominal_end_is_not_marked_once_the_target_is_reached(books, cfg):
    # Present from 08:30 with a start typed as 12:00, so a nominal end at 19:54, and the target reached at 16:24.
    seen = [outlook(books(*_full(12)[:1], now=_t(12, *c), begun=time(12)), cfg) for c in ((16, 0), (17, 0))]
    assert [entry.past_latest for entry in seen] == [True, False]


def test_a_day_without_an_end_has_no_outlook(books, cfg, opened):
    now = _t(12, 10, 0)
    assert outlook(books(now=now, begun=None), cfg) is None
    assert outlook(books(now=now, leave=(_leave(DayClass.FERIE, _MONDAY),)), cfg) is None
    assert outlook(books(now=now, flags={_MONDAY: frozenset({DayFlag.SICK})}), cfg) is None
    assert outlook(books(now=_t(17, 10, 0)), cfg) is None
    assert outlook(books(now=now), opened(date(2026, 10, 13))) is None


# The recovery estimate


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (_t(12, 9, 0), (12, 5)),
        (_t(12, 16, 23), (12, 5)),
        (_t(12, 16, 24), (15, 4)),  # Monday is over.
        (_t(13, 7, 0), (15, 4)),
        (_t(14, 12, 0), (20, 3)),
        (_t(15, 20, 0), (60, 1)),
        (_t(16, 12, 0), (60, 1)),
        (_t(16, 16, 23), (60, 1)),  # Friday counts until its nominal end, like any other day.
        (_t(16, 16, 24), None),
        (_t(17, 9, 0), None),
        (_t(18, 9, 0), None),
    ],
)
def test_an_hour_short_is_spread_over_the_working_days_left(books, cfg, now, expected):
    found = recovery(books(now=now), -_hm(1), cfg)
    assert (None if found is None else (found.minutes, found.days)) == expected


@pytest.mark.parametrize("balance", [_ZERO, _hm(1)])
def test_nothing_owed_needs_no_recovery(books, cfg, balance):
    assert recovery(books(now=_t(13, 9, 0)), balance, cfg) is None


def test_the_minutes_are_rounded_up(books, cfg):
    now = _t(14, 9, 0)
    assert recovery(books(now=now), -_hm(0, 40), cfg).minutes == 14
    assert recovery(books(now=now), -_hm(0, 45), cfg).minutes == 15
    assert recovery(books(now=now), -timedelta(seconds=1), cfg).minutes == 1


def test_leave_and_flags_are_not_days_left_and_a_partial_day_is(books, cfg):
    leave = (
        _leave(DayClass.FERIE, date(2026, 10, 15)),
        _leave(DayClass.FERIE, _FRIDAY, hours=_hm(3)),
    )
    now = _t(13, 9, 0)
    assert recovery(books(now=now, leave=leave), -_hm(1), cfg).days == 3
    sick = {date(2026, 10, 13): frozenset({DayFlag.SICK})}
    assert recovery(books(now=now, leave=leave, flags=sick), -_hm(1), cfg).days == 2


def test_a_holiday_is_not_a_day_left(books, cfg):
    # Friday 1 January 2027: on Thursday evening nothing is left.
    assert recovery(books(now=_t(28, 9, 0, month=12)), -_hm(1), cfg).days == 4
    assert recovery(books(now=_t(31, 20, 0, month=12)), -_hm(1), cfg) is None


def test_a_weekday_outside_the_contract_is_not_a_day_left(books, cfg):
    four_days = replace(cfg, contract=replace(cfg.contract, working_days=("mon", "tue", "wed", "thu")))
    assert recovery(books(now=_t(15, 16, 23)), -_hm(1), four_days).days == 1
    assert recovery(books(now=_t(15, 16, 24)), -_hm(1), four_days) is None
