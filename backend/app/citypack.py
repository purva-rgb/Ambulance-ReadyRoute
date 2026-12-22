"""City pack loader. The engine reads ALL city-specific data from here (§9.3)."""
from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from shapely.geometry import Point, shape


@dataclass
class Hospital:
    id: str
    display_name: str
    area: str
    lat: float
    lon: float
    tier: str
    capabilities: list[str]
    specialists: list[str]
    capacity: dict[str, int]
    base_service_min: dict[str, float]
    geofence: Any  # shapely Polygon
    osm_ref: str = ""

    def has(self, cap: str) -> bool:
        return cap in self.capabilities

    def public(self) -> dict:
        return {
            "id": self.id, "display_name": self.display_name, "area": self.area,
            "lat": self.lat, "lon": self.lon, "tier": self.tier,
            "capabilities": self.capabilities, "specialists": self.specialists,
            "capacity": self.capacity, "location_source": "OpenStreetMap (real location)",
            "simulated": True,
        }


@dataclass
class FloodHotspot:
    id: str
    name: str
    polygon: Any
    mode: str = "close"
    penalty_factor: float = 4.0
    aliases: list[str] = field(default_factory=list)

    def geojson(self) -> dict:
        return {"type": "Feature", "geometry": self.polygon.__geo_interface__,
                "properties": {"id": self.id, "name": self.name, "mode": self.mode, "simulated": True}}


@dataclass
class CityPack:
    path: Path
    city: dict
    hospitals: list[Hospital]
    rules: dict
    flood_hotspots: list[FloodHotspot]
    corridors: dict
    traffic: dict
    wards: dict
    partners: dict
    events: dict
    graph_path: Path

    # -- convenience -------------------------------------------------------
    @property
    def name(self) -> str:
        return self.city["name"]

    def hospital(self, hid: str) -> Hospital:
        for h in self.hospitals:
            if h.id == hid:
                return h
        raise KeyError(hid)

    def condition(self, name: str) -> dict:
        return self.rules["conditions"][name]

    def priority_weight(self, priority: str) -> float:
        return float(self.rules["priorities"][priority]["weight"])

    def hotspot(self, key: str) -> FloodHotspot:
        k = key.lower().strip()
        for f in self.flood_hotspots:
            if f.id == k or k in f.aliases or k in f.name.lower():
                return f
        raise KeyError(key)

    def cfg(self, *keys, default=None):
        d: Any = self.city
        for k in keys:
            if not isinstance(d, dict) or k not in d:
                return default
            d = d[k]
        return d

    def hospital_at(self, lat: float, lon: float) -> Hospital | None:
        p = Point(lon, lat)
        for h in self.hospitals:
            if h.geofence.contains(p):
                return h
        return None

    def load_graph(self) -> dict:
        with gzip.open(self.graph_path, "rt", encoding="utf-8") as f:
            return json.load(f)


def _yaml(p: Path) -> dict:
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}


def load_city_pack(path: str | Path) -> CityPack:
    p = Path(path)
    city = _yaml(p / "city.yaml")
    hj = json.loads((p / "hospitals.geojson").read_text(encoding="utf-8"))
    hospitals = []
    for f in hj["features"]:
        pr = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        hospitals.append(Hospital(
            id=pr["id"], display_name=pr["display_name"], area=pr["area"], lat=lat, lon=lon,
            tier=pr["tier"], capabilities=list(pr["capabilities"]), specialists=list(pr["specialists"]),
            capacity=dict(pr["capacity"]), base_service_min=dict(pr["base_service_min"]),
            geofence=shape(pr["er_bay_geofence"]), osm_ref=pr.get("osm_ref", ""),
        ))
    fj = json.loads((p / "flood_hotspots.geojson").read_text(encoding="utf-8"))
    hotspots = [FloodHotspot(id=f["properties"]["id"], name=f["properties"]["name"],
                             polygon=shape(f["geometry"]), mode=f["properties"].get("mode", "close"),
                             penalty_factor=float(f["properties"].get("penalty_factor", 4.0)),
                             aliases=[a.lower() for a in f["properties"].get("aliases", [])])
                for f in fj["features"]]
    pack = CityPack(path=p, city=city, hospitals=hospitals, rules=_yaml(p / "capability_rules.yaml"),
                    flood_hotspots=hotspots, corridors=_yaml(p / "corridors.yaml"),
                    traffic=_yaml(p / "traffic_profiles.yaml"), wards=_yaml(p / "wards.yaml"),
                    partners=_yaml(p / "partners.yaml"), events=_yaml(p / "events_calendar.yaml"),
                    graph_path=p / "road_graph.json.gz")
    validate(pack)
    return pack


def validate(pack: CityPack) -> None:
    errs = []
    for key in ("name", "timezone", "bbox", "map_center"):
        if key not in pack.city:
            errs.append(f"city.yaml missing {key}")
    ids = [h.id for h in pack.hospitals]
    if len(set(ids)) != len(ids):
        errs.append("duplicate hospital ids")
    known_caps = {c for h in pack.hospitals for c in h.capabilities}
    for name, c in pack.rules.get("conditions", {}).items():
        if c["priority"] not in pack.rules.get("priorities", {}):
            errs.append(f"rule {name}: unknown priority")
        for cap in c.get("requires_static", []):
            if cap not in known_caps:
                errs.append(f"rule {name}: no hospital has {cap}")
    for h in pack.hospitals:
        if not h.geofence.is_valid or not h.geofence.contains(Point(h.lon, h.lat)):
            errs.append(f"{h.id}: bad geofence")
    if "classes" not in pack.traffic:
        errs.append("traffic_profiles missing classes")
    else:
        for cls, e in pack.traffic["classes"].items():
            for k, arr in e["multipliers"].items():
                if len(arr) != 96:
                    errs.append(f"traffic {cls}/{k}: expected 96 buckets")
    if not pack.graph_path.exists():
        errs.append("road_graph.json.gz missing")
    if errs:
        raise ValueError("Invalid city pack: " + "; ".join(errs))


@lru_cache
def get_city_pack(path: str | None = None) -> CityPack:
    from .config import get_settings
    return load_city_pack(path or get_settings().city_pack)
