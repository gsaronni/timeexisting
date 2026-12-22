import re
import subprocess
import sys
from datetime import UTC, date, datetime, time, timedelta
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console

from timeexisting import cli, paths
from timeexisting.calendar.days import Calendar, DayClass, PartialDay, base_holidays
from timeexisting.calendar.loader import load_calendar
from timeexisting.config.models import ConfigError
from timeexisting.domain.clock import FixedClock
from timeexisting.domain.resolver import resolve
from timeexisting.domain.schedule import build_day
from timeexisting.domain.week import remaining_week
from timeexisting.ui import app

_DAY = timedelta(hours=7, minutes=24)
_EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "calendar.toml"


def _write(text: str) -> None:
    target = paths.calendar_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _load(text: str) -> Calendar:
    _write(text)
    return load_calendar(_DAY)


def _days(calendar: Calendar, year: int, wanted: DayClass) -> list[date]:
    days = (date(year, 1, 1) + timedelta(days=offset) for offset in range(366))
    return [day for day in days if day.year == year and calendar.day_class(day) is wanted]


def _example(*, extras: bool) -> Calendar:
    text = _EXAMPLE.read_text(encoding="utf-8")
    if extras:
        text = re.sub(r"^# (?=\[|\w+\s*=)", "", text, flags=re.MULTILINE)
    return _load(text)


# Base holidays


def test_store_bededag_is_gone_after_2023():
    assert date(2023, 5, 5) in base_holidays(2023)
    # The fourth Friday after Easter, where it would have been.
    assert date(2024, 4, 26) not in base_holidays(2024)
    assert [len(base_holidays(year)) for year in range(2024, 2031)] == [10] * 7


def test_a_missing_file_means_base_holidays_only():
    assert not paths.calendar_file().exists()
    assert load_calendar(_DAY) == Calendar()


def test_helligdag_count_from_base_holidays_alone():
    # Ten public holidays a year; those on a weekend stay weekend days.
    assert _days(Calendar(), 2026, DayClass.HELLIGDAG) == [
        date(2026, 1, 1),
        date(2026, 4, 2),
        date(2026, 4, 3),
        date(2026, 4, 6),
        date(2026, 5, 14),
        date(2026, 5, 25),
        date(2026, 12, 25),
    ]
    assert len(_days(Calendar(), 2027, DayClass.HELLIGDAG)) == 6


def test_helligdag_count_with_the_example_extras():
    calendar = _example(extras=True)
    assert len(_days(calendar, 2026, DayClass.HELLIGDAG)) == 10
    # 5 June 2027 is a Saturday, so only two of the three extras count.
    assert len(_days(calendar, 2027, DayClass.HELLIGDAG)) == 8


# Day classes


def test_the_shipped_example_covers_every_leave_class():
    calendar = _example(extras=False)
    assert len(_days(calendar, 2026, DayClass.HELLIGDAG)) == 7
    assert len(_days(calendar, 2026, DayClass.FERIE)) == 18  # 15 in July, 3 in December
    assert _days(calendar, 2026, DayClass.SYGDOM) == [date(2026, 2, 10), date(2026, 2, 11)]
    assert _days(calendar, 2026, DayClass.AFSPADSERING) == [date(2026, 10, 12)]
    assert _days(calendar, 2026, DayClass.FRI) == [date(2026, 9, 18)]


def test_a_range_includes_both_ends_and_nothing_beyond():
    calendar = _load('[ferie]\nx = "2026-09-15..2026-09-17"\n')
    classes = [calendar.day_class(date(2026, 9, day)) for day in range(14, 19)]
    assert classes == [DayClass.WORKING, *[DayClass.FERIE] * 3, DayClass.WORKING]


def test_an_unquoted_toml_date_is_accepted():
    assert _load("[fri]\nx = 2026-09-16\n").day_class(date(2026, 9, 16)) is DayClass.FRI


def test_leave_spanning_a_weekend_and_a_holiday_leaves_them_as_they_are():
    calendar = _load('[ferie]\nx = "2026-12-21..2026-12-31"\n')
    assert calendar.day_class(date(2026, 12, 24)) is DayClass.FERIE
    assert calendar.day_class(date(2026, 12, 25)) is DayClass.HELLIGDAG
    assert calendar.day_class(date(2026, 12, 26)) is DayClass.WEEKEND  # also Anden juledag
    assert calendar.day_class(date(2026, 12, 28)) is DayClass.FERIE


def test_leave_may_span_added_holidays_which_win_over_it():
    calendar = _load(
        '[holidays.add]\na = "2026-12-24"\nb = "2026-12-31"\n[ferie]\nx = "2026-12-21..2026-12-31"\n'
    )
    assert calendar.day_class(date(2026, 12, 24)) is DayClass.HELLIGDAG
    assert calendar.day_class(date(2026, 12, 31)) is DayClass.HELLIGDAG
    assert [day.day for day in _days(calendar, 2026, DayClass.FERIE)] == [21, 22, 23, 28, 29, 30]


def test_an_added_part_day_holiday_yields_to_full_leave_and_wins_over_part_day_leave():
    day = date(2026, 12, 24)
    added = '[holidays.add]\na = { date = "2026-12-24", hours = "3h42m" }\n'
    full = _load(added + "[ferie]\nx = 2026-12-24\n")
    assert full.day_class(day) is DayClass.FERIE
    assert full.partial_day(day) is None
    part = _load(added + '[ferie]\nx = { date = "2026-12-24", hours = "2h" }\n')
    assert part.partial_day(day) == PartialDay(DayClass.HELLIGDAG, timedelta(hours=3, minutes=42))


def test_a_removed_holiday_is_a_working_day_and_can_be_leave():
    assert _load("[holidays.remove]\nx = 2026-05-14\n").day_class(date(2026, 5, 14)) is DayClass.WORKING
    both = _load("[holidays.remove]\nx = 2026-05-14\n[ferie]\ny = 2026-05-14\n")
    assert both.day_class(date(2026, 5, 14)) is DayClass.FERIE


def test_a_partial_day_stays_working_and_reports_its_hours():
    calendar = _load('[ferie]\nx = { date = "2026-12-04", hours = "3h42m" }\n')
    day = date(2026, 12, 4)
    assert calendar.day_class(day) is DayClass.WORKING
    assert not calendar.excluded(day)
    assert calendar.partial_day(day) == PartialDay(DayClass.FERIE, timedelta(hours=3, minutes=42))
    assert calendar.partial_day(day - timedelta(days=1)) is None


@pytest.mark.parametrize("day", ["2026-12-05", "2026-12-25"])
def test_a_partial_entry_on_a_day_off_takes_nothing_off(day):
    calendar = _load(f'[afspadsering]\nx = {{ date = "{day}", hours = "2h" }}\n')
    assert calendar.partial_day(date.fromisoformat(day)) is None


def test_a_full_day_entry_has_no_partial_hours():
    assert _load("[ferie]\nx = 2026-09-16\n").partial_day(date(2026, 9, 16)) is None


# Errors


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[vacation]\nx = 2026-09-16\n", "unknown calendar key: vacation"),
        ("[holidays.extra]\nx = 2026-09-16\n", "unknown calendar key: holidays.extra"),
        ("[holidays]\nx = 2026-09-16\n", "unknown calendar key: holidays.x"),
        ("ferie = 2026-09-16\n", "ferie must be a table"),
        ("holidays = 2026-09-16\n", "holidays must be a table"),
        (
            '[ferie]\nx = { date = "2026-09-16", hours = "2h", why = "" }\n',
            "unknown calendar key: ferie.x.why",
        ),
        ('[ferie]\nx = { date = "2026-09-16" }\n', "missing calendar key: ferie.x.hours"),
        ('[ferie]\nx = { date = "2026-09-16", hours = "two" }\n', "ferie.x: not a valid duration"),
        ('[ferie]\nx = { date = "2026-09-16", hours = "0h" }\n', "ferie.x: a partial day needs"),
        ('[ferie]\nx = { date = "2026-09-16", hours = "7h24m" }\n', "ferie.x: a partial day needs"),
        ('[ferie]\nx = "16 September"\n', "ferie.x: not a date"),
        ('[ferie]\nx = "2026-02-30"\n', "ferie.x: not a date"),
        ("[ferie]\nx = 2026-09-16T08:00:00\n", "ferie.x: not a date"),
        ("[ferie]\nx = 3\n", "ferie.x: not a date"),
        ('[ferie]\nx = "2026-09-16.."\n', "ferie.x: not a date"),
        ('[ferie]\nx = "2026-09-17..2026-09-16"\n', "ferie.x: the range ends before it starts"),
        ("[holidays.remove]\nx = 2026-09-16\n", "2026-09-16 is not a public holiday"),
        ('[holidays.remove]\nx = "2026-04-02..2026-04-03"\n', "removed by its single date"),
        ("[ferie\n", "malformed TOML"),
    ],
)
def test_a_bad_calendar_is_an_error_naming_the_file(text, message):
    with pytest.raises(ConfigError, match=re.escape(message)) as raised:
        _load(text)
    assert str(paths.calendar_file()) in str(raised.value)


def test_a_file_that_is_not_utf8_is_an_error():
    _write("")
    paths.calendar_file().write_bytes('[ferie]\n"påske" = 2026-03-30\n'.encode("cp1252"))
    with pytest.raises(ConfigError, match="malformed TOML"):
        load_calendar(_DAY)


@pytest.mark.parametrize(
    "text",
    [
        '[ferie]\nx = "2026-09-14..2026-09-16"\ny = 2026-09-16\n',
        '[ferie]\nx = "2026-09-14..2026-09-18"\n[sygdom]\ny = 2026-09-16\n',
        '[ferie]\nx = 2026-09-16\n[afspadsering]\ny = { date = "2026-09-16", hours = "2h" }\n',
        '[holidays.add]\nx = "2026-09-15..2026-09-16"\ny = 2026-09-16\n',
    ],
)
def test_overlapping_entries_are_an_error(text):
    with pytest.raises(ConfigError, match="overlap on 2026-09-16"):
        _load(text)


def test_adding_a_removed_holiday_back_is_an_error():
    with pytest.raises(ConfigError, match="overlap on 2026-05-14"):
        _load("[holidays.remove]\nx = 2026-05-14\n[holidays.add]\ny = 2026-05-14\n")


# Into the week


def _monday(cfg, day: date):
    plan = build_day(day, time(8, 30), frozenset(), cfg)
    return resolve(datetime.combine(day, time(7), tzinfo=app.local_timezone()), plan)


def test_remaining_week_leaves_out_holidays_and_leave(cfg):
    # Week 52 of 2026: Friday is Juledag, the 24th is an added holiday, Wednesday is leave.
    calendar = _load("[holidays.add]\nx = 2026-12-24\n[ferie]\ny = 2026-12-23\n")
    monday = _monday(cfg, date(2026, 12, 21))
    assert remaining_week(monday, cfg) == 5 * _DAY
    assert remaining_week(monday, cfg, excluded=Calendar().excluded) == 4 * _DAY
    assert remaining_week(monday, cfg, excluded=calendar.excluded) == 2 * _DAY


def test_the_dashboard_shows_the_week_without_its_holidays(cfg, monkeypatch):
    # 07:00 on the Monday before Juledag: four days of 7h24m are left, not five.
    clock = FixedClock(datetime(2026, 12, 21, 6, 0, tzinfo=UTC))
    layout = app.build_layout(app.load_theme())
    monkeypatch.setattr(app, "build_layout", lambda _theme: layout)

    def stop(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(app.time, "sleep", stop)
    screen = Console(file=StringIO(), force_terminal=True, width=200)
    app.run(clock, cfg, time(8, 30), frozenset(), console=screen, excluded=Calendar().excluded)
    shown = Console(file=StringIO(), width=200, record=True, legacy_windows=False)
    shown.print(layout["main"]["left"]["week"].renderable)
    text = shown.export_text()
    assert "29h36m" in text
    assert "37h00m" not in text


# The command line


def test_main_hands_the_calendar_to_the_viewer(monkeypatch):
    _write("[ferie]\nx = 2026-09-16\n")
    seen = {}
    monkeypatch.setattr(cli, "run", lambda *_args, **kwargs: seen.update(kwargs))
    cli.main(["--at", "2026-09-14 07:30", "--start", "08:30"])
    assert seen["excluded"](date(2026, 9, 16))
    assert not seen["excluded"](date(2026, 9, 15))


def test_main_reports_a_bad_calendar_before_anything_else_and_exits_2(capsys, monkeypatch):
    _write("[vacation]\nx = 2026-09-16\n")
    monkeypatch.setattr(cli, "run", lambda *_args, **_kwargs: pytest.fail("the viewer started"))
    # Without --at a collector would be spawned, which conftest turns into a failure.
    with pytest.raises(SystemExit) as raised:
        cli.main(["--start", "08:30"])
    assert raised.value.code == 2
    captured = capsys.readouterr()
    assert "unknown calendar key: vacation" in captured.err
    assert captured.out == ""


def test_the_collector_command_does_not_read_the_calendar(capsys):
    _write("[vacation]\nx = 2026-09-16\n")
    cli.main(["collect", "status"])
    assert "vacation" not in capsys.readouterr().err


def test_importing_the_cli_does_not_import_the_holidays_package():
    # It costs about half a second, and the collector's start is timed by the viewer that spawns it.
    code = "import sys, timeexisting.cli; sys.exit('holidays' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False, timeout=60).returncode == 0
