"""Absolute-intensity scaling by a fixed factor or reference curve."""

from dataclasses import dataclass
import hashlib
import math
from numbers import Real
from pathlib import Path
from typing import Optional, Union

import numpy as np

from sans_reduction.models import IqCurve


ABSOLUTE_INTENSITY_UNIT = "1/cm"


@dataclass(frozen=True, eq=False)
class AbsoluteScaleReference:
    """Validated absolute I(q) reference data loaded from a text file."""

    q: np.ndarray
    intensity: np.ndarray
    combined_standard_uncertainty: Optional[np.ndarray]
    expanded_uncertainty: Optional[np.ndarray]
    source_file: str
    sha256: str

    def __post_init__(self) -> None:
        q = _as_positive_vector("q", self.q)
        intensity = _as_positive_vector("intensity", self.intensity)
        if len(q) != len(intensity):
            raise ValueError("reference q and intensity lengths must match.")
        if np.any(np.diff(q) <= 0):
            raise ValueError("reference q values must be strictly increasing.")
        combined = _as_optional_uncertainty_vector(
            "combined_standard_uncertainty",
            self.combined_standard_uncertainty,
            expected_length=len(q),
        )
        expanded = _as_optional_uncertainty_vector(
            "expanded_uncertainty",
            self.expanded_uncertainty,
            expected_length=len(q),
        )
        if not isinstance(self.source_file, str) or not self.source_file.strip():
            raise ValueError("source_file must be a non-empty string.")
        if not isinstance(self.sha256, str) or len(self.sha256) != 64:
            raise ValueError("sha256 must be a 64-character hexadecimal string.")
        try:
            int(self.sha256, 16)
        except ValueError as error:
            raise ValueError("sha256 must contain hexadecimal characters.") from error
        for values in (q, intensity, combined, expanded):
            if values is not None:
                values.setflags(write=False)
        object.__setattr__(self, "q", q)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "combined_standard_uncertainty", combined)
        object.__setattr__(self, "expanded_uncertainty", expanded)
        object.__setattr__(self, "source_file", self.source_file.strip())
        object.__setattr__(self, "sha256", self.sha256.casefold())


@dataclass(frozen=True, eq=False)
class AbsoluteScaleResult:
    """Scaled detector arrays and diagnostics for one absolute calibration."""

    method: str
    scale_factor: float
    intensity: np.ndarray
    variance: np.ndarray
    input_intensity_unit: str
    intensity_unit: str = ABSOLUTE_INTENSITY_UNIT
    reference_file: Optional[str] = None
    reference_sha256: Optional[str] = None
    fit_q_min_inv_angstrom: Optional[float] = None
    fit_q_max_inv_angstrom: Optional[float] = None
    fit_point_count: Optional[int] = None
    rms_relative_residual: Optional[float] = None
    max_abs_relative_residual: Optional[float] = None
    reference_relative_standard_uncertainty: float = 0.0
    reference_relative_expanded_uncertainty: float = 0.0
    fit_relative_standard_error: float = 0.0
    relative_scale_uncertainty: float = 0.0

    def __post_init__(self) -> None:
        if self.method not in {"factor", "reference_curve"}:
            raise ValueError("absolute scale method must be factor or reference_curve.")
        factor = _as_positive_float("scale_factor", self.scale_factor)
        intensity = _as_finite_detector_array("intensity", self.intensity)
        variance = _as_finite_detector_array("variance", self.variance)
        if variance.shape != intensity.shape:
            raise ValueError("absolute-scale variance must match intensity shape.")
        if np.any(variance < 0):
            raise ValueError("absolute-scale variance must be non-negative.")
        input_unit = _as_non_empty_text(
            "input_intensity_unit", self.input_intensity_unit
        )
        output_unit = _as_non_empty_text("intensity_unit", self.intensity_unit)
        if output_unit != ABSOLUTE_INTENSITY_UNIT:
            raise ValueError(
                f"absolute intensity_unit must be {ABSOLUTE_INTENSITY_UNIT!r}."
            )
        for name in (
            "reference_relative_standard_uncertainty",
            "reference_relative_expanded_uncertainty",
            "fit_relative_standard_error",
            "relative_scale_uncertainty",
        ):
            _as_non_negative_float(name, getattr(self, name))
        if self.method == "reference_curve":
            if self.reference_file is None or self.reference_sha256 is None:
                raise ValueError(
                    "reference-curve scaling requires reference file provenance."
                )
            if self.fit_point_count is None or self.fit_point_count < 2:
                raise ValueError(
                    "reference-curve scaling requires at least two fit points."
                )
            for name in (
                "fit_q_min_inv_angstrom",
                "fit_q_max_inv_angstrom",
                "rms_relative_residual",
                "max_abs_relative_residual",
            ):
                if getattr(self, name) is None:
                    raise ValueError(f"{name} is required for reference-curve scaling.")
        intensity.setflags(write=False)
        variance.setflags(write=False)
        object.__setattr__(self, "scale_factor", factor)
        object.__setattr__(self, "intensity", intensity)
        object.__setattr__(self, "variance", variance)
        object.__setattr__(self, "input_intensity_unit", input_unit)
        object.__setattr__(self, "intensity_unit", output_unit)

    def to_metadata(self) -> dict:
        """Return a JSON-compatible description without detector arrays."""

        return {
            "status": "applied",
            "method": self.method,
            "operation": "intensity_multiplied_by_absolute_scale_factor",
            "scale_factor": self.scale_factor,
            "input_intensity_unit": self.input_intensity_unit,
            "output_intensity_unit": self.intensity_unit,
            "reference_file": self.reference_file,
            "reference_sha256": self.reference_sha256,
            "fit_q_min_inv_angstrom": self.fit_q_min_inv_angstrom,
            "fit_q_max_inv_angstrom": self.fit_q_max_inv_angstrom,
            "fit_point_count": self.fit_point_count,
            "fit_estimator": (
                "inverse_relative_variance_weighted_geometric_mean_ratio"
                if self.method == "reference_curve"
                else None
            ),
            "reference_interpolation": (
                "linear_in_log_q_log_intensity"
                if self.method == "reference_curve"
                else None
            ),
            "rms_relative_residual": self.rms_relative_residual,
            "max_abs_relative_residual": self.max_abs_relative_residual,
            "reference_relative_standard_uncertainty": (
                self.reference_relative_standard_uncertainty
            ),
            "reference_relative_expanded_uncertainty": (
                self.reference_relative_expanded_uncertainty
            ),
            "fit_relative_standard_error": self.fit_relative_standard_error,
            "relative_scale_uncertainty": self.relative_scale_uncertainty,
            "variance_model": "input_variance_multiplied_by_scale_factor_squared",
        }


def load_absolute_scale_reference(
        source_file: Union[str, Path],
) -> AbsoluteScaleReference:
    """Load q, I, uC, and U from a whitespace-delimited reference file.

    Comment lines beginning with ``#`` and blank lines are ignored.  The first
    two numeric columns are q and intensity.  For the SRM 3600 seven-column
    file, column six is combined standard uncertainty and column seven is
    expanded uncertainty.
    """

    try:
        path = Path(source_file)
    except TypeError as error:
        raise TypeError("reference source_file must be a path.") from error
    if not path.exists():
        raise FileNotFoundError(f"Absolute-scale reference file not found: {path}")
    if not path.is_file():
        raise ValueError(f"Absolute-scale reference path is not a file: {path}")
    raw_bytes = path.read_bytes()
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(
            f"Absolute-scale reference file is not UTF-8: {path}"
        ) from error
    rows = []
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.replace(",", " ").split()
        try:
            values = [float(field) for field in fields]
        except ValueError as error:
            raise ValueError(
                f"Non-numeric value in reference file {path} line {line_number}."
            ) from error
        if len(values) < 2:
            raise ValueError(
                f"Reference file {path} line {line_number} needs q and intensity."
            )
        if len(values) not in {2, 3, 7}:
            raise ValueError(
                f"Reference file {path} line {line_number} must have 2, 3, or 7 columns."
            )
        rows.append(values)
    if len(rows) < 2:
        raise ValueError("Absolute-scale reference must contain at least two rows.")
    column_counts = {len(row) for row in rows}
    if len(column_counts) != 1:
        raise ValueError("Absolute-scale reference rows must have equal column counts.")
    data = np.asarray(rows, dtype=np.float64)
    combined = None
    expanded = None
    if data.shape[1] == 3:
        combined = data[:, 2]
    elif data.shape[1] == 7:
        combined = data[:, 5]
        expanded = data[:, 6]
    return AbsoluteScaleReference(
        q=data[:, 0],
        intensity=data[:, 1],
        combined_standard_uncertainty=combined,
        expanded_uncertainty=expanded,
        source_file=str(path.resolve()),
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
    )


def apply_absolute_scale_factor(
        intensity: np.ndarray,
        variance: np.ndarray,
        *,
        scale_factor: Real,
        input_intensity_unit: str,
        method: str = "factor",
        reference: Optional[AbsoluteScaleReference] = None,
        fit_diagnostics: Optional[dict] = None,
) -> AbsoluteScaleResult:
    """Multiply detector intensity and variance by an absolute scale."""

    working_intensity = _as_finite_detector_array("intensity", intensity)
    working_variance = _as_finite_detector_array("variance", variance)
    if working_variance.shape != working_intensity.shape:
        raise ValueError("variance must have the same shape as intensity.")
    if np.any(working_variance < 0):
        raise ValueError("variance values must be non-negative.")
    factor = _as_positive_float("scale_factor", scale_factor)
    with np.errstate(over="ignore", invalid="ignore"):
        scaled_intensity = working_intensity * factor
        scaled_variance = working_variance * factor ** 2
    if not np.all(np.isfinite(scaled_intensity)) or not np.all(
            np.isfinite(scaled_variance)
    ):
        raise ValueError("absolute scaling produced non-finite values.")
    diagnostics = {} if fit_diagnostics is None else dict(fit_diagnostics)
    return AbsoluteScaleResult(
        method=method,
        scale_factor=factor,
        intensity=scaled_intensity,
        variance=scaled_variance,
        input_intensity_unit=input_intensity_unit,
        reference_file=(None if reference is None else reference.source_file),
        reference_sha256=(None if reference is None else reference.sha256),
        **diagnostics,
    )


def fit_reference_curve_scale(
        measured_curve: IqCurve,
        reference: AbsoluteScaleReference,
        *,
        q_min_inv_angstrom: Real,
        q_max_inv_angstrom: Real,
) -> tuple[float, dict]:
    """Fit a positive multiplicative scale in log-intensity space."""

    if not isinstance(measured_curve, IqCurve):
        raise TypeError("measured_curve must be an IqCurve.")
    if not isinstance(reference, AbsoluteScaleReference):
        raise TypeError("reference must be an AbsoluteScaleReference.")
    q_min = _as_positive_float("q_min_inv_angstrom", q_min_inv_angstrom)
    q_max = _as_positive_float("q_max_inv_angstrom", q_max_inv_angstrom)
    if q_max <= q_min:
        raise ValueError("q_max_inv_angstrom must be greater than q_min_inv_angstrom.")
    q = measured_curve.q
    measured = measured_curve.intensity
    uncertainty = measured_curve.uncertainty
    mask = (
        (q >= q_min)
        & (q <= q_max)
        & (q >= reference.q[0])
        & (q <= reference.q[-1])
        & (measured > 0)
    )
    if np.count_nonzero(mask) < 2:
        raise ValueError(
            "Reference-curve absolute scaling requires at least two positive "
            "measured points in the configured q overlap."
        )
    q_used = q[mask]
    measured_used = measured[mask]
    measured_uncertainty = uncertainty[mask]
    reference_intensity = _log_log_interpolate(
        q_used, reference.q, reference.intensity
    )
    reference_standard = (
        np.zeros_like(reference_intensity)
        if reference.combined_standard_uncertainty is None
        else _log_log_interpolate(
            q_used,
            reference.q,
            reference.combined_standard_uncertainty,
        )
    )
    reference_expanded = (
        np.zeros_like(reference_intensity)
        if reference.expanded_uncertainty is None
        else _log_log_interpolate(
            q_used,
            reference.q,
            reference.expanded_uncertainty,
        )
    )
    measured_relative = measured_uncertainty / measured_used
    reference_relative = reference_standard / reference_intensity
    relative_variance = measured_relative ** 2 + reference_relative ** 2
    positive_variance = relative_variance > 0
    weights = np.ones_like(relative_variance)
    weights[positive_variance] = 1.0 / relative_variance[positive_variance]
    log_ratios = np.log(reference_intensity / measured_used)
    log_factor = float(np.average(log_ratios, weights=weights))
    factor = math.exp(log_factor)
    residual = factor * measured_used / reference_intensity - 1.0
    centered_log_ratio = log_ratios - log_factor
    effective_points = float(weights.sum() ** 2 / np.sum(weights ** 2))
    fit_standard_error = (
        0.0
        if len(log_ratios) < 2
        else float(
            np.sqrt(np.average(centered_log_ratio ** 2, weights=weights))
            / math.sqrt(effective_points)
        )
    )
    reference_standard_relative = float(
        np.median(reference_standard / reference_intensity)
    )
    reference_expanded_relative = float(
        np.median(reference_expanded / reference_intensity)
    )
    combined_scale_uncertainty = math.hypot(
        reference_standard_relative,
        fit_standard_error,
    )
    diagnostics = {
        "fit_q_min_inv_angstrom": float(q_used.min()),
        "fit_q_max_inv_angstrom": float(q_used.max()),
        "fit_point_count": int(len(q_used)),
        "rms_relative_residual": float(np.sqrt(np.mean(residual ** 2))),
        "max_abs_relative_residual": float(np.max(np.abs(residual))),
        "reference_relative_standard_uncertainty": (
            reference_standard_relative
        ),
        "reference_relative_expanded_uncertainty": (
            reference_expanded_relative
        ),
        "fit_relative_standard_error": fit_standard_error,
        "relative_scale_uncertainty": combined_scale_uncertainty,
    }
    return factor, diagnostics


def _log_log_interpolate(
        target_q: np.ndarray,
        source_q: np.ndarray,
        source_values: np.ndarray,
) -> np.ndarray:
    if np.any(source_values <= 0):
        raise ValueError("log-log interpolation requires positive reference values.")
    return np.exp(
        np.interp(np.log(target_q), np.log(source_q), np.log(source_values))
    )


def _as_finite_detector_array(name: str, values: np.ndarray) -> np.ndarray:
    if not isinstance(values, np.ndarray):
        raise TypeError(f"{name} must be a numpy array.")
    if values.ndim != 2:
        raise ValueError(f"{name} must be two-dimensional.")
    if values.size == 0:
        raise ValueError(f"{name} must not be empty.")
    if not np.issubdtype(values.dtype, np.number) or np.issubdtype(
            values.dtype, np.complexfloating
    ):
        raise TypeError(f"{name} must contain real numeric values.")
    result = np.asarray(values, dtype=np.float64).copy()
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must contain only finite values.")
    return result


def _as_positive_vector(name: str, values: np.ndarray) -> np.ndarray:
    result = np.asarray(values, dtype=np.float64).copy()
    if result.ndim != 1 or result.size < 2:
        raise ValueError(f"{name} must be a one-dimensional vector with at least two values.")
    if not np.all(np.isfinite(result)) or np.any(result <= 0):
        raise ValueError(f"{name} must contain only finite positive values.")
    return result


def _as_optional_uncertainty_vector(
        name: str,
        values: Optional[np.ndarray],
        *,
        expected_length: int,
) -> Optional[np.ndarray]:
    if values is None:
        return None
    result = np.asarray(values, dtype=np.float64).copy()
    if result.ndim != 1 or len(result) != expected_length:
        raise ValueError(f"{name} must match the reference q length.")
    if not np.all(np.isfinite(result)) or np.any(result < 0):
        raise ValueError(f"{name} must contain finite non-negative values.")
    return result


def _as_positive_float(name: str, value: Real) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{name} must be finite and greater than zero.")
    return result


def _as_non_negative_float(name: str, value: Real) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number.")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ValueError(f"{name} must be finite and non-negative.")
    return result


def _as_non_empty_text(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string.")
    return value.strip()


__all__ = [
    "ABSOLUTE_INTENSITY_UNIT",
    "AbsoluteScaleReference",
    "AbsoluteScaleResult",
    "apply_absolute_scale_factor",
    "fit_reference_curve_scale",
    "load_absolute_scale_reference",
]
