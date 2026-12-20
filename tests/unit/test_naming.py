"""Build plan 2.3: file naming and layout."""

from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath

import pytest

from colcount.data import naming

VALID_TOKEN = re.compile(r"^[A-Za-z0-9-]+$")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("COL", "COL"),
        ("colistin sulfate", "colistin-sulfate"),
        ("a/b\\c:d*e?f", "a-b-c-d-e-f"),
        ("Ciprofloxacine µg/ml", "Ciprofloxacine-g-ml"),
        ("Ærø Ünïcødé", "r-Unicde"),  # ø and Æ have no ASCII decomposition
        ("   ", "X"),
        ("///", "X"),
        ("CON", "CON-"),
        ("lpt1", "lpt1-"),
        ("trailing dots...", "trailing-dots"),
        ("-lead-", "lead"),
    ],
)
def test_sanitize_token(text: str, expected: str) -> None:
    out = naming.sanitize_token(text)
    assert out == expected
    assert VALID_TOKEN.match(out)


def test_sanitize_token_length() -> None:
    assert len(naming.sanitize_token("x" * 300)) == naming.MAX_TOKEN


@pytest.mark.parametrize(
    ("v", "s"), [(10, "10"), (0.5, "0p5"), (2.25, "2p25"), (0, "0"), (24.0, "24")]
)
def test_format_number(v: float, s: str) -> None:
    assert naming.format_number(v) == s


def test_concentration_codes() -> None:
    assert naming.concentration_codes([4, 0, 1, 2, 1]) == {0: 0, 1: 1, 2: 2, 4: 3}
    assert naming.concentration_codes([0.5, 2]) == {0.5: 1, 2: 2}


def test_architecture_example() -> None:
    stem = naming.plate_stem("CH01", "EXP02", "COL", 1, 10, 4, "1")
    assert stem == "CH01_EXP02_COL_C1_T10_D4_R1"


def test_folder_layout(tmp_path: Path) -> None:
    [p] = naming.plate_image_paths(tmp_path, "Ana Smith", "CH01", "EXP02", "STEM")
    assert p == tmp_path / "Ana-Smith" / "CH01" / "EXP02" / "STEM.tiff"


def test_duplicates_get_suffix_and_modes_stay_a_set(tmp_path: Path) -> None:
    paths = naming.plate_image_paths(tmp_path, "op", "P", "E", "S", ["", "dark", "top"])
    assert [p.name for p in paths] == ["S.tiff", "S_dark.tiff", "S_top.tiff"]
    paths[0].parent.mkdir(parents=True)
    paths[1].write_bytes(b"x")  # any member existing triggers a new set
    again = naming.plate_image_paths(tmp_path, "op", "P", "E", "S", ["", "dark", "top"])
    assert [p.name for p in again] == ["S_2.tiff", "S_2_dark.tiff", "S_2_top.tiff"]
    again[0].write_bytes(b"x")
    third = naming.plate_image_paths(tmp_path, "op", "P", "E", "S", ["", "dark"])
    assert third[0].name == "S_3.tiff"


NASTY = [
    "  spaces  everywhere ",
    "slash/back\\slash",
    "日本語のテキスト",
    "émoji 🧫 plate",
    "CON",
    "a" * 300,
    "..",
    "",
]


@pytest.mark.parametrize("nasty", NASTY)
def test_nasty_inputs_give_valid_windows_paths(tmp_path: Path, nasty: str) -> None:
    stem = naming.plate_stem(nasty, nasty, nasty, 1, 0.5, 4, nasty)
    [p] = naming.plate_image_paths(tmp_path, nasty, nasty, nasty, stem)
    rel = PureWindowsPath(p.relative_to(tmp_path).as_posix())
    for part in rel.parts:
        name = part.removesuffix(".tiff")
        assert all(VALID_TOKEN.match(t) for t in name.split("_")), part
        assert name.split(".")[0].upper() not in {"CON", "PRN", "AUX", "NUL"}
        assert not part.endswith((" ", "."))
    assert len(str(p)) + naming.RESERVED_SUFFIX < naming.WINDOWS_MAX_PATH


def test_long_data_root_still_fits() -> None:
    root = Path("C:/" + "/".join(["very-long-folder-name-for-data"] * 5))
    stem = naming.plate_stem("P" * 40, "E" * 40, "D" * 40, 3, 24, 7, "R" * 40)
    [p] = naming.plate_image_paths(root, "O" * 40, "P" * 40, "E" * 40, stem)
    assert len(str(p)) + naming.RESERVED_SUFFIX < naming.WINDOWS_MAX_PATH
    assert p.name.startswith("P")


def test_impossible_root_raises() -> None:
    root = Path("C:/" + "x" * 250)
    with pytest.raises(naming.PathTooLongError):
        naming.plate_image_paths(root, "o", "p", "e", "s")
