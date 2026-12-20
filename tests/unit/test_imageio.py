"""Build plan 2.4: TIFF + JSON sidecar, checksum."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile

from colcount.data import imageio


def sidecar() -> dict[str, Any]:
    return {
        "image": {"mode": "BL", "primary": True},
        "capture": {"captured_at": "2026-12-20T10:00:00+00:00", "exposure_us": 5000.0, "gain_db": 0.0},
        "experiment": {"project_id": "CH01", "experiment_id": "EXP02", "operator": "Ana", "count_type": "CFU"},
        "plate": {"seq": 1, "drug": "COL", "concentration": 2.0, "concentration_code": 1,
                  "time_point_h": 10.0, "dilution_exp": 4, "volume_ul": 100.0, "replicate_id": "1"},
        "analysis": [],
        "corrections": [],
    }  # fmt: skip


@pytest.fixture
def img() -> np.ndarray:
    rng = np.random.default_rng(0)
    return rng.integers(0, 4096, size=(300, 400), dtype=np.uint16)


def test_pixel_exact_round_trip(tmp_path: Path, img: np.ndarray) -> None:
    path = tmp_path / "a.tiff"
    sc = imageio.write_image(path, img, sidecar())
    back, sc2 = imageio.read_image(path)
    assert back.dtype == np.uint16
    assert np.array_equal(back, img)
    assert sc2 == sc
    assert sc["image"]["file"] == "a.tiff"
    assert sc["schema_version"] == 1
    assert imageio.verify_image(path)
    assert not path.with_name("a.tiff.tmp").exists()


def test_tiff_is_deflate_compressed(tmp_path: Path) -> None:
    flat = np.full((500, 500), 1000, dtype=np.uint16)
    path = tmp_path / "flat.tiff"
    imageio.write_image(path, flat, sidecar())
    with tifffile.TiffFile(path) as tf:
        assert tf.pages[0].compression == tifffile.COMPRESSION.ADOBE_DEFLATE
    assert path.stat().st_size < flat.nbytes / 20


def test_sidecar_validates_against_schema(tmp_path: Path, img: np.ndarray) -> None:
    path = tmp_path / "a.tiff"
    imageio.write_image(path, img, sidecar())
    data = json.loads(path.with_suffix(".json").read_text("utf-8"))
    imageio.validate_sidecar(data)


@pytest.mark.parametrize(
    ("mutate", "where"),
    [
        (lambda sc: sc["plate"].pop("seq"), "plate"),
        (lambda sc: sc["plate"].update(dilution_exp=-1), "plate/dilution_exp"),
        (lambda sc: sc["experiment"].update(count_type="XYZ"), "experiment/count_type"),
        (lambda sc: sc["capture"].update(exposure_us=0), "capture/exposure_us"),
    ],
)
def test_invalid_sidecar_rejected(tmp_path: Path, img: np.ndarray, mutate: Any, where: str) -> None:
    sc = sidecar()
    mutate(sc)
    with pytest.raises(imageio.SidecarError, match=where):
        imageio.write_image(tmp_path / "a.tiff", img, sc)
    assert not (tmp_path / "a.tiff").exists()


def test_checksum_detects_flipped_bit(img: np.ndarray) -> None:
    ref = imageio.pixel_checksum(img)
    flipped = img.copy()
    flipped[123, 45] ^= 1
    assert imageio.pixel_checksum(flipped) != ref
    assert imageio.pixel_checksum(img.copy()) == ref


def test_verify_detects_changed_file(tmp_path: Path, img: np.ndarray) -> None:
    path = tmp_path / "a.tiff"
    imageio.write_image(path, img, sidecar())
    changed = img.copy()
    changed[0, 0] ^= 1
    tifffile.imwrite(path, changed, compression="zlib")  # pixels replaced behind our back
    assert not imageio.verify_image(path)


def test_verify_detects_corrupt_bytes(tmp_path: Path, img: np.ndarray) -> None:
    path = tmp_path / "a.tiff"
    imageio.write_image(path, img, sidecar())
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x10
    path.write_bytes(bytes(data))
    assert not imageio.verify_image(path)


def test_update_sidecar(tmp_path: Path, img: np.ndarray) -> None:
    path = tmp_path / "a.tiff"
    imageio.write_image(path, img, sidecar())
    entry = {
        "region": "plate",
        "algorithm_version": "1",
        "params_hash": "h",
        "auto_count": 3,
        "flags": [],
    }
    imageio.update_sidecar(path, lambda sc: sc["analysis"].append(entry))
    assert imageio.read_sidecar(path.with_suffix(".json"))["analysis"] == [entry]
    with pytest.raises(imageio.SidecarError):
        imageio.update_sidecar(path, lambda sc: sc["analysis"].append({"bad": 1}))
    assert imageio.read_sidecar(path.with_suffix(".json"))["analysis"] == [entry]


def test_rejects_float_image(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        imageio.write_image(tmp_path / "a.tiff", np.zeros((4, 4), np.float32), sidecar())  # type: ignore[arg-type]
