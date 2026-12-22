"""Matching engine: capability filter -> T_eff -> city-wide CP-SAT assignment -> explanation."""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field

import networkx as nx

from ..models.schemas import Recommendation, Rejected, TEff
from ..routing.service import Route, TrafficContext
from . import capability
from .assignment import AssignmentIncident, solve
from .explain import explain
from .teff import r_penalty, t_eff

RESOURCE_LABEL = {"cath_lab": "Cath lab", "ct": "CT", "ot": "OT", "icu_bed": "ICU bed",
                  "er_bay": "ER bay", "ventilator": "Ventilator"}


@dataclass
class Candidate:
    hospital_id: str
    name: str
    route: Route | None
    eta: float
    eta_p90: float
    t_ready: float
    confidence: float
    r_penalty: float
    teff: TEff
    readiness: dict
    flooded: list[str] = field(default_factory=list)


class HospitalMatrix:
    """Hospital-to-hospital mean travel minutes, cached per traffic context (for R_penalty)."""

    def __init__(self, routing, pack):
        self.routing, self.pack = routing, pack
        self._cache: dict[tuple, dict[str, dict[str, float]]] = {}
        self._lock = threading.Lock()

    def get(self, ctx: TrafficContext) -> dict[str, dict[str, float]]:
        key = (ctx.bucket // 4, ctx.day_type, ctx.rain, ctx.active_floods)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        mu, _ = self.routing.edge_times(ctx)
        w = self.routing._weight(mu)
        nodes = {h.id: self.routing.nearest_node(h.lat, h.lon) for h in self.pack.hospitals}
        out = {}
        for h in self.pack.hospitals:
            d = nx.single_source_dijkstra_path_length(self.routing.G, nodes[h.id], weight=w)
            out[h.id] = {o: d.get(n, math.inf) for o, n in nodes.items()}
        with self._lock:
            self._cache[key] = out
            if len(self._cache) > 16:
                self._cache.pop(next(iter(self._cache)))
        return out


class MatchingEngine:
    def __init__(self, pack, routing, readiness):
        self.pack, self.routing, self.readiness = pack, routing, readiness
        self.matrix = HospitalMatrix(routing, pack)
        m = pack.cfg("matching", default={})
        self.r_base = float(m.get("r_penalty_base_min", 8))
        self.switch_threshold = float(m.get("switch_threshold_min", 4))

    # ------------------------------------------------------------------ step 1 + 2
    def candidates(self, world, inc, origin: tuple[float, float] | None = None) -> tuple[list[Candidate], list[tuple]]:
        rules = self.pack.rules
        cond = self.pack.condition(inc.condition)
        res = cond.get("gating_resource", "er_bay")
        now, ctx = world.now_min, world.ctx

        def live(hid, r):
            o = [v for (h, rr, s), v in self.readiness.obs.items() if h == hid and rr == r]
            return max(o, key=lambda x: x.ts_min).readiness if o else None
        capable, excluded = capability.filter_hospitals(rules, inc.condition, self.pack.hospitals, live)
        origin = origin or world.incident_origin(inc)
        routes = self.routing.routes_from(origin, {h.id: (h.lat, h.lon) for h in capable}, ctx)
        matrix = self.matrix.get(ctx)
        cands = []
        for h in capable:
            r = routes.get(h.id)
            if r is None:
                excluded.append((h, ["unreachable: route closed (flooding)"]))
                continue
            est = self.readiness.estimate(h.id, res, now, world.now_dt, ctx.rain,
                                          specialists=cond.get("requires_specialist", []),
                                          event_load=world.event_load())
            alts = [matrix[h.id].get(o.id, math.inf) for o in capable if o.id != h.id]
            redirect = min([a for a in alts if math.isfinite(a)], default=None)
            rp = r_penalty(self.r_base, redirect)
            te = t_eff(r.eta_p90_min, r.eta_min, est.t_ready_min, est.confidence, rp)
            cands.append(Candidate(h.id, h.display_name, r, r.eta_min, r.eta_p90_min, est.t_ready_min,
                                   est.confidence, rp, te, est.as_dict(), r.flooded_nearby))
        cands.sort(key=lambda c: c.teff.total)
        return cands, excluded

    # ------------------------------------------------------------------ step 3
    def solve_city(self, world) -> tuple[dict[str, str], dict, dict[str, tuple[list[Candidate], list]]]:
        """Joint assignment for all active (not yet arrived) incidents with triage."""
        active = world.assignable_incidents()
        cand_map: dict[str, tuple[list[Candidate], list]] = {}
        incs = []
        for inc in active:
            cands, excluded = self.candidates(world, inc)
            cand_map[inc.id] = (cands, excluded)
            cond = self.pack.condition(inc.condition)
            incs.append(AssignmentIncident(
                id=inc.id, weight=self.pack.priority_weight(cond["priority"]),
                t_eff={c.hospital_id: c.teff.total for c in
                       [c for c in cands if inc.allowed is None or c.hospital_id in inc.allowed][:8]},
                resource=cond.get("capacity_resource"), committed=inc.committed_hospital,
                pinned=inc.pinned))
        capacity, service = world.capacity_snapshot()
        result = solve(incs, capacity, service, self.switch_threshold)
        return result.assignment, {"status": result.status, "objective": result.objective,
                                   "moved": result.moved, "overflow": {f"{k[0]}:{k[1]}": v for k, v in result.overflow.items()},
                                   "solve_ms": round(result.solve_ms, 1), "incidents": len(incs)}, cand_map

    # ------------------------------------------------------------------ output
    def recommend(self, world, inc) -> tuple[Recommendation, dict]:
        t0 = time.perf_counter()
        assignment, meta, cand_map = self.solve_city(world)
        cands, excluded = cand_map[inc.id] if inc.id in cand_map else self.candidates(world, inc)
        if not cands:
            raise RuntimeError("no capable reachable hospital")
        primary_id = assignment.get(inc.id, cands[0].hospital_id)
        primary = next(c for c in cands if c.hospital_id == primary_id)
        others = [c for c in cands if c.hospital_id != primary_id]
        backup = others[0] if others else None
        blockers = {c.hospital_id: iid for iid, h in assignment.items() if iid != inc.id
                    for c in cands if c.hospital_id == h}
        why, rejected = explain(self.pack, inc, primary, others, excluded, blockers, world.incident_label)
        rec = Recommendation(
            incident=inc.id, primary=primary.hospital_id, primary_name=primary.name,
            backup=backup.hospital_id if backup else None, backup_name=backup.name if backup else None,
            t_eff=primary.teff, confidence=round(primary.confidence, 2), why=why,
            rejected=[Rejected(**r) for r in rejected],
            computed_ms=round((time.perf_counter() - t0) * 1000, 1))
        snapshot = {
            "clock": world.now_dt.isoformat(), "rain": world.rain, "active_floods": sorted(world.active_floods),
            "condition": inc.condition, "origin": world.incident_origin(inc),
            "r_penalty_base": self.r_base, "assignment": assignment, "solver": meta,
            "candidates": [{"hospital": c.hospital_id, "eta": round(c.eta, 2), "eta_p90": round(c.eta_p90, 2),
                            "t_ready": round(c.t_ready, 2), "confidence": round(c.confidence, 3),
                            "r_penalty": round(c.r_penalty, 2), "t_eff": c.teff.model_dump(),
                            "readiness_sources": c.readiness["sources"]} for c in cands],
        }
        return rec, snapshot
