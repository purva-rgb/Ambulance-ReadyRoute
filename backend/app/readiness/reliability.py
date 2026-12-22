"""Per-hospital reliability as Beta(α, β), updated from arrival outcomes (§7.1b)."""
from __future__ import annotations

from dataclasses import dataclass

# outcome -> (Δα, Δβ): how much the arrival supports "this hospital's readiness claims hold"
OUTCOME_UPDATES: dict[str, tuple[float, float]] = {
    "accepted_fast": (1.0, 0.0),
    "accepted_slow": (0.5, 0.5),
    "redirected": (0.0, 1.0),
    "refused": (0.0, 1.5),
}


@dataclass
class Reliability:
    alpha: float = 4.0
    beta: float = 1.0

    @property
    def mean(self) -> float:
        return self.alpha / (self.alpha + self.beta)

    @property
    def n(self) -> float:
        return self.alpha + self.beta

    def variance(self) -> float:
        a, b = self.alpha, self.beta
        return a * b / ((a + b) ** 2 * (a + b + 1))

    def update(self, outcome: str) -> "Reliability":
        if outcome not in OUTCOME_UPDATES:
            raise ValueError(f"unknown outcome {outcome!r}")
        da, db = OUTCOME_UPDATES[outcome]
        self.alpha += da
        self.beta += db
        return self

    def as_dict(self) -> dict:
        return {"alpha": round(self.alpha, 2), "beta": round(self.beta, 2), "mean": round(self.mean, 3)}
