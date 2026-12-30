from datetime import timedelta

import pytest
from rich.style import Style

from timeexisting.ui.theme import load_theme


@pytest.mark.parametrize("palette", ["grimdark", "hygge"])
def test_drift_color_bands_include_their_upper_bound(cfg, palette):
    theme = load_theme(palette)
    green, amber, crimson = theme.drift_green, theme.drift_amber, theme.drift_crimson
    second = timedelta(seconds=1)
    limits = cfg.drift.green_max, cfg.drift.amber_max
    moments = (timedelta(0), limits[0], limits[0] + second, limits[1], limits[1] + second)
    assert [theme.drift_color(drift, cfg.drift) for drift in moments] == [green, green, amber, amber, crimson]
    assert len({green, amber, crimson}) == 3
    for style in (green, amber, crimson):
        Style.parse(style)


def test_grimdark_palette_loads_every_role():
    theme = load_theme()
    assert theme.header_border == "yellow"
    assert theme.danger == "bold red"


def test_grimdark_palette_sets_every_derived_state_role():
    theme = load_theme()
    assert set(theme.state) == {"present", "away", "asleep", "unevidenced"}
    assert theme.state["present"] == "green"


def test_weekday_colors_keyed_monday_zero_through_sunday_six():
    theme = load_theme()
    assert set(theme.weekday) == set(range(7))
    assert theme.weekday[0] == "red"  # Monday
    assert theme.weekday[6] == "blue"  # Sunday


def test_unknown_palette_falls_back_to_grimdark():
    theme = load_theme("does-not-exist")
    assert theme == load_theme("grimdark")


def test_progress_color_thresholds():
    theme = load_theme()
    assert theme.progress_color(0) == theme.progress_low
    assert theme.progress_color(32) == theme.progress_low
    assert theme.progress_color(33) == theme.progress_mid
    assert theme.progress_color(65) == theme.progress_mid
    assert theme.progress_color(66) == theme.progress_high
    assert theme.progress_color(100) == theme.progress_high
