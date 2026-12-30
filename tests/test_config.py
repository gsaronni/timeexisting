import re
from datetime import date, time, timedelta
from pathlib import Path

import pytest

from timeexisting import paths
from timeexisting.config import loader
from timeexisting.config.models import ConfigError, parse_clock_time, parse_duration, parse_signed_duration


def test_defaults_load():
    config = loader.load_config()

    assert config.version == 1
    assert config.contract.weekly_target == timedelta(hours=37)
    assert config.contract.daily_target == timedelta(hours=7, minutes=24)
    assert config.contract.working_days == ("mon", "tue", "wed", "thu", "fri")
    assert config.contract.flex_start == time(8, 0)
    assert config.contract.flex_end == time(9, 0)
    assert config.lunch.window_start == time(11, 0)
    assert config.lunch.deduction == timedelta(minutes=30)
    assert (config.lunch.observed_start, config.lunch.observed_end) == (time(10, 50), time(11, 40))
    assert config.credit.default_start == time(9, 0)
    assert config.absence.meeting_slots == (timedelta(minutes=30), timedelta(hours=1))
    assert config.display.voice == "grimdark"
    assert config.profiles.hosts == {}
    assert config.power.action == "sleep"
    assert config.power.postpone_max == 1
    assert config.power.weekends is False


def test_parse_duration_rejects_malformed_text():
    with pytest.raises(ConfigError):
        parse_duration("not-a-duration")


def test_parse_duration_accepts_hours_minutes_and_seconds():
    assert parse_duration("1h30m") == timedelta(hours=1, minutes=30)
    assert parse_duration("45s") == timedelta(seconds=45)
    assert parse_duration("10m") == timedelta(minutes=10)


def test_parse_clock_time_rejects_a_string():
    with pytest.raises(ConfigError):
        parse_clock_time("11:00")


def test_the_balance_opens_level_on_1_september_by_default():
    balance = loader.load_config().balance
    assert (balance.opening_date, balance.opening) == (date(2026, 9, 1), timedelta(0))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("+0h00m", timedelta(0)),
        ("+1h30m", timedelta(hours=1, minutes=30)),
        ("-0h45m", -timedelta(minutes=45)),
        ("-12h", -timedelta(hours=12)),
    ],
)
def test_parse_signed_duration(text, expected):
    assert parse_signed_duration(text) == expected


@pytest.mark.parametrize("value", ["1h30m", "", "+", "-", "+-1h", "+ 1h", "+1.5h", 90])
def test_parse_signed_duration_rejects_a_missing_sign_and_malformed_text(value):
    with pytest.raises(ConfigError):
        parse_signed_duration(value)


@pytest.mark.parametrize("line", ['opening_date = "2026-10-05"', "opening_date = 2026-10-05T08:00:00"])
def test_the_opening_date_is_a_toml_date(tmp_path, monkeypatch, line):
    overlay = tmp_path / "config.toml"
    overlay.write_text(f"[balance]\n{line}\n", encoding="utf-8")
    monkeypatch.setattr(paths, "config_file", lambda: overlay)
    with pytest.raises(ConfigError, match="not a date"):
        loader.load_config()


def test_unknown_top_level_key_fails(tmp_path, monkeypatch):
    overlay = tmp_path / "config.toml"
    overlay.write_text("[nonsense]\nkey = 1\n", encoding="utf-8")
    monkeypatch.setattr(paths, "config_file", lambda: overlay)

    with pytest.raises(ConfigError, match="unknown config key: nonsense"):
        loader.load_config()


def test_unknown_nested_key_fails(tmp_path, monkeypatch):
    overlay = tmp_path / "config.toml"
    overlay.write_text('[display]\nnonexistent = "x"\n', encoding="utf-8")
    monkeypatch.setattr(paths, "config_file", lambda: overlay)

    with pytest.raises(ConfigError, match=re.escape("unknown config key: display.nonexistent")):
        loader.load_config()


def test_malformed_duration_in_overlay_fails(tmp_path, monkeypatch):
    overlay = tmp_path / "config.toml"
    overlay.write_text('[contract]\nweekly_target = "not-a-duration"\n', encoding="utf-8")
    monkeypatch.setattr(paths, "config_file", lambda: overlay)

    with pytest.raises(ConfigError):
        loader.load_config()


def test_overlay_overrides_one_value_and_leaves_the_rest(tmp_path, monkeypatch):
    overlay = tmp_path / "config.toml"
    overlay.write_text('[display]\nvoice = "hygge"\n', encoding="utf-8")
    monkeypatch.setattr(paths, "config_file", lambda: overlay)

    config = loader.load_config()

    assert config.display.voice == "hygge"
    assert config.display.locale == "en"
    assert config.display.palette == "grimdark"
    assert config.contract.weekly_target == timedelta(hours=37)


def test_profiles_hosts_is_an_open_map_not_subject_to_unknown_key_checks(tmp_path, monkeypatch):
    overlay = tmp_path / "config.toml"
    overlay.write_text(
        '[profiles.hosts]\n"TEST-HOST" = "work"\n"some-laptop" = "fun"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "config_file", lambda: overlay)

    config = loader.load_config()

    assert config.profiles.hosts == {"TEST-HOST": "work", "some-laptop": "fun"}
    assert config.profiles.default == "fun"


_EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "config.toml"


def test_the_shipped_example_config_is_valid(monkeypatch):
    monkeypatch.setattr(paths, "config_file", lambda: _EXAMPLE)
    config = loader.load_config()
    assert config.profiles.hosts == {"EXAMPLE-HOST": "work"}


def test_the_example_configs_commented_overrides_are_valid(tmp_path, monkeypatch):
    uncommented = re.sub(r"^# (?=\[|\w+\s*=)", "", _EXAMPLE.read_text(encoding="utf-8"), flags=re.MULTILINE)
    overlay = tmp_path / "config.toml"
    overlay.write_text(uncommented, encoding="utf-8")
    monkeypatch.setattr(paths, "config_file", lambda: overlay)
    config = loader.load_config()
    assert config.credit.default_start == time(8, 30)
    assert config.balance.opening_date == date(2026, 10, 5)
    assert config.balance.opening == -timedelta(hours=1, minutes=15)
    assert config.contract.working_days == ("mon", "tue", "wed", "thu")
