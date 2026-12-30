"""The week and lifetime balances, the remaining week, today's outlook and the recovery estimate (roadmap section 9), derived from the ledger day by day.

Pure: the caller hands in a `Books` with the replayed ledger, the flags, the calendar and `now`. No clock, no I/O, no rich.

Every figure of a day is cut to the whole second before anything is added up, so the balances are exactly the sums of the daily figures as printed.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from timeexisting.config.models import Config
from timeexisting.domain import week
from timeexisting.domain.classify import Absence, merged_absences, observed_lunch
from timeexisting.domain.credit import Stretch, credit_day, credited_spans, day_timeline, leave_credit
from timeexisting.domain.day_end import projected_end
from timeexisting.domain.resolver import resolve
from timeexisting.domain.schedule import DayFlag, DayOff, DayPlan, build_day
from timeexisting.ledger.replay import Timeline

_ZERO = timedelta(0)
_SECOND = timedelta(seconds=1)
_MINUTE = timedelta(minutes=1)
_WEEKEND = DayOff("weekend")
_AFSPADSERING = "afspadsering"


@dataclass(frozen=True, slots=True)
class Books:
    """What the balances of one host are read from. `flags` holds the day flags by local date and `day_off` what the calendar takes off a day. `start` is today's start, `None` while the day has none. `observed_until` is as in `credit.day_timeline`."""

    timeline: Timeline
    host: str
    now: datetime
    flags: Mapping[date, frozenset[DayFlag]]
    day_off: Callable[[date], DayOff | None]
    start: time | None = None
    observed_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class DayBalance:
    """One day of the books, in whole seconds. `off` is the label of a day or part of a day off. `target` is contractual, so paid leave has one and meets it; today's is only what the schedule has asked for so far. `debit` is what `afspadsering` takes from the lifetime balance. `withheld` and `off_hours` are as in `DayCredit`, and in no balance."""

    day: date
    off: str | None
    credited: timedelta
    target: timedelta
    debit: timedelta
    withheld: timedelta
    off_hours: timedelta

    @property
    def balance(self) -> timedelta:
        return self.credited - self.target


def _whole(span: timedelta) -> timedelta:
    return span // _SECOND * _SECOND


def _today(books: Books, cfg: Config) -> date:
    return books.now.astimezone(ZoneInfo(cfg.display.timezone)).date()


def _plan(books: Books, day: date, start: time, cfg: Config) -> DayPlan:
    """`day` as the schedule builds it. A weekday the contract does not work is a weekend, whatever flag or leave falls on it: it has no hours to credit or to owe."""
    if day.weekday() not in week.working_weekdays(cfg):
        return build_day(day, start, frozenset(), cfg, _WEEKEND)
    return build_day(day, start, books.flags.get(day, frozenset()), cfg, books.day_off(day))


def _target_so_far(books: Books, plan: DayPlan, cfg: Config) -> timedelta:
    """The whole target on a past day. Today, the scheduled paid time elapsed: none before the day has a start. Paid leave owes its hours from midnight on, as it credits them, so it is neutral at any hour."""
    leave = leave_credit(plan, cfg)
    if plan.day < _today(books, cfg):
        return plan.target + leave
    if books.start is None:
        return leave
    now = books.now.astimezone(ZoneInfo(cfg.display.timezone))
    return resolve(now, plan).expected_credit + leave


def _stretches(books: Books, day: date, cfg: Config) -> tuple[Stretch, ...]:
    return day_timeline(
        books.timeline,
        books.host,
        day,
        ZoneInfo(cfg.display.timezone),
        books.now,
        observed_until=books.observed_until,
    )


def _day_balance(books: Books, day: date, cfg: Config) -> DayBalance:
    # A past day's start decides nothing: its target is the whole one, and its credit comes from the ledger.
    plan = _plan(books, day, books.start or cfg.credit.default_start, cfg)
    credit = credit_day(_stretches(books, day, cfg), plan, cfg)
    label = None if plan.off is None else plan.off.label
    return DayBalance(
        day=day,
        off=label,
        credited=_whole(credit.credited),
        target=_whole(_target_so_far(books, plan, cfg)),
        debit=_whole(leave_credit(plan, cfg)) if label == _AFSPADSERING else _ZERO,
        withheld=_whole(credit.withheld),
        off_hours=_whole(credit.off_hours),
    )


def day_balances(books: Books, first: date, cfg: Config) -> tuple[DayBalance, ...]:
    """Every day from `first` to today, weekends included. Days before `balance.opening_date` are never derived."""
    first = max(first, cfg.balance.opening_date)
    count = (_today(books, cfg) - first).days + 1
    return tuple(_day_balance(books, first + timedelta(days=offset), cfg) for offset in range(count))


def in_week_of(days: Iterable[DayBalance], day: date) -> tuple[DayBalance, ...]:
    """Those of `days` in `day`'s ISO week."""
    monday = week.week_start(day)
    return tuple(entry for entry in days if week.week_start(entry.day) == monday)


def week_balance(days: Iterable[DayBalance]) -> timedelta:
    """The balance of one week's `days`. `afspadsering` is neutral here."""
    return sum((entry.balance for entry in days), _ZERO)


def lifetime_balance(days: Iterable[DayBalance], cfg: Config) -> timedelta:
    """`balance.opening` plus every day since `balance.opening_date`, which `days` must hold, less the hours of `afspadsering` taken."""
    return cfg.balance.opening + sum((entry.balance - entry.debit for entry in days), _ZERO)


def remaining_week(books: Books, cfg: Config) -> timedelta:
    """The weekly target minus the week's credit so far. Paid leave and holidays still to come count as already credited. What unpaid leave and half days take off their day comes off the target, and so does a working day before `balance.opening_date`, which nobody derives."""
    today = _today(books, cfg)
    monday = week.week_start(today)
    credited = sum((entry.credited for entry in day_balances(books, monday, cfg)), _ZERO)
    lowered = _ZERO
    for weekday in sorted(week.working_weekdays(cfg)):
        day = monday + timedelta(days=weekday)
        if day < cfg.balance.opening_date:
            lowered += cfg.contract.daily_target
            continue
        plan = _plan(books, day, cfg.credit.default_start, cfg)
        leave = leave_credit(plan, cfg)
        lowered += cfg.contract.daily_target - plan.target - leave
        if day > today:
            credited += leave
    return week.remaining_week(credited, cfg, lowered=lowered)


@dataclass(frozen=True, slots=True)
class Outlook:
    """Where today is heading. Both ends are in the display zone; `drift` is the time between them, in whole seconds and never negative.

    `short` is set once the projected end has passed with the target not reached: the end is then no longer a time to aim for, and this is what the day still lacks. `past_latest` says the projected end is still ahead but later than `credit.latest`, after which presence credits only when answered `work`.

    `lunch` is the lunch as it was, once it is over, and `deduction` what the day takes for it whatever its length."""

    nominal_end: datetime
    projected_end: datetime
    drift: timedelta
    short: timedelta | None
    past_latest: bool
    lunch: Absence | None
    deduction: timedelta


def outlook(books: Books, cfg: Config) -> Outlook | None:
    """Today's `Outlook`, or `None` when today has no end to speak of: no start yet, a day off, or a day before `balance.opening_date`."""
    today = _today(books, cfg)
    if books.start is None or today < cfg.balance.opening_date:
        return None
    plan = _plan(books, today, books.start, cfg)
    if not plan.target:
        return None
    zone = ZoneInfo(cfg.display.timezone)
    stretches = _stretches(books, today, cfg)
    nominal = plan.nominal_end.astimezone(UTC)
    end = projected_end(stretches, plan, books.now, cfg)
    drift = _whole(end - nominal)
    missing = plan.target + leave_credit(plan, cfg) - credit_day(stretches, plan, cfg).credited
    latest = datetime.combine(today, cfg.credit.latest, tzinfo=zone)
    over = end < books.now
    return Outlook(
        nominal_end=plan.nominal_end,
        projected_end=(nominal + drift).astimezone(zone),
        drift=drift,
        short=missing if over and missing > _ZERO else None,
        past_latest=not over and missing > _ZERO and end > latest,
        lunch=observed_lunch(merged_absences(credited_spans(stretches, plan, cfg)), plan, cfg),
        deduction=plan.deduction,
    )


@dataclass(frozen=True, slots=True)
class Recovery:
    """What clears the week's deficit by its end: `minutes` more on each of `days` working days, rounded up so that they are enough."""

    minutes: int
    days: int


def recovery(books: Books, balance: timedelta, cfg: Config) -> Recovery | None:
    """The recovery estimate for a week balance of `balance`, or `None` when nothing is owed or no working day is left.

    Today is a day left until its nominal end. Holidays and whole days of leave are not; a partial one is."""
    if balance >= _ZERO:
        return None
    now = books.now.astimezone(ZoneInfo(cfg.display.timezone))
    today = now.date()
    days = 0
    for weekday in week.working_weekdays(cfg):
        day = week.week_start(today) + timedelta(days=weekday)
        plan = _plan(books, day, books.start or cfg.credit.default_start, cfg)
        if not plan.target or day < today:
            continue
        if day == today and books.start is not None and now >= plan.nominal_end:
            continue
        days += 1
    if not days:
        return None
    return Recovery(minutes=-(balance // (days * _MINUTE)), days=days)
