"""Known or unknown: the one way a rulebook value leaves a kernel.

Ground rule 2: a value that cannot be computed is unknown, with the reason, never 0 and never filled from
somewhere else. Inside numerical kernels unknown is NaN in float arrays; at the boundary where values are
stored, frozen or shown, every value becomes a Measure, and NaN or infinity can no longer pass silently.
"""
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True, slots=True)
class Measure:
    """A finite value with no reason, or no value with the reason it is unknown."""

    value: float | None
    reason: str | None = None

    def __post_init__(self):
        if self.value is None:
            if not isinstance(self.reason, str) or not self.reason.strip():
                raise ValueError("an unknown value needs a reason")
            return
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise TypeError(f"a known value must be a real number, got {type(self.value).__name__}")
        if not math.isfinite(self.value):
            raise ValueError("NaN or infinity is not a value: use Measure.unknown(reason)")
        if self.reason is not None:
            raise ValueError("a known value carries no reason")
        object.__setattr__(self, "value", float(self.value))

    @classmethod
    def unknown(cls, reason):
        return cls(None, reason)

    @property
    def known(self):
        return self.value is not None


def from_kernel(values, reasons):
    """Turn a kernel's float array into Measures: each NaN must come with a reason from `reasons`.

    `reasons` is an array of the same shape holding a reason string where the value is NaN (and None where it
    is finite). A NaN without a reason, or infinity anywhere, is a kernel bug and raises.
    """
    values = np.asarray(values, dtype=float)
    reasons = np.asarray(reasons, dtype=object)
    if values.shape != reasons.shape:
        raise ValueError(f"values {values.shape} and reasons {reasons.shape} differ in shape")
    if np.isinf(values).any():
        raise ValueError("a kernel returned infinity")
    out = np.empty(values.shape, dtype=object)
    for index, value in np.ndenumerate(values):
        if math.isnan(value):
            out[index] = Measure.unknown(reasons[index])
        elif reasons[index] is not None:
            raise ValueError(f"a finite value at {index} also carries an unknown-reason")
        else:
            out[index] = Measure(float(value))
    return out
