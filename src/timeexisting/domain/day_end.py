"""Where the day is heading (roadmap section 9, end-time drift): the projected end beside the nominal one, which never moves.

Pure: no clock, no I/O, no rich.
"""

from datetime import UTC, datetime, timedelta

from timeexisting.config.models import Config
from timeexisting.domain.credit import NO_ANSWERS, Answers, Stretch, credited_spans
from timeexisting.domain.schedule import DayPlan
from timeexisting.domain.segments import Phase

_ZERO = timedelta(0)


def _overlap(start: datetime, end: datetime, other_start: datetime, other_end: datetime) -> timedelta:
    return max(_ZERO, min(end, other_end) - max(start, other_start))


def _lunch_not_lost(
    stretches: tuple[Stretch, ...], plan: DayPlan, start: datetime, end: datetime
) -> timedelta:
    """The scheduled lunch between `start` and `end`, less what `downtime` while unlocked covers of it."""
    kept = _ZERO
    for segment in plan.segments:
        if segment.phase is not Phase.LUNCH:
            continue
        opens = max(start, segment.start.astimezone(UTC))
        closes = min(end, segment.end.astimezone(UTC))
        if opens >= closes:
            continue
        kept += closes - opens
        kept -= sum(
            (_overlap(opens, closes, s.start, s.end) for s in stretches if s.unlocked),
            _ZERO,
        )
    return kept


def projected_end(
    stretches: tuple[Stretch, ...],
    plan: DayPlan,
    now: datetime,
    cfg: Config,
    answers: Answers = NO_ANSWERS,
) -> datetime:
    """`plan.nominal_end` plus the time lost since the start, in aware UTC and never earlier than the nominal end. `plan` is a working day's.

    Lost is what is not credited: `downtime` while unlocked, unless it was answered `work`, and any other hole in the day. A hole that credited time has followed counts in full, so working past the nominal end does not shrink it, and one that opens after the target was reached counts for nothing. The time since the last credit counts only for the scheduled paid time in it, up to the nominal end: that keeps the figure still once the user has left, and at the lunch. An absence is such a hole until the user is back, and then it is paid and gone.

    Credit from before the start, which a start typed later than the first presence leaves, makes up for lost time."""
    begins, nominal = plan.start.astimezone(UTC), plan.nominal_end.astimezone(UTC)
    spans = credited_spans(stretches, plan, cfg, answers)
    early = sum((max(_ZERO, min(span.end, begins) - span.start) for span in spans), _ZERO)
    end = nominal - early
    reached = begins
    for span in spans:
        if reached >= end:
            break
        end += max(_ZERO, span.start - reached)
        reached = max(reached, span.end)
    limit = min(now.astimezone(UTC), nominal)
    if reached < limit:
        end += limit - reached - _lunch_not_lost(stretches, plan, reached, limit)
    return max(nominal, end)
