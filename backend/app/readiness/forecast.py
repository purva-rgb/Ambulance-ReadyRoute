"""Pattern baseline forecast for hospitals without live data (§7.1c, rule-based; LightGBM is a stretch goal).

Returns P(resource busy) and expected T_ready plus additive, SHAP-style contributions so the
explanation can say *why* ("busy because: monsoon evening, 3 ambulances inbound").
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

TIER_BASE_BUSY = {"tertiary": 0.35, "secondary": 0.30, "basic": 0.25}
TYPICAL_REMAINING = {"cath_lab": 30.0, "ct": 12.0, "ot": 40.0, "icu_bed": 45.0,
                     "ventilator": 45.0, "er_bay": 8.0, "blood_available": 20.0}


@dataclass
class Forecast:
    p_busy: float
    t_ready_min: float
    contributions: list[tuple[str, float]] = field(default_factory=list)


def baseline_forecast(tier: str, resource: str, when: datetime, rain: bool, monsoon_months: list[int],
                      event_load: float = 1.0, inbound: int = 0, recent_dwell_min: float | None = None,
                      recent_redirects: int = 0) -> Forecast:
    contrib: list[tuple[str, float]] = []
    base = TIER_BASE_BUSY.get(tier, 0.3)
    contrib.append((f"{tier} hospital base load", base))
    h = when.hour + when.minute / 60
    if 17.5 <= h <= 22:
        contrib.append(("evening peak", 0.10))
    elif 8 <= h <= 11:
        contrib.append(("morning peak", 0.06))
    elif h < 6:
        contrib.append(("night", -0.08))
    if rain:
        contrib.append(("rain", 0.06))
    if when.month in monsoon_months:
        contrib.append(("monsoon day", 0.04))
    if event_load > 1.0:
        contrib.append(("festival / event night", round(0.3 * (event_load - 1.0), 3)))
    if inbound:
        contrib.append((f"{inbound} ambulance(s) inbound", 0.08 * inbound))
    if recent_dwell_min is not None and recent_dwell_min > 12:
        contrib.append(("long recent ER dwell", min(0.25, 0.01 * (recent_dwell_min - 12))))
    if recent_redirects:
        contrib.append((f"{recent_redirects} recent redirect(s)", 0.07 * recent_redirects))
    p = max(0.02, min(0.97, sum(v for _, v in contrib)))
    return Forecast(p_busy=p, t_ready_min=p * TYPICAL_REMAINING.get(resource, 15.0), contributions=contrib)
