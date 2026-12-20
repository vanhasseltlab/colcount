from pathlib import Path

import pytest

from colcount.app.settings import (
    ENV_SETTINGS,
    Settings,
    SettingsError,
    load_defaults,
    load_settings,
    user_settings_path,
)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "settings.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_file_matches_dataclass_defaults() -> None:
    assert load_defaults() == Settings()


def test_missing_user_file_gives_defaults(tmp_path: Path) -> None:
    assert load_settings(tmp_path / "nope.toml") == load_defaults()


def test_override_one_key(tmp_path: Path) -> None:
    s = load_settings(write(tmp_path, "[run]\nsettle_delay_s = 1.25\n"))
    assert s.run.settle_delay_s == 1.25
    assert s.run.review_sample_fraction == load_defaults().run.review_sample_fraction
    assert s.qc == load_defaults().qc


def test_int_accepted_for_float(tmp_path: Path) -> None:
    s = load_settings(write(tmp_path, "[run]\nsettle_delay_s = 1\n"))
    assert s.run.settle_delay_s == 1.0
    assert isinstance(s.run.settle_delay_s, float)


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ('[run]\nsettle_delay_s = "fast"\n', "'run.settle_delay_s' must be float"),
        ("[qc]\ntntc_count = 2.5\n", "'qc.tntc_count' must be int"),
        ("[devices]\nallow_simulation = 1\n", "'devices.allow_simulation' must be bool"),
        ("[qc]\ntntc_count = true\n", "'qc.tntc_count' must be int"),
        ("[run]\nreview_sample_fraction = 1.5\n", "outside"),
        ('[logging]\nlevel = "LOUD"\n', "must be one of"),
        ("[run]\nsettle_dleay_s = 1.0\n", "unknown key 'run.settle_dleay_s'"),
        ("[nonsense]\na = 1\n", "unknown section [nonsense]"),
        ("run = 3\n", "[run] must be a table"),
        ("[run\n", "not valid TOML"),
    ],
)
def test_invalid_values_rejected(tmp_path: Path, text: str, fragment: str) -> None:
    path = write(tmp_path, text)
    with pytest.raises(SettingsError) as info:
        load_settings(path)
    assert fragment in str(info.value)
    assert str(path) in str(info.value)


def test_env_var_points_to_user_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write(tmp_path, '[paths]\ndata_root = "D:/plates"\n')
    monkeypatch.setenv(ENV_SETTINGS, str(path))
    assert user_settings_path() == path
    assert load_settings().data_root == Path("D:/plates")


def test_default_data_root_in_home() -> None:
    assert Settings().data_root == Path.home() / "colcount-data"
