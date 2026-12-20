"""Synthetic plate generator for tests (build plan 1.2).

The implementation lives in :mod:`colcount.devices.synth` so the installed
package (SimCamera) can use it; tests import it from here.
"""

from colcount.devices.synth import (
    FIDUCIALS_MM,
    FULL_SCALE,
    IMAGE_SHAPE,
    MODE_LEVELS,
    GroundTruth,
    Levels,
    PlateSpec,
    SynthImage,
    expose,
    generate,
    generate_scene,
    place_colonies,
)

__all__ = [
    "FIDUCIALS_MM",
    "FULL_SCALE",
    "IMAGE_SHAPE",
    "MODE_LEVELS",
    "GroundTruth",
    "Levels",
    "PlateSpec",
    "SynthImage",
    "expose",
    "generate",
    "generate_scene",
    "place_colonies",
]
