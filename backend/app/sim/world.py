"""The live simulated city (M3): a SimPy environment (time unit = minutes) advanced by an asyncio ticker.

Owns the fleet, simulated hospitals, incidents and the decision services (matching, Ready-Check,
pre-alert, corridor). Every value it produces is SIMULATED and labelled as such.
"""
from __future__ import annotations

import logging
import math
import random
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import simpy

from ..matching.engine import MatchingEngine
from ..readiness.fusion import ReadinessModel
from ..routing.service import Route, TrafficContext

log = logging.getLogger("readyroute.sim")

RES_UNITS = {"cath_lab": "cath_labs", "ct": "ct_scanners", "ot": "ots"}
SERVICE_MIN = {"cath_lab": 60.0, "ct": 15.0, "ot": 75.0, "icu_bed": 240.0, "er_bay": 10.0}
CONDITION_VITALS = {
    "STEMI": dict(hr=(95, 125), sbp=(85, 110), spo2=(91, 96), gcs=(14, 15), rr=(18, 26)),
    "Stroke": dict(hr=(70, 100), sbp=(150, 200), spo2=(94, 98), gcs=(9, 14), rr=(14, 20)),
    "MajorTrauma": dict(hr=(110, 140), sbp=(75, 100), spo2=(88, 95), gcs=(8, 14), rr=(22, 32)),
    "Obstetric": dict(hr=(100, 130), sbp=(80, 105), spo2=(94, 98), gcs=(15, 15), rr=(18, 24)),
    "RespiratoryFailure": dict(hr=(105, 130), sbp=(100, 140), spo2=(78, 88), gcs=(12, 15), rr=(28, 38)),
    "Other": dict(hr=(80, 110), sbp=(100, 140), spo2=(94, 99), gcs=(15, 15), rr=(14, 20)),
}


@dataclass
class Trip:
    route: Route
    t0: float
    factor: float               # realised / expected travel time (lognormal draw)
    kind: str                   # scene | hospital | base
    hospital_id: str | None = None

    def progress(self, now: float) -> float:
        dur = max(1e-6, self.route.eta_min * self.factor)
        return min(1.0, (now - self.t0) / dur)

    def position(self, now: float) -> tuple[float, float]:
        r = self.route
        if not r.coords:
            return r.dest
        target = self.progress(now) * r.eta_min
        cum = r.cum_time_min
        for k in range(1, len(cum)):
            if cum[k] >= target:
                span = cum[k] - cum[k - 1]
                f = 0.0 if span <= 0 else (target - cum[k - 1]) / span
                a, b = r.coords[k - 1], r.coords[k]
                return (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))
        return r.coords[-1]

    def remaining_expected(self, now: float) -> float:
        return max(0.0, self.route.eta_min * self.factor - (now - self.t0))


@dataclass
class Vehicle:
    id: str
    crew_id: str
    base: tuple[float, float]
    lat: float
    lon: float
    status: str = "idle"          # idle | to_scene | on_scene | to_hospital | at_hospital | returning
    trip: Trip | None = None
    incident_id: str | None = None
    in_geofence: str | None = None
    background: bool = False
    simulated: bool = True
    gps_min: float | None = None  # last real GPS fix (live mode only)

    def public(self) -> dict:
        return {"id": self.id, "crew_id": self.crew_id, "lat": round(self.lat, 6), "lon": round(self.lon, 6),
                "status": self.status, "incident": self.incident_id,
                "dest": self.trip.hospital_id if self.trip and self.trip.kind == "hospital" else None,
                "in_geofence": self.in_geofence, "simulated": self.simulated}


@dataclass
class HospLive:
    id: str
    units: dict[str, list[float]]
    icu_free: int
    vent_free: int
    has_feed: bool
    mode: str = "auto"            # auto | manual | script
    script: list = field(default_factory=list)
    blood_ok: bool = True


@dataclass
class Incident:
    id: str
    lat: float
    lon: float
    created_min: float
    condition: str = "Other"
    priority: str = "P3"
    triage: dict | None = None
    vehicle_id: str | None = None
    status: str = "awaiting_ambulance"
    committed_hospital: str | None = None
    backup: str | None = None
    pinned: bool = False
    recommendation: dict | None = None
    rec_snapshot: dict | None = None
    readycheck: dict | None = None
    escalated: bool = False
    override: dict | None = None
    prealert_hospital: str | None = None
    prealert: dict | None = None
    family_token: str | None = None
    corridor: dict | None = None
    redirects: int = 0
    treated_min: float | None = None
    outcome: str | None = None
    source: str = "crew_app"
    timeline: list = field(default_factory=list)
    allowed: set | None = None     # restrict assignment to these hospitals (Ready-Check acceptors)
    released: list = field(default_factory=list)
    simulated: bool = True
    reported_condition: str | None = None   # what the caller said; the crew confirms it at the patient
    place: str | None = None                # landmark typed by dispatch
    arrived_min: float | None = None

    def public(self, world) -> dict:
        h = self.committed_hospital
        v = world.vehicles.get(self.vehicle_id) if self.vehicle_id else None
        if v and v.incident_id != self.id:
            v = None                    # the ambulance has moved on to another patient
        eta = scene_eta = None
        if v and v.trip and v.trip.kind == "hospital":
            eta = round(v.trip.remaining_expected(world.now_min), 1)
        elif v and v.trip and v.trip.kind == "scene":
            scene_eta = round(v.trip.remaining_expected(world.now_min), 1)
        return {"id": self.id, "condition": self.condition, "priority": self.priority, "status": self.status,
                "lat": self.lat, "lon": self.lon, "vehicle": self.vehicle_id, "hospital": h,
                "hospital_name": world.pack.hospital(h).display_name if h else None,
                "backup": self.backup, "backup_name": world.pack.hospital(self.backup).display_name if self.backup else None,
                "pinned": self.pinned, "escalated": self.escalated, "eta_min": eta,
                "created": world.fmt(self.created_min), "readycheck": self.readycheck,
                "recommendation": self.recommendation, "override": self.override,
                "triage": self.triage, "redirects": self.redirects, "outcome": self.outcome,
                "call_to_treatment_min": round(self.treated_min - self.created_min, 1) if self.treated_min else None,
                "corridor": self.corridor, "timeline": self.timeline[-30:], "source": self.source,
                "reported_condition": self.reported_condition, "place": self.place, "scene_eta_min": scene_eta,
                "simulated": self.simulated}


class World:
    mode = "demo"
    simulated = True

    def __init__(self, pack, routing, bus, hub, audit, vault, db=None, seed: int = 42):
        self.pack, self.routing, self.bus, self.hub, self.audit, self.vault, self.db = \
            pack, routing, bus, hub, audit, vault, db
        self.seed = seed
        self.readiness = ReadinessModel(pack, simulated=self.simulated)
        self.engine = MatchingEngine(pack, routing, self.readiness)
        self.speed = 1.0
        self.paused = False
        self.auto_emergencies = True
        self.demo: dict = {}
        self.reset()

    # ------------------------------------------------------------------ setup
    def reset(self, start: datetime | None = None, rain: bool | None = None, auto_emergencies: bool = True,
              seed: int | None = None) -> None:
        sim = self.pack.cfg("simulation", default={})
        self.start_dt = start or datetime.fromisoformat(sim.get("default_start", "2026-07-14T18:40:00"))
        self.rain = sim.get("default_rain", False) if rain is None else rain
        self.rng = random.Random(self.seed if seed is None else seed)
        self.env = simpy.Environment()
        self.active_floods: set[str] = set()
        self.readiness = ReadinessModel(self.pack, simulated=self.simulated)
        self.engine = MatchingEngine(self.pack, self.routing, self.readiness)
        self.incidents: dict[str, Incident] = {}
        self.readychecks: dict[str, dict] = {}
        self.auto_emergencies = auto_emergencies
        self.demo = {}
        self._init_fleet()
        self._init_hospitals()
        self.last_assignment: dict = {}
        self.env.process(self._fleet_proc())
        self.env.process(self._resolve_proc())
        self.env.process(self._emergency_proc())
        self.env.process(self._housekeeping_proc())
        for h in self.pack.hospitals:
            self.env.process(self._hospital_proc(h.id))
        self.bus.publish("incident", {"type": "sim.reset", "ts": self.now_dt.isoformat(), "rain": self.rain})

    def _init_fleet(self) -> None:
        wards = sorted(self.pack.wards.get("wards", []), key=lambda w: -w["weight"])
        n = int(self.pack.cfg("fleet", "size", default=15))
        self.vehicles: dict[str, Vehicle] = {}
        for i in range(n):
            w = wards[i % len(wards)]
            lat, lon = self._jitter(w["at"][0], w["at"][1], 400)
            vid = f"AMB-{i + 1:02d}"
            self.vehicles[vid] = Vehicle(vid, f"C-{2200 + i + 1}", (lat, lon), lat, lon)

    def _init_hospitals(self) -> None:
        self.hlive: dict[str, HospLive] = {}
        for i, h in enumerate(self.pack.hospitals):
            units = {r: [0.0] * int(h.capacity.get(k, 0)) for r, k in RES_UNITS.items() if h.capacity.get(k, 0)}
            has_feed = h.tier != "basic" and (i % 3 != 2)
            self.hlive[h.id] = HospLive(h.id, units, max(0, h.capacity.get("icu_beds", 4) - self.rng.randint(1, 4)),
                                        max(0, h.capacity.get("ventilators", 2) - self.rng.randint(0, 2)), has_feed)

    # ------------------------------------------------------------------ time
    @property
    def now_min(self) -> float:
        return float(self.env.now)

    @property
    def now_dt(self) -> datetime:
        return self.start_dt + timedelta(minutes=self.env.now)

    def fmt(self, m: float) -> str:
        return (self.start_dt + timedelta(minutes=m)).strftime("%H:%M:%S")

    @property
    def ctx(self) -> TrafficContext:
        return TrafficContext(self.now_dt, self.rain, frozenset(self.active_floods))

    def event_load(self) -> float:
        d = self.now_dt
        f = 1.0
        for ev in self.pack.events.get("events", []):
            if ev.get("month") == d.month and d.day in ev.get("days", []):
                f = max(f, float(ev.get("er_load_factor", 1.0)))
        return f

    def tick(self, real_s: float) -> None:
        if not self.paused:
            self.advance(real_s * self.speed / 60.0)

    def advance(self, sim_minutes: float) -> None:
        if sim_minutes > 0:
            self.env.run(until=self.env.now + sim_minutes)

    # ------------------------------------------------------------------ helpers
    def _jitter(self, lat, lon, meters):
        r = meters * math.sqrt(self.rng.random())
        a = self.rng.random() * 2 * math.pi
        return (lat + r * math.sin(a) / 111320, lon + r * math.cos(a) / (111320 * math.cos(math.radians(lat))))

    def note(self, inc: Incident, text: str) -> None:
        inc.timeline.append({"t": self.fmt(self.now_min), "text": text})
        self.hub.send("dispatch", {"type": "timeline", "incident": inc.id, "t": self.fmt(self.now_min), "text": text})

    def incident_label(self, iid: str | None) -> str:
        if not iid or iid not in self.incidents:
            return "another patient"
        i = self.incidents[iid]
        return f"{i.id} ({i.condition})"

    def new_incident_id(self) -> str:
        while True:
            iid = "#" + secrets.token_hex(2).upper()
            if iid not in self.incidents:
                return iid

    def incident_origin(self, inc: Incident) -> tuple[float, float]:
        v = self.vehicles.get(inc.vehicle_id) if inc.vehicle_id else None
        if v and v.status in ("on_scene", "to_hospital"):
            return (v.lat, v.lon)
        return (inc.lat, inc.lon)

    def assignable_incidents(self) -> list[Incident]:
        return [i for i in self.incidents.values() if i.triage and i.status in ("on_scene", "transporting")]

    def capacity_snapshot(self):
        cap, svc = {}, {}
        for h in self.pack.hospitals:
            hl = self.hlive[h.id]
            for r, units in hl.units.items():
                cap[(h.id, r)] = len(units)
                svc[(h.id, r)] = h.base_service_min.get("cath_case", SERVICE_MIN[r]) if r == "cath_lab" else SERVICE_MIN[r]
            cap[(h.id, "icu_bed")] = hl.icu_free
            svc[(h.id, "icu_bed")] = SERVICE_MIN["icu_bed"] / 4
        return cap, svc

    def unit_wait(self, hid: str, resource: str) -> float:
        hl = self.hlive[hid]
        if resource in hl.units and hl.units[resource]:
            return max(0.0, min(hl.units[resource]) - self.now_min)
        if resource == "icu_bed":
            return 0.0 if hl.icu_free > 0 else 45.0
        if resource == "er_bay":
            return 0.0
        return 0.0

    # ------------------------------------------------------------------ routing
    def start_trip(self, v: Vehicle, dest: tuple[float, float], kind: str, hospital_id: str | None = None) -> Trip | None:
        route = self.routing.route((v.lat, v.lon), dest, self.ctx)
        if route is None:
            log.warning("%s: no route to %s (flooding?)", v.id, dest)
            return None
        sigma = 0.18 if not self.rain else 0.24
        factor = math.exp(self.rng.gauss(-sigma * sigma / 2, sigma))
        v.trip = Trip(route, self.now_min, factor, kind, hospital_id)
        return v.trip

    def reroute(self, v: Vehicle, reason: str) -> bool:
        if not v.trip:
            return False
        old = v.trip
        route = self.routing.continue_route(old.route, old.progress(self.now_min) * old.route.eta_min, self.ctx)
        if route is None:
            return False
        new = v.trip = Trip(route, self.now_min, old.factor, old.kind, old.hospital_id)
        if v.incident_id and v.incident_id in self.incidents:
            inc = self.incidents[v.incident_id]
            self.note(inc, f"Route updated ({reason}): ETA {new.route.eta_min * new.factor:.0f} min")
            self.send_prealert(inc, reason="route update")
            self._update_corridor(inc)
        self.bus.publish("recommendation", {"type": "reroute", "vehicle": v.id, "reason": reason,
                                            "eta_min": round(new.route.eta_min, 1), "ts": self.now_dt.isoformat()})
        return True

    # ------------------------------------------------------------------ processes
    def _fleet_proc(self):
        step = float(self.pack.cfg("fleet", "gps_interval_s", default=5)) / 60.0
        idle_every = int(round(float(self.pack.cfg("fleet", "idle_gps_interval_s", default=30)) / 60.0 / step))
        n = 0
        while True:
            yield self.env.timeout(step)
            n += 1
            for v in self.vehicles.values():
                self._move(v)
                if v.status != "idle" or n % max(1, idle_every) == 0:
                    self.bus.publish("gps", {"vehicle": v.id, "lat": round(v.lat, 6), "lon": round(v.lon, 6),
                                             "ts": self.now_dt.isoformat(), "status": v.status,
                                             "incident": v.incident_id})
                    self._geofence(v)
            if n % 12 == 0:  # once a sim-minute: ETA drift check
                for v in self.vehicles.values():
                    self._drift_check(v)

    def _move(self, v: Vehicle) -> None:
        if not v.trip:
            return
        v.lat, v.lon = v.trip.position(self.now_min)
        if v.trip.progress(self.now_min) >= 1.0:
            trip, v.trip = v.trip, None
            v.lat, v.lon = trip.route.dest
            self._arrived(v, trip)

    def _geofence(self, v: Vehicle) -> None:
        h = self.pack.hospital_at(v.lat, v.lon)
        hid = h.id if h else None
        if hid == v.in_geofence:
            return
        if v.in_geofence:
            redirected = bool(v.incident_id and v.trip and v.trip.kind == "hospital" and v.trip.hospital_id != v.in_geofence)
            dwell = self.readiness.geofence_exit(v.in_geofence, v.id, self.now_min, redirected=redirected)
            self.bus.publish("gps", {"type": "geofence.exit", "vehicle": v.id, "hospital": v.in_geofence,
                                     "dwell_min": dwell, "redirected": redirected, "ts": self.now_dt.isoformat()})
        if hid:
            self.readiness.geofence_enter(hid, v.id, self.now_min)
            self.bus.publish("gps", {"type": "geofence.enter", "vehicle": v.id, "hospital": hid,
                                     "ts": self.now_dt.isoformat()})
        v.in_geofence = hid

    def _drift_check(self, v: Vehicle) -> None:
        if not v.trip or v.trip.kind != "hospital":
            return
        limit = float(self.pack.cfg("ready_check", "eta_drift_reroute_min", default=2))
        fresh = self.routing.continue_route(v.trip.route, v.trip.progress(self.now_min) * v.trip.route.eta_min, self.ctx)
        if fresh is None:
            return
        planned = v.trip.route.eta_min * (1.0 - v.trip.progress(self.now_min))   # plan's remaining mean
        if abs(fresh.eta_min - planned) > limit:
            self.reroute(v, "ETA drift > %g min" % limit)

    def _resolve_proc(self):
        every = float(self.pack.cfg("matching", "resolve_interval_s", default=30)) / 60.0
        while True:
            yield self.env.timeout(every)
            self.resolve(reason="periodic")

    def _housekeeping_proc(self):
        while True:
            yield self.env.timeout(1.0)
            inbound: dict[str, dict] = {h.id: {} for h in self.pack.hospitals}
            for v in self.vehicles.values():
                if v.trip and v.trip.kind == "hospital":
                    inbound[v.trip.hospital_id][v.id] = v.trip.remaining_expected(self.now_min)
            for hid, d in inbound.items():
                self.readiness.set_inbound(hid, d)
            try:
                self.vault.purge(self.now_dt.isoformat())
            except Exception as exc:  # vault must never stop the city
                log.warning("vault purge failed: %s", exc)

    def _emergency_proc(self):
        rate = float(self.pack.cfg("simulation", "emergencies_per_hour", default=12))
        prof = self.pack.wards.get("hourly_profile", [1.0] * 24)
        while True:
            lam = rate * prof[self.now_dt.hour] / 60.0
            yield self.env.timeout(self.rng.expovariate(max(lam, 1e-3)))
            if self.auto_emergencies:
                self.random_emergency()

    def _hospital_proc(self, hid: str):
        """Walk-in / non-ambulance load (cath-lab busy/free cycles, CT, OT), ICU drift, status feed."""
        h = self.pack.hospital(hid)
        hl = self.hlive[hid]
        rates = {"cath_lab": 1 / 110, "ct": 1 / 30, "ot": 1 / 150}
        nxt = {r: self.rng.expovariate(rates[r]) for r in hl.units}
        feed_at = self.rng.uniform(0, 10)
        while True:
            yield self.env.timeout(1.0)
            now = self.now_min
            if hl.mode == "script":
                continue
            for r in hl.units:
                if now >= nxt[r]:
                    nxt[r] = now + self.rng.expovariate(rates[r])
                    k = min(range(len(hl.units[r])), key=lambda j: hl.units[r][j])
                    if hl.units[r][k] - now < 20:
                        svc = h.base_service_min.get("cath_case", 60) if r == "cath_lab" else SERVICE_MIN[r]
                        hl.units[r][k] = max(hl.units[r][k], now) + self.rng.uniform(0.7, 1.3) * svc
            if int(now) % 15 == 0:
                hl.icu_free = max(0, min(h.capacity.get("icu_beds", 4), hl.icu_free + self.rng.choice([-1, 0, 0, 1])))
                hl.vent_free = max(0, min(h.capacity.get("ventilators", 2), hl.vent_free + self.rng.choice([-1, 0, 1])))
            if hl.has_feed and now >= feed_at:
                feed_at = now + self.rng.uniform(8, 14)
                self.publish_status_feed(hid)

    def publish_status_feed(self, hid: str) -> dict:
        h = self.pack.hospital(hid)
        hl = self.hlive[hid]
        res: dict = {"icu_beds_free": hl.icu_free, "ventilators_free": hl.vent_free}
        for r in hl.units:
            w = self.unit_wait(hid, r)
            res[r] = {"status": "available"} if w < 0.5 else {"status": "busy", "ready_in_min": round(w)}
        res["specialists_on_call"] = [s for s in h.specialists if self.rng.random() > 0.08]
        if "blood_bank" in h.capabilities:
            res["blood"] = {"O+": "available" if hl.blood_ok else "low", "O-": "low", "source": "e-raktkosh"}
        feed = {"hospital_id": hid, "ts": self.now_dt.isoformat(), "source": "status_app", "resources": res,
                "simulated": True}
        self.readiness.ingest_status_feed(feed, self.now_min)
        self.bus.publish("hospital_status", feed)
        return feed

    # ------------------------------------------------------------------ incidents
    def random_emergency(self, condition: str | None = None) -> Incident:
        wards = self.pack.wards["wards"]
        w = self.rng.choices(wards, weights=[x["weight"] for x in wards])[0]
        lat, lon = self._jitter(w["at"][0], w["at"][1], float(self.pack.wards.get("jitter_m", 1000)))
        mix = self.pack.wards["condition_mix"]
        condition = condition or self.rng.choices(list(mix), weights=list(mix.values()))[0]
        inc = self.create_incident(lat, lon, None, source="sim_generator", condition_hint=condition)
        return inc

    def synth_triage(self, condition: str) -> dict:
        v = CONDITION_VITALS[condition]
        r = self.rng
        lo = 20 if condition == "Obstetric" else 35
        age = r.randint(lo, 40 if condition == "Obstetric" else 85)
        sbp = r.randint(*v["sbp"])
        return {"condition": condition, "age_band": f"{age // 5 * 5}-{age // 5 * 5 + 5}",
                "sex": "F" if condition == "Obstetric" else r.choice(["M", "F"]),
                "vitals": {"hr": r.randint(*v["hr"]), "bp": f"{sbp}/{int(sbp * 0.65)}", "spo2": r.randint(*v["spo2"]),
                           "gcs": r.randint(*v["gcs"]), "rr": r.randint(*v["rr"])},
                "ecg": None, "interventions": [], "simulated": True}

    def create_incident(self, lat: float, lon: float, triage: dict | None, vehicle_id: str | None = None,
                        family_contact: dict | None = None, source: str = "crew_app", incident_id: str | None = None,
                        condition_hint: str | None = None, at_scene: bool = True,
                        place: str | None = None) -> Incident:
        iid = incident_id or self.new_incident_id()
        inc = Incident(iid, lat, lon, self.now_min, source=source, simulated=self.simulated, place=place)
        if not self.simulated:
            inc.reported_condition = condition_hint
        inc._hint = condition_hint  # type: ignore[attr-defined]
        self.incidents[iid] = inc
        self.note(inc, f"Incident created ({source})")
        self.bus.publish("incident", {"type": "incident.created", "incident": iid, "lat": lat, "lon": lon,
                                      "source": source, "ts": self.now_dt.isoformat()})
        actor = {"crew_app": f"crew:{vehicle_id or '?'}", "dispatch": "dispatch"}.get(source, "system")
        self.audit.append(actor, "incident.created", iid,
                          {"lat": round(lat, 5), "lon": round(lon, 5), "source": source, "sim_time": self.now_dt.isoformat()})
        if family_contact and family_contact.get("phone"):
            token, otp = self.vault.store(iid, family_contact["phone"], family_contact.get("name"))
            inc.family_token = token
            inc._otp = otp  # type: ignore[attr-defined]  # kept only until the mock SMS is "sent"
        if vehicle_id and vehicle_id in self.vehicles:
            v = self.vehicles[vehicle_id]
            self._assign_vehicle(inc, v, at_scene=at_scene)
        else:
            self._dispatch_vehicle(inc)
        if triage:
            self.set_triage(inc, triage)
        return inc

    def _assign_vehicle(self, inc: Incident, v: Vehicle, at_scene: bool) -> None:
        inc.vehicle_id = v.id
        v.incident_id = inc.id
        if at_scene:
            v.trip = None
            v.lat, v.lon = inc.lat, inc.lon
            v.status = "on_scene"
            inc.status = "on_scene"
        else:
            self.start_trip(v, (inc.lat, inc.lon), "scene")
            v.status = "to_scene"
            inc.status = "dispatched"
            self.note(inc, f"{v.id} dispatched to scene")

    def _dispatch_vehicle(self, inc: Incident) -> None:
        idle = [v for v in self.vehicles.values() if v.status in ("idle", "returning") and not v.background]
        if not idle:
            self.note(inc, "No ambulance free: queued")

            def retry():
                yield self.env.timeout(1.0)
                if inc.vehicle_id is None:
                    self._dispatch_vehicle(inc)
            self.env.process(retry())
            return
        v = min(idle, key=lambda v: (v.lat - inc.lat) ** 2 + ((v.lon - inc.lon) * 0.946) ** 2)
        self._assign_vehicle(inc, v, at_scene=False)

    def set_triage(self, inc: Incident, triage: dict) -> None:
        first = inc.triage is None
        inc.triage = {**triage, "simulated": triage.get("simulated", self.simulated)}
        inc.condition = triage["condition"]
        inc.priority = self.pack.condition(inc.condition)["priority"]
        self.bus.publish("triage", {"type": "triage.created" if first else "triage.updated", "incident": inc.id,
                                    "condition": inc.condition, "priority": inc.priority,
                                    "ts": self.now_dt.isoformat()})
        self.audit.append(f"crew:{inc.vehicle_id}", "triage." + ("created" if first else "updated"), inc.id,
                          {"condition": inc.condition, "priority": inc.priority, "age_band": triage.get("age_band"),
                           "sex": triage.get("sex"), "vitals": triage.get("vitals")})
        self.note(inc, f"Triage: {inc.condition} ({inc.priority})")
        if first and inc.status == "on_scene":
            self.decide(inc)
        elif not first and inc.prealert_hospital:
            self.send_prealert(inc, reason="vitals/condition change")

    def _arrived(self, v: Vehicle, trip: Trip) -> None:
        inc = self.incidents.get(v.incident_id) if v.incident_id else None
        if trip.kind == "scene" and inc:
            v.status = "on_scene"
            inc.status = "on_scene"
            self.note(inc, f"{v.id} on scene")

            def scene():
                yield self.env.timeout(self.rng.uniform(5, 9))
                if inc.triage is None:
                    self.set_triage(inc, self.synth_triage(getattr(inc, "_hint", None) or "Other"))
            self.env.process(scene())
        elif trip.kind == "hospital" and inc:
            v.status = "at_hospital"
            inc.status = "at_hospital"
            self._geofence(v)
            self.note(inc, f"Arrived at {self.pack.hospital(trip.hospital_id).display_name}")
            self.env.process(self._handover(v, inc, trip.hospital_id))
        elif trip.kind == "base":
            v.status = "idle"

    def _handover(self, v: Vehicle, inc: Incident, hid: str):
        h = self.pack.hospital(hid)
        cond = self.pack.condition(inc.condition)
        res = cond.get("gating_resource", "er_bay")
        gps = self.readiness.gps_signal(hid, self.now_min) or {}
        wait = self.unit_wait(hid, res)
        accepted_rc = bool(inc.readycheck and hid in inc.readycheck.get("acceptors", []))
        overloaded = gps.get("long_dwellers", 0) >= 2
        p_refuse = 0.03 if accepted_rc else (0.55 if (wait > 30 or overloaded) else 0.08)
        if v.background:
            p_refuse = 0.0
        if self.demo.get("no_refusals"):
            p_refuse = 0.0
        if self.rng.random() < p_refuse:
            yield self.env.timeout(self.rng.uniform(3, 6))
            self._record_outcome(inc, hid, "refused")
            self.note(inc, f"Refused at {h.display_name}: redirecting")
            inc.redirects += 1
            alt = inc.backup if inc.backup and inc.backup != hid else None
            inc.pinned = False
            inc.status = "transporting"
            if alt:
                self._commit(inc, alt, pinned=True, why="redirect to pre-confirmed backup after refusal")
            else:
                inc.allowed = None
                self.decide(inc, exclude={hid}, redirect=True)
            return
        queue = len(self.readiness.gps[hid].current)
        handover = h.base_service_min.get("er_handover", 7) * (1 + 0.35 * max(0, queue - 1)) * self.rng.uniform(0.8, 1.3)
        start = self.now_min + handover
        units = self.hlive[hid].units.get(res)
        if units:
            k = min(range(len(units)), key=lambda j: units[j])
            start = max(start, units[k])
            svc = h.base_service_min.get("cath_case", 60) if res == "cath_lab" else SERVICE_MIN.get(res, 30)
            units[k] = start + svc
        elif res == "icu_bed":
            self.hlive[hid].icu_free = max(0, self.hlive[hid].icu_free - 1)
        inc.treated_min = start
        outcome = "accepted_fast" if start - self.now_min <= 15 else "accepted_slow"
        self._record_outcome(inc, hid, outcome)
        yield self.env.timeout(handover)
        inc.status = "treated"
        self.note(inc, f"Handover complete; treatment starts {self.fmt(start)} "
                       f"(call-to-treatment {start - inc.created_min:.0f} min)")
        self._close(inc)
        v.incident_id = None
        v.status = "returning"
        self.start_trip(v, v.base, "base")
        if v.trip is None:
            v.status = "idle"

    def _record_outcome(self, inc: Incident, hid: str, outcome: str) -> None:
        inc.outcome = outcome
        self.readiness.record_outcome(hid, outcome)
        self.bus.publish("outcome", {"incident": inc.id, "hospital": hid, "outcome": outcome,
                                     "reliability": self.readiness.reliability[hid].as_dict(),
                                     "ts": self.now_dt.isoformat()})
        self.audit.append("system", "arrival.outcome", inc.id, {"hospital": hid, "outcome": outcome,
                                                                "reliability": self.readiness.reliability[hid].as_dict()})
        if self.db is not None:
            try:
                self.db.execute("INSERT INTO arrival_outcomes (incident, hospital, outcome, sim_ts, simulated) "
                                "VALUES (%s,%s,%s,%s,%s)",
                                (inc.id, hid, outcome, self.now_dt.isoformat(), self.simulated))
            except Exception as exc:
                log.warning("outcome persist failed: %s", exc)

    def _close(self, inc: Incident) -> None:
        if inc.corridor:
            inc.corridor["status"] = "expired_on_arrival"
        if inc.prealert_hospital:
            self.hub.send(f"hospital:{inc.prealert_hospital}", {"type": "arrived", "incident": inc.id})
        keep = float(self.pack.cfg("pii", "retention_after_close_min", default=30))
        self.vault.schedule_delete(inc.id, (self.now_dt + timedelta(minutes=keep)).isoformat())
        self.audit.append("system", "incident.closed", inc.id,
                          {"hospital": inc.committed_hospital, "outcome": inc.outcome,
                           "call_to_treatment_min": round(inc.treated_min - inc.created_min, 1) if inc.treated_min else None})
        if self.db is not None:
            try:
                self.db.execute("""INSERT INTO incidents (id, condition, priority, location, sim_created, status, hospital,
                                   outcome, call_to_treatment_min, simulated)
                                   VALUES (%s,%s,%s, ST_GeogFromText(%s),%s,%s,%s,%s,%s,%s)
                                   ON CONFLICT (id) DO UPDATE SET status=EXCLUDED.status, outcome=EXCLUDED.outcome""",
                                (inc.id, inc.condition, inc.priority, f"POINT({inc.lon} {inc.lat})", self.fmt(inc.created_min),
                                 "closed", inc.committed_hospital, inc.outcome,
                                 (inc.treated_min - inc.created_min) if inc.treated_min else None, self.simulated))
            except Exception as exc:
                log.warning("incident persist failed: %s", exc)

    # ------------------------------------------------------------------ decisions
    def decide(self, inc: Incident, exclude: set | None = None, redirect: bool = False) -> dict:
        """Recommendation (< 3 s, ambulance departs at once) then Ready-Check in parallel."""
        from ..services import readycheck
        if exclude:
            inc.allowed = {h.id for h in self.pack.hospitals} - set(exclude)
        rec, snap = self.recommend(inc)
        self._commit(inc, rec["primary"], pinned=False, why="initial recommendation")
        inc.backup = rec.get("backup")
        if inc.priority == "P1":
            self._request_corridor(inc)
        self.env.process(readycheck.run(self, inc))
        return rec

    def recommend(self, inc: Incident) -> tuple[dict, dict]:
        rec, snap = self.engine.recommend(self, inc)
        d = {**rec.model_dump(), "simulated": self.simulated}
        if inc.pinned:
            d["status"] = "overridden" if inc.override else "confirmed"
        elif inc.escalated:
            d["status"] = "escalated"
        inc.recommendation, inc.rec_snapshot = d, snap
        self.audit.append("system", "recommendation", inc.id, {"recommendation": d, "input_snapshot": snap})
        self.bus.publish("recommendation", {"incident": inc.id, "primary": d["primary"], "backup": d["backup"],
                                            "t_eff": d["t_eff"], "confidence": d["confidence"],
                                            "computed_ms": d["computed_ms"], "ts": self.now_dt.isoformat()})
        return d, snap

    def _commit(self, inc: Incident, hid: str, pinned: bool, why: str) -> None:
        prev = inc.committed_hospital
        inc.committed_hospital = hid
        inc.pinned = pinned
        v = self.vehicles.get(inc.vehicle_id) if inc.vehicle_id else None
        if v and (prev != hid or not v.trip or v.trip.kind != "hospital"):
            h = self.pack.hospital(hid)
            self.start_trip(v, (h.lat, h.lon), "hospital", hid)
            v.status = "to_hospital"
            inc.status = "transporting"
            self.note(inc, f"Heading to {h.display_name} ({why})")
            if prev and prev != hid and inc.prealert_hospital == prev:
                self.hub.send(f"hospital:{prev}", {"type": "released", "incident": inc.id,
                                                    "text": "Incoming patient re-assigned. Hold released."})
                inc.prealert_hospital = None
            self.hub.send(f"crew:{v.id}", {"type": "destination", "incident": inc.id, "hospital": hid})
            self._update_corridor(inc)

    def resolve(self, reason: str = "event") -> dict:
        if not self.assignable_incidents():
            return {}
        try:
            assignment, meta, _ = self.engine.solve_city(self)
        except Exception as exc:
            log.exception("city-wide solve failed: %s", exc)
            return {}
        self.last_assignment = {"assignment": assignment, **meta, "reason": reason, "ts": self.fmt(self.now_min)}
        for iid, hid in assignment.items():
            inc = self.incidents[iid]
            if inc.pinned or inc.status != "transporting" or inc.committed_hospital == hid:
                continue
            old = inc.committed_hospital
            self.audit.append("system", "reassign", iid, {"from": old, "to": hid, "reason": reason, "solver": meta})
            self._commit(inc, hid, pinned=False, why=f"city-wide re-assignment ({reason})")
            self.recommend(inc)
        return self.last_assignment

    # ------------------------------------------------------------------ pre-alert / family / corridor
    def send_prealert(self, inc: Incident, reason: str = "update") -> dict | None:
        from ..services.prealert import build_prealert
        hid = inc.committed_hospital
        if not hid or not inc.pinned or inc.status not in ("transporting", "at_hospital"):
            return None
        pkt = build_prealert(self, inc)
        first = inc.prealert_hospital != hid
        inc.prealert_hospital, inc.prealert = hid, pkt
        self.hub.send(f"hospital:{hid}", {"type": "prealert", "first": first, "reason": reason, "packet": pkt})
        self.bus.publish("prealert", {**pkt, "hospital": hid, "reason": reason})
        if first:
            self.audit.append("system", "prealert.sent", inc.id, {"hospital": hid, "eta": pkt["eta"],
                                                                  "eta_p90_min": pkt["eta_p90_min"]})
        return pkt

    def notify_family(self, inc: Incident) -> None:
        if not inc.family_token or not inc.committed_hospital:
            return
        h = self.pack.hospital(inc.committed_hospital)
        v = self.vehicles.get(inc.vehicle_id)
        eta = self.now_dt + timedelta(minutes=v.trip.remaining_expected(self.now_min) if v and v.trip else 0)
        try:
            phone = self.vault.phone_for_sms(inc.id)
        except Exception:
            phone = None
        masked = (phone[:3] + "•••••" + phone[-2:]) if phone else "unknown"
        otp = getattr(inc, "_otp", None)
        log.warning("MOCK SMS to %s: Your family member is being taken to %s. Expected arrival %s. "
                    "Track (OTP needed): /family/%s  OTP: %s", masked, h.display_name, eta.strftime("%H:%M"),
                    inc.family_token, otp)
        self.audit.append("notification", "family.sms", inc.id, {"hospital": h.id, "channel": "mock-sms"})
        self.demo.setdefault("family", {})[inc.id] = {"token": inc.family_token, "otp": otp}

    def _request_corridor(self, inc: Incident) -> None:
        from ..services.corridor import request_corridor
        request_corridor(self, inc)

    def _update_corridor(self, inc: Incident) -> None:
        if inc.corridor and inc.corridor.get("status") == "active":
            from ..services.corridor import request_corridor
            request_corridor(self, inc, update=True)

    # ------------------------------------------------------------------ external actions
    def set_flood(self, hid: str, active: bool, source: str = "dispatch") -> dict:
        hs = self.pack.hotspot(hid)
        changed = (hs.id in self.active_floods) != active
        (self.active_floods.add if active else self.active_floods.discard)(hs.id)
        if changed:
            self.bus.publish("flood", {"hotspot": hs.id, "name": hs.name, "active": active, "source": source,
                                       "ts": self.now_dt.isoformat()})
            self.audit.append(source, "flood." + ("activated" if active else "cleared"), None,
                              {"hotspot": hs.id, "name": hs.name})
            self.engine.matrix.get(self.ctx)
            for v in list(self.vehicles.values()):
                if v.trip and v.trip.kind in ("hospital", "scene"):
                    self.reroute(v, f"{hs.name} {'flooded' if active else 'reopened'}")
            self.resolve(reason=f"flood {'on' if active else 'off'}: {hs.name}")
            for inc in self.assignable_incidents():
                self.recommend(inc)
        return {"hotspot": hs.id, "active": active}

    def override(self, inc: Incident, hid: str, reason: str, actor: str, note: str | None = None) -> dict:
        prev = inc.committed_hospital
        before = inc.recommendation
        inc.override = {"from": prev, "to": hid, "reason": reason, "actor": actor, "note": note,
                        "at": self.fmt(self.now_min)}
        inc.allowed = None
        self._commit(inc, hid, pinned=True, why=f"override by {actor}: {reason}")
        if inc.backup == hid:
            inc.backup = prev
        rec, snap = self.recommend(inc)
        self.audit.append(actor, "override", inc.id, {"from": prev, "to": hid, "system_recommendation": before,
                                                      "after": rec, "note": note}, reason=reason)
        self.send_prealert(inc, reason="override")
        self.notify_family(inc)
        self.resolve(reason="override")
        return rec

    def snapshot(self) -> dict:
        hospitals = []
        for h in self.pack.hospitals:
            res = "cath_lab" if h.has("cath_lab_24x7") else ("ct" if h.has("ct") else "er_bay")
            est = self.readiness.estimate(h.id, res, self.now_min, self.now_dt, self.rain, event_load=self.event_load())
            gps = self.readiness.gps_signal(h.id, self.now_min) or {}
            hospitals.append({"id": h.id, "name": h.display_name, "lat": h.lat, "lon": h.lon, "tier": h.tier,
                              "capabilities": h.capabilities, "resource": res,
                              "readiness": round(est.readiness, 2), "confidence": round(est.confidence, 2),
                              "t_ready_min": round(est.t_ready_min, 1), "er_wait_min": round(est.er_wait_min, 1),
                              "at_bay": gps.get("current", 0), "inbound": len(self.readiness.gps[h.id].inbound),
                              "reliability": self.readiness.reliability[h.id].as_dict(),
                              "mode": self.hlive[h.id].mode, "has_feed": self.hlive[h.id].has_feed,
                              "simulated": self.simulated})
        return {"type": "snapshot", "mode": self.mode, "clock": self.now_dt.isoformat(), "speed": self.speed, "paused": self.paused,
                "rain": self.rain, "active_floods": sorted(self.active_floods),
                "vehicles": [v.public() for v in self.vehicles.values()],
                "hospitals": hospitals,
                "incidents": [i.public(self) for i in sorted(self.incidents.values(), key=lambda i: -i.created_min)][:40],
                "assignment": self.last_assignment, "auto_emergencies": self.auto_emergencies,
                "demo": {k: v for k, v in self.demo.items() if k != "family"},
                "simulated": self.simulated}
