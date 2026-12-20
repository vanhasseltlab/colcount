import subprocess
import sys

import pytest

from colcount.__version__ import __version__
from colcount.app.cli import main
from colcount.version import format_version, get_version


@pytest.mark.parametrize(
    ("describe", "expected"),
    [
        (None, "0.1.0"),
        ("", "0.1.0"),
        ("abc1234", "0.1.0+gabc1234"),
        ("abc1234-dirty", "0.1.0+gabc1234.dirty"),
        ("v0.1.0-3-gabc1234", "0.1.0+gabc1234"),
        ("v0.1.0-0-gabc1234-dirty", "0.1.0+gabc1234.dirty"),
    ],
)
def test_format_version(describe: str | None, expected: str) -> None:
    assert format_version("0.1.0", describe) == expected


def test_get_version_starts_with_release() -> None:
    assert get_version().startswith(__version__)


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        main(["--version"])
    assert info.value.code == 0
    assert capsys.readouterr().out.strip() == f"colcount {get_version()}"


def test_module_entry_point() -> None:
    out = subprocess.run(
        [sys.executable, "-m", "colcount", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.startswith(f"colcount {__version__}")
