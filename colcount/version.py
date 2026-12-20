"""Version string for logs, sidecars and CSV headers.

Release builds report ``__version__``. In a git checkout the version is
extended with ``git describe`` so dev builds are traceable to a commit,
e.g. ``0.1.0+g1a2b3c4.dirty``.
"""

from __future__ import annotations

import functools
import subprocess
from pathlib import Path

from colcount.__version__ import __version__

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _git_describe(repo: Path) -> str | None:
    if not (repo / ".git").exists():
        return None
    try:
        out = subprocess.run(
            ["git", "describe", "--always", "--dirty", "--tags", "--long"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    desc = out.stdout.strip()
    return desc or None


def format_version(base: str, describe: str | None) -> str:
    """Combine the release version with ``git describe --always --dirty --tags --long``.

    The commit id goes into the PEP 440 local part: ``0.1.0+gabc1234`` or
    ``0.1.0+gabc1234.dirty``.
    """
    if not describe:
        return base
    parts = describe.split("-")
    dirty = parts[-1] == "dirty"
    if dirty:
        parts = parts[:-1]
    if not parts or not parts[-1]:
        return base
    commit = parts[-1]
    if not (len(parts) >= 3 and commit.startswith("g")):
        commit = "g" + commit
    return f"{base}+{commit}" + (".dirty" if dirty else "")


@functools.cache
def get_version() -> str:
    """Return the version, with git information when running from a checkout."""
    return format_version(__version__, _git_describe(_REPO_ROOT))
