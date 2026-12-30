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
    timeline: Timeline,
    host: str,
    day: date,
    zone: tzinfo,
    now: datetime,
    *,
    observed_until: datetime | None = None,
) -> tuple[Stretch, ...]:
    """`host`'s intervals clipped to `day` in `zone`, in start order, as seen at `now`: an open interval ends there, and nothing after it counts. `observed_until` is the last moment a collector is known to have watched, when none does now: an open interval ends there instead, because its state after that is a guess. Open `downtime` still runs to `now`, since it states that nobody watched."""
    day_start, day_end = day_bounds(day, zone)
    day_end = min(day_end, now.astimezone(UTC))
    stretches: list[Stretch] = []
    for interval in timeline.intervals:
        if interval.host != host:
            continue
        start = max(interval.start, day_start)
        closes = interval.end
        if closes is None and interval.kind is not IntervalType.DOWNTIME:
            closes = observed_until
        end = day_end if closes is None else min(closes, day_end)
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


def leave_credit(plan: DayPlan, cfg: Config) -> timedelta:
    """What `plan`'s day credits without any work: the daily target on a paid day off, the hours of a paid partial leave, else nothing. A weekend credits nothing under a flag either: it has no contractual hours, so any credit there would be an invented surplus."""
    if plan.off is None or not _PAID_OFF[plan.off.label]:
        return _ZERO
    if plan.off.hours is not None:
        return plan.off.hours
    return cfg.contract.daily_target if plan.day.weekday() < 5 else _ZERO


def _after(start: datetime, end: datetime, moment: datetime) -> timedelta:
    """How much of `start` to `end` lies after `moment`."""
    return max(_ZERO, end - max(start, moment))


def _off_as_a_whole(plan: DayPlan) -> bool:
    return plan.off is not None and plan.off.hours is None


def _at(plan: DayPlan, moment: time, cfg: Config) -> datetime:
    return datetime.combine(plan.day, moment, tzinfo=ZoneInfo(cfg.display.timezone)).astimezone(UTC)


def _window(plan: DayPlan, cfg: Config) -> tuple[datetime, datetime]:
    return _at(plan, cfg.credit.earliest, cfg), _at(plan, cfg.credit.latest, cfg)


@dataclass(frozen=True, slots=True)
class CreditedSpan:
    """A piece of the day that credits, before the lunch deduction, in aware UTC. `absence` says it is time away that is paid, neither presence nor answered `downtime`. `inferred` says it rests on an inferred interval and not on an answer."""

    start: datetime
    end: datetime
    absence: bool
    inferred: bool


def credited_spans(
    stretches: tuple[Stretch, ...], plan: DayPlan, cfg: Config, answers: Answers = NO_ANSWERS
) -> tuple[CreditedSpan, ...]:
    """What credits on `plan.day`, in start order; nothing on a day off, which credits by its label.

    Presence is clipped to the credit window first, and an absence is what lies between the first and the last of what remains; it is paid. Presence wholly outside the window bounds nothing, so an evening at the laptop does not pay the hours before it, whatever its answer. `downtime` that began while locked belongs to the absence around it; while unlocked it stands on its own, and credits only when answered `work`."""
    if _off_as_a_whole(plan):
        return ()
    opens, closes = _window(plan, cfg)
    bounds = tuple(
        stretch for stretch in _present(stretches) if stretch.start < closes and stretch.end > opens
    )
    spans: list[CreditedSpan] = []
    for stretch in stretches:
        start, end = max(stretch.start, opens), min(stretch.end, closes)
        absence = False
        if stretch.kind is IntervalType.PRESENT:
            if answers.off_hours is Answer.WORK:
                start, end = stretch.start, stretch.end
        elif stretch.unlocked:
            if answers.downtime.get(stretch.opened) is not Answer.WORK:
                continue
        elif bounds and bounds[0].start < stretch.start < bounds[-1].start:
            absence = True
        else:
            continue
        if start < end:
            spans.append(CreditedSpan(start, end, absence, stretch.inferred and not stretch.unlocked))
    return tuple(spans)


def credit_day(
    stretches: tuple[Stretch, ...], plan: DayPlan, cfg: Config, answers: Answers = NO_ANSWERS
) -> DayCredit:
    """The credit of `plan.day` from its `stretches` (`day_timeline`): its `credited_spans` less the lunch.

    The lunch deduction is the credited time after the lunch window's opening, up to the plan's full deduction: the credit stands still while the lunch is taken off it and never drops, and never falls below zero. `downtime` while unlocked is withheld until answered.

    A day off credits by its label, whatever the ledger shows; its presence is reported and never added."""
    leave = leave_credit(plan, cfg)
    if _off_as_a_whole(plan):
        seen = sum((stretch.end - stretch.start for stretch in _present(stretches)), _ZERO)
        return DayCredit(credited=leave, withheld=_ZERO, off_hours=seen, inferred=_ZERO)

    opens, closes = _window(plan, cfg)
    lunch_opens = _at(plan, cfg.lunch.window_start, cfg)
    withheld = off_hours = _ZERO
    for stretch in stretches:
        inside = max(_ZERO, min(stretch.end, closes) - max(stretch.start, opens))
        if stretch.kind is IntervalType.PRESENT:
            if answers.off_hours is not Answer.WORK:
                off_hours += stretch.end - stretch.start - inside
        elif stretch.unlocked and stretch.opened not in answers.downtime:
            withheld += inside

    worked = after_lunch_opens = inferred = _ZERO
    for span in credited_spans(stretches, plan, cfg, answers):
        worked += span.end - span.start
        after_lunch_opens += _after(span.start, span.end, lunch_opens)
        if span.inferred:
            inferred += span.end - span.start

    worked -= min(plan.deduction, after_lunch_opens)
    return DayCredit(
        credited=worked + leave, withheld=withheld, off_hours=off_hours, inferred=min(inferred, worked)
    )
