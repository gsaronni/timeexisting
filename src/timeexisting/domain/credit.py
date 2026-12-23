"""Credited time of one local day (roadmap sections 4, 7, 9 and 11), derived from the typed timeline and never from the schedule.

Pure: `(day timeline, plan, cfg, answers) -> DayCredit`. No clock, no I/O, no rich. `day_timeline` cuts one host's day out of a replayed ledger, `credit_day` turns it into figures. Governing rule: the tracker may lose credit but never invents it, so time nobody observed waits for an answer.

On a working day credit is the sum of the presence inside the credit window, the absences between the first and the last of that presence, and what the user answered `work` for, minus the lunch deduction, plus the hours of a paid partial leave. Every instant is compared in UTC, because subtracting two local times across a DST change gives the clock-face difference and not the time that passed.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
from types import MappingProxyType
from zoneinfo import ZoneInfo

from timeexisting.config.models import Config
from timeexisting.domain.schedule import DayPlan
from timeexisting.domain.timeline_view import day_bounds
from timeexisting.ledger.events import Confidence, Event, EventType
from timeexisting.ledger.replay import IntervalType, Timeline
from timeexisting.presence.eventlog import BootKind

_ZERO = timedelta(0)

# Whether a day or part of a day off credits its hours: the labels `schedule.build_day` puts in `DayPlan.off`, which are the calendar's classes and the whole-day flags. `afspadsering` credits like the others here; its debit belongs to the lifetime balance.
_PAID_OFF = {
    "helligdag": True,
    "ferie": True,
    "sygdom": True,
    "sick": True,
    "offsite": True,
    "afspadsering": True,
    "fri": False,
    "weekend": False,
}


class Answer(StrEnum):
    """The answers that decide credit: the first four for `downtime` while unlocked, `work` and `not_work` for a day's presence outside the credit window."""

    WORK = "work"
    AWAY = "away"
    REBOOT = "reboot"
    FORGOTTEN = "forgotten"
    NOT_WORK = "not_work"


@dataclass(frozen=True, slots=True)
class Answers:
    """What the user has answered about one day. `downtime` maps the start of a `downtime` interval, as replay gives it and before any clipping to the day, to its answer; `off_hours` is the answer for the day's presence outside the credit window. What is missing is unanswered."""

    downtime: Mapping[datetime, Answer] = field(default_factory=lambda: MappingProxyType({}))
    off_hours: Answer | None = None


NO_ANSWERS = Answers()


@dataclass(frozen=True, slots=True)
class Stretch:
    """One interval of the typed timeline clipped to a local day, in aware UTC. `opened` is the interval's start before clipping. `unlocked` is set only for a `downtime` that began with the session unlocked."""

    kind: IntervalType
    start: datetime
    end: datetime
    inferred: bool
    opened: datetime
    unlocked: bool = False


@dataclass(frozen=True, slots=True)
class DayCredit:
    """`credited` counts towards the target. `inferred` is the part of it that rests on inferred intervals. `withheld` is `downtime` while unlocked, inside the credit window, still unanswered. `off_hours` is presence that credits nothing: outside the credit window and not answered `work`, or any presence on a day off."""

    credited: timedelta
    withheld: timedelta
    off_hours: timedelta
    inferred: timedelta


def _leaves_unlocked(event: Event) -> bool | None:
    """The session state `event` leaves behind, or `None` when it says nothing about it. A machine that has just started shows the sign-in screen, so a boot start leaves it locked."""
    if event.event is EventType.UNLOCK:
        return True
    if event.event is EventType.LOCK:
        return False
    if event.event is EventType.BOOT and event.data.get("boot_kind") == BootKind.START:
        return False
    return None


def _unlocked_at(timeline: Timeline, host: str, moment: datetime) -> bool:
    """Whether the last `lock`, `unlock` or boot start on `host` up to `moment` left the session unlocked. With none on record it counts as unlocked: the time is then asked about instead of being paid as part of an absence."""
    for event in reversed(timeline.events):
        if event.host != host or event.ts > moment:
            continue
        unlocked = _leaves_unlocked(event)
        if unlocked is not None:
            return unlocked
    return True


def day_timeline(
    timeline: Timeline, host: str, day: date, zone: tzinfo, now: datetime
) -> tuple[Stretch, ...]:
    """`host`'s intervals clipped to `day` in `zone`, in start order, as seen at `now`: an open interval ends there, and nothing after it counts."""
    day_start, day_end = day_bounds(day, zone)
    day_end = min(day_end, now.astimezone(UTC))
    stretches: list[Stretch] = []
    for interval in timeline.intervals:
        if interval.host != host:
            continue
        start = max(interval.start, day_start)
        end = day_end if interval.end is None else min(interval.end, day_end)
        if start >= end:
            continue
        stretches.append(
            Stretch(
                interval.kind,
                start,
                end,
                inferred=interval.confidence is Confidence.INFERRED,
                opened=interval.start,
                unlocked=interval.kind is IntervalType.DOWNTIME
                and _unlocked_at(timeline, host, interval.start),
            )
        )
    return tuple(stretches)


def _present(stretches: tuple[Stretch, ...]) -> tuple[Stretch, ...]:
    return tuple(stretch for stretch in stretches if stretch.kind is IntervalType.PRESENT)


def _credit_day_off(stretches: tuple[Stretch, ...], day: date, label: str, cfg: Config) -> DayCredit:
    """A day off credits by its label, whatever the ledger shows; its presence is reported and never added. A weekend credits nothing under a flag either: it has no contractual hours, so any credit there would be an invented surplus."""
    seen = sum((stretch.end - stretch.start for stretch in _present(stretches)), _ZERO)
    credited = cfg.contract.daily_target if _PAID_OFF[label] and day.weekday() < 5 else _ZERO
    return DayCredit(credited=credited, withheld=_ZERO, off_hours=seen, inferred=_ZERO)


def credit_day(
    stretches: tuple[Stretch, ...], plan: DayPlan, cfg: Config, answers: Answers = NO_ANSWERS
) -> DayCredit:
    """The credit of `plan.day` from its `stretches` (`day_timeline`).

    Presence is clipped to the credit window first, and an absence is what lies between the first and the last of what remains; it is paid. Presence wholly outside the window bounds nothing, so an evening at the laptop does not pay the hours before it, whatever its answer. `downtime` that began while locked belongs to the absence around it; while unlocked it stands on its own, withheld until answered. The lunch deduction is taken once, in full, as soon as some credited time lies after the lunch window's opening, and never takes the day below zero."""
    if plan.off is not None and plan.off.hours is None:
        return _credit_day_off(stretches, plan.day, plan.off.label, cfg)

    zone = ZoneInfo(cfg.display.timezone)

    def at(moment: time) -> datetime:
        return datetime.combine(plan.day, moment, tzinfo=zone).astimezone(UTC)

    opens, closes, lunch_opens = at(cfg.credit.earliest), at(cfg.credit.latest), at(cfg.lunch.window_start)
    bounds = tuple(
        stretch for stretch in _present(stretches) if stretch.start < closes and stretch.end > opens
    )
    worked = withheld = off_hours = inferred = _ZERO
    reached_lunch = False

    for stretch in stretches:
        start, end = max(stretch.start, opens), min(stretch.end, closes)
        inside = max(_ZERO, end - start)
        credit = _ZERO
        from_answer = False
        if stretch.kind is IntervalType.PRESENT:
            credit = inside
            outside = stretch.end - stretch.start - inside
            if answers.off_hours is Answer.WORK:
                credit += outside
            else:
                off_hours += outside
        elif stretch.unlocked:
            answer = answers.downtime.get(stretch.opened)
            if answer is None:
                withheld += inside
            elif answer is Answer.WORK:
                credit = inside
                from_answer = True
        elif bounds and bounds[0].start < stretch.start < bounds[-1].start:
            credit = inside
        if credit > _ZERO:
            worked += credit
            reached_lunch = reached_lunch or end > lunch_opens
            if stretch.inferred and not from_answer:
                inferred += credit

    if reached_lunch:
        worked = max(_ZERO, worked - plan.deduction)
    leave = _ZERO
    if plan.off is not None and plan.off.hours is not None and _PAID_OFF[plan.off.label]:
        leave = plan.off.hours
    return DayCredit(
        credited=worked + leave, withheld=withheld, off_hours=off_hours, inferred=min(inferred, worked)
    )
