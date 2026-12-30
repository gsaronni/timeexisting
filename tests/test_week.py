"""The week's arithmetic without a ledger, and the week panel's remark. The figures from a ledger are in test_balance.py."""

import re
from datetime import date, datetime, time, timedelta
from io import StringIO

import pytest
from rich.console import Console

from timeexisting.content import phrases
from timeexisting.domain.resolver import resolve
from timeexisting.domain.schedule import build_day
from timeexisting.domain.week import remaining_week, scheduled_credit, week_start
from timeexisting.ui.app import local_timezone
from timeexisting.ui.panels import week
from timeexisting.ui.theme import load_theme

_MONDAY = date(2026, 9, 14)
_START = time(8, 30)
_DAY = timedelta(hours=7, minutes=24)


def _resolved(cfg, day: date, hour: int, minute: int = 0):
    plan = build_day(day, _START, frozenset(), cfg)
    return resolve(datetime.combine(day, time(hour, minute), tzinfo=local_timezone()), plan)


@pytest.mark.parametrize("offset", range(7))
def test_the_week_starts_on_its_monday(offset):
    assert week_start(_MONDAY + timedelta(days=offset)) == _MONDAY


def test_the_remaining_week_is_the_weekly_target_less_the_credit(cfg):
    assert remaining_week(timedelta(0), cfg) == cfg.contract.weekly_target
    assert remaining_week(_DAY, cfg) == 4 * _DAY
    assert remaining_week(_DAY, cfg, lowered=_DAY / 2) == 3 * _DAY + _DAY / 2
    assert remaining_week(timedelta(hours=50), cfg) == timedelta(0)


@pytest.mark.parametrize(
    ("offset", "clock", "expected"),
    [
        (0, (7, 0), timedelta(0)),
        (0, (10, 0), timedelta(hours=1, minutes=30)),
        (0, (11, 15), timedelta(hours=2, minutes=30)),  # The lunch adds nothing.
        (0, (11, 30), timedelta(hours=2, minutes=30)),
        (3, (7, 0), 3 * _DAY),
        (4, (18, 0), 5 * _DAY),
        (6, (12, 0), 5 * _DAY),
    ],
)
def test_the_scheduled_credit_is_the_plan_followed_to_the_letter(cfg, offset, clock, expected):
    assert scheduled_credit(_resolved(cfg, _MONDAY + timedelta(days=offset), *clock), cfg) == expected


def test_weekday_lines_carry_no_hardcoded_figures():
    for weekday in range(7):
        for line in phrases._pool(phrases.DEFAULT_VOICE, phrases.DEFAULT_LOCALE, f"weekday.{weekday}"):
            assert not re.search(r"\d", line), line


@pytest.mark.parametrize(
    ("remaining", "shown"),
    [
        (None, "35h30m"),  # Without a ledger, as in the demo: what the schedule leaves.
        (timedelta(hours=12, minutes=5), "12h05m"),
    ],
)
def test_monday_comment_shows_the_remaining_week(cfg, remaining, shown):
    console = Console(file=StringIO(), width=200, record=True)
    console.print(week.render(_resolved(cfg, _MONDAY, 10), cfg, load_theme(), remaining=remaining))
    text = console.export_text()
    assert f"{shown} of corporate servitude remain" in text
    assert "96 hours" not in text
