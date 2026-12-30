"""The Live render loop and clean shutdown.

Naive `datetime.now()` calls (defect 13) are gone: `clock.now()` is always
an aware UTC call, converted to Europe/Copenhagen once, here, at the render
boundary. The loop runs one cadence (defect 7): `refresh_hz` drives both the
Live repaint rate and the content-update sleep. On Ctrl+C, `Live`'s context
manager stops the display before the `except` block prints the exit line;
nothing sleeps on the way out (defect 11).

Keys (roadmap section 12). The loop is handed `keys`, a non-blocking poll
returning one pending key per call or `None`, from `ui/keys.py`; this module
never touches the terminal itself. After each tick's sleep every pending key
is drained; a `q` leaves `Live` cleanly and prints the quit line. Capital
`Q`, which is to stop the collector too, does nothing yet. Without `keys`
the loop ends only on Ctrl+C.

Each tick builds the day's `DayPlan` from the (already-localized) date and
resolves it against the (already-localized) instant, so `Resolved.now` is
directly usable by the panels without further conversion. The day's flags and
what the calendar takes off it are looked up by that date too, so a dashboard
left open past midnight carries neither into the next day.

The footer's second line reports the collector and the derived state of
this host's ledger: present, away, asleep, unevidenced, or not observing,
and since when (roadmap section 6). The viewer is handed a callable
returning a `CollectorState` and asks it once per tick, so a collector that
dies or appears while the dashboard is open is reported without a restart.
The line trails the live session by up to one collector tick plus the event
log lag, since it reads the ledger, never the session itself.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from datetime import time as day_time
from functools import cache
from zoneinfo import ZoneInfo

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.text import Text

from timeexisting.config.models import Config
from timeexisting.content.phrases import pick
from timeexisting.domain.clock import Clock
from timeexisting.domain.resolver import Resolved, resolve
from timeexisting.domain.schedule import DayFlag, DayOff, build_day
from timeexisting.domain.timeline_view import CollectorState
from timeexisting.ledger.replay import IntervalType
from timeexisting.ui.layout import build_layout
from timeexisting.ui.panels import day, week, year
from timeexisting.ui.theme import Theme, load_theme

TIMEZONE_NAME = "Europe/Copenhagen"

QUIT_KEY = "q"

Poll = Callable[[], str | None]


class _Quit(Exception):
    """Raised inside the `Live` block when the quit key is read, so `Live` stops the display before the quit line is printed, exactly as Ctrl+C does."""


@cache
def local_timezone() -> ZoneInfo:
    return ZoneInfo(TIMEZONE_NAME)


def _localize(now_utc: datetime) -> datetime:
    return now_utc.astimezone(local_timezone())


def _update(
    layout: Layout,
    resolved: Resolved,
    cfg: Config,
    theme: Theme,
    *,
    start_inferred: bool = False,
    remaining: timedelta | None = None,
) -> None:
    layout["main"]["left"]["year"].update(year.render(resolved.now, theme))
    layout["main"]["left"]["week"].update(week.render(resolved, cfg, theme, remaining=remaining))
    layout["main"]["right"].update(day.render(resolved, theme, start_inferred=start_inferred))


def _quit_pressed(keys: Poll | None) -> bool:
    """Drain every key pressed since the last tick. `q` quits; every other key, `Q` included, is dropped."""
    if keys is None:
        return False
    quit_seen = False
    while (key := keys()) is not None:
        quit_seen = quit_seen or key == QUIT_KEY
    return quit_seen


_STATE_KEYS = {
    IntervalType.PRESENT: "present",
    IntervalType.AWAY: "away",
    IntervalType.ASLEEP: "asleep",
    IntervalType.UNEVIDENCED: "unevidenced",
}


def _hhmm(moment: datetime | None) -> str:
    return "" if moment is None else f"{_localize(moment):%H:%M}"


def collector_phrase(state: CollectorState, spawn_failed: bool) -> str:
    """The footer's sentence for `state`, which `te collect status` prints too. Without a collector: the failed spawn, else not observing since the last checkpoint, else plain absence. With one: the open interval's state and start, or the collector's own start when the ledger holds no open interval."""
    if not state.running:
        if spawn_failed:
            return pick("app.collector.spawn_failed")
        if state.since is None:
            return pick("app.collector.absent")
        return pick("app.collector.not_observing").format(since=_hhmm(state.since))
    key = _STATE_KEYS.get(state.kind) if state.kind is not None else None
    if key is None:
        return pick("app.collector.alive").format(since=_hhmm(state.since))
    return pick(f"app.collector.state.{key}").format(since=_hhmm(state.since))


def _collector_style(state: CollectorState, theme: Theme) -> str:
    if not state.running:
        return theme.collector_absent
    key = _STATE_KEYS.get(state.kind) if state.kind is not None else None
    return theme.collector_alive if key is None else theme.state[key]


def _collector_line(state: CollectorState, spawn_failed: bool, theme: Theme) -> Text:
    return Text(collector_phrase(state, spawn_failed), style=_collector_style(state, theme), justify="center")


def _footer(text: str, collector: Text | None, theme: Theme) -> Text:
    footer = Text(text, style=theme.muted, justify="center")
    if collector is not None:
        footer.append("\n")
        footer.append_text(collector)
    return footer


def _nothing_off(_day: date) -> None:
    return None


def _no_ledger(_now: datetime) -> None:
    return None


def run(
    clock: Clock,
    cfg: Config,
    start: day_time,
    flags: Mapping[date, frozenset[DayFlag]],
    *,
    refresh_hz: float = 1.0,
    label: str = "",
    console: Console | None = None,
    collector_state: Callable[[], CollectorState] | None = None,
    spawn_failed: bool = False,
    start_inferred: bool = False,
    remaining_week: Callable[[datetime], timedelta | None] = _no_ledger,
    day_off: Callable[[date], DayOff | None] = _nothing_off,
    keys: Poll | None = None,
) -> None:
    """`flags` holds the day flags by local date; a day without an entry has none. `day_off` says what the calendar takes off a day (`Calendar.day_off`). `collector_state` returns whether a collector runs and the derived state of this host's ledger; when it is itself `None` the footer carries no collector line. `spawn_failed` marks a collector the viewer tried to start that never took its lock. `start_inferred` says `start` was inferred (roadmap section 4), which the day panel shows. `remaining_week` gives what is left of the week at a moment, from the ledger; `None` from it leaves the week panel to the schedule. `keys` is the non-blocking key poll drained after every tick; `None` means the loop ends only on Ctrl+C."""
    theme = load_theme()
    layout = build_layout(theme)
    console = console or Console()

    footer_text = pick("app.footer")
    if label:
        footer_text = f"{footer_text} [{label}]"

    console.print(pick("app.starting"), style=theme.muted)

    interval = 1.0 / refresh_hz
    try:
        with Live(layout, console=console, refresh_per_second=refresh_hz, screen=True):
            while True:
                collector = None
                if collector_state is not None:
                    state = collector_state()
                    # Once a collector has been seen, a later absence is a stop, not a failed spawn.
                    spawn_failed = spawn_failed and not state.running
                    collector = _collector_line(state, spawn_failed, theme)
                layout["footer"].update(_footer(footer_text, collector, theme))
                now_local = _localize(clock.now())
                today = now_local.date()
                plan = build_day(today, start, flags.get(today, frozenset()), cfg, day_off(today))
                resolved = resolve(now_local, plan)
                _update(
                    layout,
                    resolved,
                    cfg,
                    theme,
                    start_inferred=start_inferred,
                    remaining=remaining_week(now_local),
                )
                time.sleep(interval)
                if _quit_pressed(keys):
                    raise _Quit
    except KeyboardInterrupt:
        console.print(pick("app.interrupted"), style=theme.danger)
    except _Quit:
        console.print(pick("app.quit"), style=theme.muted)


def run_demo(
    scenarios: Sequence[tuple[str, Resolved]],
    cfg: Config,
    *,
    step_seconds: float = 4.0,
    refresh_hz: float = 1.0,
    console: Console | None = None,
    keys: Poll | None = None,
) -> None:
    """Cycle the panels through a fixed list of `(label, resolved)` scenarios,
    each held for `step_seconds` before advancing, looping forever. Every
    scenario is a precomputed `Resolved` at a fixed moment: this is a
    showcase of states, not an accelerated clock. `keys` is as in `run`.
    """
    theme = load_theme()
    layout = build_layout(theme)
    console = console or Console()

    console.print(pick("app.starting"), style=theme.muted)

    interval = 1.0 / refresh_hz
    ticks_per_step = max(1, round(step_seconds / interval))
    demo_tag = pick("app.demo_tag")

    try:
        with Live(layout, console=console, refresh_per_second=refresh_hz, screen=True):
            while True:
                for label, resolved in scenarios:
                    footer_text = f"{label} {demo_tag}" if demo_tag else label
                    layout["footer"].update(Text(footer_text, style=theme.muted, justify="center"))
                    for _ in range(ticks_per_step):
                        _update(layout, resolved, cfg, theme)
                        time.sleep(interval)
                        if _quit_pressed(keys):
                            raise _Quit
    except KeyboardInterrupt:
        console.print(pick("app.interrupted"), style=theme.danger)
    except _Quit:
        console.print(pick("app.quit"), style=theme.muted)
