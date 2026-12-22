"""Live mode: the same matching, Ready-Check, pre-alert and audit services, running on what people enter.

Nothing here is generated. Ambulances are added by dispatch and move only when the crew's phone sends a GPS fix.
Hospitals answer for themselves. The clock is the real one. What is still modelled (road travel times, and the
hospital names/departments in the city pack) is reported as such in `snapshot()["modelled"]`.
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import simpy

from ..matching.engine import MatchingEngine
from ..readiness.fusion import ReadinessModel
from ..readiness.reliability import Reliability
from ..sim.world import RES_UNITS, HospLive, Incident, Trip, Vehicle, World

log = logging.getLogger("readyroute.live")

DONE = ("treated", "closed", "cancelled")
GPS_FRESH_MIN = 2.0
STATUS_FRESH_MIN = 120.0
KEEP_INCIDENTS = 1000


class LiveError(ValueError):
    """The request does not fit the current state (HTTP 409)."""


class LiveWorld(World):
    mode = "live"
    simulated = False

    def __init__(self, *args, now=None, **kw):
        self._wall = now
        self._saved: str | None = None
        super().__init__(*args, **kw)
        self.load()

    # ------------------------------------------------------------------ setup / clock
    def wall_now(self) -> datetime:
        if self._wall:
            return self._wall()
        return datetime.now(ZoneInfo(self.pack.cfg("timezone", default="UTC"))).replace(tzinfo=None)

    def reset(self, *_, **__) -> None:
        self.start_dt = self.wall_now().replace(microsecond=0)
        self.rain, self.auto_emergencies, self.demo = False, False, {}
        self.env = simpy.Environment()
        self.active_floods: set[str] = set()
        self.readiness = ReadinessModel(self.pack, simulated=False)
        self.engine = MatchingEngine(self.pack, self.routing, self.readiness)
        self.incidents: dict[str, Incident] = {}
        self.readychecks: dict[str, dict] = {}
        self.vehicles: dict[str, Vehicle] = {}
        self.reports: dict[str, dict] = {}       # hospital -> last status it sent
        self.last_assignment: dict = {}
        self.hlive = {}
        for h in self.pack.hospitals:
            # free until the hospital says otherwise; `status_known` tells people when that is only an assumption
            units = {r: [0.0] * int(h.capacity.get(k, 0)) for r, k in RES_UNITS.items() if h.capacity.get(k, 0)}
            self.hlive[h.id] = HospLive(h.id, units, int(h.capacity.get("icu_beds", 0)),
                                        int(h.capacity.get("ventilators", 0)), has_feed=False, mode="manual")
        self.env.process(self._resolve_proc())
        self.env.process(self._housekeeping_proc())

    def tick(self, real_s: float) -> None:
        self.advance((self.wall_now() - self.start_dt) / timedelta(minutes=1) - self.env.now)
        self.save()

    # ------------------------------------------------------------------ ambulances
    def add_vehicle(self, vid: str, lat: float, lon: float) -> Vehicle:
        if vid in self.vehicles:
            raise LiveError(f"{vid} is already on the list")
        v = self.vehicles[vid] = Vehicle(vid, f"C-{vid}", (lat, lon), lat, lon, simulated=False)
        self.audit.append("dispatch", "vehicle.added", None, {"vehicle": vid})
        return v

    def remove_vehicle(self, vid: str) -> None:
        if self.vehicles[vid].incident_id:
            raise LiveError(f"{vid} has a patient case open. Finish it first")
        del self.vehicles[vid]
        self.audit.append("dispatch", "vehicle.removed", None, {"vehicle": vid})

    def gps_update(self, v: Vehicle, lat: float, lon: float) -> None:
        v.lat, v.lon, v.gps_min = lat, lon, self.now_min
        self.bus.publish("gps", {"vehicle": v.id, "lat": round(lat, 6), "lon": round(lon, 6),
                                 "ts": self.now_dt.isoformat(), "status": v.status, "incident": v.incident_id})
        inc = self.incidents.get(v.incident_id) if v.incident_id else None
        if not inc or not v.trip:
            return
        if v.trip.kind == "hospital":
            h = self.pack.hospital_at(lat, lon)
            if h and h.id == v.trip.hospital_id:
                self.arrive_hospital(inc, "GPS")
                return
        if self.now_min - v.trip.t0 >= 0.25:     # at most every 15 s: new ETA from where the ambulance really is
            old = v.trip
            self.start_trip(v, old.route.dest, old.kind, old.hospital_id)
            if v.trip is None:
                v.trip = old

    def gps_fresh(self, v: Vehicle) -> bool:
        return v.gps_min is not None and self.now_min - v.gps_min <= GPS_FRESH_MIN

    def start_trip(self, v, dest, kind, hospital_id=None):
        route = self.routing.route((v.lat, v.lon), dest, self.ctx)
        v.trip = Trip(route, self.now_min, 1.0, kind, hospital_id) if route else None
        return v.trip

    def reroute(self, v, reason: str) -> bool:
        old = v.trip
        if not old:
            return False
        if self.gps_fresh(v):
            route = self.routing.route((v.lat, v.lon), old.route.dest, self.ctx)
        else:
            route = self.routing.continue_route(old.route, old.progress(self.now_min) * old.route.eta_min, self.ctx)
        if route is None:
            return False
        v.trip = Trip(route, self.now_min, 1.0, old.kind, old.hospital_id)
        inc = self.incidents.get(v.incident_id) if v.incident_id else None
        if inc:
            self.note(inc, f"Route updated ({reason}): about {route.eta_min:.0f} min left")
            self.send_prealert(inc, reason="route update")
        return True

    # ------------------------------------------------------------------ emergency steps, each one entered by a person
    def new_incident_id(self) -> str:
        while True:
            iid = super().new_incident_id()
            if not self.audit.for_incident(iid):   # the audit trail is shared with demo runs
                return iid

    def _dispatch_vehicle(self, inc: Incident) -> None:
        idle = [v for v in self.vehicles.values() if v.status == "idle"]
        if not idle:
            self.note(inc, "No free ambulance. Assign one when it is ready")
            return
        v = min(idle, key=lambda v: (v.lat - inc.lat) ** 2 + ((v.lon - inc.lon) * 0.946) ** 2)
        self._assign_vehicle(inc, v, at_scene=False)

    def assign(self, inc: Incident, vid: str) -> None:
        v = self.vehicles[vid]
        if inc.vehicle_id:
            raise LiveError(f"{inc.vehicle_id} is already on this emergency")
        if v.status != "idle":
            raise LiveError(f"{vid} is busy")
        self._assign_vehicle(inc, v, at_scene=False)
        self.audit.append("dispatch", "vehicle.assigned", inc.id, {"vehicle": vid})

    def arrive_scene(self, inc: Incident, actor: str) -> None:
        if inc.status != "dispatched":
            raise LiveError("The ambulance is not on its way to a patient")
        v = self.vehicles[inc.vehicle_id]
        v.trip, v.status, inc.status = None, "on_scene", "on_scene"
        if not self.gps_fresh(v):
            v.lat, v.lon = inc.lat, inc.lon
        self.note(inc, f"{v.id} is with the patient")
        self.audit.append(actor, "arrived.scene", inc.id, {"vehicle": v.id})
        if inc.triage:
            self.decide(inc)

    def arrive_hospital(self, inc: Incident, actor: str) -> None:
        if inc.status != "transporting" or not inc.committed_hospital:
            raise LiveError("The ambulance is not on its way to a hospital")
        v, hid = self.vehicles[inc.vehicle_id], inc.committed_hospital
        h = self.pack.hospital(hid)
        v.trip, v.status, inc.status = None, "at_hospital", "at_hospital"
        v.lat, v.lon, v.in_geofence, inc.arrived_min = h.lat, h.lon, hid, self.now_min
        self.readiness.geofence_enter(hid, v.id, self.now_min)      # the wait at the door is measured from here
        self.note(inc, f"Arrived at {h.display_name}" + (" (from GPS)" if actor == "GPS" else ""))
        self.audit.append("system" if actor == "GPS" else actor, "arrived.hospital", inc.id, {"hospital": hid})
        self.hub.send(f"hospital:{hid}", {"type": "arrived", "incident": inc.id, "text": "Ambulance has arrived"})

    def _leave_door(self, inc: Incident, redirected: bool) -> float:
        v = self.vehicles[inc.vehicle_id]
        dwell = self.readiness.geofence_exit(inc.committed_hospital, v.id, self.now_min, redirected=redirected)
        v.in_geofence = None
        return dwell or 0.0

    def handover(self, inc: Incident, actor: str) -> None:
        if inc.status != "at_hospital":
            raise LiveError("Mark the ambulance as arrived at the hospital first")
        dwell = self._leave_door(inc, redirected=False)
        inc.treated_min, inc.status = self.now_min, "treated"
        self._record_outcome(inc, inc.committed_hospital, "accepted_fast" if dwell <= 15 else "accepted_slow")
        self.note(inc, f"Patient handed over after {dwell:.0f} min at the door "
                       f"({self.now_min - inc.created_min:.0f} min since the call)")
        self.audit.append(actor, "handover", inc.id, {"hospital": inc.committed_hospital, "wait_min": round(dwell, 1)})
        self._close(inc)
        self._free(inc)

    def refuse(self, inc: Incident, actor: str) -> None:
        if inc.status != "at_hospital":
            raise LiveError("Mark the ambulance as arrived at the hospital first")
        hid = inc.committed_hospital
        self._leave_door(inc, redirected=True)
        self._record_outcome(inc, hid, "refused")
        self.note(inc, f"Refused at {self.pack.hospital(hid).display_name}. Finding another hospital")
        self.audit.append(actor, "refused", inc.id, {"hospital": hid})
        inc.redirects += 1
        inc.pinned, inc.status = False, "transporting"
        if inc.override:
            inc.override["superseded"] = True
        if inc.backup and inc.backup != hid:
            alt, inc.backup = inc.backup, None
            self._commit(inc, alt, pinned=True, why="backup, after the refusal")
            self.recommend(inc)
            self.send_prealert(inc, reason="redirect after refusal")
        else:
            self.decide(inc, exclude={hid}, redirect=True)

    def cancel(self, inc: Incident, reason: str, actor: str) -> None:
        if inc.status in DONE:
            raise LiveError("This emergency is already closed")
        if inc.status == "at_hospital":
            self._leave_door(inc, redirected=False)
        if inc.prealert_hospital:
            self.hub.send(f"hospital:{inc.prealert_hospital}", {"type": "released", "incident": inc.id,
                                                               "text": "Emergency cancelled. No action needed"})
            inc.prealert_hospital = None
        inc.status, inc.outcome = "cancelled", "cancelled"
        self.note(inc, f"Cancelled: {reason}")
        self.audit.append(actor, "incident.cancelled", inc.id, {}, reason=reason)
        self._close(inc)
        self._free(inc)

    def _free(self, inc: Incident) -> None:
        v = self.vehicles.get(inc.vehicle_id) if inc.vehicle_id else None
        if v:
            v.trip, v.status, v.incident_id = None, "idle", None

    def decide(self, inc, exclude=None, redirect=False):
        try:
            return super().decide(inc, exclude=exclude, redirect=redirect)
        except RuntimeError as exc:
            inc.escalated = True
            self.note(inc, f"No suitable hospital found ({exc}). Choose one by hand")
            self.hub.send("dispatch", {"type": "escalation", "incident": inc.id,
                                       "text": f"{inc.id}: no suitable hospital found. Choose one by hand"})
            return {}

    # no police link and no SMS gateway are connected, so live mode must not pretend it used them
    def _request_corridor(self, inc) -> None: ...

    def _update_corridor(self, inc) -> None: ...

    def notify_family(self, inc) -> None: ...

    # ------------------------------------------------------------------ hospitals
    def hospital_status(self, hid: str, resources: dict, ts_min: float | None = None) -> None:
        ts = self.now_min if ts_min is None else ts_min
        self.reports[hid] = {"resources": resources, "ts_min": ts}
        self.hlive[hid].has_feed = True
        if "icu_beds_free" in resources:
            self.hlive[hid].icu_free = int(resources["icu_beds_free"])
        if "ventilators_free" in resources:
            self.hlive[hid].vent_free = int(resources["ventilators_free"])
        self.readiness.ingest_status_feed({"hospital_id": hid, "resources": resources}, ts)

    def status_info(self, hid: str) -> dict:
        rep = self.reports.get(hid)
        seen = [o.ts_min for (h, _, _), o in list(self.readiness.obs.items()) if h == hid]
        age = self.now_min - max(seen) if seen else None
        return {"status_known": age is not None and age <= STATUS_FRESH_MIN,
                "status_age_min": None if age is None else round(age, 1),
                "reported": rep["resources"] if rep else None,
                "reported_age_min": round(self.now_min - rep["ts_min"], 1) if rep else None}

    # ------------------------------------------------------------------ output
    def vehicle_public(self, v: Vehicle) -> dict:
        return {**v.public(), "gps_age_min": None if v.gps_min is None else round(self.now_min - v.gps_min, 1),
                "gps_live": self.gps_fresh(v)}

    def snapshot(self) -> dict:
        s = super().snapshot()
        for h in s["hospitals"]:
            h.update(self.status_info(h["id"]))
        s["vehicles"] = [self.vehicle_public(v) for v in list(self.vehicles.values())]
        s["modelled"] = ["road travel times", "hospital names, departments and bed counts"]
        return s

    # ------------------------------------------------------------------ keep entries across restarts
    def _iso(self, m: float | None) -> str | None:
        return None if m is None else (self.start_dt + timedelta(minutes=m)).isoformat()

    def _min(self, iso: str | None) -> float | None:
        return None if iso is None else (datetime.fromisoformat(iso) - self.start_dt) / timedelta(minutes=1)

    TIMES = ("created_min", "treated_min", "arrived_min")

    def dump(self) -> dict:
        incs = []
        for i in list(self.incidents.values())[-KEEP_INCIDENTS:]:
            d = asdict(i)
            d["rec_snapshot"] = None          # already in the audit trail
            d["allowed"] = sorted(i.allowed) if i.allowed is not None else None
            for k in self.TIMES:
                d[k] = self._iso(d[k])
            incs.append(d)
        return {"rain": self.rain, "floods": sorted(self.active_floods), "incidents": incs,
                "check_seq": getattr(self, "readychecks_seq", None),
                "vehicles": [{"id": v.id, "crew_id": v.crew_id, "base": v.base, "lat": v.lat, "lon": v.lon,
                              "status": v.status, "incident_id": v.incident_id, "gps": self._iso(v.gps_min)}
                             for v in list(self.vehicles.values())],
                "reports": {h: {"resources": r["resources"], "ts": self._iso(r["ts_min"])}
                            for h, r in self.reports.items()},
                "reliability": {h: [r.alpha, r.beta] for h, r in self.readiness.reliability.items()}}

    def save(self) -> None:
        if self.db is None:
            return
        data = json.dumps(self.dump(), default=str, sort_keys=True)
        if data == self._saved:
            return
        try:
            self.db.execute("INSERT INTO live_state (id, data) VALUES (1, %s) "
                            "ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data, saved_at=now()", (data,))
            self._saved = data
        except Exception as exc:
            log.error("live state NOT saved: %s", exc)

    def load(self) -> None:
        if self.db is None:
            return
        rows = self.db.execute("SELECT data FROM live_state WHERE id=1")
        if rows:
            self.restore(rows[0][0])

    def restore(self, d: dict) -> None:
        from ..services import readycheck
        self.rain, self.active_floods = bool(d["rain"]), set(d["floods"])
        if d.get("check_seq"):
            self.readychecks_seq = d["check_seq"]
        for h, (a, b) in d["reliability"].items():
            if h in self.readiness.reliability:
                self.readiness.reliability[h] = Reliability(a, b)
        for h, r in d["reports"].items():
            if h in self.hlive:
                self.hospital_status(h, r["resources"], self._min(r["ts"]))
        for x in d["vehicles"]:
            self.vehicles[x["id"]] = Vehicle(x["id"], x["crew_id"], tuple(x["base"]), x["lat"], x["lon"], x["status"],
                                             incident_id=x["incident_id"], simulated=False, gps_min=self._min(x["gps"]))
        for x in d["incidents"]:
            x = {**x, **{k: self._min(x[k]) for k in self.TIMES}}
            x["allowed"] = set(x["allowed"]) if x["allowed"] is not None else None
            inc = self.incidents[x["id"]] = Incident(**x)
            v = self.vehicles.get(inc.vehicle_id) if inc.vehicle_id else None
            if inc.status in DONE or not v:
                continue
            if inc.status == "dispatched":
                self.start_trip(v, (inc.lat, inc.lon), "scene")
            elif inc.status == "at_hospital":
                v.in_geofence = inc.committed_hospital
                self.readiness.geofence_enter(inc.committed_hospital, v.id, inc.arrived_min or 0.0)
            elif inc.status == "transporting":
                h = self.pack.hospital(inc.committed_hospital)
                self.start_trip(v, (h.lat, h.lon), "hospital", h.id)
                if inc.pinned:
                    self.env.process(readycheck._prealert_updates(self, inc))
                else:                                  # the check was cut off: ask again
                    self.env.process(readycheck.run(self, inc))
        log.info("live state restored: %d ambulances, %d emergencies", len(self.vehicles), len(self.incidents))
