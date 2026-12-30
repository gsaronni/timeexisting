"""The merged absences and the lunch among them (phase 4 step 6). Synthetic ledgers on Tuesday 13 October 2026, replayed with the packaged defaults; times are Copenhagen local time."""

from dataclasses import replace
from datetime import date, time

import pytest

from tests.timeline_helpers import _CPH, _HOST, INF, _t, lock, resume, start, stop, suspend, unlock
from timeexisting.domain.classify import merged_absences, observed_lunch
from timeexisting.domain.credit import credited_spans, day_timeline
from timeexisting.domain.schedule import DayFlag, build_day
from timeexisting.ledger.events import Event
from timeexisting.ledger.replay import replay

_TUESDAY = date(2026, 10, 13)


@pytest.fixture
def seen(cfg):
    """`(absences, lunch)` as `HH:MM:SS-HH:MM:SS`, from the events between an unlock at 08:30 and `now` at 18:00."""

    def text(absence) -> str | None:
        if absence is None:
            return None
        return "-".join(f"{edge.astimezone(_CPH):%H:%M:%S}" for edge in (absence.start, absence.end))

    def of(*events: Event, flags: frozenset[DayFlag] = frozenset(), config=cfg):
        timeline = replay(
            [start(_t(13, 0, 0)), unlock(_t(13, 8, 30)), *events],
            micro_max=cfg.absence.micro_max,
            tick=cfg.collector.tick,
        )
        stretches = day_timeline(timeline, _HOST, _TUESDAY, _CPH, _t(13, 18, 0))
        plan = build_day(_TUESDAY, time(8, 30), flags, config)
        absences = merged_absences(credited_spans(stretches, plan, config))
        return [text(absence) for absence in absences], text(observed_lunch(absences, plan, config))

    return of


def _away(begin: tuple[int, ...], back: tuple[int, ...]) -> list[Event]:
    return [lock(_t(13, *begin)), unlock(_t(13, *back))]


def test_a_lock_followed_by_sleep_is_one_absence(seen):
    events = [
        lock(_t(13, 11, 4)),
        suspend(_t(13, 11, 4, 31)),
        resume(_t(13, 11, 51, 50)),
        unlock(_t(13, 11, 52)),
    ]
    assert seen(*events) == (["11:04:00-11:52:00"], "11:04:00-11:52:00")


def test_absences_apart_stay_apart_and_the_last_one_still_open_is_not_there(seen):
    events = [*_away((9, 0), (9, 15)), *_away((14, 0), (14, 20)), lock(_t(13, 16, 24))]
    assert seen(*events) == (["09:00:00-09:15:00", "14:00:00-14:20:00"], None)


@pytest.mark.parametrize(
    ("begin", "back", "is_lunch"),
    [
        ((11, 0), (11, 10), True),
        ((11, 0), (11, 9, 59), False),
        ((10, 0), (10, 50), False),
        ((10, 0), (10, 50, 1), True),
        ((11, 39, 59), (12, 30), True),
        ((11, 40), (12, 30), False),
        ((10, 0), (13, 0), True),
    ],
)
def test_the_lunch_is_ten_minutes_or_more_and_overlaps_the_observed_hours(seen, begin, back, is_lunch):
    _, lunch = seen(*_away(begin, back))
    assert (lunch is not None) is is_lunch


def test_a_meeting_that_ends_as_the_hours_open_is_not_the_lunch(seen):
    # The meeting overlaps 5m, the lunch its whole 30m.
    absences, lunch = seen(*_away((10, 0), (10, 55)), *_away((11, 5), (11, 35)))
    assert absences == ["10:00:00-10:55:00", "11:05:00-11:35:00"]
    assert lunch == "11:05:00-11:35:00"


def test_a_meeting_that_starts_after_the_lunch_is_not_the_lunch(seen):
    # The lunch overlaps 25m, the meeting 5m, although it is the longer absence.
    absences, lunch = seen(*_away((11, 5), (11, 30)), *_away((11, 35), (12, 35)))
    assert absences == ["11:05:00-11:30:00", "11:35:00-12:35:00"]
    assert lunch == "11:05:00-11:30:00"


def test_on_a_tie_the_earlier_absence_is_the_lunch(seen):
    # 15m of each lie inside 10:50 to 11:40.
    assert seen(*_away((10, 0), (11, 5)), *_away((11, 25), (12, 25)))[1] == "10:00:00-11:05:00"


def test_an_absence_too_short_to_be_a_lunch_does_not_stand_in_the_way(seen):
    # 9m inside the hours against 5m of a longer one.
    assert seen(*_away((11, 0), (11, 9)), *_away((11, 35), (12, 0)))[1] == "11:35:00-12:00:00"


def test_the_observed_hours_are_config_keys_apart_from_the_lunch_window(seen, cfg):
    later = replace(cfg.lunch, observed_start=time(12, 0), observed_end=time(13, 0))
    events = [*_away((11, 0), (11, 30)), *_away((12, 10), (12, 40))]
    assert seen(*events)[1] == "11:00:00-11:30:00"
    assert seen(*events, config=replace(cfg, lunch=later))[1] == "12:10:00-12:40:00"
    moved = replace(cfg.lunch, window_start=time(12, 0), window_end=time(12, 30))
    assert seen(*events, config=replace(cfg, lunch=moved))[1] == "11:00:00-11:30:00"


def test_downtime_while_unlocked_is_no_lunch(seen):
    events = [stop(_t(13, 11, 0), "unclean", INF), start(_t(13, 11, 40)), unlock(_t(13, 11, 40))]
    assert seen(*events) == ([], None)


def test_a_day_off_has_neither(seen):
    assert seen(*_away((11, 0), (11, 40)), flags=frozenset({DayFlag.SICK})) == ([], None)
