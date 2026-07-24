"""Tests for versioned YAML detector-mask definitions."""

from pathlib import Path

import numpy as np
import pytest

from sans_reduction.io import (
    read_mask_definition,
    read_valid_pixel_mask,
)
from sans_reduction.reduction import (
    MaskDefinition,
    MaskRegion,
    compile_valid_pixel_mask,
)


def write_mask(path, *, shape=(4, 4), regions=None):
    if regions is None:
        regions = (
            "  - name: corner\n"
            "    type: rectangle\n"
            "    x_range: [0, 0]\n"
            "    y_range: [0, 0]\n"
        )
    path.write_text(
        "format: carr-sans-mask\n"
        "version: 1\n"
        f"detector_shape: [{shape[0]}, {shape[1]}]\n"
        "regions:\n"
        f"{regions}",
        encoding="utf-8",
    )
    return path


def test_reads_and_normalizes_yaml_mask_definition(tmp_path):
    path = write_mask(
        tmp_path / "mask.yaml",
        regions=(
            "  - name: reversed\n"
            "    type: rectangle\n"
            "    enabled: true\n"
            "    x_range: [2, 1]\n"
            "    y_range: [3, 2]\n"
            "  - name: disabled-edge\n"
            "    type: edge\n"
            "    enabled: false\n"
            "    width_pixels: 1\n"
        ),
    )

    definition = read_mask_definition(path)
    mask = compile_valid_pixel_mask(
        definition,
        detector_shape=(4, 4),
    )

    assert definition.detector_shape == (4, 4)
    assert definition.regions == (
        MaskRegion(
            name="reversed",
            type="rectangle",
            enabled=True,
            x_range=(1, 2),
            y_range=(2, 3),
        ),
        MaskRegion(
            name="disabled-edge",
            type="edge",
            enabled=False,
            width_pixels=1,
        ),
    )
    expected = np.ones((4, 4), dtype=bool)
    expected[2:4, 1:3] = False
    np.testing.assert_array_equal(mask, expected)


def test_repository_yaml_compiles_to_expected_mask():
    path = Path(__file__).resolve().parents[1] / "config" / "mask.yaml"

    definition = read_mask_definition(path)
    mask = read_valid_pixel_mask(
        path,
        detector_shape=(128, 128),
    )

    assert definition.to_dict()["format"] == "carr-sans-mask"
    assert definition.to_dict()["version"] == 1
    assert mask.shape == (128, 128)
    assert np.count_nonzero(mask) == 14_831
    assert mask.size - np.count_nonzero(mask) == 1_553
    assert not mask[0, 0]
    assert mask[2, 2]
    assert not mask[47, 112]
    assert not mask[95, 112]
    assert mask[46, 112]
    assert mask[96, 112]
    assert not np.any(mask[:, 120])
    assert not np.any(mask[:, 121])
    assert not np.any(mask[:, 123])
    assert not np.any(mask[:, 125])


def test_yml_extension_is_supported(tmp_path):
    definition = read_mask_definition(write_mask(tmp_path / "mask.yml"))

    assert isinstance(definition, MaskDefinition)


def test_disabled_regions_leave_all_pixels_valid(tmp_path):
    path = write_mask(
        tmp_path / "mask.yaml",
        regions=(
            "  - name: disabled\n"
            "    type: rectangle\n"
            "    enabled: false\n"
            "    x_range: [0, 3]\n"
            "    y_range: [0, 3]\n"
        ),
    )

    mask = read_valid_pixel_mask(path, detector_shape=(4, 4))

    assert np.all(mask)


def test_missing_mask_file_is_rejected(tmp_path):
    with pytest.raises(FileNotFoundError, match="Mask file not found"):
        read_mask_definition(tmp_path / "missing.yaml")


def test_mask_path_type_is_validated():
    with pytest.raises(TypeError, match="mask path"):
        read_mask_definition(None)


def test_mask_directory_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="not a file"):
        read_mask_definition(tmp_path)


def test_non_yaml_extension_is_rejected(tmp_path):
    path = tmp_path / "mask.txt"
    path.write_text("not yaml", encoding="utf-8")

    with pytest.raises(ValueError, match=".yaml or .yml"):
        read_mask_definition(path)


@pytest.mark.parametrize(
    ("content", "error_type", "message"),
    [
        ("[]\n", TypeError, "mapping at the top level"),
        (
            "format: carr-sans-mask\n"
            "format: duplicate\n"
            "version: 1\n"
            "detector_shape: [4, 4]\n"
            "regions: []\n",
            ValueError,
            "duplicate key",
        ),
        (
            "format: carr-sans-mask\n"
            "version: 1\n"
            "detector_shape: [4, 4]\n"
            "regions: []\n"
            "unexpected: true\n",
            ValueError,
            "Unknown field",
        ),
        (
            "format: other\n"
            "version: 1\n"
            "detector_shape: [4, 4]\n"
            "regions: []\n",
            ValueError,
            "Mask format",
        ),
        (
            "format: carr-sans-mask\n"
            "version: 2\n"
            "detector_shape: [4, 4]\n"
            "regions: []\n",
            ValueError,
            "Mask version",
        ),
        (
            "format: carr-sans-mask\n"
            "version: 1\n"
            "detector_shape: [4, 4]\n"
            "regions: invalid\n",
            TypeError,
            "YAML sequence",
        ),
    ],
)
def test_invalid_top_level_yaml_is_rejected(
        tmp_path,
        content,
        error_type,
        message,
):
    path = tmp_path / "mask.yaml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(error_type, match=message):
        read_mask_definition(path)


@pytest.mark.parametrize(
    ("regions", "error_type", "message"),
    [
        (
            "  - name: unknown\n"
            "    type: circle\n"
            "    radius: 2\n",
            ValueError,
            "type must be one of",
        ),
        (
            "  - name: incomplete\n"
            "    type: rectangle\n"
            "    x_range: [0, 1]\n",
            ValueError,
            "missing required field",
        ),
        (
            "  - name: extra\n"
            "    type: edge\n"
            "    width_pixels: 1\n"
            "    x_range: [0, 1]\n",
            ValueError,
            "Unknown field",
        ),
        (
            "  - name: out-of-bounds\n"
            "    type: rectangle\n"
            "    x_range: [0, 4]\n"
            "    y_range: [0, 1]\n",
            ValueError,
            "within \\[0, 3\\]",
        ),
        (
            "  - name: wide-edge\n"
            "    type: edge\n"
            "    width_pixels: 2\n",
            ValueError,
            "leave at least one interior",
        ),
        (
            "  - name: invalid-enabled\n"
            "    type: rectangle\n"
            "    enabled: 1\n"
            "    x_range: [0, 1]\n"
            "    y_range: [0, 1]\n",
            TypeError,
            "enabled must be a boolean",
        ),
        (
            "  - name: duplicate\n"
            "    type: rectangle\n"
            "    x_range: [0, 0]\n"
            "    y_range: [0, 0]\n"
            "  - name: duplicate\n"
            "    type: edge\n"
            "    width_pixels: 1\n",
            ValueError,
            "names must be unique",
        ),
    ],
)
def test_invalid_regions_are_rejected(
        tmp_path,
        regions,
        error_type,
        message,
):
    path = write_mask(tmp_path / "mask.yaml", regions=regions)

    with pytest.raises(error_type, match=message):
        read_mask_definition(path)


def test_non_utf8_mask_is_rejected(tmp_path):
    path = tmp_path / "mask.yaml"
    path.write_bytes(b"\xff\xfe\x00\x01")

    with pytest.raises(ValueError, match="not UTF-8"):
        read_mask_definition(path)


def test_detector_shape_mismatch_is_rejected(tmp_path):
    path = write_mask(tmp_path / "mask.yaml")

    with pytest.raises(ValueError, match="does not match"):
        read_valid_pixel_mask(path, detector_shape=(5, 4))


def test_definition_that_masks_every_pixel_is_rejected(tmp_path):
    path = write_mask(
        tmp_path / "mask.yaml",
        regions=(
            "  - name: all\n"
            "    type: rectangle\n"
            "    x_range: [0, 3]\n"
            "    y_range: [0, 3]\n"
        ),
    )

    with pytest.raises(ValueError, match="excludes every"):
        read_valid_pixel_mask(path, detector_shape=(4, 4))
