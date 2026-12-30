"""Colour and style tokens.

Every colour string in the program lives here, loaded from
content/palettes/<name>.toml. Nothing outside this module names a colour.
"""

import tomllib
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from importlib.resources import files

from timeexisting.config.models import DriftConfig

DEFAULT_PALETTE = "grimdark"

_PALETTES_DIR = "content/palettes"

# The footer's derived-state roles (roadmap section 6), keyed by interval type; a palette may override any of them.
_STATE_DEFAULTS = {
    "present": "green",
    "away": "yellow",
    "asleep": "blue",
    "unevidenced": "dark_orange3",
}


@cache
def _load_palette(name: str) -> dict:
    path = files("timeexisting").joinpath(_PALETTES_DIR).joinpath(f"{name}.toml")
    if not path.is_file():
        path = files("timeexisting").joinpath(_PALETTES_DIR).joinpath(f"{DEFAULT_PALETTE}.toml")
    with path.open("rb") as handle:
        return tomllib.load(handle)


@dataclass(frozen=True, slots=True)
class Theme:
    header_border: str
    header_text: str
    header_subtitle: str
    muted: str
    emphasis: str
    year_footer: str
    footer: str
    weekend_title: str
    weekend_message: str
    clock: str
    countdown: str
    countdown_emphasis: str
    start_inferred: str
    post_work_message: str
    next_break: str
    danger: str
    collector_alive: str
    collector_absent: str
    bar_track: str
    season: dict[str, str]
    weekday: dict[int, str]
    break_type: dict[str, str]
    phase: dict[str, str]
    state: dict[str, str]
    progress_low: str
    progress_mid: str
    progress_high: str
    drift_green: str
    drift_amber: str
    drift_crimson: str

    def drift_color(self, drift: timedelta, bands: DriftConfig) -> str:
        """The colour of a drift past the nominal end by the bands of `[drift]`, each of which includes its upper bound."""
        if drift <= bands.green_max:
            return self.drift_green
        if drift <= bands.amber_max:
            return self.drift_amber
        return self.drift_crimson

    def progress_color(self, percentage: int) -> str:
        if percentage < 33:
            return self.progress_low
        if percentage < 66:
            return self.progress_mid
        return self.progress_high

    def bold(self, style: str) -> str:
        return f"bold {style}"


@cache
def load_theme(name: str = DEFAULT_PALETTE) -> Theme:
    data = _load_palette(name)
    roles = data.get("roles", {})
    progress = data.get("progress", {})
    drift = data.get("drift", {})
    weekday = {int(key): value for key, value in data.get("weekday", {}).items()}
    return Theme(
        header_border=roles.get("header_border", "white"),
        header_text=roles.get("header_text", "white"),
        header_subtitle=roles.get("header_subtitle", "bold white"),
        muted=roles.get("muted", "dim"),
        emphasis=roles.get("emphasis", "italic"),
        year_footer=roles.get("year_footer", "dim"),
        footer=roles.get("footer", "dim"),
        weekend_title=roles.get("weekend_title", "bold white"),
        weekend_message=roles.get("weekend_message", "italic"),
        clock=roles.get("clock", "white"),
        countdown=roles.get("countdown", "white"),
        countdown_emphasis=roles.get("countdown_emphasis", "bold white"),
        start_inferred=roles.get("start_inferred", "italic"),
        post_work_message=roles.get("post_work_message", "italic"),
        next_break=roles.get("next_break", "dim"),
        danger=roles.get("danger", "bold red"),
        collector_alive=roles.get("collector_alive", "dim green"),
        collector_absent=roles.get("collector_absent", "dim red"),
        bar_track=roles.get("bar_track", "grey37"),
        season=dict(data.get("season", {})),
        weekday=weekday,
        break_type=dict(data.get("break", {})),
        phase=dict(data.get("phase", {})),
        state={**_STATE_DEFAULTS, **data.get("state", {})},
        progress_low=progress.get("low", "red"),
        progress_mid=progress.get("mid", "yellow"),
        progress_high=progress.get("high", "green"),
        drift_green=drift.get("green", "green"),
        drift_amber=drift.get("amber", "orange1"),
        drift_crimson=drift.get("crimson", "red3"),
    )
