"""Image files: 16-bit TIFF (deflate) + versioned JSON sidecar (build plan 2.4).

The sidecar sits next to the image with the same stem (``X.tiff`` ->
``X.json``) and carries everything needed to rebuild the database: metadata,
capture settings, profile, calibration, analysis results, corrections and
history. ``image.pixel_sha256`` lets :func:`verify_image` detect any change
to the pixels.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from collections.abc import Callable
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

import jsonschema
import numpy as np
import tifffile
from numpy.typing import NDArray

from colcount.version import get_version

SIDECAR_SCHEMA = "colcount.sidecar"
SIDECAR_VERSION = 1

Sidecar = dict[str, Any]


class SidecarError(ValueError):
    """A sidecar does not match the schema."""


@cache
def sidecar_schema() -> dict[str, Any]:
    text = resources.files("colcount.data").joinpath("sidecar_schema.json").read_text("utf-8")
    schema: dict[str, Any] = json.loads(text)
    return schema


def validate_sidecar(sidecar: Sidecar) -> None:
    try:
        jsonschema.validate(sidecar, sidecar_schema(), format_checker=jsonschema.FormatChecker())
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "(root)"
        raise SidecarError(f"sidecar invalid at {where}: {exc.message}") from exc


def pixel_checksum(img: NDArray[Any]) -> str:
    """SHA-256 over dtype, shape and little-endian pixel bytes."""
    arr = np.ascontiguousarray(img, dtype=img.dtype.newbyteorder("<"))
    h = hashlib.sha256()
    h.update(f"{arr.dtype.str}|{arr.shape}|".encode())
    h.update(arr.tobytes())
    return h.hexdigest()


def sidecar_path(image_path: Path) -> Path:
    return image_path.with_suffix(".json")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_sidecar(path: Path, sidecar: Sidecar) -> None:
    validate_sidecar(sidecar)
    text = json.dumps(sidecar, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    _atomic_write_bytes(path, text.encode("utf-8"))


def read_sidecar(path: Path) -> Sidecar:
    data: Sidecar = json.loads(path.read_text("utf-8"))
    validate_sidecar(data)
    return data


def write_image(
    path: Path, img: NDArray[np.uint16], sidecar: Sidecar, bit_depth: int = 12
) -> Sidecar:
    """Write ``path`` (TIFF) and its sidecar; returns the completed sidecar.

    Fills ``schema``, ``schema_version``, ``software_version`` (if missing) and
    the ``image`` section. The TIFF is written to a temporary name first, so a
    crash never leaves a half-written image under the real name.
    """
    if img.ndim != 2 or img.dtype not in (np.uint16, np.uint8):
        raise ValueError(f"expected a 2-D uint16/uint8 image, got {img.dtype} {img.shape}")
    sc = copy.deepcopy(sidecar)
    sc["schema"] = SIDECAR_SCHEMA
    sc["schema_version"] = SIDECAR_VERSION
    sc.setdefault("software_version", get_version())
    sc["image"] = {
        **sc.get("image", {}),
        "file": path.name,
        "shape": list(img.shape),
        "dtype": str(img.dtype),
        "bit_depth": bit_depth,
        "pixel_sha256": pixel_checksum(img),
    }
    sc["image"].setdefault("mode", "BL")
    validate_sidecar(sc)

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tifffile.imwrite(
        tmp,
        img,
        compression="zlib",
        compressionargs={"level": 6},
        predictor=True,
        description=json.dumps(
            {"colcount": sc["software_version"], "sidecar": sidecar_path(path).name}
        ),
        metadata=None,
    )
    os.replace(tmp, path)
    write_sidecar(sidecar_path(path), sc)
    return sc


def read_image(path: Path) -> tuple[NDArray[np.uint16], Sidecar]:
    img: NDArray[np.uint16] = tifffile.imread(path)
    return img, read_sidecar(sidecar_path(path))


def verify_image(path: Path) -> bool:
    """True when the pixels still match the checksum in the sidecar."""
    try:
        img, sc = read_image(path)
    except Exception:
        return False
    return bool(pixel_checksum(img) == sc["image"]["pixel_sha256"])


def update_sidecar(image_path: Path, change: Callable[[Sidecar], None]) -> Sidecar:
    """Read, modify in place with ``change``, validate and atomically rewrite a sidecar."""
    path = sidecar_path(image_path)
    sc = read_sidecar(path)
    change(sc)
    write_sidecar(path, sc)
    return sc
