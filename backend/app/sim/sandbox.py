"""Simulation sandbox (M9): the same seeded emergencies under four policies (§10.3).

Policies: nearest hospital · ask-one-by-one · alert-all · ReadyRoute.
Discrete-event (SimPy). Pickup times are identical across policies (the PS is about
pickup-to-treatment), so differences come only from the destination policy.
Hospital ground truth (walk-in load on cath labs / CT / OT, ER bays) is pre-generated per seed and
replayed identically for every policy. ALL RESULTS ARE SIMULATED.
"""
from __future__ import annotations

import hashlib
import math
import random
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import networkx as nx
import numpy as np
import simpy

from ..routing.graph_router import Z90, lognormal_quantile
from ..routing.service import TrafficContext

POLICIES = ["nearest", "ask_one_by_one", "alert_all", "readyroute"]
POLICY_LABEL = {"nearest": "Nearest hospital", "ask_one_by_one": "Ask one-by-one",
                "alert_all": "Alert all", "readyroute": "ReadyRoute"}
SERVICE = {"cath_lab": 60.0, "ct": 15.0, "ot": 75.0}
WALKIN_RATE = {"cath_lab": 1 / 110, "ct": 1 / 30, "ot": 1 / 150}   # per minute per hospital (SIMULATED)
ACCEPT_WAIT = 15.0          # a hospital says yes if its resource is free within this (truth)
REFUSE_WAIT = 30.0
_TABLES: dict = {}


def _hash_rng(*parts) -> random.Random:
    h = hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()
    return random.Random(int(h[:16], 16))


@dataclass
class Emergency:
    id: int
    t_call: float
    pickup_delay: float
    node: int
    lat: float
    lon: float
    condition: str
    ward: str


@dataclass
class Outcome:
    policy: str
    emergency: int
    condition: str
    first_hospital: str
    final_hospital: str
    redirects: int
    call_to_treatment: float
    resource_wait: float
    collision: bool


@dataclass
class HState:
    units: dict[str, list[float]]
    er_busy: list[float] = field(default_factory=list)   # handover end times
    inbound: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))


class TravelTables:
    """Per traffic context: mean / P90 minutes from every graph node to every hospital (reverse Dijkstra)."""

    def __init__(self, routing, pack):
        self.routing, self.pack = routing, pack
        self.hnode = {h.id: routing.nearest_node(h.lat, h.lon) for h in pack.hospitals}
        self.R = routing.G.reverse(copy=False)

    def get(self, ctx: TrafficContext):
        key = (ctx.bucket // 8, ctx.day_type, ctx.rain, ctx.active_floods)
        if key in _TABLES:
            return _TABLES[key]
        mu, sd = self.routing.edge_times(ctx)
        n = len(self.routing.node_ll)
        rho = self.routing.rho
        mean = {}
        p90 = {}
        for hid, hn in self.hnode.items():
            pred, dist = nx.dijkstra_predecessor_and_distance(self.R, hn, weight=self.routing._weight(mu))
            s1 = np.zeros(n)
            s2 = np.zeros(n)
            m = np.full(n, np.inf)
            for node in sorted(dist, key=dist.get):
                m[node] = dist[node]
                ps = pred.get(node)
                if ps:
                    p = ps[0]
                    i = self.R[p][node]["i"]
                    s1[node] = s1[p] + sd[i]
                    s2[node] = s2[p] + sd[i] ** 2
            var = (1 - rho) * s2 + rho * s1 ** 2
            q = np.array([lognormal_quantile(m[k], var[k]) if math.isfinite(m[k]) and m[k] > 0 else
                          (0.0 if m[k] == 0 else np.inf) for k in range(n)])
            mean[hid], p90[hid] = m, q
        _TABLES[key] = (mean, p90)
        return mean, p90


def _gen_emergencies(pack, routing, n: int, seed: int, start: datetime) -> list[Emergency]:
    rng = random.Random(seed)
    wards = pack.wards["wards"]
    mix = {k: v for k, v in pack.wards["condition_mix"].items()}
    prof = pack.wards.get("hourly_profile", [1] * 24)
    # spread n calls over 24 h following the hourly profile
    tot = sum(prof)
    times = []
    for _ in range(n):
        hour = rng.choices(range(24), weights=prof)[0]
        times.append(hour * 60 + rng.random() * 60)
    times.sort()
    out = []
    for k, t in enumerate(times):
        w = rng.choices(wards, weights=[x["weight"] for x in wards])[0]
        r = float(pack.wards.get("jitter_m", 1000)) * math.sqrt(rng.random())
        a = rng.random() * 2 * math.pi
        lat = w["at"][0] + r * math.sin(a) / 111320
        lon = w["at"][1] + r * math.cos(a) / (111320 * math.cos(math.radians(lat)))
        cond = rng.choices(list(mix), weights=list(mix.values()))[0]
        out.append(Emergency(k, t, rng.uniform(8, 16), routing.nearest_node(lat, lon), lat, lon, cond, w["id"]))
    _ = tot
    return out


def _walkins(pack, seed: int, horizon: float):
    rng = random.Random(seed + 1)
    out = []
    for h in pack.hospitals:
        for r, key in (("cath_lab", "cath_labs"), ("ct", "ct_scanners"), ("ot", "ots")):
            if not h.capacity.get(key):
                continue
            t = rng.expovariate(WALKIN_RATE[r])
            while t < horizon:
                svc = (h.base_service_min.get("cath_case", 60) if r == "cath_lab" else SERVICE[r]) * rng.uniform(0.7, 1.3)
                out.append((t, h.id, r, svc))
                t += rng.expovariate(WALKIN_RATE[r])
    return sorted(out)


class Sandbox:
    def __init__(self, pack, routing, n: int, seed: int):
        self.pack, self.routing, self.n, self.seed = pack, routing, n, seed
        self.cfg = pack.cfg("sandbox", default={})
        self.start = datetime.fromisoformat(self.cfg.get("start", "2026-07-14T06:00:00"))
        self.tables = TravelTables(routing, pack)
        self.emergencies = _gen_emergencies(pack, routing, n, seed, self.start)
        self.walkins = _walkins(pack, seed, 26 * 60)
        self.feed = {h.id: (h.tier != "basic" and i % 3 != 2) for i, h in enumerate(pack.hospitals)}
        self.rules = pack.rules["conditions"]
        self.capable = {c: [h for h in pack.hospitals if all(x in h.capabilities for x in r.get("requires_static", []))
                            and all(s in h.specialists for s in r.get("requires_specialist", []))]
                        for c, r in self.rules.items()}

    # ---------------------------------------------------------------- context
    def ctx(self, t: float) -> TrafficContext:
        when = self.start + timedelta(minutes=t)
        h = when.hour
        r0, r1 = self.cfg.get("rain_hours", [0, 0])
        f0, f1 = self.cfg.get("flood_hours", [0, 0])
        rain = r0 <= h < r1
        floods = frozenset(self.cfg.get("flood_hotspots", [])) if f0 <= h < f1 else frozenset()
        return TrafficContext(when, rain, floods)

    def eta(self, t: float, node: int, hid: str) -> tuple[float, float]:
        mean, p90 = self.tables.get(self.ctx(t))
        return float(mean[hid][node]), float(p90[hid][node])

    def realised(self, e: Emergency, leg: str, mean: float, t: float) -> float:
        sigma = 0.24 if self.ctx(t).rain else 0.18
        return mean * math.exp(_hash_rng(self.seed, e.id, leg).gauss(-sigma * sigma / 2, sigma))

    # ---------------------------------------------------------------- run one policy
    def run(self, policy: str) -> list[Outcome]:
        env = simpy.Environment()
        hs = {h.id: HState({r: [0.0] * int(h.capacity.get(k, 0))
                            for r, k in (("cath_lab", "cath_labs"), ("ct", "ct_scanners"), ("ot", "ots"))
                            if h.capacity.get(k)}) for h in self.pack.hospitals}
        outcomes: list[Outcome] = []

        def occupy(hid, r, start_at, svc):
            u = hs[hid].units[r]
            k = min(range(len(u)), key=lambda j: u[j])
            s = max(start_at, u[k])
            u[k] = s + svc
            return s

        def walkin_proc():
            for (t, hid, r, svc) in self.walkins:
                if t > env.now:
                    yield env.timeout(t - env.now)
                occupy(hid, r, env.now, svc)

        def true_wait(hid, r, at):
            u = hs[hid].units.get(r)
            if not u:
                return 0.0
            return max(0.0, min(u) - at)

        def projected_wait(hid, r, arrive):
            """ReadyRoute's estimate incl. city-wide reservations of inbound patients (noisy if no feed)."""
            u = sorted(hs[hid].units.get(r, []))
            if not u:
                return 0.0
            for a in sorted(x[0] for x in hs[hid].inbound[r] if x[0] <= arrive):
                k = min(range(len(u)), key=lambda j: u[j])
                u[k] = max(a, u[k]) + SERVICE.get(r, 30)
            return max(0.0, min(u) - arrive)

        def er_queue(hid, at):
            return sum(1 for x in hs[hid].er_busy if x > at)

        def emergency_proc(e: Emergency):
            yield env.timeout(e.t_call + e.pickup_delay - env.now)
            rule = self.rules[e.condition]
            r = rule.get("gating_resource")
            res = r if r in SERVICE else None
            cands = self.capable[e.condition] or self.pack.hospitals
            now = env.now
            etas = {h.id: self.eta(now, e.node, h.id) for h in cands}
            etas = {k: v for k, v in etas.items() if math.isfinite(v[0])}
            if not etas:   # pickup point cut off by flooding: wait for water to recede (+20 min)
                dry = TrafficContext(self.ctx(now).when, self.ctx(now).rain)
                mean, p90 = self.tables.get(dry)
                etas = {h.id: (float(mean[h.id][e.node]) + 20, float(p90[h.id][e.node]) + 20) for h in cands}
                etas = {k: v for k, v in etas.items() if math.isfinite(v[0])}
            order = sorted(etas, key=lambda k: etas[k][0])
            scene_delay, confirmed = 0.0, None
            if policy == "nearest":
                dest = order[0]
            elif policy == "ask_one_by_one":
                dest = order[0]
                for k in order[:4]:
                    scene_delay += 1.5          # ~90 s per phone call, ambulance waits
                    if res is None or true_wait(k, res, now + scene_delay) <= ACCEPT_WAIT:
                        dest, confirmed = k, k
                        break
            elif policy == "alert_all":
                scene_delay = 1.0
                ring = [k for k in order if etas[k][0] <= 30] or order[:3]
                acc = [k for k in ring if res is None or true_wait(k, res, now) <= ACCEPT_WAIT]
                rng = _hash_rng(self.seed, e.id, "alert")
                if acc:
                    dest = min(acc, key=lambda k: rng.expovariate(1.0))   # fastest to reply, not best
                    confirmed = dest
                    for k in acc:                                         # fake holds block other teams
                        if k != dest and res:
                            occupy(k, res, now, 10.0)
                else:
                    dest = order[0]
            else:  # readyroute
                rng = _hash_rng(self.seed, e.id, "rr")
                scores = {}
                for k in order[:8]:
                    m, p = etas[k]
                    noise = rng.gauss(0, 3.0 if self.feed[k] else 10.0)
                    w_est = max(0.0, (projected_wait(k, res, now + m) if res else 0.0) + noise)
                    er = er_queue(k, now + m)
                    conf = (0.88 if self.feed[k] else 0.6) * (1.0 if er < 2 else 0.6)
                    alts = [self.eta(now, self.tables.hnode[k], o)[0] for o in order[:4] if o != k]
                    rp = 8.0 + (min(alts) if alts else 20.0)
                    scores[k] = p + max(0.0, w_est - m) + (1 - conf) * rp
                ranked = sorted(scores, key=scores.get)
                dest = ranked[0]
                # Ready-Check while driving: hospitals answer from their true state
                for k in ranked[:4]:
                    tw = true_wait(k, res, now + etas[k][0]) if res else 0.0
                    if tw <= ACCEPT_WAIT + 10:
                        if k != dest:
                            scene_delay += 0.5      # short detour, the ambulance never waited
                        dest, confirmed = k, k
                        break
                if res:
                    hs[dest].inbound[res].append((now + etas[dest][0], e.id))
            first, redirects, total_wait = dest, 0, 0.0
            visited = {dest}
            yield env.timeout(scene_delay + self.realised(e, f"leg0-{dest}", etas[dest][0], now))
            while True:
                at = env.now
                tw = true_wait(dest, res, at) if res else 0.0
                bays = self.pack.hospital(dest).capacity.get("er_bays", 3)
                overloaded = er_queue(dest, at) >= bays
                p_ref = 0.05 if confirmed == dest else (0.8 if (tw > REFUSE_WAIT or overloaded) else 0.05)
                if redirects < 4 and _hash_rng(self.seed, e.id, policy, "ref", redirects).random() < p_ref:
                    redirects += 1
                    alts = [k for k in order if k not in visited]
                    if not alts:
                        break
                    hn = self.tables.hnode[dest]
                    nxt = min(alts, key=lambda k: self.eta(at, hn, k)[0])
                    leg = self.eta(at, hn, nxt)[0]
                    leg = leg if math.isfinite(leg) else 30.0
                    yield env.timeout(8.0 + self.realised(e, f"redir{redirects}", leg, at))
                    dest, confirmed = nxt, None
                    visited.add(nxt)
                    continue
                break
            at = env.now
            h = self.pack.hospital(dest)
            handover = h.base_service_min.get("er_handover", 7) * (1 + 0.35 * er_queue(dest, at))
            hs[dest].er_busy.append(at + handover)
            if res:
                hs[first].inbound[res] = [x for x in hs[first].inbound[res] if x[1] != e.id]
                svc = h.base_service_min.get("cath_case", 60) if res == "cath_lab" else SERVICE[res]
                start = occupy(dest, res, at + handover, svc)
            else:
                start = at + handover
            total_wait = start - (at + handover)
            outcomes.append(Outcome(policy, e.id, e.condition, first, dest, redirects, start - e.t_call, total_wait,
                                    collision=(res == "cath_lab" and total_wait > 10)))

        env.process(walkin_proc())
        for e in self.emergencies:
            env.process(emergency_proc(e))
        env.run()
        return outcomes


def _pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 1)


def summarise(outs: list[Outcome], pack) -> dict:
    ctt = [o.call_to_treatment for o in outs]
    stemi = [o.call_to_treatment for o in outs if o.condition == "STEMI"]
    loads = defaultdict(int)
    for o in outs:
        loads[o.final_hospital] += 1
    vals = [loads.get(h.id, 0) for h in pack.hospitals if h.tier != "basic"]
    mean = statistics.fmean(vals) if vals else 0
    cv = statistics.pstdev(vals) / mean if mean else 0
    return {
        "n": len(outs),
        "median_call_to_treatment": _pct(ctt, 0.5), "p90_call_to_treatment": _pct(ctt, 0.9),
        "stemi_median": _pct(stemi, 0.5), "stemi_p90": _pct(stemi, 0.9),
        "redirect_rate": round(sum(1 for o in outs if o.redirects) / len(outs), 3),
        "cath_lab_collisions": sum(1 for o in outs if o.collision),
        "mean_resource_wait": round(statistics.fmean(o.resource_wait for o in outs), 1),
        "load_balance_cv": round(cv, 3),
        "by_condition": {c: {"n": len(v), "median": _pct(v, 0.5), "p90": _pct(v, 0.9)}
                         for c in sorted({o.condition for o in outs})
                         for v in [[o.call_to_treatment for o in outs if o.condition == c]]},
        "histogram": _hist(ctt),
        "hospital_load": dict(sorted(loads.items())),
    }


def _hist(xs, step=5, top=90):
    bins = [0] * (top // step + 1)
    for x in xs:
        bins[min(len(bins) - 1, int(x // step))] += 1
    return [{"from": i * step, "to": (i + 1) * step if i < len(bins) - 1 else None, "count": c} for i, c in enumerate(bins)]


def run_sandbox(pack, routing, n: int = 500, seed: int = 20260714) -> dict:
    t0 = time.perf_counter()
    sb = Sandbox(pack, routing, n, seed)
    results = {}
    for p in POLICIES:
        results[p] = {"label": POLICY_LABEL[p], **summarise(sb.run(p), pack)}
    base, rr = results["nearest"], results["readyroute"]
    return {
        "simulated": True, "label": "SIMULATED — synthetic emergencies, simulated hospitals and traffic",
        "seed": seed, "emergencies": n, "policies": results, "policy_order": POLICIES,
        "scenario": pack.cfg("sandbox", "description", default="city-pack sandbox scenario"),
        "headline": {
            "median_saved_min": round(base["median_call_to_treatment"] - rr["median_call_to_treatment"], 1),
            "p90_saved_min": round(base["p90_call_to_treatment"] - rr["p90_call_to_treatment"], 1),
            "redirects_avoided_pct": round(100 * (base["redirect_rate"] - rr["redirect_rate"]), 1),
            "collisions": {"nearest": base["cath_lab_collisions"], "readyroute": rr["cath_lab_collisions"]},
        },
        "notes": ["Pickup delay identical across policies: differences are pickup-to-treatment only.",
                  "Nearest = nearest hospital with the static capability (a generous baseline).",
                  "Ask one-by-one: ~90 s per call while the ambulance waits; alert-all: first responder wins, other acceptors hold a team 10 min.",
                  "ReadyRoute: T_eff with noisy readiness (larger error without a live feed), inbound reservations (city-wide), Ready-Check while driving."],
        "runtime_s": round(time.perf_counter() - t0, 1),
    }
