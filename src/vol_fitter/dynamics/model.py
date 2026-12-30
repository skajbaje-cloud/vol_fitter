"""How the fitted smile moves when the forward moves (docs/plans/spot_vol_dynamics.docx, section 8).

Driver: the forward move in z, u = -dlnF / (a * sqrt(T)), with pre-move a and T.
  d atm       = lam_a * skew * u + del_a * u^2
  d skew      = lam_s * (kappa_put + kappa_call) * u      (kappa_put + kappa_call = convexity at the money)
  d kappa_call = nu_c * u
  d kappa_put  = nu_p * u
One coefficient set per name group; a coefficient pruned by the estimator is 0.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields
from typing import ClassVar

ALL_GROUPS = "ALL"          # group_name of the pooled row: the fallback for names whose group has none


@dataclass(frozen=True)
class DynamicsCoefs:
    lam_a: float = 0.0
    del_a: float = 0.0
    lam_s: float = 0.0
    nu_c: float = 0.0
    nu_p: float = 0.0

    NAMES: ClassVar[tuple[str, ...]] = ("lam_a", "del_a", "lam_s", "nu_c", "nu_p")

    @classmethod
    def from_mapping(cls, m) -> "DynamicsCoefs":
        return cls(**{f.name: float(m.get(f.name) or 0.0) for f in fields(cls)})


def z_move(forward_from: float, forward_to: float, atm: float, T: float) -> float:
    """u = -ln(F_to / F_from) / (atm * sqrt(T)): where the new ATM point sits on the old z axis."""
    return -math.log(forward_to / forward_from) / (atm * math.sqrt(T))


def predict(params, u: float, c: DynamicsCoefs) -> tuple[float, float, float, float]:
    """(atm, skew, kappa_put, kappa_call) after a forward move u, from the pre-move params (scalars or arrays)."""
    atm, skew, k_put, k_call = params
    return (
        atm + c.lam_a * skew * u + c.del_a * u * u,
        skew + c.lam_s * (k_put + k_call) * u,
        k_put + c.nu_p * u,
        k_call + c.nu_c * u,
    )
