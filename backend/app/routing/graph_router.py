"""OSMnx/NetworkX routing over the city pack's cached drive graph.

Per-edge travel time T_e ~ LogNormal with mean mu_e = length / speed(class, bucket, day, rain, corridor,
events) and sd = cv(class, rain) * mu_e. Trip P90 aggregates edges with a common-shock correlation rho:
  Var = (1-rho)·Σσ² + rho·(Σσ)²  -> lognormal moment match -> 90th percentile.
Active flood hotspots close (or penalise) the edges that intersect their polygon.
"""
from __future__ import annotations

import math
import threading
from collections import OrderedDict

import networkx as nx
import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry import LineString, Point, mapping

from ..citypack import CityPack
from .service import Route, TrafficContext

Z90 = 1.2815515655446004


def lognormal_quantile(mean: float, var: float, z: float = Z90) -> float:
    if mean <= 0:
        return 0.0
    s2 = math.log1p(var / (mean * mean))
    m = math.log(mean) - s2 / 2
    return math.exp(m + z * math.sqrt(s2))


def _lerp(a, b, ta, tb, t):
    f = 0.0 if tb <= ta else (t - ta) / (tb - ta)
    return (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))


def trip_p90(mus: np.ndarray, sds: np.ndarray, rho: float) -> float:
    mean = float(mus.sum())
    var = (1 - rho) * float((sds ** 2).sum()) + rho * float(sds.sum()) ** 2
    return lognormal_quantile(mean, var)


def _area(pts: np.ndarray, r: float = 0.0042, cell: float = 0.002):
    """Outline around the reachable junctions (lon, lat). One disc per grid cell: a disc per junction took 20 s."""
    pts = np.unique(np.round(pts / cell), axis=0) * cell
    geom = shapely.union_all(shapely.buffer(shapely.points(pts), r, quad_segs=4)).simplify(0.0008)
    parts = []
    for g in getattr(geom, "geoms", [geom]):        # specks and pinholes only make the ring hard to read
        if shapely.Polygon(g.exterior).area > 4e-4:
            parts.append(shapely.Polygon(g.exterior, [h for h in g.interiors if shapely.Polygon(h).area > 4e-4]))
    return shapely.MultiPolygon(parts) if parts else geom


class GraphRoutingService:
    def __init__(self, pack: CityPack, speed_factor: float | None = None):
        self.pack = pack
        g = pack.load_graph()
        self.node_ll = np.array(g["nodes"], dtype=float)          # (lat, lon)
        E = g["edges"]
        self.n_edges = len(E)
        self.e_u = np.array([e[0] for e in E], dtype=np.int64)
        self.e_v = np.array([e[1] for e in E], dtype=np.int64)
        self.e_len = np.array([e[2] for e in E], dtype=float)
        classes = list(pack.traffic["classes"].keys())
        unknown = pack.traffic.get("unknown_class", classes[-1])

        def cls_of(hw):
            hw = (hw or unknown).replace("_link", "")
            return hw if hw in classes else unknown
        self.classes = classes
        self.e_cls = np.array([classes.index(cls_of(e[3])) for e in E], dtype=np.int64)
        self.e_name = [e[4] for e in E]
        self.e_pts = [e[5] for e in E]
        self.speed_factor = speed_factor if speed_factor is not None else float(
            pack.cfg("fleet", "cruise_speed_factor", default=1.0))
        self.rho = float(pack.traffic.get("correlation_rho", 0.3))
        self._corridor_mask = self._build_corridor_mask()
        self._peak_buckets = self._build_peak_buckets()

        # Graph: keep the fastest parallel edge per (u, v) by length.
        self.G = nx.DiGraph()
        for i in range(self.n_edges):
            u, v = int(self.e_u[i]), int(self.e_v[i])
            if self.G.has_edge(u, v) and self.e_len[self.G[u][v]["i"]] <= self.e_len[i]:
                continue
            self.G.add_edge(u, v, i=i)

        lines = [self.edge_line(i) for i in range(self.n_edges)]
        self._tree = STRtree(lines)
        self.hotspot_edges: dict[str, np.ndarray] = {}
        elevated = [p.lower() for p in pack.cfg("routing", "flood_exclude_name_patterns", default=[])]
        for hs in pack.flood_hotspots:
            idx = self._tree.query(hs.polygon, predicate="intersects")
            keep = [int(i) for i in idx if not any(p in self.e_name[int(i)].lower() for p in elevated)]
            self.hotspot_edges[hs.id] = np.array(sorted(set(keep)), dtype=np.int64)

        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ geometry
    def edge_line(self, i: int) -> LineString:
        u, v = self.e_u[i], self.e_v[i]
        pts = [(self.node_ll[u][1], self.node_ll[u][0])] + [(p[1], p[0]) for p in self.e_pts[i]] + \
              [(self.node_ll[v][1], self.node_ll[v][0])]
        return LineString(pts)

    def edge_coords(self, i: int) -> list[tuple[float, float]]:
        u, v = self.e_u[i], self.e_v[i]
        return [tuple(self.node_ll[u])] + [tuple(p) for p in self.e_pts[i]] + [tuple(self.node_ll[v])]

    def nearest_node(self, lat: float, lon: float) -> int:
        d = (self.node_ll[:, 0] - lat) ** 2 + ((self.node_ll[:, 1] - lon) * math.cos(math.radians(lat))) ** 2
        return int(np.argmin(d))

    # ------------------------------------------------------------------ speeds
    def _build_corridor_mask(self) -> np.ndarray:
        extra = np.ones(self.n_edges)
        for c in self.pack.corridors.get("corridors", []):
            pats = [m.lower() for m in c["match"]]
            for i, n in enumerate(self.e_name):
                ln = n.lower()
                if ln and any(p in ln for p in pats):
                    extra[i] = float(c.get("peak_extra", 1.0))
        return extra

    def _build_peak_buckets(self) -> set[int]:
        out = set()
        for a, b in self.pack.corridors.get("peak_windows", []):
            ha, ma = map(int, a.split(":"))
            hb, mb = map(int, b.split(":"))
            out.update(range((ha * 60 + ma) // 15, (hb * 60 + mb) // 15))
        return out

    def _event_factor(self, ctx: TrafficContext) -> float:
        f = 1.0
        for ev in self.pack.events.get("events", []):
            if ev.get("month") == ctx.when.month and ctx.when.day in ev.get("days", []):
                f = min(f, float(ev.get("speed_factor", 1.0)))
        return f

    def edge_times(self, ctx: TrafficContext) -> tuple[np.ndarray, np.ndarray]:
        """(mean minutes, sd minutes) per edge; inf mean for closed edges. Cached per context."""
        key = ctx.key()
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        prof = self.pack.traffic["classes"]
        wx = "rain" if ctx.rain else "dry"
        mult = np.array([prof[c]["multipliers"][f"{ctx.day_type}_{wx}"][ctx.bucket] for c in self.classes])
        ff = np.array([prof[c]["free_flow_kmh"] for c in self.classes], dtype=float)
        cv = np.array([prof[c]["cv_rain" if ctx.rain else "cv_dry"] for c in self.classes], dtype=float)
        speed = ff[self.e_cls] * mult[self.e_cls] * self._event_factor(ctx) * self.speed_factor
        if ctx.day_type == "weekday" and ctx.bucket in self._peak_buckets:
            speed = speed * self._corridor_mask
        mu = self.e_len / (speed * 1000 / 60)          # minutes
        sd = mu * cv[self.e_cls]
        for hid in ctx.active_floods:
            idx = self.hotspot_edges.get(hid)
            if idx is None or len(idx) == 0:
                continue
            hs = next(h for h in self.pack.flood_hotspots if h.id == hid)
            if hs.mode == "close":
                mu[idx] = np.inf
            else:
                mu[idx] *= hs.penalty_factor
                sd[idx] *= hs.penalty_factor
        with self._lock:
            self._cache[key] = (mu, sd)
            if len(self._cache) > 64:
                self._cache.popitem(last=False)
        return mu, sd

    def _weight(self, mu: np.ndarray):
        def w(u, v, d):
            t = mu[d["i"]]
            return None if not math.isfinite(t) else t
        return w

    # ------------------------------------------------------------------ API
    def _build_route(self, origin, dest, node_path, mu, sd, ctx) -> Route:
        eidx = [self.G[a][b]["i"] for a, b in zip(node_path[:-1], node_path[1:])]
        coords: list[tuple[float, float]] = [tuple(origin)]
        cum = [0.0]
        names: list[str] = []
        node_idx = [0]
        t = 0.0
        for i in eidx:
            pts = self.edge_coords(i)
            seg_len = [math.dist(pts[k], pts[k + 1]) for k in range(len(pts) - 1)]
            tot = sum(seg_len) or 1.0
            for k in range(1, len(pts)):
                t += mu[i] * seg_len[k - 1] / tot
                coords.append(pts[k])
                cum.append(t)
            node_idx.append(len(coords) - 1)
            n = self.e_name[i]
            if n and (not names or names[-1] != n):
                names.append(n)
        coords.append(tuple(dest))
        cum.append(t)
        mus, sds = mu[eidx], sd[eidx]
        flooded = []
        for hid in ctx.active_floods:
            hs = next((h for h in self.pack.flood_hotspots if h.id == hid), None)
            if hs is not None and LineString([(c[1], c[0]) for c in coords]).distance(hs.polygon) < 0.01:
                flooded.append(hs.name)
        return Route(origin=tuple(origin), dest=tuple(dest), nodes=list(node_path), coords=coords,
                     length_m=float(self.e_len[eidx].sum()), eta_min=float(mus.sum()),
                     eta_p90_min=trip_p90(mus, sds, self.rho) if eidx else 0.0,
                     cum_time_min=cum, road_names=names, flooded_nearby=flooded, node_coord_idx=node_idx)

    def route(self, origin, dest, ctx: TrafficContext) -> Route | None:
        mu, sd = self.edge_times(ctx)
        s, t = self.nearest_node(*origin), self.nearest_node(*dest)
        try:
            path = nx.dijkstra_path(self.G, s, t, weight=self._weight(mu))
        except nx.NetworkXNoPath:
            return None
        return self._build_route(origin, dest, path, mu, sd, ctx)

    def continue_route(self, old: Route, elapsed_min: float, ctx: TrafficContext) -> Route | None:
        if not old.nodes or not old.node_coord_idx:
            return self.route(old.dest if not old.coords else old.coords[0], old.dest, ctx)
        cum = old.cum_time_min
        # next node ahead of the vehicle
        j = next((n for n, ci in enumerate(old.node_coord_idx) if cum[ci] >= elapsed_min), len(old.nodes) - 1)
        ci = old.node_coord_idx[j]
        k = next((x for x in range(len(cum)) if cum[x] >= elapsed_min), len(cum) - 1)
        here = old.coords[k] if k == 0 else _lerp(old.coords[k - 1], old.coords[k], cum[k - 1], cum[k], elapsed_min)
        pre_coords = [here] + old.coords[k:ci + 1]
        pre_cum = [0.0] + [max(0.0, cum[x] - elapsed_min) for x in range(k, ci + 1)]
        mu, sd = self.edge_times(ctx)
        node = old.nodes[j]
        dest_node = self.nearest_node(*old.dest)
        try:
            path = nx.dijkstra_path(self.G, node, dest_node, weight=self._weight(mu))
        except nx.NetworkXNoPath:
            return None
        tail = self._build_route(tuple(self.node_ll[node]), old.dest, path, mu, sd, ctx)
        off = pre_cum[-1]
        coords = pre_coords + tail.coords[1:]
        cumt = pre_cum + [off + c for c in tail.cum_time_min[1:]]
        ratio = tail.eta_p90_min / tail.eta_min if tail.eta_min > 0 else 1.3
        base = len(pre_coords) - 1
        return Route(origin=here, dest=old.dest, nodes=path, coords=coords, length_m=tail.length_m,
                     eta_min=off + tail.eta_min, eta_p90_min=off * ratio + tail.eta_p90_min, cum_time_min=cumt,
                     road_names=tail.road_names, flooded_nearby=tail.flooded_nearby,
                     node_coord_idx=[base + x for x in tail.node_coord_idx])

    def eta_p90(self, origin, dest, ctx: TrafficContext) -> float | None:
        r = self.route(origin, dest, ctx)
        return None if r is None else r.eta_p90_min

    def routes_from(self, origin, dests: dict, ctx: TrafficContext) -> dict:
        """One Dijkstra from origin to many destinations (used by matching)."""
        mu, sd = self.edge_times(ctx)
        s = self.nearest_node(*origin)
        _, paths = nx.single_source_dijkstra(self.G, s, weight=self._weight(mu))
        out = {}
        for k, d in dests.items():
            t = self.nearest_node(*d)
            out[k] = self._build_route(origin, d, paths[t], mu, sd, ctx) if t in paths else None
        return out

    def isochrone(self, origin, minutes: list[int], ctx: TrafficContext) -> dict:
        """GeoJSON FeatureCollection of travel-time rings (P90-adjusted per edge)."""
        mu, sd = self.edge_times(ctx)
        conservative = mu + Z90 * sd * 0.6
        s = self.nearest_node(*origin)
        dist = nx.single_source_dijkstra_path_length(self.G, s, cutoff=max(minutes),
                                                     weight=self._weight(conservative))
        feats = []
        for m in sorted(minutes):
            pts = [(self.node_ll[n][1], self.node_ll[n][0]) for n, d in dist.items() if d <= m]
            if len(pts) < 3:
                geom = Point(origin[1], origin[0]).buffer(0.003)
            else:
                geom = _area(np.array(pts))
            feats.append({"type": "Feature", "geometry": mapping(geom),
                          "properties": {"minutes": m, "nodes": len(pts), "basis": "P90-adjusted travel time"}})
        return {"type": "FeatureCollection", "features": feats, "simulated_traffic": True}

    # helpers for the map
    def hotspot_geojson(self, active: set[str]) -> dict:
        feats = []
        for hs in self.pack.flood_hotspots:
            f = hs.geojson()
            f["properties"]["active"] = hs.id in active
            f["properties"]["edges_affected"] = int(len(self.hotspot_edges.get(hs.id, [])))
            feats.append(f)
        return {"type": "FeatureCollection", "features": feats}
