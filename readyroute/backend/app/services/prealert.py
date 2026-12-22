"""Pre-alert packet (§8.2/§14): chosen hospital only; minimal clinical data, no name / no Aadhaar."""
from __future__ import annotations

from datetime import timedelta


def build_prealert(world, inc) -> dict:
    v = world.vehicles.get(inc.vehicle_id) if inc.vehicle_id else None
    remaining = v.trip.remaining_expected(world.now_min) if v and v.trip and v.trip.kind == "hospital" else 0.0
    p90 = remaining
    if v and v.trip and v.trip.kind == "hospital":
        p90 = max(remaining, v.trip.route.eta_p90_min - (world.now_min - v.trip.t0))
    t = inc.triage or {}
    return {
        "incident": inc.id, "condition": inc.condition, "priority": inc.priority,
        "age_band": t.get("age_band"), "sex": t.get("sex"), "vitals": t.get("vitals", {}),
        "ecg": t.get("ecg") or (f"blob://ecg/{inc.id.strip('#')}-1.png" if world.simulated and inc.condition == "STEMI" else None),
        "interventions": t.get("interventions", []),
        "eta": (world.now_dt + timedelta(minutes=remaining)).strftime("%H:%M"),
        "eta_min": round(remaining, 1), "eta_p90_min": round(p90, 1),
        "updated": world.now_dt.strftime("%H:%M:%S"), "crew_contact": "masked",
        "vehicle_id": inc.vehicle_id, "fhir_profile": "Encounter+Observation+Condition (R4-aligned JSON)",
        "simulated": world.simulated,
    }
