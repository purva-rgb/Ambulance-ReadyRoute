"""Confidence decay: w_i(t) = w_i · e^(−age/τ) with source-specific τ (static: no decay)."""
from __future__ import annotations

import math


def decayed_weight(base_weight: float, age_min: float, tau_min: float | None) -> float:
    if tau_min is None:
        return base_weight
    if age_min < 0:
        age_min = 0.0
    return base_weight * math.exp(-age_min / tau_min)


class DecayPolicy:
    def __init__(self, tau_min: dict[str, float | None], base_weight: dict[str, float]):
        self.tau = dict(tau_min)
        self.base = dict(base_weight)

    @classmethod
    def from_pack(cls, pack) -> "DecayPolicy":
        r = pack.cfg("readiness", default={})
        return cls(r.get("tau_min", {"gps": 20, "crew": 45, "feed": 60, "static": None}),
                   r.get("base_weight", {"gps": 0.6, "crew": 0.8, "feed": 1.0, "static": 0.3}))

    def weight(self, source: str, age_min: float) -> float:
        return decayed_weight(self.base.get(source, 0.5), age_min, self.tau.get(source))
