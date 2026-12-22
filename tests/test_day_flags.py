"""Day flags in the ledger and the calendar in the day's plan (phase 4 step 3): what `--flag` writes, what replay collects, and what the dashboard makes of a day that the calendar, a flag or both speak about."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

from timeexisting import cli, paths
from timeexisting.calendar.days import Calendar, DayClass, Entry
from timeexisting.collector import daemon
from timeexisting.domain import schedule
from timeexisting.domain.resolver import Resolved
from timeexisting.domain.schedule import DayFlag, build_day
from timeexisting.domain.segments import Phase
from timeexisting.ledger import store
from timeexisting.ledger.events import Confidence, Event, EventType, Source
from timeexisting.ledger.replay import replay
from timeexisting.ui import app

_WEDNESDAY = date(2026, 9, 16)
_THURSDAY = date(2026, 9, 17)
_SATURDAY = date(2026, 9, 19)
_START = time(8, 30)
_FULL = timedelta(hours=7, minutes=24)
_HALF = timedelta(hours=3, minutes=42)


def _local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=app.local_timezone())


def _dayflag(minute: int, flag: str, day: str = "2026-09-16", host: str = "laptop", **data: str) -> Event:
    return Event.new(
        ts=datetime(2026, 9, 16, 8, minute, tzinfo=UTC),
        host=host,
        profile="work",
        event=EventType.DAYFLAG,
        source=Source.USER,
        data={"flag": flag, "day": day, **data},
    )


def _collected(*events: Event) -> dict[tuple[str, date], frozenset[DayFlag]]:
    return {(entry.host, entry.day): entry.flags for entry in replay(events).flagged_days}


# Replay


def test_replay_collects_the_flags_of_each_day_and_host():
    assert _collected(
        _dayflag(0, "no-lunch"),
        _dayflag(1, "half-day"),
        _dayflag(2, "sick", day="2026-09-17"),
        _dayflag(3, "fri", host="desktop"),
    ) == {
        ("laptop", _WEDNESDAY): frozenset({DayFlag.NO_LUNCH, DayFlag.HALF_DAY}),
        ("laptop", _THURSDAY): frozenset({DayFlag.SICK}),
        ("desktop", _WEDNESDAY): frozenset({DayFlag.FRI}),
    }


def test_the_latest_event_for_a_day_and_flag_wins_whatever_the_input_order():
    on, off, on_again = _dayflag(0, "sick"), _dayflag(1, "sick", state="off"), _dayflag(2, "sick")
    assert _collected(on) == {("laptop", _WEDNESDAY): frozenset({DayFlag.SICK})}
    assert _collected(off, on) == {}
    assert _collected(on_again, off, on) == {("laptop", _WEDNESDAY): frozenset({DayFlag.SICK})}


_ONE_OF_A_KIND = ["sick", "offsite", "afspadsering", "fri", "half-day"]


@pytest.mark.parametrize("newer", _ONE_OF_A_KIND)
@pytest.mark.parametrize("older", _ONE_OF_A_KIND)
def test_the_newest_flag_of_the_group_counts_and_no_lunch_stays(older, newer):
    first, second = _dayflag(1, older), _dayflag(2, newer)
    expected = {("laptop", _WEDNESDAY): frozenset({schedule.FLAG_NAMES[newer], DayFlag.NO_LUNCH})}
    assert _collected(_dayflag(0, "no-lunch"), first, second) == expected
    assert _collected(second, first, _dayflag(3, "no-lunch")) == expected


def test_a_replaced_flag_does_not_come_back_and_clearing_it_leaves_the_newer_one():
    sick, half = _dayflag(0, "sick"), _dayflag(1, "half-day")
    assert _collected(sick, half, _dayflag(2, "half-day", state="off")) == {}
    assert _collected(sick, half, _dayflag(2, "sick", state="off")) == {
        ("laptop", _WEDNESDAY): frozenset({DayFlag.HALF_DAY})
    }


def test_a_flag_replaces_only_those_of_its_own_day_and_host():
    assert _collected(
        _dayflag(0, "sick"),
        _dayflag(1, "half-day", day="2026-09-17"),
        _dayflag(2, "fri", host="desktop"),
    ) == {
        ("laptop", _WEDNESDAY): frozenset({DayFlag.SICK}),
        ("laptop", _THURSDAY): frozenset({DayFlag.HALF_DAY}),
        ("desktop", _WEDNESDAY): frozenset({DayFlag.FRI}),
    }


def test_clearing_one_flag_leaves_the_others_and_the_other_days():
    assert _collected(
        _dayflag(0, "no-lunch"),
        _dayflag(1, "half-day"),
        _dayflag(2, "half-day", day="2026-09-17"),
        _dayflag(3, "half-day", state="off"),
    ) == {
        ("laptop", _WEDNESDAY): frozenset({DayFlag.NO_LUNCH}),
        ("laptop", _THURSDAY): frozenset({DayFlag.HALF_DAY}),
    }


@pytest.mark.parametrize(
    "data",
    [
        {"flag": "holiday", "day": "2026-09-16"},
        {"flag": "sick", "day": "yesterday"},
        {"flag": "sick"},
        {"day": "2026-09-16"},
        {"flag": "sick", "day": "2026-09-16", "state": "maybe"},
    ],
)
def test_a_dayflag_that_does_not_read_is_ignored(data):
    good = _dayflag(0, "no-lunch")
    bad = Event.new(
        ts=datetime(2026, 9, 16, 9, tzinfo=UTC),
        host="laptop",
        profile="work",
        event=EventType.DAYFLAG,
        source=Source.USER,
        data=data,
    )
    assert _collected(good, bad) == {("laptop", _WEDNESDAY): frozenset({DayFlag.NO_LUNCH})}


def test_a_dayflag_changes_no_interval():
    def event(hour: int, kind: EventType, source: Source, **data: str) -> Event:
        ts = datetime(2026, 9, 16, hour, tzinfo=UTC)
        return Event.new(ts=ts, host="laptop", profile="work", event=kind, source=source, data=data)

    ledger = [
        event(6, EventType.COLLECTOR_START, Source.COLLECTOR, reason="launch"),
        event(6, EventType.UNLOCK, Source.EVENTLOG),
        event(10, EventType.LOCK, Source.EVENTLOG),
    ]
    plain, flagged = replay(ledger), replay([*ledger, _dayflag(0, "sick")])
    assert len(plain.intervals) == 2
    assert (flagged.intervals, flagged.presences, flagged.gaps) == (
        plain.intervals,
        plain.presences,
        plain.gaps,
    )


# The plan: calendar and flags


def _calendar(day_class: DayClass = DayClass.FERIE, hours: timedelta | None = None) -> Calendar:
    return Calendar(leave=(Entry("test.x", day_class, _WEDNESDAY, _WEDNESDAY, hours),))


def _plan(cfg, *flags: DayFlag, calendar: Calendar | None = None, day: date = _WEDNESDAY):
    off = calendar.day_off(day) if calendar is not None else None
    return build_day(day, _START, frozenset(flags), cfg, off)


@pytest.mark.parametrize(
    "day_class", [DayClass.FERIE, DayClass.SYGDOM, DayClass.AFSPADSERING, DayClass.FRI, DayClass.HELLIGDAG]
)
def test_a_whole_day_off_in_the_calendar_is_one_off_day_segment(cfg, day_class):
    plan = _plan(cfg, calendar=_calendar(day_class))
    assert [(segment.phase, segment.label) for segment in plan.segments] == [(Phase.OFF_DAY, day_class.value)]
    assert plan.target == timedelta(0)


def test_a_base_holiday_is_off_and_an_ordinary_day_is_not(cfg):
    juledag = date(2026, 12, 25)
    assert _plan(cfg, calendar=Calendar(), day=juledag).segments[0].label == "helligdag"
    assert Calendar().day_off(_WEDNESDAY) is None
    assert _plan(cfg, calendar=Calendar()) == _plan(cfg)


def test_a_partial_leave_day_is_worked_for_the_hours_left(cfg):
    plan = _plan(cfg, calendar=_calendar(hours=timedelta(hours=2)))
    assert plan.target == timedelta(hours=5, minutes=24)
    assert plan.nominal_end == _local(_WEDNESDAY, 14, 24)  # 08:30 + 5h24m + 30m of lunch


@pytest.mark.parametrize("flag", [DayFlag.SICK, DayFlag.OFFSITE, DayFlag.AFSPADSERING, DayFlag.FRI])
def test_a_flag_for_the_whole_day_wins_over_the_calendar(cfg, flag):
    for calendar in (_calendar(), _calendar(hours=timedelta(hours=2))):
        assert [segment.label for segment in _plan(cfg, flag, calendar=calendar).segments] == [flag.value]


def test_half_day_wins_over_a_whole_day_and_over_a_partial_day(cfg):
    for calendar in (_calendar(), _calendar(hours=timedelta(hours=2)), Calendar()):
        assert _plan(cfg, DayFlag.HALF_DAY, calendar=calendar).target == _HALF


def test_no_lunch_says_nothing_about_a_day_off_and_combines_with_a_partial_one(cfg):
    assert _plan(cfg, DayFlag.NO_LUNCH, calendar=_calendar()).segments[0].phase is Phase.OFF_DAY
    partial = _plan(cfg, DayFlag.NO_LUNCH, calendar=_calendar(hours=timedelta(hours=2)))
    assert (partial.target, partial.deduction) == (timedelta(hours=5, minutes=24), timedelta(0))


def test_is_day_off_agrees_with_the_plan(cfg):
    for calendar in (Calendar(), _calendar(), _calendar(hours=timedelta(hours=2))):
        for flags in (frozenset(), *(frozenset({flag}) for flag in DayFlag)):
            for day in (_WEDNESDAY, _SATURDAY):
                off = calendar.day_off(day)
                plan = build_day(day, _START, flags, cfg, off)
                assert schedule.is_day_off(day, flags, off) == (plan.segments[0].phase is Phase.OFF_DAY)


# The command line, up to what the dashboard is given


def _launch(monkeypatch, argv: list[str], *moments: datetime) -> list[Resolved]:
    """Run `te argv` with no collector and return what each tick handed to the panels, one tick per moment."""
    monkeypatch.setattr(daemon, "system_boot_time", lambda: None)
    monkeypatch.setattr(cli, "_prompt_start", lambda *_a, **_k: pytest.fail("asked for a start"))
    ticks = iter([moments[0], *moments])  # the launch itself reads the clock once

    class Clock:
        def now(self) -> datetime:
            return next(ticks).astimezone(UTC)

    clock = Clock()
    monkeypatch.setattr(cli, "SystemClock", lambda: clock)
    seen: list[Resolved] = []
    monkeypatch.setattr(app, "_update", lambda _layout, resolved, *_a, **_k: seen.append(resolved))

    def sleep(_seconds: float) -> None:
        if len(seen) >= len(moments):
            raise KeyboardInterrupt

    monkeypatch.setattr(app.time, "sleep", sleep)
    cli.main(["--no-collector", *argv])
    return seen


def _ledger() -> tuple[Event, ...]:
    return store.read_shard(store.shard_path(paths.current_host())).events


def _flags_written() -> list[dict[str, str]]:
    return [dict(event.data) for event in _ledger() if event.event is EventType.DAYFLAG]


def _write_calendar(text: str) -> None:
    target = paths.calendar_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def test_flag_writes_one_dayflag_event_and_applies_at_once(cfg, monkeypatch):
    now = _local(_WEDNESDAY, 10)
    [shown] = _launch(monkeypatch, ["--start", "08:30", "--flag", "half-day"], now)
    assert shown.plan.target == _HALF
    [event] = [event for event in _ledger() if event.event is EventType.DAYFLAG]
    assert (event.ts, event.source, event.confidence) == (now, Source.USER, Confidence.OBSERVED)
    assert event.profile == cfg.profiles.default
    assert dict(event.data) == {"flag": "half-day", "day": "2026-09-16"}


def test_a_flag_survives_a_relaunch_and_is_not_written_twice(monkeypatch):
    _launch(monkeypatch, ["--start", "08:30", "--flag", "half-day"], _local(_WEDNESDAY, 10))
    [relaunch] = _launch(monkeypatch, [], _local(_WEDNESDAY, 11))
    assert relaunch.plan.flags == {DayFlag.HALF_DAY}
    assert relaunch.plan.target == _HALF
    [again] = _launch(monkeypatch, ["-f", "half-day", "-f", "no-lunch"], _local(_WEDNESDAY, 12))
    assert again.plan.flags == {DayFlag.HALF_DAY, DayFlag.NO_LUNCH}
    assert [data["flag"] for data in _flags_written()] == ["half-day", "no-lunch"]


def test_a_cleared_flag_is_gone_at_the_next_launch_and_can_be_set_again(monkeypatch):
    _launch(monkeypatch, ["--start", "08:30", "--flag", "sick"], _local(_WEDNESDAY, 8))
    host = paths.current_host()
    store.append(_dayflag(0, "sick", host=host, state="off"))  # 10:00 local
    [cleared] = _launch(monkeypatch, [], _local(_WEDNESDAY, 11))
    assert cleared.plan.target == _FULL
    [again] = _launch(monkeypatch, ["--flag", "sick"], _local(_WEDNESDAY, 12))
    assert again.plan.target == timedelta(0)
    assert len(_flags_written()) == 3


def test_sick_then_half_day_is_a_half_day_now_and_after_a_relaunch(monkeypatch):
    _launch(monkeypatch, ["--start", "08:30", "--flag", "sick"], _local(_WEDNESDAY, 9))
    [corrected] = _launch(monkeypatch, ["--flag", "half-day"], _local(_WEDNESDAY, 10))
    [relaunch] = _launch(monkeypatch, [], _local(_WEDNESDAY, 11))
    for shown in (corrected, relaunch):
        assert shown.plan.flags == {DayFlag.HALF_DAY}
        assert shown.plan.target == _HALF
    assert [data["flag"] for data in _flags_written()] == ["sick", "half-day"]


def test_half_day_then_sick_is_a_sick_day_now_and_after_a_relaunch(monkeypatch):
    _launch(monkeypatch, ["--start", "08:30", "--flag", "half-day"], _local(_WEDNESDAY, 9))
    [corrected] = _launch(monkeypatch, ["--flag", "sick"], _local(_WEDNESDAY, 10))
    [relaunch] = _launch(monkeypatch, [], _local(_WEDNESDAY, 11))
    for shown in (corrected, relaunch):
        assert shown.plan.flags == {DayFlag.SICK}
        assert shown.plan.segments[0].label == "sick"
    assert [data["flag"] for data in _flags_written()] == ["half-day", "sick"]


def test_the_last_flag_of_the_group_on_one_command_line_is_the_one_written(monkeypatch):
    argv = ["--start", "08:30", "-f", "sick", "-f", "no-lunch", "-f", "half-day"]
    for hour in (9, 10):  # the same line again writes nothing
        [shown] = _launch(monkeypatch, argv, _local(_WEDNESDAY, hour))
        assert shown.plan.flags == {DayFlag.HALF_DAY, DayFlag.NO_LUNCH}
    assert sorted(data["flag"] for data in _flags_written()) == ["half-day", "no-lunch"]


def test_none_after_sick_clears_the_day_and_a_relaunch_keeps_it_clear(monkeypatch):
    _launch(monkeypatch, ["--start", "08:30", "-f", "sick", "-f", "no-lunch"], _local(_WEDNESDAY, 9))
    [cleared] = _launch(monkeypatch, ["--flag", "none"], _local(_WEDNESDAY, 10))
    [relaunch] = _launch(monkeypatch, [], _local(_WEDNESDAY, 11))
    for shown in (cleared, relaunch):
        assert shown.plan.flags == frozenset()
        assert shown.plan.target == _FULL
    assert _flags_written()[2:] == [
        {"flag": "no-lunch", "day": "2026-09-16", "state": "off"},
        {"flag": "sick", "day": "2026-09-16", "state": "off"},
    ]


def test_none_writes_nothing_on_a_day_without_flags(monkeypatch):
    _launch(monkeypatch, ["--flag", "sick"], _local(_WEDNESDAY, 9))
    [other_day] = _launch(monkeypatch, ["--start", "08:30", "--flag", "none"], _local(_THURSDAY, 9))
    assert other_day.plan.target == _FULL
    assert _flags_written() == [{"flag": "sick", "day": "2026-09-16"}]


def test_none_applies_in_the_order_typed(monkeypatch):
    _launch(monkeypatch, ["--start", "08:30", "--flag", "sick"], _local(_WEDNESDAY, 9))
    [then_flag] = _launch(monkeypatch, ["-f", "none", "-f", "no-lunch"], _local(_WEDNESDAY, 10))
    assert then_flag.plan.flags == {DayFlag.NO_LUNCH}
    [then_none] = _launch(monkeypatch, ["-f", "half-day", "-f", "none"], _local(_WEDNESDAY, 11))
    assert then_none.plan.flags == frozenset()
    [relaunch] = _launch(monkeypatch, [], _local(_WEDNESDAY, 12))
    assert relaunch.plan.flags == frozenset()


def test_none_under_a_fixed_moment_shows_the_day_unflagged_and_writes_nothing(monkeypatch):
    _launch(monkeypatch, ["--start", "08:30", "--flag", "sick"], _local(_WEDNESDAY, 9))
    before = store.shard_path(paths.current_host()).read_bytes()
    argv = ["--at", "2026-09-16 12:00", "--flag", "none"]
    [shown] = _launch(monkeypatch, argv, _local(_THURSDAY, 9))
    assert shown.plan.target == _FULL
    assert store.shard_path(paths.current_host()).read_bytes() == before


def test_a_flag_holds_for_its_day_only_even_in_a_dashboard_left_open(monkeypatch):
    late, next_day = _local(_WEDNESDAY, 23, 59), _local(_THURSDAY, 9)
    today, tomorrow = _launch(monkeypatch, ["--flag", "sick"], late, next_day)
    assert today.plan.segments[0].label == "sick"
    assert tomorrow.plan.flags == frozenset()
    assert tomorrow.plan.target == _FULL


def test_a_fixed_moment_reads_the_days_flags_and_writes_none(monkeypatch):
    _launch(monkeypatch, ["--start", "08:30", "--flag", "no-lunch"], _local(_WEDNESDAY, 10))
    before = store.shard_path(paths.current_host()).read_bytes()
    argv = ["--at", "2026-09-16 12:00", "--start", "08:30", "--flag", "half-day"]
    [shown] = _launch(monkeypatch, argv, _local(_THURSDAY, 9))
    assert shown.plan.flags == {DayFlag.NO_LUNCH, DayFlag.HALF_DAY}
    assert store.shard_path(paths.current_host()).read_bytes() == before


def test_a_flag_still_applies_when_the_ledger_can_be_neither_read_nor_written(monkeypatch):
    def refuse(_argument):
        raise PermissionError("locked")

    monkeypatch.setattr(store, "append", refuse)
    monkeypatch.setattr(store, "read_shard", refuse)
    [shown] = _launch(monkeypatch, ["--flag", "sick"], _local(_WEDNESDAY, 10))
    assert shown.plan.segments[0].label == "sick"


@pytest.mark.parametrize(
    ("table", "label"),
    [("[ferie]", "ferie"), ("[holidays.add]", "helligdag"), ("[sygdom]", "sygdom"), ("[fri]", "fri")],
)
def test_today_off_in_the_calendar_shows_as_a_day_off_and_asks_for_no_start(monkeypatch, table, label):
    _write_calendar(f"{table}\nx = 2026-09-16\n")
    [shown] = _launch(monkeypatch, [], _local(_WEDNESDAY, 10))
    assert [segment.label for segment in shown.plan.segments] == [label]
    assert _ledger() == ()


def test_a_flag_on_a_calendar_day_off_wins_on_the_dashboard(monkeypatch):
    _write_calendar("[ferie]\nx = 2026-09-16\n")
    [shown] = _launch(monkeypatch, ["--flag", "half-day", "--start", "08:30"], _local(_WEDNESDAY, 10))
    assert shown.plan.target == _HALF


def test_a_dashboard_left_open_into_a_holiday_shows_it(monkeypatch):
    _write_calendar("[ferie]\nx = 2026-09-17\n")
    late, next_day = _local(_WEDNESDAY, 23, 30), _local(_THURSDAY, 9)
    today, tomorrow = _launch(monkeypatch, [], late, next_day)
    assert today.plan.target == _FULL
    assert tomorrow.plan.segments[0].label == "ferie"


def test_timeline_events_name_the_flag(cfg):
    host = paths.current_host()
    store.append(_dayflag(0, "half-day", host=host))
    store.append(_dayflag(5, "half-day", host=host, state="off"))
    lines: list[str] = []
    cli._collect_timeline(cfg, _WEDNESDAY, _local(_WEDNESDAY, 12), events=True, write=lines.append)
    assert [line.split()[-1] for line in lines[-2:]] == ["half-day", "off"]
