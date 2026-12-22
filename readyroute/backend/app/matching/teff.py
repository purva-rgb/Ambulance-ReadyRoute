"""Effective time-to-treatment (§7.3 step 2), WITHOUT the D_door term:

    T_eff = ETA_P90 + max(0, T_ready − ETA) + (1 − C) × R_penalty
"""
from __future__ import annotations

from ..models.schemas import TEff


def t_eff(eta_p90: float, eta: float, t_ready: float, confidence: float, r_penalty: float) -> TEff:
    if not 0.0 <= confidence <= 1.0:
        raise ValueError("confidence must be in [0, 1]")
    if eta_p90 < 0 or eta < 0 or t_ready < 0 or r_penalty < 0:
        raise ValueError("times must be non-negative")
    wait = max(0.0, t_ready - eta)
    risk = (1.0 - confidence) * r_penalty
    total = eta_p90 + wait + risk
    return TEff(eta_p90=round(eta_p90, 1), wait=round(wait, 1), risk=round(risk, 1), total=round(total, 1))


def r_penalty(base_min: float, redirect_travel_min: float | None) -> float:
    """Time lost if refused: re-handover/turnaround + travel to the next-best capable hospital."""
    return base_min + (redirect_travel_min if redirect_travel_min is not None else 20.0)
