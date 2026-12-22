"""Build the Mumbai city pack's OSM-derived files (run once, results are committed).

Fetches from OpenStreetMap (Overpass):
  * hospital locations (amenity=hospital) -> ~25 picked, spread across the city
  * locality names (place=suburb|neighbourhood) -> neutral display names
  * the drivable road network (motorway..tertiary + links) via OSMnx

Writes:
  city-packs/<pack>/hospitals.geojson   real locations, neutral names, SIMULATED capabilities
  city-packs/<pack>/road_graph.json.gz  compact graph used by the routing service

Static capabilities and capacities are *assigned* (seeded RNG + tiering), never read from
OSM: they are simulated and labelled as such, so no real hospital's readiness is implied.

Usage:  python scripts/build_city_pack.py --pack city-packs/mumbai
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import random
from pathlib import Path

import requests
import yaml

OVERPASS = "https://overpass-api.de/api/interpreter"
HIGHWAYS = ("motorway|motorway_link|trunk|trunk_link|primary|primary_link|"
            "secondary|secondary_link|tertiary|tertiary_link")


def haversine_m(a, b):
    lat1, lon1 = a
    lat2, lon2 = b
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


MIRRORS = [OVERPASS, "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]


def overpass(query: str) -> dict:
    import time
    last = None
    for attempt in range(6):
        url = MIRRORS[attempt % len(MIRRORS)]
        try:
            r = requests.post(url, data={"data": query}, timeout=180,
                              headers={"User-Agent": "readyroute-citypack-builder/0.1"})
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # transient 429/502/504 are common on public Overpass
            last = exc
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Overpass failed: {last}")


def fetch_hospitals(bbox):
    s, w, n, e = bbox
    q = f"""[out:json][timeout:120];
    nwr["amenity"="hospital"]["name"]({s},{w},{n},{e});
    out center tags;"""
    out = []
    for el in overpass(q)["elements"]:
        c = el.get("center") or {"lat": el.get("lat"), "lon": el.get("lon")}
        if c["lat"] is None:
            continue
        tags = el.get("tags", {})
        out.append({"osm_id": f"{el['type']}/{el['id']}", "lat": c["lat"], "lon": c["lon"],
                    "is_area": el["type"] != "node", "beds": tags.get("beds"),
                    "emergency": tags.get("emergency")})
    return out


def fetch_localities(bbox):
    s, w, n, e = bbox
    q = f"""[out:json][timeout:60];
    node["place"~"suburb|neighbourhood|quarter"]["name"]({s},{w},{n},{e});
    out;"""
    res = []
    for el in overpass(q)["elements"]:
        name = el["tags"].get("name:en") or el["tags"]["name"]
        if name.isascii():
            res.append({"name": name, "lat": el["lat"], "lon": el["lon"],
                        "rank": 0 if el["tags"]["place"] == "suburb" else 1})
    return res


def pick_spread(cands, k, must_near, rng):
    """Farthest-point sampling (prefers mapped areas / emergency tags), seeded by anchors."""
    def score(h):
        return (2 if h["is_area"] else 0) + (2 if h["emergency"] == "yes" else 0)
    pool = sorted(cands, key=lambda h: -score(h))
    chosen = []
    for anchor in must_near:   # guarantee coverage near the demo area
        best = min((h for h in pool if h not in chosen), key=lambda h: haversine_m((h["lat"], h["lon"]), anchor))
        chosen.append(best)
    while len(chosen) < k and len(chosen) < len(pool):
        best, bestd = None, -1
        for h in pool:
            if h in chosen:
                continue
            d = min(haversine_m((h["lat"], h["lon"]), (c["lat"], c["lon"])) for c in chosen) if chosen else 1e9
            d *= 1 + 0.15 * score(h)
            if d > bestd:
                best, bestd = h, d
        chosen.append(best)
    return chosen


def nearest_locality(h, localities):
    best = min(localities, key=lambda l: haversine_m((h["lat"], h["lon"]), (l["lat"], l["lon"])) * (1 + 0.5 * l["rank"]))
    return best["name"]


def er_bay_polygon(lat, lon, half_m=35.0):
    """Approximate ER-bay geofence: a square ~70 m across around the hospital point (SIMULATED)."""
    dlat = half_m / 111_320.0
    dlon = half_m / (111_320.0 * math.cos(math.radians(lat)))
    ring = [[lon - dlon, lat - dlat], [lon + dlon, lat - dlat], [lon + dlon, lat + dlat],
            [lon - dlon, lat + dlat], [lon - dlon, lat - dlat]]
    return [[[round(x, 6), round(y, 6)] for x, y in ring]]


TIERS = {
    # tier: (static capabilities, icu range, vent range, er bays, cath labs)
    "tertiary": (["cath_lab_24x7", "ct", "stroke_unit", "trauma_centre", "obstetric_ot", "nicu",
                  "blood_bank", "ventilators", "icu", "ot"], (14, 30), (6, 14), (5, 8), (1, 2)),
    "secondary": (["ct", "obstetric_ot", "nicu", "blood_bank", "ventilators", "icu", "ot"],
                  (6, 14), (3, 7), (3, 5), (0, 0)),
    "basic": (["ventilators", "icu", "ot"], (2, 6), (1, 3), (2, 3), (0, 0)),
}
SPECIALISTS = {
    "cath_lab_24x7": "interventional_cardiology",
    "stroke_unit": "neurology",
    "trauma_centre": "trauma_surgery",
    "obstetric_ot": "obstetrics",
}


def assign_capabilities(i, rng, forced_tier=None, extra=()):
    tier = forced_tier or rng.choices(["tertiary", "secondary", "basic"], weights=[0.35, 0.4, 0.25])[0]
    caps, icu, vent, bays, cath = TIERS[tier]
    caps = list(caps)
    if tier == "secondary":
        for opt, p in (("cath_lab_24x7", 0.35), ("stroke_unit", 0.3), ("trauma_centre", 0.25)):
            if rng.random() < p:
                caps.append(opt)
    for c in extra:
        if c not in caps:
            caps.append(c)
    caps.sort()
    return {
        "tier": tier,
        "capabilities": caps,
        "specialists": sorted({SPECIALISTS[c] for c in caps if c in SPECIALISTS}),
        "capacity": {
            "icu_beds": rng.randint(*icu),
            "ventilators": rng.randint(*vent),
            "er_bays": rng.randint(*bays),
            "cath_labs": (max(1, rng.randint(*cath)) if "cath_lab_24x7" in caps else 0),
            "ct_scanners": 1 if "ct" in caps else 0,
            "ots": rng.randint(1, 3) if "ot" in caps else 0,
        },
        "base_service_min": {"er_handover": rng.randint(5, 10), "cath_case": rng.randint(45, 75)},
    }


def build_graph(bbox):
    import networkx as nx
    import osmnx as ox
    s, w, n, e = bbox
    ox.settings.use_cache = True
    ox.settings.log_console = False
    G = ox.graph_from_bbox((w, s, e, n), network_type="drive", simplify=True,
                           custom_filter=f'["highway"~"{HIGHWAYS}"]')
    G = ox.truncate.largest_component(G, strongly=True)
    nodes, idx = [], {}
    for i, (nid, d) in enumerate(G.nodes(data=True)):
        idx[nid] = i
        nodes.append([round(d["y"], 6), round(d["x"], 6)])
    edges = []
    for u, v, d in G.edges(data=True):
        hw = d.get("highway")
        hw = hw[0] if isinstance(hw, list) else hw
        name = d.get("name")
        name = name[0] if isinstance(name, list) else name
        geom = d.get("geometry")
        pts = [[round(y, 5), round(x, 5)] for x, y in geom.coords][1:-1] if geom is not None else []
        edges.append([idx[u], idx[v], round(float(d["length"]), 1), hw, name or "", pts])
    return {"nodes": nodes, "edges": edges, "source": "OpenStreetMap contributors (ODbL)",
            "filter": HIGHWAYS}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default="city-packs/mumbai")
    ap.add_argument("--count", type=int, default=25)
    ap.add_argument("--skip-graph", action="store_true")
    args = ap.parse_args()
    pack = Path(args.pack)
    city = yaml.safe_load((pack / "city.yaml").read_text(encoding="utf-8"))
    bbox = city["bbox"]  # [south, west, north, east]
    rng = random.Random(city.get("seed", 7))

    hospitals = fetch_hospitals(bbox)
    if city.get("areas"):
        localities = [{"name": k, "lat": v[0], "lon": v[1], "rank": 0} for k, v in city["areas"].items()]
    else:
        localities = fetch_localities(bbox)
    print(f"OSM: {len(hospitals)} hospitals, {len(localities)} localities")
    anchors = [tuple(a["at"]) for a in city.get("hospital_anchors", [])]
    picked = pick_spread(hospitals, args.count, anchors, rng)

    forced = {i: a for i, a in enumerate(city.get("hospital_anchors", []))}
    feats = []
    for i, h in enumerate(picked):
        hid = f"H{i + 1:02d}"
        area = nearest_locality(h, localities)
        a = forced.get(i, {})
        caps = assign_capabilities(i, rng, a.get("tier"), a.get("extra", ()))
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [round(h["lon"], 6), round(h["lat"], 6)]},
            "properties": {
                "id": hid,
                "display_name": f"Hospital {i + 1:02d} · {area}",
                "area": area,
                "osm_ref": h["osm_id"],
                "location_source": "OpenStreetMap (real location)",
                "er_bay_geofence": {"type": "Polygon", "coordinates": er_bay_polygon(h["lat"], h["lon"])},
                **caps,
                "simulated": True,
                "simulated_fields": ["display_name", "tier", "capabilities", "specialists", "capacity",
                                     "base_service_min", "er_bay_geofence"],
            },
        })
    fc = {"type": "FeatureCollection", "name": "hospitals",
          "note": "Real OSM locations; names neutralised; capabilities/capacity SIMULATED.",
          "features": feats}
    (pack / "hospitals.geojson").write_text(json.dumps(fc, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {len(feats)} hospitals")

    if not args.skip_graph:
        g = build_graph(bbox)
        with gzip.open(pack / "road_graph.json.gz", "wt", encoding="utf-8") as f:
            json.dump(g, f, separators=(",", ":"))
        print(f"wrote graph: {len(g['nodes'])} nodes, {len(g['edges'])} edges")


if __name__ == "__main__":
    main()
