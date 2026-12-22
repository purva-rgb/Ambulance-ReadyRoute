"""Readiness model (§7.1): fuse GPS / crew / feed layers + static prior with decaying confidence.

Output per hospital × resource: readiness ∈ [0,1], T_ready (minutes from now until the resource can
start treating), confidence C ∈ [0,1]. ER-bay dwell (GPS) feeds T_ready (handover wait) and C;
it is NOT a separate term in T_eff.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .decay import DecayPolicy
from .forecast import baseline_forecast
from .reliability import Reliability

# readiness value for a reported resource status (the wait itself is priced by T_ready)
STATUS_READINESS = {"available": 1.0, "busy_with_eta": 0.95, "busy": 0.5, "unavailable": 0.05}


@dataclass
class Observation:
    source: str            # gps | crew | feed | readycheck
    ts_min: float          # sim minutes
    resource: str
    readiness: float
    ready_in_min: float | None = None
    detail: str = ""


@dataclass
class ResourceReadiness:
    hospital_id: str
    resource: str
    readiness: float
    t_ready_min: float
    confidence: float
    sources: list[dict]
    er_wait_min: float = 0.0
    explanation: list[str] = field(default_factory=list)
    simulated: bool = True

    def as_dict(self) -> dict:
        return {"hospital_id": self.hospital_id, "resource": self.resource,
                "readiness": round(self.readiness, 3), "t_ready_min": round(self.t_ready_min, 1),
                "confidence": round(self.confidence, 3), "er_wait_min": round(self.er_wait_min, 1),
                "sources": self.sources, "explanation": self.explanation, "simulated": self.simulated}


@dataclass
class GeofenceTracker:
    """Passive GPS layer for one hospital: dwell times, redirects, inbound load."""
    current: dict[str, float] = field(default_factory=dict)          # vehicle -> entry ts_min
    completed: list[tuple[float, float]] = field(default_factory=list)  # (exit ts, dwell min)
    redirects: list[float] = field(default_factory=list)
    inbound: dict[str, float] = field(default_factory=dict)          # vehicle -> eta min
    last_event_min: float | None = None


class ReadinessModel:
    def __init__(self, pack, decay: DecayPolicy | None = None, simulated: bool = True):
        self.pack = pack
        self.simulated = simulated
        self.decay = decay or DecayPolicy.from_pack(pack)
        r = pack.cfg("readiness", default={})
        self.dwell_overloaded = float(r.get("dwell_overloaded_min", 20))
        self.dwell_ready = float(r.get("dwell_ready_min", 6))
        prior = r.get("reliability_prior", {"alpha": 4, "beta": 1})
        self.reliability: dict[str, Reliability] = {
            h.id: Reliability(float(prior["alpha"]), float(prior["beta"])) for h in pack.hospitals}
        self.obs: dict[tuple[str, str, str], Observation] = {}    # (hospital, resource, source) -> latest
        self.gps: dict[str, GeofenceTracker] = {h.id: GeofenceTracker() for h in pack.hospitals}
        self.monsoon = pack.events.get("monsoon_months", [])

    # ------------------------------------------------------------------ inputs
    def add(self, hospital_id: str, obs: Observation) -> None:
        self.obs[(hospital_id, obs.resource, obs.source)] = obs

    def ingest_status_feed(self, feed: dict, ts_min: float) -> None:
        hid = feed["hospital_id"]
        res = feed.get("resources", {})
        src = "feed"
        for key in ("cath_lab", "ct", "ot", "er_bay"):
            if key in res:
                st = res[key].get("status", "available")
                rin = res[key].get("ready_in_min")
                val = STATUS_READINESS["busy_with_eta" if st == "busy" and rin is not None else st]
                self.add(hid, Observation(src, ts_min, key, val, 0.0 if st == "available" else rin,
                                          f"status feed: {key} {st}" + (f", ready in {rin:g} min" if rin else "")))
        if "icu_beds_free" in res:
            n = res["icu_beds_free"]
            self.add(hid, Observation(src, ts_min, "icu_bed", 1.0 if n > 0 else 0.1, 0.0 if n > 0 else 45.0,
                                      f"status feed: {n} ICU bed(s) free"))
        if "ventilators_free" in res:
            n = res["ventilators_free"]
            self.add(hid, Observation(src, ts_min, "ventilator", 1.0 if n > 0 else 0.1, 0.0 if n > 0 else 45.0,
                                      f"status feed: {n} ventilator(s) free"))
        if "blood" in res:
            ok = any(v == "available" for k, v in res["blood"].items() if k != "source")
            self.add(hid, Observation(src, ts_min, "blood_available", 1.0 if ok else 0.2, None,
                                      "blood stock (e-RaktKosh, simulated)"))
        if "specialists_on_call" in res:
            for sp in self.pack.hospital(hid).specialists:
                on = sp in res["specialists_on_call"]
                self.add(hid, Observation(src, ts_min, f"spec:{sp}", 1.0 if on else 0.0, None,
                                          f"{sp.replace('_', ' ')} {'on call' if on else 'not on call'}"))

    def ingest_readycheck_reply(self, hospital_id: str, resource: str, reply: str, ready_in: float | None,
                                ts_min: float) -> None:
        if reply == "accept":
            o = Observation("readycheck", ts_min, resource, 1.0, 0.0, "Ready-Check: accepted")
        elif reply == "ready_in":
            o = Observation("readycheck", ts_min, resource, STATUS_READINESS["busy_with_eta"], ready_in,
                            f"Ready-Check: ready in {ready_in:g} min")
        else:
            o = Observation("readycheck", ts_min, resource, 0.05, None, "Ready-Check: declined")
        self.add(hospital_id, o)

    def ingest_crew_report(self, report: dict, ts_min: float, gating_resource: str | None = None) -> None:
        hid = report.get("hospital_id")
        if not hid:
            return
        t = report["type"]
        mapping = {
            "er_crowded": ("er_bay", 0.15, 20.0, "crew report: ER crowded"),
            "handover_fast": ("er_bay", 0.95, 0.0, "crew: fast handover"),
            "handover_slow": ("er_bay", 0.4, 12.0, "crew: slow handover"),
            "patient_refused": ("er_bay", 0.05, None, "crew report: patient refused"),
            "specialist_unavailable": (gating_resource or "cath_lab", 0.05, None, "crew report: specialist unavailable"),
            "equipment_unavailable": (gating_resource or "cath_lab", 0.1, None, "crew report: equipment unavailable"),
        }
        if t in mapping:
            res, val, rin, det = mapping[t]
            self.add(hid, Observation("crew", ts_min, res, val, rin, det))

    # GPS layer -----------------------------------------------------------
    def geofence_enter(self, hospital_id: str, vehicle: str, ts_min: float) -> None:
        g = self.gps[hospital_id]
        g.current[vehicle] = ts_min
        g.last_event_min = ts_min

    def geofence_exit(self, hospital_id: str, vehicle: str, ts_min: float, redirected: bool = False) -> float | None:
        g = self.gps[hospital_id]
        start = g.current.pop(vehicle, None)
        g.last_event_min = ts_min
        if start is None:
            return None
        dwell = ts_min - start
        if redirected:
            g.redirects.append(ts_min)
        else:
            g.completed.append((ts_min, dwell))
        g.completed = [c for c in g.completed if ts_min - c[0] <= 120][-30:]
        g.redirects = [r for r in g.redirects if ts_min - r <= 120]
        return dwell

    def set_inbound(self, hospital_id: str, inbound: dict[str, float]) -> None:
        self.gps[hospital_id].inbound = dict(inbound)

    def gps_signal(self, hospital_id: str, now_min: float) -> dict | None:
        g = self.gps[hospital_id]
        cur = [now_min - t for t in g.current.values()]
        recent = [d for (t, d) in g.completed if now_min - t <= 60]
        redirects = len([r for r in g.redirects if now_min - r <= 60])
        if not cur and not recent and not redirects:
            return None
        signal = statistics.fmean(cur) if cur else 0.0
        if recent:
            signal = max(signal, statistics.median(recent))
        bays = max(1, self.pack.hospital(hospital_id).capacity.get("er_bays", 3))
        long_dwellers = sum(1 for c in cur if c >= self.dwell_overloaded)
        span = max(1.0, self.dwell_overloaded - self.dwell_ready)
        readiness = 1.0 - 0.85 * max(0.0, (signal - self.dwell_ready) / span) - 0.1 * redirects - 0.1 * long_dwellers
        readiness = max(0.0, min(1.0, readiness))
        queue_factor = min(1.5, 0.5 + len(cur) / bays)
        er_wait = max(0.0, signal - self.dwell_ready) * queue_factor
        age = 0.0 if cur else now_min - (g.last_event_min or now_min)
        detail = []
        if cur:
            detail.append(f"{len(cur)} ambulance(s) at ER bay, avg dwell {statistics.fmean(cur):.0f} min (GPS)")
        if recent:
            detail.append(f"median handover {statistics.median(recent):.0f} min over last hour (GPS)")
        if redirects:
            detail.append(f"{redirects} redirect(s) in last hour (GPS)")
        return {"readiness": readiness, "er_wait": er_wait, "age": age, "detail": "; ".join(detail), "signal": signal,
                "current": len(cur), "long_dwellers": long_dwellers, "redirects": redirects,
                "inbound": len(g.inbound)}

    # ------------------------------------------------------------------ output
    def estimate(self, hospital_id: str, resource: str, now_min: float, when: datetime, rain: bool,
                 specialists: list[str] | None = None, event_load: float = 1.0) -> ResourceReadiness:
        h = self.pack.hospital(hospital_id)
        gps = self.gps_signal(hospital_id, now_min)
        fc = baseline_forecast(h.tier, resource, when, rain, self.monsoon, event_load,
                               inbound=len(self.gps[hospital_id].inbound),
                               recent_dwell_min=gps["signal"] if gps else None,
                               recent_redirects=gps["redirects"] if gps else 0)

        # static/forecast prior: never decays
        entries = [{"source": "static", "readiness": 1.0 - 0.5 * fc.p_busy, "t_ready": fc.t_ready_min,
                    "w": self.decay.weight("static", 0), "age": 0.0,
                    "detail": "pattern forecast: " + ", ".join(n for n, v in fc.contributions if v > 0)}]
        for src in ("feed", "readycheck", "crew"):
            o = self.obs.get((hospital_id, resource, src))
            if o is None:
                continue
            age = now_min - o.ts_min
            t_ready = None if o.ready_in_min is None else max(0.0, o.ready_in_min - age)
            entries.append({"source": src, "readiness": o.readiness, "t_ready": t_ready,
                            "w": self.decay.weight("feed" if src == "readycheck" else src, age),
                            "age": age, "detail": o.detail})
        # crew reports on the ER (crowded / handover) are folded into the ER factor below
        er_crew = self.obs.get((hospital_id, "er_bay", "crew")) if resource != "er_bay" else None

        live = [e for e in entries if e["source"] != "static"]
        w_tot = sum(e["w"] for e in entries)
        readiness = sum(e["w"] * e["readiness"] for e in entries) / w_tot
        tr = [e for e in entries if e["t_ready"] is not None]
        t_ready = sum(e["w"] * e["t_ready"] for e in tr) / sum(e["w"] for e in tr) if tr else fc.t_ready_min
        # freshest explicit reply/feed wins on T_ready if it is strongly weighted
        strong = [e for e in live if e["t_ready"] is not None and e["w"] >= 0.5]
        if strong:
            best = max(strong, key=lambda e: e["w"])
            t_ready = best["t_ready"]

        # ER congestion (GPS + crew) -> handover wait and confidence
        er_readiness, er_wait, w_gps = 1.0, 0.0, 0.0
        if gps is not None:
            w_gps = self.decay.weight("gps", gps["age"])
            er_readiness = gps["readiness"]
            er_wait = gps["er_wait"] * (w_gps / (w_gps + 0.15))
            entries.append({"source": "gps", "readiness": gps["readiness"], "t_ready": er_wait, "w": w_gps,
                            "age": gps["age"], "detail": gps["detail"]})
        if er_crew is not None:
            wc = self.decay.weight("crew", now_min - er_crew.ts_min)
            er_readiness = (er_readiness * (w_gps + 0.2) + er_crew.readiness * wc) / (w_gps + 0.2 + wc)
            if er_crew.ready_in_min:
                er_wait = max(er_wait, er_crew.ready_in_min * wc / (wc + 0.2))
            entries.append({"source": "crew", "readiness": er_crew.readiness, "t_ready": er_crew.ready_in_min,
                            "w": wc, "age": now_min - er_crew.ts_min, "detail": er_crew.detail})
        t_ready_total = max(t_ready, er_wait)

        # specialists on call (feed) gate the resource
        spec_factor = 1.0
        for sp in specialists or []:
            o = self.obs.get((hospital_id, f"spec:{sp}", "feed"))
            if o is not None and o.readiness < 0.5:
                spec_factor = min(spec_factor, 0.3 + 0.7 * (1 - self.decay.weight("feed", now_min - o.ts_min)))

        # confidence
        w_live = sum(e["w"] for e in entries if e["source"] != "static")
        evidence = 0.45 + 0.55 * (1 - math.exp(-w_live / 0.35))
        vals = [e["readiness"] for e in live]
        agreement = max(0.5, 1 - (statistics.pstdev(vals) if len(vals) > 1 else 0.0))
        er_factor = 0.5 + 0.5 * er_readiness
        rel = self.reliability[hospital_id].mean
        conf = rel * evidence * agreement * er_factor * readiness_gate(readiness) * spec_factor
        conf = max(0.03, min(0.99, conf))

        expl = []
        if er_wait >= 3:
            expl.append(f"ER handover wait ≈{er_wait:.0f} min")
        for e in sorted(entries, key=lambda e: -e["w"]):
            if e["source"] != "static" and e["detail"]:
                expl.append(f"{e['detail']} ({e['age']:.0f} min ago)")
        if not live:
            expl.append("no live data: " + entries[0]["detail"])
        return ResourceReadiness(
            hospital_id=hospital_id, resource=resource, readiness=readiness * (0.5 + 0.5 * er_readiness),
            t_ready_min=t_ready_total, confidence=conf, er_wait_min=er_wait,
            sources=[{"source": e["source"], "weight": round(e["w"], 3), "age_min": round(e["age"], 1),
                      "readiness": round(e["readiness"], 2), "detail": e["detail"]} for e in entries],
            explanation=expl, simulated=self.simulated)

    def record_outcome(self, hospital_id: str, outcome: str) -> None:
        self.reliability[hospital_id].update(outcome)


def readiness_gate(readiness: float) -> float:
    """Map fused resource readiness to a confidence multiplier (busy-with-ETA stays high: T_ready prices it)."""
    return max(0.05, min(1.0, 0.1 + readiness))


def minutes_between(a: datetime, b: datetime) -> float:
    return (b - a) / timedelta(minutes=1)
