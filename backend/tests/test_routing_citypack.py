import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Point, shape

from app.routing.graph_router import lognormal_quantile, trip_p90
from app.routing.service import TrafficContext

GHATKOPAR = (19.0940, 72.9280)
EVENING = datetime(2026, 7, 14, 18, 40)


# ---------------------------------------------------------------- city pack (M1)
def test_pack_contents(pack):
    assert 20 <= len(pack.hospitals) <= 30
    assert all(h.display_name.startswith("Hospital ") and "·" in h.display_name for h in pack.hospitals)
    assert {f.id for f in pack.flood_hotspots} >= {"hindmata", "milan_subway", "andheri_subway", "kurla", "sion"}
    assert set(pack.rules["conditions"]) >= {"STEMI", "Stroke", "MajorTrauma", "Obstetric", "RespiratoryFailure"}
    for cls in pack.traffic["classes"].values():
        assert set(cls["multipliers"]) == {"weekday_dry", "weekday_rain", "weekend_dry", "weekend_rain"}
        assert all(len(v) == 96 for v in cls["multipliers"].values())


def test_hospitals_have_valid_geofences(pack):
    for h in pack.hospitals:
        assert h.geofence.contains(Point(h.lon, h.lat))
        assert pack.hospital_at(h.lat, h.lon).id == h.id


def test_engine_has_no_mumbai_constants():
    """Engine code must read only from the city pack (demo script aside)."""
    app = Path(__file__).resolve().parents[1] / "app"
    banned = re.compile(r"Mumbai|Ghatkopar|Hindmata|Powai|Chembur|19\.0\d{2}|72\.9\d{2}")
    offenders = []
    for p in app.rglob("*.py"):
        if p.name in ("demo.py",):
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#")[0]
            if banned.search(code) and '"""' not in line:
                offenders.append(f"{p.name}:{n}: {line.strip()}")
    assert not offenders, offenders


# ---------------------------------------------------------------- routing (M2)
def test_p90_analytic_matches_monte_carlo():
    rng = np.random.default_rng(1)
    mus = rng.uniform(0.2, 2.0, 40)
    sds = mus * 0.35
    rho = 0.35
    # correlated lognormals via a common shock
    n = 200_000
    common = rng.standard_normal(n)
    total = np.zeros(n)
    for m, s in zip(mus, sds):
        s2 = np.log1p((s / m) ** 2)
        z = np.sqrt(rho) * common + np.sqrt(1 - rho) * rng.standard_normal(n)
        total += np.exp(np.log(m) - s2 / 2 + np.sqrt(s2) * z)
    mc = np.quantile(total, 0.9)
    assert trip_p90(mus, sds, rho) == pytest.approx(mc, rel=0.05)


def test_lognormal_quantile_degenerate():
    assert lognormal_quantile(10, 0) == pytest.approx(10)
    assert lognormal_quantile(0, 1) == 0


def test_route_p90_above_mean(pack, routing):
    h = pack.hospital("H02")
    r = routing.route(GHATKOPAR, (h.lat, h.lon), TrafficContext(EVENING, rain=True))
    assert r is not None and r.eta_p90_min > r.eta_min > 0
    assert r.coords[0] == GHATKOPAR and len(r.coords) == len(r.cum_time_min)


def test_rain_and_peak_slow_down(pack, routing):
    h = pack.hospital("H03")
    dest = (h.lat, h.lon)
    night = routing.route(GHATKOPAR, dest, TrafficContext(datetime(2026, 7, 14, 3, 0), rain=False))
    peak = routing.route(GHATKOPAR, dest, TrafficContext(EVENING, rain=False))
    rain = routing.route(GHATKOPAR, dest, TrafficContext(EVENING, rain=True))
    assert night.eta_min < peak.eta_min < rain.eta_min


def test_flood_closure_reroutes(pack, routing):
    h = pack.hospital("H01")
    dry = TrafficContext(EVENING, rain=True)
    wet = TrafficContext(EVENING, rain=True, active_floods=frozenset({"lbs_ghatkopar_underpass"}))
    a = routing.route(GHATKOPAR, (h.lat, h.lon), dry)
    b = routing.route(GHATKOPAR, (h.lat, h.lon), wet)
    assert len(routing.hotspot_edges["lbs_ghatkopar_underpass"]) > 0
    assert b.eta_min > a.eta_min
    assert b.flooded_nearby


def test_isochrones_are_nested(routing):
    iso = routing.isochrone(GHATKOPAR, [10, 20, 30], TrafficContext(EVENING, rain=True))
    polys = [shape(f["geometry"]) for f in iso["features"]]
    assert [f["properties"]["minutes"] for f in iso["features"]] == [10, 20, 30]
    assert polys[0].area < polys[1].area < polys[2].area
    assert polys[2].buffer(1e-6).contains(polys[0].representative_point())


def test_continue_route_keeps_progress(pack, routing):
    h = pack.hospital("H02")
    ctx = TrafficContext(EVENING, rain=True)
    r = routing.route(GHATKOPAR, (h.lat, h.lon), ctx)
    c = routing.continue_route(r, r.eta_min / 2, ctx)
    assert c is not None
    assert c.eta_min == pytest.approx(r.eta_min / 2, rel=0.15)


def test_rings_are_ready_while_hospitals_are_being_asked(routing):
    """A Ready-Check ring waits about 30 s, so the map must not need most of that to draw it (it once took 20 s)."""
    import time
    ctx = TrafficContext(EVENING)
    routing.edge_times(ctx)
    start = time.perf_counter()
    routing.isochrone(GHATKOPAR, [10, 20, 30], ctx)
    assert time.perf_counter() - start < 3
