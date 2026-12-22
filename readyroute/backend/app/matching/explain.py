"""Explainability engine (§7.4): plain-language 'why' + rejection reasons from the T_eff terms."""
from __future__ import annotations

RES_LABEL = {"cath_lab": "Cath lab", "ct": "CT", "ot": "OT", "icu_bed": "ICU bed", "er_bay": "ER bay",
             "ventilator": "Ventilator"}


def _resource_phrase(pack, inc, c) -> str:
    res = pack.condition(inc.condition).get("gating_resource", "er_bay")
    label = RES_LABEL.get(res, res)
    if _unheard(c):
        return f"{label}: the hospital has sent no status, so a wait of {c.t_ready:.0f} min is assumed"
    if c.t_ready < 0.5:
        return f"{label} ready now"
    return f"{label} ready in {c.t_ready:.0f} min"


def _unheard(c) -> bool:
    """Live mode only: nothing has come from this hospital, its readiness is purely the general pattern."""
    return not c.readiness.get("simulated", True) and all(s["source"] == "static" for s in c.readiness.get("sources", []))


def _top_source(c) -> str | None:
    src = [s for s in c.readiness.get("sources", []) if s["source"] != "static" and s["weight"] > 0.05]
    if not src:
        return None
    s = max(src, key=lambda s: s["weight"])
    return f"{s['detail']} ({s['age_min']:.0f} min ago)"


def explain(pack, inc, primary, others, excluded, blockers: dict, label_of) -> tuple[list[str], list[dict]]:
    route = primary.route
    via = f" via {route.road_names[0]}" if route and route.road_names else ""
    why = [
        f"{primary.name} chosen: T_eff {primary.teff.total:.0f} min = {primary.eta_p90:.0f} travel (P90){via}"
        f" + {primary.teff.wait:.0f} wait + {primary.teff.risk:.0f} redirect risk",
        _resource_phrase(pack, inc, primary) + (f"; arrives in ~{primary.eta:.0f} min" if primary.t_ready > 0.5 else ""),
        f"Confidence {primary.confidence:.2f}" + (f": {_top_source(primary)}" if _top_source(primary) else
                                                  " (no word from the hospital yet)" if _unheard(primary) else
                                                  " (pattern forecast, no live data)"),
    ]
    if primary.flooded:
        why.append("Route avoids active flooding: " + ", ".join(primary.flooded))
    if others and others[0].teff.total < primary.teff.total:
        o = others[0]
        holder = blockers.get(o.hospital_id)
        ov = getattr(inc, "override", None)
        allowed = getattr(inc, "allowed", None)
        if ov and ov.get("to") == primary.hospital_id:
            why.append(f"Crew override ({ov.get('reason', '').replace('_', ' ')}): system would choose"
                       f" {o.name} at {o.teff.total:.0f} min")
        elif holder:
            why.append(f"City-wide assignment: {o.name} held for {label_of(holder)}"
                       f" (would otherwise score {o.teff.total:.0f} min)")
        elif allowed is not None and o.hospital_id not in allowed:
            why.append(f"{o.name} would score {o.teff.total:.0f} min but did not accept the Ready-Check")
        elif getattr(inc, "pinned", False):
            why.append(f"Kept confirmed hospital: {o.name} scores {o.teff.total:.0f} min, below the switch threshold")
        else:
            why.append(f"City-wide assignment: {o.name} (T_eff {o.teff.total:.0f} min) gives a lower city-wide total"
                       " when assigned elsewhere")

    rejected = []
    for c in others:
        diffs = {"travel": c.teff.eta_p90 - primary.teff.eta_p90, "wait": c.teff.wait - primary.teff.wait,
                 "risk": c.teff.risk - primary.teff.risk}
        parts = []
        holder = blockers.get(c.hospital_id)
        if holder:
            parts.append(f"{RES_LABEL.get(pack.condition(inc.condition).get('capacity_resource') or '', 'Resource')}"
                         f" assigned to {label_of(holder)} (city-wide)")
        er = c.readiness.get("er_wait_min", 0)
        if diffs["wait"] > 2:
            if er >= 5:
                parts.append(f"ER queue ≈{er:.0f} min")
            parts.append(_resource_phrase(pack, inc, c))
        if diffs["risk"] > 2:
            src = _top_source(c)
            parts.append(f"low confidence {c.confidence:.2f}" + (f" ({src})" if src else " (no live data)"))
        if diffs["travel"] > 2:
            parts.append(f"{c.eta_p90:.0f} min away (P90)")
        if c.flooded:
            parts.append("route affected: " + ", ".join(c.flooded))
        if not parts:
            parts.append(f"T_eff {c.teff.total:.0f} vs {primary.teff.total:.0f} min")
        rejected.append({"id": c.hospital_id, "name": c.name, "reason": "; ".join(parts), "t_eff": c.teff})
    for h, reasons in excluded:
        rejected.append({"id": h.id, "name": h.display_name, "reason": "excluded: " + ", ".join(reasons)})
    return why, rejected
