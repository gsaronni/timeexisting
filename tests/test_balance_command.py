"""`te balance` and the remaining week on the dashboard, through a real shard in the isolated state directory. The week is ISO week 42 of 2026; times are Copenhagen local time."""

import json
import re
from datetime import datetime, timedelta

import pytest

from tests.timeline_helpers import _t
from timeexisting import cli, paths
from timeexisting.calendar.days import Calendar
from timeexisting.collector import lockfile
from timeexisting.content import phrases
from timeexisting.ledger import store
from timeexisting.ledger.events import Event, EventType, Source

_DAY = timedelta(hours=7, minutes=24)


def _write(ts: datetime, kind: EventType, source: Source = Source.EVENTLOG, **data: str) -> None:
    store.append(
        Event.new(ts=ts, host=paths.current_host(), profile="work", event=kind, source=source, data=data)
    )


def _work(day: int, begin: tuple[int, int], end: tuple[int, int] | None) -> None:
    _write(_t(day, *begin), EventType.UNLOCK)
    if end is not None:
        _write(_t(day, *end), EventType.LOCK)


def _config(text: str) -> None:
    target = paths.config_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _calendar(text: str) -> None:
    target = paths.calendar_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _checkpoint(ts: datetime) -> None:
    target = paths.checkpoint_file(paths.current_host())
    target.write_text(json.dumps({"ts": ts.isoformat(), "pid": 1}), encoding="utf-8")


def _the_week() -> None:
    """Monday 45m over, Tuesday 29m of downtime while unlocked, Wednesday afspadsering, Thursday 19:00 to 21:00 on top of a plain day, Friday from 08:30 and still there."""
    _config('[balance]\nopening_date = 2026-10-12\nopening = "-1h30m"\n')
    _calendar("[afspadsering]\nx = 2026-10-14\n")
    _write(_t(12, 0, 0), EventType.COLLECTOR_START, Source.COLLECTOR, reason="launch")
    _work(12, (8, 30), (17, 9))
    _work(13, (8, 30), None)
    _write(_t(13, 14, 2), EventType.COLLECTOR_STOP, Source.COLLECTOR, reason="unclean")
    _write(_t(13, 14, 31), EventType.COLLECTOR_START, Source.COLLECTOR, reason="launch")
    _work(13, (14, 31), (16, 24))
    _work(15, (8, 30), (16, 24))
    _work(15, (19, 0), (21, 0))
    _work(16, (8, 30), None)


def _balance(capsys, at: str) -> list[str]:
    cli.main(["--at", at, "balance"])
    return capsys.readouterr().out.splitlines()


def test_the_figures_and_one_line_per_day(capsys):
    _the_week()
    lockfile.acquire("collector")
    assert _balance(capsys, "2026-10-16 10:00") == [
        "Week 42, 2026: surplus 00:16:00",
        "Lifetime since 2026-10-12, opened at -01:30:00: deficit 08:38:00",
        "Mon 2026-10-12  credited 08:09:00  target 07:24:00  +00:45:00",
        "Tue 2026-10-13  credited 06:55:00  target 07:24:00  -00:29:00  withheld 00:29:00",
        "Wed 2026-10-14  credited 07:24:00  target 07:24:00  +00:00:00  afspadsering"
        "  afspadsering debit -07:24:00",
        "Thu 2026-10-15  credited 07:24:00  target 07:24:00  +00:00:00  off hours 02:00:00",
        "Fri 2026-10-16  credited 01:30:00  target 01:30:00  +00:00:00  so far",
    ]


def _seconds(text: str) -> int:
    hours, minutes, seconds = (int(part) for part in text[1:].split(":"))
    return (-1 if text[0] == "-" else 1) * (hours * 3600 + minutes * 60 + seconds)


def test_the_signed_figures_of_the_lines_and_the_opening_add_up_to_the_lifetime(capsys):
    """Live check 8, from the printed text alone."""
    _the_week()
    _, lifetime, *days = _balance(capsys, "2026-10-18 12:00")
    assert len(days) == 7
    signed = [_seconds(figure) for line in days for figure in re.findall(r"[+-]\d\d:\d\d:\d\d", line)]
    opening = _seconds(re.search(r"opened at (\S+):", lifetime)[1])
    word, figure = lifetime.split()[-2:]
    assert opening + sum(signed) == _seconds(("-" if word == "deficit" else "+") + figure)


def test_level_has_a_line_of_its_own_and_no_figure(capsys):
    _config("[balance]\nopening_date = 2026-10-12\n")
    week, lifetime, monday = _balance(capsys, "2026-10-12 07:30")
    level = phrases._pool(phrases.DEFAULT_VOICE, phrases.DEFAULT_LOCALE, "balance.level")
    assert week.removeprefix("Week 42, 2026: ") in level
    assert lifetime.endswith(tuple(level))
    assert monday == "Mon 2026-10-12  credited 00:00:00  target 00:00:00  +00:00:00  so far"


def test_a_typed_start_sets_todays_target(capsys):
    _config("[balance]\nopening_date = 2026-10-12\n")
    typed = _t(12, 8, 0).isoformat()
    _write(_t(12, 8, 40), EventType.DAY_START, Source.USER, start=typed, detail="flag")
    assert _balance(capsys, "2026-10-12 09:00")[2].split()[5] == "01:00:00"


def test_a_recorded_flag_counts(capsys):
    _config("[balance]\nopening_date = 2026-10-12\n")
    _write(_t(12, 9, 0), EventType.DAYFLAG, Source.USER, flag="half-day", day="2026-10-12")
    assert "target 03:42:00" in _balance(capsys, "2026-10-13 07:00")[2]


def test_a_killed_collector_credits_only_up_to_its_last_checkpoint(capsys):
    _config("[balance]\nopening_date = 2026-10-12\n")
    _write(_t(12, 8, 0), EventType.COLLECTOR_START, Source.COLLECTOR, reason="launch")
    _work(12, (8, 30), None)
    _checkpoint(_t(12, 10, 0))
    # Typing something later does not mean anybody watched.
    _write(_t(12, 14, 0), EventType.DAYFLAG, Source.USER, flag="no-lunch", day="2026-10-12")
    assert "credited 01:30:00" in _balance(capsys, "2026-10-12 15:00")[2]
    lockfile.acquire("collector")
    assert "credited 06:30:00" in _balance(capsys, "2026-10-12 15:00")[2]


def test_the_balance_writes_nothing_and_starts_no_collector(capsys):
    _the_week()
    shard = store.shard_path(paths.current_host())
    before = shard.read_bytes()
    cli.main(["balance"])  # conftest fails a spawn
    assert "Lifetime" in capsys.readouterr().out
    assert shard.read_bytes() == before
    assert [path.name for path in paths.ledger_dir().iterdir()] == [shard.name]
    assert not paths.lock_file("collector").exists()


def test_an_unreadable_ledger_is_an_error_and_not_a_deficit(capsys, monkeypatch):
    def refuse(_path):
        raise PermissionError("locked")

    monkeypatch.setattr(store, "read_shard", refuse)
    with pytest.raises(SystemExit) as raised:
        cli.main(["balance"])
    assert raised.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == phrases.pick("balance.unreadable")


def test_malformed_lines_are_counted_on_stderr(capsys):
    _the_week()
    with store.shard_path(paths.current_host()).open("a", encoding="utf-8") as shard:
        shard.write("not json\n")
    cli.main(["--at", "2026-10-16 10:00", "balance"])
    assert capsys.readouterr().err.startswith("1 malformed")


# The dashboard's remaining week


def _remaining(cfg, at: datetime) -> timedelta | None:
    return cli._RemainingWeek(cfg, cli._Shard(cfg), {}, Calendar().day_off)(
        at.astimezone(cli.local_timezone())
    )


def test_the_dashboard_counts_what_was_credited(cfg):
    _write(_t(12, 0, 0), EventType.COLLECTOR_START, Source.COLLECTOR, reason="launch")
    _work(12, (8, 30), (15, 24))  # An hour short.
    assert _remaining(cfg, _t(13, 7, 0)) == 4 * _DAY + timedelta(hours=1)


def test_the_dashboard_falls_back_on_the_schedule_without_a_ledger_to_read(cfg, monkeypatch):
    assert _remaining(cfg, _t(31, 7, 0, month=8)) is None  # Before the opening.

    def refuse(_path):
        raise PermissionError("locked")

    monkeypatch.setattr(store, "read_shard", refuse)
    assert _remaining(cfg, _t(13, 7, 0)) is None
