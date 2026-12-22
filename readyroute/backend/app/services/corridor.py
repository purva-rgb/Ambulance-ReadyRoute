"""Green-corridor request to the traffic police (§8.5) — MOCK endpoint, P1 only, NO patient data."""
from __future__ import annotations

import logging

log = logging.getLogger("readyroute.corridor")


def request_corridor(world, inc, update: bool = False) -> dict | None:
    tp = world.pack.partners.get("traffic_police", {})
    if inc.priority not in tp.get("eligible_priorities", ["P1"]):
        return None
    v = world.vehicles.get(inc.vehicle_id) if inc.vehicle_id else None
    if not v or not v.trip or v.trip.kind != "hospital":
        return None
    hour = int(world.now_min // 60)
    sent = world.demo.setdefault("corridor_count", {}).get(hour, 0)
    if not update and sent >= int(tp.get("rate_limit_per_hour", 30)):
        log.warning("green corridor rate limit reached")
        return None
    r = v.trip.route
    step = max(1, len(r.coords) // 12)
    junctions = [{"lat": round(r.coords[k][0], 5), "lon": round(r.coords[k][1], 5),
                  "eta": world.fmt(world.now_min + r.cum_time_min[k] * v.trip.factor)}
                 for k in range(0, len(r.coords), step)]
    req = {"request_id": (inc.corridor or {}).get("request_id") or f"gc-{inc.id.strip('#')}",
           "vehicle_id": v.id, "priority": inc.priority, "status": "active",
           "endpoint": tp.get("endpoint", "mock://"), "eta": world.fmt(world.now_min + v.trip.remaining_expected(world.now_min)),
           "route_polyline": [[round(a, 5), round(b, 5)] for a, b in r.coords[::max(1, len(r.coords) // 60)]],
           "junction_etas": junctions, "contains_patient_data": False, "simulated": True}
    inc.corridor = {k: req[k] for k in ("request_id", "status", "eta", "vehicle_id", "endpoint")}
    if not update:
        world.demo["corridor_count"][hour] = sent + 1
    world.bus.publish("corridor", {"type": "update" if update else "request", **req})
    world.audit.append("system", "corridor." + ("update" if update else "request"), inc.id,
                       {"request_id": req["request_id"], "vehicle_id": v.id, "eta": req["eta"],
                        "junctions": len(junctions), "contains_patient_data": False})
    if not update:
        world.note(inc, "Green-corridor request sent to traffic police control room (MOCK, no patient data)")
    return req
