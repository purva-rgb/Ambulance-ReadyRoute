"""REST API (§15). `simulated` is true for everything in demo mode, false for what people enter in live mode."""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from datetime import datetime

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request

from ..audit.chain import verify_chain
from ..matching.teff import t_eff
from ..auth import family_limit, guard, me, own_case, own_hospital
from ..live.world import LiveError
from ..models.schemas import (CaseStep, CrewReport, GpsFix, HospitalStatusFeed, IncidentCreate, OverrideRequest,
                              PreAlertAck, ReadyCheckReply, Triage, VehicleCreate)
from ..services import readycheck
from ..services.demo import run_demo
from ..services.intent import parse_voice

router = APIRouter(prefix="/v1", dependencies=[Depends(guard)])    # every endpoint here is checked


def S():
    from ..main import STATE
    return STATE


def W():
    return S().world


def _iid(raw: str) -> str:
    raw = raw.strip()
    return raw if raw.startswith("#") else "#" + raw.upper()


def _inc(raw: str):
    iid = _iid(raw)
    w = W()
    if iid not in w.incidents:
        raise HTTPException(404, f"incident {iid} not found")
    return w.incidents[iid]


def _demo_only():
    w = W()
    if not w.simulated:
        raise HTTPException(409, "This only works in demo mode")
    return w


def _live():
    w = W()
    if w.simulated:
        raise HTTPException(409, "This only works in live mode. Leave the demo first")
    return w


def _in_city(w, lat: float, lon: float) -> None:
    s, west, n, e = w.pack.cfg("bbox")
    if not w.simulated and not (s <= lat <= n and west <= lon <= e):
        raise HTTPException(422, f"That place is outside {w.pack.name}")


# ---------------------------------------------------------------- meta
@router.get("/health")
def health():
    w = W()
    return {"ok": True, "mode": w.mode, "clock": w.now_dt.isoformat(), "db": S().db is not None,
            "redis": S().bus.redis is not None, "simulated": w.simulated}


@router.post("/mode")
def change_mode(body: dict = Body(...)):
    """live = real entries only; demo = simulated city. Blocked while a real emergency is open."""
    from ..main import set_mode
    w, mode = W(), body.get("mode")
    if mode not in ("live", "demo"):
        raise HTTPException(400, "mode must be live or demo")
    if mode != w.mode:
        if not w.simulated:
            busy = [i.id for i in w.incidents.values() if i.status not in ("treated", "closed", "cancelled")]
            if busy:
                raise HTTPException(409, f"Finish the open emergencies first: {', '.join(busy)}")
            w.save()
        w = set_mode(mode)
        w.audit.append("dispatch", "mode." + mode, None, {})
    return {"mode": w.mode}


@router.get("/city")
def city():
    w = W()
    p = w.pack
    return {"name": p.name, "code": p.cfg("code"), "timezone": p.cfg("timezone"), "center": p.cfg("map_center"),
            "zoom": p.cfg("map_zoom", default=11), "bbox": p.cfg("bbox"), "speeds": p.cfg("simulation", "speeds"),
            "conditions": {k: {"label": v["label"], "priority": v["priority"]} for k, v in p.rules["conditions"].items()},
            "hotspots": [{"id": h.id, "name": h.name} for h in p.flood_hotspots],
            "hospitals": [h.public() for h in p.hospitals],
            "mode": w.mode, "simulated": w.simulated,
            "data_note": "Hospital locations: OpenStreetMap (real). Names neutralised. Capabilities and capacity: "
                         "SAMPLE DATA. Travel times: modelled. " +
                         ("Readiness, fleet and emergencies: SIMULATED." if w.simulated else
                          "Readiness, ambulances and emergencies: entered by people using the site.")}


@router.get("/state")
def state():
    return W().snapshot()


@router.get("/streams")
async def streams():
    return {"streams": await S().bus.stream_lengths(), "backend": "redis" if S().bus.redis else "memory"}


# ---------------------------------------------------------------- sim control
@router.post("/sim/control")
def sim_control(body: dict = Body(...)):
    w = W() if set(body) <= {"rain"} else _demo_only()     # rain is a real road condition; the rest is simulator
    if "speed" in body:
        sp = float(body["speed"])
        if sp <= 0 or sp > 60:
            raise HTTPException(400, "speed must be in (0, 60]")
        w.speed = sp
    if "paused" in body:
        w.paused = bool(body["paused"])
    if "rain" in body:
        w.rain = bool(body["rain"])
        w.audit.append("dispatch", "weather.rain", None, {"rain": w.rain})
    if "auto_emergencies" in body:
        w.auto_emergencies = bool(body["auto_emergencies"])
    if body.get("reset"):
        w.reset(start=datetime.fromisoformat(body["start"]) if body.get("start") else None)
    return {"speed": w.speed, "paused": w.paused, "rain": w.rain, "auto_emergencies": w.auto_emergencies,
            "clock": w.now_dt.isoformat()}


@router.post("/sim/emergency")
def new_emergency(body: dict = Body(default={})):
    inc = _demo_only().random_emergency(body.get("condition"))
    return inc.public(W())


@router.post("/demo/scenario")
def demo(body: dict = Body(default={})):
    return run_demo(_demo_only(), speed=body.get("speed"), auto_flood=body.get("auto_flood", True))


# ---------------------------------------------------------------- hospitals
@router.get("/hospitals")
def hospitals():
    return W().snapshot()["hospitals"]


@router.get("/hospitals/{hid}")
def hospital(hid: str):
    w = W()
    try:
        h = w.pack.hospital(hid)
    except KeyError:
        raise HTTPException(404, "unknown hospital")
    resources = sorted({r for c in w.pack.rules["conditions"].values() for r in [c.get("gating_resource")] if r})
    est = {r: w.readiness.estimate(hid, r, w.now_min, w.now_dt, w.rain).as_dict() for r in resources}
    hl = w.hlive[hid]
    window = int(w.pack.cfg("ready_check", "window_s", default=30))
    pending = [{"check_id": cid, **e["rc"]["pinged"][hid], "expires_in_s": window, "incident_condition": w.incidents[e["incident"]].condition,
                "replied": e["rc"]["replies"].get(hid), "status": e["rc"]["status"]}
               for cid, e in list(w.readychecks.items()) if hid in e["rc"]["pinged"]]
    incoming = [i.public(w) for i in list(w.incidents.values()) if i.prealert_hospital == hid
                and i.status not in (("closed",) if w.simulated else ("closed", "treated", "cancelled"))]
    extra = {} if w.simulated else w.status_info(hid)
    return {**h.public(), "readiness": est, "mode": hl.mode, "has_feed": hl.has_feed,
            "reliability": w.readiness.reliability[hid].as_dict(), "readychecks": pending[-10:],
            "incoming": [{"id": i["id"], "packet": w.incidents[i["id"]].prealert, "status": i["status"]}
                         for i in incoming], "clock": w.now_dt.isoformat(), "app_mode": w.mode, **extra,
            "simulated": w.simulated}


@router.post("/hospitals/{hid}/status")
def hospital_status(hid: str, feed: HospitalStatusFeed):
    w = W()
    if feed.hospital_id != hid:
        raise HTTPException(400, "hospital_id mismatch")
    if hid not in w.hlive:
        raise HTTPException(404, "unknown hospital")
    d = {**feed.model_dump(exclude_none=True), "ts": w.now_dt.isoformat(), "simulated": w.simulated}
    d["resources"] = {k: v for k, v in d["resources"].items() if v is not None}
    if not d["resources"]:
        raise HTTPException(422, "Fill in at least one field")
    if w.simulated:
        w.readiness.ingest_status_feed(d, w.now_min)
    else:
        w.hospital_status(hid, d["resources"])
    w.bus.publish("hospital_status", d)
    w.audit.append(f"hospital:{hid}", "hospital.status", None, {"resources": d["resources"]})
    w.resolve(reason=f"status update {hid}")
    return {"ok": True}


@router.post("/hospitals/{hid}/mode")
def hospital_mode(hid: str, body: dict = Body(...)):
    w = _demo_only()
    mode = body.get("mode")
    if mode not in ("auto", "manual"):
        raise HTTPException(400, "mode must be auto|manual")
    w.hlive[hid].mode = mode
    return {"hospital": hid, "mode": mode}


# ---------------------------------------------------------------- incidents
@router.post("/incidents")
def create_incident(body: IncidentCreate):
    w = W()
    if (u := me()) and u.role == "crew":      # a crew can only start a case for itself, where it is
        if u.scope not in w.vehicles:
            raise HTTPException(404, f"{u.scope} is not on the ambulance list")
        body = body.model_copy(update={"vehicle_id": u.scope, "at_scene": True, "source": "crew_app"})
        if w.vehicles[u.scope].incident_id:
            raise HTTPException(409, "Finish the case you are on first")
    _in_city(w, body.lat, body.lon)
    if not w.simulated and body.vehicle_id:
        v = w.vehicles.get(body.vehicle_id)
        if v is None:
            raise HTTPException(404, f"{body.vehicle_id} is not on the ambulance list")
        if v.status != "idle":
            raise HTTPException(409, f"{v.id} is busy with {v.incident_id}")
    inc = w.create_incident(body.lat, body.lon, body.triage.model_dump() if body.triage else None,
                            vehicle_id=body.vehicle_id,
                            family_contact=body.family_contact.model_dump() if body.family_contact else None,
                            source=body.source, at_scene=body.at_scene, condition_hint=body.reported_condition,
                            place=body.place)
    out = inc.public(w)
    if not w.simulated and inc.family_token:
        # no SMS gateway is connected: hand the link and code to the dispatcher once, then forget the code
        out["family"] = {"token": inc.family_token, "otp": inc.__dict__.pop("_otp", None)}
    return out


@router.post("/incidents/{iid}/step")
def case_step(iid: str, body: CaseStep):
    """Move a real emergency forward. Every step is pressed by a person (or by the phone's GPS on arrival)."""
    w, inc = _live(), _inc(iid)
    own_case(w, inc)
    if (u := me()) and u.role == "crew":
        if body.step in ("assign", "cancel"):
            raise HTTPException(403, "Ask dispatch to do this")
        body = body.model_copy(update={"by": "crew"})
    actor = f"crew:{inc.vehicle_id}" if body.by == "crew" and inc.vehicle_id else "dispatch"
    try:
        if body.step == "assign":
            if body.vehicle_id not in w.vehicles:
                raise HTTPException(404, "Choose an ambulance from the list")
            w.assign(inc, body.vehicle_id)
        elif body.step == "at_patient":
            w.arrive_scene(inc, actor)
        elif body.step == "at_hospital":
            w.arrive_hospital(inc, actor)
        elif body.step == "handed_over":
            w.handover(inc, actor)
        elif body.step == "refused":
            w.refuse(inc, actor)
        else:
            if not (body.reason or "").strip():
                raise HTTPException(422, "Give a reason for cancelling")
            w.cancel(inc, body.reason.strip(), actor)
    except LiveError as exc:
        raise HTTPException(409, str(exc))
    return inc.public(w)


# ---------------------------------------------------------------- ambulances (live mode)
@router.post("/vehicles")
def add_vehicle(body: VehicleCreate):
    w = _live()
    _in_city(w, body.lat, body.lon)
    try:
        return w.vehicle_public(w.add_vehicle(body.id.upper(), body.lat, body.lon))
    except LiveError as exc:
        raise HTTPException(409, str(exc))


@router.delete("/vehicles/{vid}")
def remove_vehicle(vid: str):
    w = _live()
    if vid not in w.vehicles:
        raise HTTPException(404, "unknown ambulance")
    try:
        w.remove_vehicle(vid)
    except LiveError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True}


@router.post("/vehicles/{vid}/gps")
def vehicle_gps(vid: str, body: GpsFix):
    """Position from the crew's phone. Only the ambulance's place is stored, never a track of the phone."""
    w = _live()
    if vid not in w.vehicles:
        raise HTTPException(404, "unknown ambulance")
    _in_city(w, body.lat, body.lon)
    w.gps_update(w.vehicles[vid], body.lat, body.lon)
    return {"ok": True}


@router.get("/incidents")
def incidents():
    w = W()
    return [i.public(w) for i in sorted(w.incidents.values(), key=lambda i: -i.created_min)]


@router.get("/incidents/{iid}")
def incident(iid: str):
    return _inc(iid).public(W())


@router.patch("/incidents/{iid}/triage")
def triage(iid: str, body: Triage):
    w = W()
    inc = _inc(iid)
    own_case(w, inc)
    if not w.simulated and inc.status in ("treated", "closed", "cancelled"):
        raise HTTPException(409, "This emergency is already closed")
    w.set_triage(inc, body.model_dump())
    return inc.public(w)


@router.get("/incidents/{iid}/recommendation")
def recommendation(iid: str, fresh: bool = False):
    """Primary, backup, T_eff breakdown, explanation. Budget < 3 s (cached result if still fresh)."""
    w = W()
    inc = _inc(iid)
    if not inc.triage:
        raise HTTPException(409, "no triage yet: recommendation needs the condition")
    t0 = time.perf_counter()
    if fresh or inc.recommendation is None:
        rec, _ = w.recommend(inc)
    else:
        rec = inc.recommendation
    return {**rec, "served_ms": round((time.perf_counter() - t0) * 1000, 1)}


@router.post("/incidents/{iid}/override")
def override(iid: str, body: OverrideRequest):
    w = W()
    inc = _inc(iid)
    own_case(w, inc)
    if (u := me()) and u.role == "crew":
        body = body.model_copy(update={"actor": "crew"})
    try:
        w.pack.hospital(body.hospital_id)
    except KeyError:
        raise HTTPException(404, "unknown hospital")
    if not w.simulated and inc.status not in ("on_scene", "transporting"):
        raise HTTPException(409, "You can change the hospital once the ambulance is with the patient, "
                                 "until it arrives at the hospital")
    actor = body.actor if ":" in body.actor else (f"crew:{w.vehicles[inc.vehicle_id].crew_id}"
                                                  if body.actor == "crew" and inc.vehicle_id else "dispatch")
    return w.override(inc, body.hospital_id, body.reason, actor, body.note)


@router.post("/incidents/{iid}/escalate")
def escalate(iid: str, body: dict = Body(default={})):
    w = W()
    inc = _inc(iid)
    inc.escalated = True
    w.audit.append("dispatch", "escalation", inc.id, {"note": body.get("note", "manual phone escalation")})
    w.note(inc, "Flagged for manual escalation by dispatch")
    return inc.public(w)


@router.get("/incidents/{iid}/isochrone")
def isochrone(iid: str, minutes: str = "10,20,30"):
    w = W()
    inc = _inc(iid)
    mins = [int(m) for m in minutes.split(",") if m.strip()]
    return w.routing.isochrone(w.incident_origin(inc), mins, w.ctx)


@router.get("/incidents/{iid}/route")
def route(iid: str):
    w = W()
    inc = _inc(iid)
    v = w.vehicles.get(inc.vehicle_id) if inc.vehicle_id else None
    if not v or not v.trip or v.incident_id != inc.id:
        return {"coords": [], "kind": None}
    step = max(1, len(v.trip.route.coords) // 400)
    return {"kind": v.trip.kind, "hospital": v.trip.hospital_id, "summary": v.trip.route.summary(),
            "coords": [[round(b, 5), round(a, 5)] for a, b in v.trip.route.coords[::step]] +
                      [[round(v.trip.route.dest[1], 5), round(v.trip.route.dest[0], 5)]]}


# ---------------------------------------------------------------- crew
def crew_view(w, vid: str) -> dict:
    v = w.vehicles.get(vid)
    if v is None:
        raise HTTPException(404, "unknown vehicle")
    inc = w.incidents.get(v.incident_id) if v.incident_id else None
    out = {"type": "crew", "vehicle": v.public(), "clock": w.now_dt.isoformat(), "incident": None,
           "hospitals": [{"id": h.id, "name": h.display_name} for h in w.pack.hospitals], "mode": w.mode,
           "simulated": w.simulated}
    if not w.simulated:
        out["vehicle"] = w.vehicle_public(v)
    if inc:
        out["incident"] = inc.public(w)
        if inc.committed_hospital:
            h = w.pack.hospital(inc.committed_hospital)
            out["hospital_at"] = {"lat": h.lat, "lon": h.lon}
    return out


@router.get("/crew/{vid}")
def crew(vid: str):
    return crew_view(W(), vid)


@router.post("/reports")
def report(body: CrewReport):
    w = W()
    if (u := me()) and u.role == "crew":
        if u.scope not in w.vehicles:
            raise HTTPException(404, f"{u.scope} is not on the ambulance list")
        mine = w.vehicles[u.scope]
        body = body.model_copy(update={"crew_id": mine.crew_id})
        case = w.incidents.get(mine.incident_id) if mine.incident_id else None
        if body.hospital_id and (case is None or case.committed_hospital != body.hospital_id):
            raise HTTPException(403, "You can only report on the hospital you are going to")
    d = body.model_dump()
    d["report_id"] = d.get("report_id") or f"r-{int(time.time() * 1000) % 100000:05x}"
    d["ts"], d["simulated"] = w.now_dt.isoformat(), w.simulated
    w.bus.publish("crew_report", d)
    result = {"report": d, "effect": "logged"}
    if body.type in ("road_flooded", "road_blocked") and body.location:
        hs = _nearest_hotspot(w, body.location)
        if hs:
            w.set_flood(hs.id, True, source=f"crew:{body.crew_id}")
            result["effect"] = f"{hs.name} closed; routes updated"
        else:
            result["effect"] = "no known hotspot nearby; logged for dispatch"
            if not w.simulated:
                where = f"{body.location.get('lat', 0):.4f}, {body.location.get('lon', 0):.4f}"
                w.hub.send("dispatch", {"type": "escalation", "text": f"{body.crew_id} reports "
                                        f"{body.type.replace('_', ' ')} near {where}"})
                result["effect"] = "Dispatch has been told"
    elif body.hospital_id:
        res = None
        for i in w.incidents.values():
            if i.committed_hospital == body.hospital_id and i.triage:
                res = w.pack.condition(i.condition).get("gating_resource")
        w.readiness.ingest_crew_report(d, w.now_min, res)
        if body.type == "patient_refused" and w.simulated:      # live: counted once, by the "refused" step
            w.readiness.record_outcome(body.hospital_id, "refused")
        w.resolve(reason=f"crew report {body.type}")
        result["effect"] = "readiness updated"
    w.audit.append(f"crew:{body.crew_id}", "crew.report", None, {k: d[k] for k in ("type", "location", "hospital_id",
                                                                                     "input", "lang", "confirmed")})
    return result


def _nearest_hotspot(w, loc: dict):
    from shapely.geometry import Point
    if loc.get("place"):
        try:
            return w.pack.hotspot(loc["place"])
        except KeyError:
            pass
    if "lat" in loc and "lon" in loc:
        p = Point(loc["lon"], loc["lat"])
        best = min(w.pack.flood_hotspots, key=lambda h: h.polygon.distance(p))
        if best.polygon.distance(p) < 0.006:   # ~600 m
            return best
    return None


@router.post("/reports/voice")
def voice_report(body: dict = Body(...)):
    """Push-to-talk demo: transcript (from on-device ASR, mocked) -> intent -> confirm step."""
    w = W()
    parsed = parse_voice(body.get("transcript", ""), w.pack)
    if body.get("confirm") and parsed.get("type"):
        rep = CrewReport(crew_id=body.get("crew_id", "C-0000"), type=parsed["type"],
                         location={"place": parsed.get("place")} if parsed.get("place") else None,
                         hospital_id=parsed.get("hospital_id"), input="voice", lang=parsed.get("lang"),
                         asr_confidence=body.get("asr_confidence", 0.9), confirmed=True)
        return {"parsed": parsed, **report(rep)}
    return {"parsed": parsed, "needs_confirmation": True}


# ---------------------------------------------------------------- ready-check / pre-alert
@router.post("/readycheck/{check_id}/reply")
def rc_reply(check_id: str, body: ReadyCheckReply):
    w = W()
    own_hospital(body.hospital_id)
    try:
        rc = readycheck.reply(w, check_id, body.hospital_id, body.reply, body.ready_in_min, actor=f"hospital:{body.hospital_id}")
    except KeyError:
        raise HTTPException(404, "unknown check")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "check": rc}


@router.post("/prealerts/{iid}/ack")
def prealert_ack(iid: str, body: PreAlertAck):
    w = W()
    inc = _inc(iid)
    own_hospital(body.hospital_id)
    if inc.prealert_hospital != body.hospital_id:
        raise HTTPException(409, "no active pre-alert for this hospital")
    if not w.simulated and inc.status != "transporting" and body.action == "decline":
        raise HTTPException(409, "The ambulance is already at your door. Ask the crew to mark it as refused")
    return readycheck.prealert_ack(w, inc, body.hospital_id, body.action)


# ---------------------------------------------------------------- floods / corridor / gateway
@router.get("/floods")
def floods():
    w = W()
    return w.routing.hotspot_geojson(w.active_floods)


@router.post("/floods/{hid}")
def flood(hid: str, body: dict = Body(default={"active": True})):
    try:
        return W().set_flood(hid, bool(body.get("active", True)), source="dispatch")
    except KeyError:
        raise HTTPException(404, "unknown hotspot")


@router.get("/corridor/requests")
def corridor_requests():
    return list(S().bus.recent["corridor"])[-50:]


@router.post("/corridor/requests")
def corridor_request(body: dict = Body(...)):
    """Manual dispatch-approved request (P1 only). Delegates to the same mock service."""
    from ..services.corridor import request_corridor
    w = _demo_only()       # a mock: live mode has no link to the traffic police
    inc = _inc(body.get("incident", ""))
    if inc.priority != "P1":
        raise HTTPException(403, "green corridor is P1-only")
    req = request_corridor(w, inc, update=bool(inc.corridor))
    if req is None:
        raise HTTPException(409, "no active hospital trip or rate limit reached")
    return req


@router.post("/gateway/{partner}/events")
async def gateway(partner: str, request: Request, x_signature: str | None = Header(default=None)):
    """Integration gateway (108 / private CAD) — MOCK. Optional HMAC-SHA256 over the raw body."""
    w = W()
    cfg = w.pack.partners.get("partners", {}).get(partner)
    if cfg is None:
        raise HTTPException(404, "unknown partner")
    raw = await request.body()
    secret = os.environ.get(cfg.get("secret_env", ""), "")
    if secret:
        good = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not x_signature or not hmac.compare_digest(good, x_signature):
            raise HTTPException(401, "bad signature")
    elif not ((u := me()) and u.role == "dispatch"):
        raise HTTPException(401, "This partner has no signing secret set up")
    ev = await request.json()
    w.bus.publish("gateway", {"partner": partner, **ev})
    out = {"accepted": True, "partner": partner, "type": ev.get("type")}
    if ev.get("type") == "incident.created":
        tri = ev.get("triage")
        inc = w.create_incident(float(ev["lat"]), float(ev["lon"]), tri, vehicle_id=ev.get("vehicle_id"),
                                source=f"gateway:{partner}")
        out["incident"] = inc.id
    w.audit.append(f"partner:{partner}", "gateway.event", out.get("incident"),
                   {"type": ev.get("type"), "message_id": ev.get("message_id")})
    return out


# ---------------------------------------------------------------- family
@router.get("/family/{token}")
def family(token: str, otp: str | None = Query(default=None)):
    w = W()
    if not w.vault.token_exists(token):
        raise HTTPException(404, "link expired or unknown")
    if not otp:
        return {"otp_required": True}
    family_limit.check(token)
    iid = w.vault.incident_for(token, otp)
    if iid is None or iid not in w.incidents:
        family_limit.fail(token)
        raise HTTPException(401, "wrong OTP")
    inc = w.incidents[iid]
    h = w.pack.hospital(inc.committed_hospital) if inc.committed_hospital else None
    v = w.vehicles.get(inc.vehicle_id) if inc.vehicle_id else None
    eta = None
    if v and v.trip and v.trip.kind == "hospital" and v.incident_id == iid:
        from datetime import timedelta
        eta = (w.now_dt + timedelta(minutes=v.trip.remaining_expected(w.now_min))).strftime("%H:%M")
    # destination + ETA ONLY: no medical details
    return {"destination": h.display_name if h else "being decided", "area": h.area if h else None,
            "eta": eta, "status": {"awaiting_ambulance": "waiting for an ambulance",
                                   "dispatched": "ambulance going to the patient",
                                   "on_scene": "ambulance with the patient",
                                   "transporting": "on the way", "at_hospital": "arrived",
                                   "treated": "arrived", "closed": "arrived",
                                   "cancelled": "closed"}.get(inc.status, "on the way"),
            "simulated": w.simulated}


# ---------------------------------------------------------------- audit
@router.get("/audit/verify")
def audit_verify():
    w = W()
    return {**verify_chain(w.audit.store.all()), "store": "postgres" if S().db else "memory"}


@router.get("/audit")
def audit_recent(limit: int = 50):
    return [r.as_dict() for r in W().audit.store.all()[-limit:]]


@router.get("/audit/{iid}/replay")
def audit_replay(iid: str):
    """Replay every decision for an incident from its logged input snapshot."""
    w = W()
    iid = _iid(iid)
    recs = w.audit.for_incident(iid)
    if not recs:
        raise HTTPException(404, "no audit records for incident")
    decisions = []
    for r in recs:
        if r.action != "recommendation":
            continue
        snap = r.payload["input_snapshot"]
        logged = r.payload["recommendation"]
        replayed = []
        for c in snap["candidates"]:
            te = t_eff(c["eta_p90"], c["eta"], c["t_ready"], c["confidence"], c["r_penalty"])
            replayed.append({"hospital": c["hospital"], "t_eff": te.model_dump(),
                             "matches_log": abs(te.total - c["t_eff"]["total"]) < 0.11})
        decisions.append({"seq": r.seq, "ts": r.ts, "primary": logged["primary"], "backup": logged["backup"],
                          "t_eff": logged["t_eff"], "why": logged["why"], "status": logged["status"],
                          "input_snapshot": {k: snap[k] for k in ("clock", "rain", "active_floods", "condition",
                                                                  "origin", "solver")},
                          "replayed_candidates": replayed,
                          "replay_consistent": all(x["matches_log"] for x in replayed)})
    overrides = [{"seq": r.seq, "ts": r.ts, "actor": r.actor, "reason": r.reason, **r.payload}
                 for r in recs if r.action == "override"]
    return {"incident": iid, "records": [r.as_dict() for r in recs], "decisions": decisions,
            "overrides": overrides, "chain": verify_chain(w.audit.store.all()), "contains_pii": False}


# ---------------------------------------------------------------- simulation sandbox
@router.post("/sim/runs")
def sim_run(body: dict = Body(default={})):
    from ..sim.sandbox import run_sandbox
    w = W()
    n = int(body.get("emergencies", 500))
    seed = int(body.get("seed", 20260714))
    key = f"run-{seed}-{n}"
    if key in S().sim_runs and not body.get("force"):
        return S().sim_runs[key]
    res = run_sandbox(w.pack, w.routing, n=n, seed=seed)
    res["id"] = key
    S().sim_runs[key] = res
    S().sim_runs["latest"] = res
    if S().db is not None:
        import json
        S().db.execute("INSERT INTO sim_runs (id, params, results) VALUES (%s,%s,%s) ON CONFLICT (id) DO UPDATE "
                       "SET results=EXCLUDED.results", (key, json.dumps({"n": n, "seed": seed}), json.dumps(res)))
    w.audit.append("sandbox", "sim.run", None, {"id": key, "n": n, "seed": seed})
    return res


@router.get("/sim/runs/latest")
def sim_latest():
    r = S().sim_runs.get("latest")
    if r is None:
        raise HTTPException(404, "no run yet")
    return r


# ---------------------------------------------------------------- heatmap
def _recorded_heat(w) -> dict:
    """Live mode: only emergencies people entered, grouped by the nearest ward."""
    feats, by_ward = [], {}
    wards = w.pack.wards.get("wards", [])
    for i in list(w.incidents.values()):
        if i.status == "cancelled":
            continue
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(i.lon, 5), round(i.lat, 5)]},
                      "properties": {"weight": 1.0, "source": "incident"}})
        wd = min(wards, key=lambda x: (x["at"][0] - i.lat) ** 2 + (x["at"][1] - i.lon) ** 2)
        a = by_ward.setdefault(wd["name"], {"name": wd["name"], "at": wd["at"], "score": 0, "detail": ""})
        a["score"] += 1
        a["detail"] = f"{a['score']} emergenc{'y' if a['score'] == 1 else 'ies'} recorded"
    return {"type": "FeatureCollection", "features": feats, "kind": "emergencies", "clock": w.now_dt.isoformat(),
            "top": sorted(by_ward.values(), key=lambda a: -a["score"])[:8], "simulated": False}


@router.get("/heatmap")
def heatmap(kind: str = Query("emergencies", pattern="^(emergencies|waits)$"), sample: bool = False):
    """Heat points for the dashboard. `emergencies`: where time-critical calls cluster (ward demand model +
    live incidents, trauma weighted up). `waits`: where ambulances queue at ER bays (GPS dwell + ER wait)."""
    import math
    import random
    w = W()
    if kind == "emergencies" and not w.simulated and not sample:
        return _recorded_heat(w)
    feats, areas = [], []

    def pt(lat, lon, weight, **props):
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 5), round(lat, 5)]},
                      "properties": {"weight": round(weight, 3), **props}})

    if kind == "emergencies":
        wards = w.pack.wards.get("wards", [])
        mix = w.pack.wards.get("condition_mix", {})
        hour = w.now_dt.hour
        hourly = w.pack.wards.get("hourly_profile", [1.0] * 24)[hour]
        jitter = float(w.pack.wards.get("jitter_m", 1000))
        rng = random.Random(int(w.pack.cfg("seed", default=7)))
        trauma = 1.0 + float(mix.get("MajorTrauma", 0.2))
        for wd in wards:
            n = max(4, int(wd["weight"] * 28))
            for _ in range(n):
                r = abs(rng.gauss(0, jitter / 1.6))
                a = rng.uniform(0, 2 * math.pi)
                lat = wd["at"][0] + (r * math.cos(a)) / 111_000
                lon = wd["at"][1] + (r * math.sin(a)) / (111_000 * math.cos(math.radians(wd["at"][0])))
                pt(lat, lon, wd["weight"] * hourly * rng.uniform(0.5, 1.0), source="demand")
            areas.append({"name": wd["name"], "at": wd["at"], "score": round(wd["weight"] * hourly * trauma, 2),
                          "detail": f"~{wd['weight'] * hourly * 14 / sum(x['weight'] for x in wards):.1f} critical calls/h"})
        for inc in list(w.incidents.values()) if w.simulated else []:
            lat, lon = w.incident_origin(inc)
            pt(lat, lon, 2.5 if inc.condition == "MajorTrauma" else 1.6, source="incident", id=inc.id)
        if w.rain:
            for h in w.pack.flood_hotspots:
                c = h.polygon.centroid
                pt(c.y, c.x, 1.2, source="flood")
    else:
        for h in w.pack.hospitals:
            g = w.readiness.gps_signal(h.id, w.now_min) or {}
            est = w.readiness.estimate(h.id, "er_bay", w.now_min, w.now_dt, w.rain, event_load=w.event_load())
            at_bay = g.get("current", 0)
            if not w.simulated and not at_bay and est.er_wait_min < 1:
                continue
            score = est.er_wait_min + 4 * at_bay + 3 * g.get("long_dwellers", 0)
            if score <= 0.5:
                continue
            for k in range(1 + int(score // 4)):
                pt(h.lat + (k % 3 - 1) * 0.0006, h.lon + (k // 3 % 3 - 1) * 0.0006, min(3.0, score / 10), source="hospital", id=h.id)
            areas.append({"name": h.display_name, "id": h.id, "at": [h.lat, h.lon], "score": round(score, 1),
                          "detail": f"{at_bay} ambulance(s) at ER bay · ER wait ≈{est.er_wait_min:.0f} min"})
    areas.sort(key=lambda a: -a["score"])
    return {"type": "FeatureCollection", "features": feats, "kind": kind, "top": areas[:8],
            "clock": w.now_dt.isoformat(), "simulated": w.simulated or kind == "emergencies"}
