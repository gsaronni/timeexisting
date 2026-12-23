"""What kind of day a date is: working, weekend, holiday or leave (roadmap section 11).

Pure: `Calendar` holds the entries of a loaded `calendar.toml` and answers from them and from the Danish public holidays, which the `holidays` package computes. No I/O and no clock; reading the file is `calendar/loader.py`'s job.

Importing this module imports `holidays`, which takes a noticeable part of a second, so the collector never does.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from functools import cache

import holidays

from timeexisting.domain.schedule import DayOff

_COUNTRY = "DK"


class DayClass(StrEnum):
    WORKING = "working"
    WEEKEND = "weekend"
    HELLIGDAG = "helligdag"
    FERIE = "ferie"
    SYGDOM = "sygdom"
    AFSPADSERING = "afspadsering"
    FRI = "fri"


@cache
def base_holidays(year: int) -> frozenset[date]:
    """The Danish public holidays of `year`, those that fall on a weekend included."""
    return frozenset(holidays.country_holidays(_COUNTRY, years=year))


@dataclass(frozen=True, slots=True)
class Entry:
    """One line of `calendar.toml`: the days `start` to `end`, both included. `hours` is set only for a partial day. `name` is `table.label`, for error messages."""

    name: str
    day_class: DayClass
    start: date
    end: date
    hours: timedelta | None = None

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end

    def overlaps(self, other: Entry) -> bool:
        return self.start <= other.end and other.start <= self.end


def _covering(entries: tuple[Entry, ...], day: date) -> Entry | None:
    return next((entry for entry in entries if entry.covers(day)), None)


@dataclass(frozen=True, slots=True)
class PartialDay:
    """The part of a working day taken off, and as what."""

    day_class: DayClass
    hours: timedelta


@dataclass(frozen=True, slots=True)
class Calendar:
    """`added` are the user's extra holidays, `leave` the entries of the leave tables, `removed` the base holidays that are worked. The empty calendar knows the base holidays only, which is what a missing `calendar.toml` means."""

    added: tuple[Entry, ...] = ()
    leave: tuple[Entry, ...] = ()
    removed: tuple[Entry, ...] = ()

    def day_class(self, day: date) -> DayClass:
        """The class of the whole day. A weekend stays a weekend whatever else falls on it, since it has no contractual hours to credit; then a holiday, base or added, wins over leave, so a range of leave may span one. A partial entry leaves its day `working`, unless full leave covers it too; `partial_day` has its hours."""
        if day.weekday() >= 5:
            return DayClass.WEEKEND
        if day in base_holidays(day.year) and _covering(self.removed, day) is None:
            return DayClass.HELLIGDAG
        for entry in (_covering(self.added, day), _covering(self.leave, day)):
            if entry is not None and entry.hours is None:
                return entry.day_class
        return DayClass.WORKING

    def partial_day(self, day: date) -> PartialDay | None:
        """The hours taken off a working day, or `None`. A partial entry on a day that is off as a whole takes nothing off; an added part-day holiday wins over part-day leave."""
        if self.day_class(day) is not DayClass.WORKING:
            return None
        entry = _covering(self.added, day) or _covering(self.leave, day)
        if entry is None or entry.hours is None:
            return None
        return PartialDay(entry.day_class, entry.hours)

    def day_off(self, day: date) -> DayOff | None:
        """What `domain.schedule.build_day` takes off `day`: the whole day, a partial entry's hours, or `None`. A weekend is `None` too, since `build_day` knows it by itself."""
        day_class = self.day_class(day)
        if day_class is DayClass.WEEKEND:
            return None
        if day_class is not DayClass.WORKING:
            return DayOff(day_class.value)
        partial = self.partial_day(day)
        return None if partial is None else DayOff(partial.day_class.value, partial.hours)

    def excluded(self, day: date) -> bool:
        """Whether no work is planned on `day` at all: the predicate `domain.week.remaining_week` takes."""
        return self.day_class(day) is not DayClass.WORKING
