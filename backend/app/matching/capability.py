"""Step 1: capability filter. Rules come from the city pack's capability_rules.yaml (data, not code)."""
from __future__ import annotations

from typing import Callable

CAP_LABELS = {
    "cath_lab_24x7": "24×7 cath lab", "ct": "CT scanner", "stroke_unit": "stroke unit (thrombolysis)",
    "trauma_centre": "trauma team", "blood_bank": "blood bank", "ot": "operating theatre", "icu": "ICU",
    "obstetric_ot": "obstetric OT", "nicu": "NICU", "ventilators": "ventilators",
}
LIVE_LABELS = {"blood_available": "blood available (e-RaktKosh)", "icu_bed": "free ICU bed",
               "ventilator": "free ventilator"}


def check(rules: dict, condition: str, hospital, live_readiness: Callable[[str], float | None] | None = None
          ) -> tuple[bool, list[str]]:
    """Return (passes, reasons-it-fails). live_readiness(resource) -> fused readiness or None."""
    rule = rules["conditions"].get(condition)
    if rule is None:
        raise KeyError(f"no capability rule for {condition!r}")
    reasons = []
    for cap in rule.get("requires_static", []):
        if cap not in hospital.capabilities:
            reasons.append(f"no {CAP_LABELS.get(cap, cap)}")
    for sp in rule.get("requires_specialist", []):
        if sp not in hospital.specialists:
            reasons.append(f"no {sp.replace('_', ' ')} on roster")
    if live_readiness is not None and not reasons:
        for res in rule.get("requires_live", []):
            r = live_readiness(res)
            if r is not None and r < 0.3:
                reasons.append(f"no {LIVE_LABELS.get(res, res)} right now")
    return (not reasons), reasons


def filter_hospitals(rules: dict, condition: str, hospitals, live_readiness_for=None):
    """Split hospitals into (capable, excluded[(hospital, reasons)])."""
    ok, excluded = [], []
    for h in hospitals:
        lr = (lambda res, _h=h: live_readiness_for(_h.id, res)) if live_readiness_for else None
        passes, reasons = check(rules, condition, h, lr)
        (ok if passes else excluded).append(h if passes else (h, reasons))
    return ok, excluded
