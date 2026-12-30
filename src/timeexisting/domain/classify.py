"""The merged absences of a day and the lunch among them (roadmap sections 7 and 9).

Pure: no clock, no I/O, no rich. The other classes of section 7 come with phase 4 step 7. Nothing here changes a credit: the lunch deduction is fixed, and what the lunch really was is commentary.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from timeexisting.config.models import Config
from timeexisting.domain.credit import CreditedSpan
from timeexisting.domain.schedule import DayPlan


@dataclass(frozen=True, slots=True)
class Absence:
    """One absence, however many intervals of the timeline it is made of, in aware UTC."""

    start: datetime
    end: datetime

    @property
    def duration(self) -> timedelta:
        return self.end - self.start


def merged_absences(spans: Iterable[CreditedSpan]) -> tuple[Absence, ...]:
    """The absences among a day's `credit.credited_spans`, touching ones joined. They are over: an absence with no presence after it is not credited yet, so it is not here."""
    merged: list[Absence] = []
    for span in spans:
        if not span.absence:
            continue
        if merged and merged[-1].end == span.start:
            merged[-1] = Absence(merged[-1].start, span.end)
        else:
            merged.append(Absence(span.start, span.end))
    return tuple(merged)


def observed_lunch(absences: Iterable[Absence], plan: DayPlan, cfg: Config) -> Absence | None:
    """The absence of at least `lunch.min_minutes` that overlaps `lunch.observed_start` to `lunch.observed_end` the most, the earlier one on a tie, or `None` when none does. The most and not the first, so that a meeting next to the lunch does not take its place."""
    zone = ZoneInfo(cfg.display.timezone)

    def at(moment: time) -> datetime:
        return datetime.combine(plan.day, moment, tzinfo=zone).astimezone(UTC)

    opens, closes = at(cfg.lunch.observed_start), at(cfg.lunch.observed_end)
    shortest = timedelta(minutes=cfg.lunch.min_minutes)
    lunch, most = None, timedelta(0)
    for absence in absences:
        overlap = min(absence.end, closes) - max(absence.start, opens)
        if absence.duration >= shortest and overlap > most:
            lunch, most = absence, overlap
    return lunch
