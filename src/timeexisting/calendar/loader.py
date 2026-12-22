"""Loads the user's `calendar.toml` into a `Calendar`. The file is optional: without it only the base holidays apply. Never rewrites it.

Every table maps a label of the user's choosing to a value: a date, a range `"2026-12-21..2026-12-23"`, or a partial day `{ date = "2026-12-04", hours = "3h42m" }`. An unknown table or key, a malformed value, two leave entries on the same day and two holiday entries on the same day are all a `ConfigError` naming the file and the entry.
"""

import tomllib
from datetime import date, datetime, timedelta
from itertools import combinations

from timeexisting import paths
from timeexisting.calendar.days import Calendar, DayClass, Entry, base_holidays
from timeexisting.config.models import ConfigError, parse_duration

_HOLIDAYS = "holidays"
_LEAVE_TABLES = {
    "ferie": DayClass.FERIE,
    "sygdom": DayClass.SYGDOM,
    "afspadsering": DayClass.AFSPADSERING,
    "fri": DayClass.FRI,
}
# A removed holiday is an ordinary working day again.
_HOLIDAY_TABLES = {"add": DayClass.HELLIGDAG, "remove": DayClass.WORKING}
_PARTIAL_KEYS = {"date", "hours"}
_RANGE_SEPARATOR = ".."


def _parse_date(value: object, name: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value  # an unquoted TOML date
    if isinstance(value, str):
        try:
            return datetime.strptime(value.strip(), "%Y-%m-%d").date()  # noqa: DTZ007 -- a calendar date, no time involved
        except ValueError:
            pass
    raise ConfigError(f"{name}: not a date like 2026-12-04: {value!r}")


def _parse_entry(value: object, day_class: DayClass, name: str, daily_target: timedelta) -> Entry:
    if isinstance(value, dict):
        if unknown := sorted(value.keys() - _PARTIAL_KEYS):
            raise ConfigError(f"unknown calendar key: {name}.{unknown[0]}")
        if missing := sorted(_PARTIAL_KEYS - value.keys()):
            raise ConfigError(f"missing calendar key: {name}.{missing[0]}")
        day = _parse_date(value["date"], name)
        try:
            hours = parse_duration(value["hours"])
        except ConfigError as error:
            raise ConfigError(f"{name}: {error}") from error
        if not timedelta(0) < hours < daily_target:
            raise ConfigError(
                f"{name}: a partial day needs more than zero and less than a full day's hours; "
                f"for a full day write the date alone: {value['hours']!r}"
            )
        return Entry(name, day_class, day, day, hours)
    if isinstance(value, str) and _RANGE_SEPARATOR in value:
        first, _, last = value.partition(_RANGE_SEPARATOR)
        start, end = _parse_date(first, name), _parse_date(last, name)
        if end < start:
            raise ConfigError(f"{name}: the range ends before it starts: {value!r}")
        return Entry(name, day_class, start, end)
    day = _parse_date(value, name)
    return Entry(name, day_class, day, day)


def _parse_table(table: object, day_class: DayClass, name: str, daily_target: timedelta) -> tuple[Entry, ...]:
    if not isinstance(table, dict):
        raise ConfigError(f"calendar key {name} must be a table")
    return tuple(
        _parse_entry(value, day_class, f"{name}.{label}", daily_target) for label, value in table.items()
    )


def _reject_overlaps(entries: tuple[Entry, ...]) -> None:
    for first, second in combinations(entries, 2):
        if first.overlaps(second):
            shared = max(first.start, second.start)
            raise ConfigError(f"{first.name} and {second.name} overlap on {shared}")


def _check_removed(removed: tuple[Entry, ...]) -> None:
    for entry in removed:
        if entry.start != entry.end or entry.hours is not None:
            raise ConfigError(f"{entry.name}: a holiday is removed by its single date")
        if entry.start not in base_holidays(entry.start.year):
            raise ConfigError(f"{entry.name}: {entry.start} is not a public holiday")


def _build_calendar(data: dict, daily_target: timedelta) -> Calendar:
    if unknown := sorted(data.keys() - _LEAVE_TABLES.keys() - {_HOLIDAYS}):
        raise ConfigError(f"unknown calendar key: {unknown[0]}")
    holiday_tables = data.get(_HOLIDAYS, {})
    if not isinstance(holiday_tables, dict):
        raise ConfigError(f"calendar key {_HOLIDAYS} must be a table")
    if unknown := sorted(holiday_tables.keys() - _HOLIDAY_TABLES.keys()):
        raise ConfigError(f"unknown calendar key: {_HOLIDAYS}.{unknown[0]}")

    added, removed = (
        _parse_table(holiday_tables.get(key, {}), day_class, f"{_HOLIDAYS}.{key}", daily_target)
        for key, day_class in _HOLIDAY_TABLES.items()
    )
    leave = tuple(
        entry
        for key, day_class in _LEAVE_TABLES.items()
        for entry in _parse_table(data.get(key, {}), day_class, key, daily_target)
    )
    _check_removed(removed)
    # Leave may share a day with either holiday table: an added holiday wins over it, a removed one is a working day it can be taken on. Adding a removed holiday back is a contradiction.
    _reject_overlaps(leave)
    _reject_overlaps(added + removed)
    return Calendar(added=added, leave=leave, removed=removed)


def load_calendar(daily_target: timedelta) -> Calendar:
    """The calendar of `paths.calendar_file()`, or the base holidays alone when there is no such file. `daily_target` bounds a partial day's hours."""
    path = paths.calendar_file()
    if not path.is_file():
        return Calendar()
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(f"malformed TOML in {path}: {error}") from error
    try:
        return _build_calendar(data, daily_target)
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from error
