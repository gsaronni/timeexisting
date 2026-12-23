"""The working week's arithmetic (roadmap section 9): which days it has, and what is left of it.

Pure: no clock, no I/O, no rich, and no ledger. `domain/balance.py` derives the credit from the ledger; `scheduled_credit` stands in for it where there is none, as in the demo.
"""

from datetime import date, timedelta

from timeexisting.config.models import Config
from timeexisting.domain.resolver import Resolved

# Index-aligned with `date.weekday()`: Monday = 0 .. Sunday = 6. The spelling of `contract.working_days`.
WEEKDAY_ABBREVIATIONS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def working_weekdays(cfg: Config) -> frozenset[int]:
    return frozenset(WEEKDAY_ABBREVIATIONS.index(day) for day in cfg.contract.working_days)


def week_start(day: date) -> date:
    """The Monday of `day`'s ISO week."""
    return day - timedelta(days=day.weekday())


def scheduled_credit(resolved: Resolved, cfg: Config) -> timedelta:
    """The week's credit had the schedule been followed to the letter: the daily target for each working day before today, plus today's scheduled paid time so far."""
    completed = sum(1 for index in working_weekdays(cfg) if index < resolved.plan.day.weekday())
    return completed * cfg.contract.daily_target + resolved.expected_credit


def remaining_week(credited: timedelta, cfg: Config, *, lowered: timedelta = timedelta(0)) -> timedelta:
    """The weekly target minus what is credited, never below zero. `lowered` is what unpaid leave and half days take off the target."""
    return max(timedelta(0), cfg.contract.weekly_target - lowered - credited)
