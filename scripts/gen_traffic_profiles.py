"""Generate city-packs/<pack>/traffic_profiles.yaml: SIMULATED speed multipliers.

Table shape: road_class x 15-min bucket (96) x {weekday, weekend} x {dry, rain}.
Modelled from a double-peak congestion curve; can later be calibrated from fleet GPS traces.
"""
import argparse
import math
from pathlib import Path

import yaml

CLASSES = {
    # free-flow km/h, coefficient of variation of travel time (dry), rain speed factor, rain CV add
    "motorway":  (62, 0.30, 0.72, 0.12),
    "trunk":     (50, 0.32, 0.70, 0.12),
    "primary":   (38, 0.30, 0.68, 0.12),
    "secondary": (30, 0.28, 0.70, 0.10),
    "tertiary":  (25, 0.26, 0.72, 0.10),
}
# how strongly each class feels congestion (arterials worst)
SENSITIVITY = {"motorway": 0.95, "trunk": 1.0, "primary": 1.0, "secondary": 0.85, "tertiary": 0.7}


def bump(h, centre, width, depth):
    return depth * math.exp(-((h - centre) / width) ** 2)


def curve(h, weekend):
    if weekend:
        c = bump(h, 12.5, 2.5, 0.25) + bump(h, 19.0, 2.5, 0.35)
    else:
        c = bump(h, 9.75, 1.5, 0.40) + bump(h, 19.0, 1.8, 0.45) + bump(h, 13.5, 2.5, 0.15)
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default="city-packs/mumbai")
    a = ap.parse_args()
    profiles = {}
    for cls, (ff, cv, rain_f, rain_cv) in CLASSES.items():
        entry = {"free_flow_kmh": ff, "cv_dry": cv, "cv_rain": round(cv + rain_cv, 3), "multipliers": {}}
        for day in ("weekday", "weekend"):
            for wx in ("dry", "rain"):
                vals = []
                for b in range(96):
                    h = b / 4 + 0.125
                    m = 1.0 - SENSITIVITY[cls] * curve(h, day == "weekend")
                    if wx == "rain":
                        m *= rain_f
                    vals.append(round(max(0.18, m), 3))
                entry["multipliers"][f"{day}_{wx}"] = vals
        profiles[cls] = entry
    doc = {
        "simulated": True,
        "note": "SIMULATED speed multipliers: road_class x 15-min bucket (96, local time) x weekday/weekend x dry/rain.",
        "bucket_minutes": 15,
        "link_suffix_maps_to_parent": True,
        "unknown_class": "tertiary",
        "correlation_rho": 0.35,
        "classes": profiles,
    }
    out = Path(a.pack) / "traffic_profiles.yaml"
    out.write_text(yaml.safe_dump(doc, sort_keys=False, width=200), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
