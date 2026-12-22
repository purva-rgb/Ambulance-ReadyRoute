"""One-click §11 demo scenario: 6:40 pm monsoon evening, STEMI in Ghatkopar. All SIMULATED."""
from __future__ import annotations

from datetime import datetime

DEMO_TRIAGE = {
    "condition": "STEMI", "age_band": "55-60", "sex": "M",
    "vitals": {"hr": 112, "bp": "90/60", "spo2": 94, "gcs": 15, "rr": 22},
    "ecg": None, "interventions": ["aspirin 300mg"], "note": "12-lead ECG: ST elevation (simulated)",
    "simulated": True,
}
DEMO_TRIAGE_2 = {
    "condition": "STEMI", "age_band": "60-65", "sex": "F",
    "vitals": {"hr": 104, "bp": "100/70", "spo2": 95, "gcs": 15, "rr": 20},
    "ecg": None, "interventions": ["aspirin 300mg"], "simulated": True,
}


def roles(pack) -> dict[str, str]:
    out = {}
    for i, a in enumerate(pack.cfg("hospital_anchors", default=[])):
        out[a["role"]] = f"H{i + 1:02d}"
    return out


def run_demo(world, speed: float | None = None, auto_flood: bool = True, second_after_min: float = 3.0) -> dict:
    pack = world.pack
    start = datetime.fromisoformat(pack.cfg("simulation", "default_start", default="2026-07-14T18:40:00"))
    world.reset(start=start, rain=True, auto_emergencies=False)
    if speed:
        world.speed = speed
    world.demo = {"scenario": "§11 worked example", "no_refusals": True, "steps": []}
    r = roles(pack)
    A, B, C = r["demo_A_nearest"], r["demo_B_ready"], r["demo_C_backup"]
    now = world.now_min

    # Hospital states (SIMULATED): A overloaded, B's cath lab finishing a case in 10 min, C free.
    for hid in (A, B, C):
        world.hlive[hid].mode = "script"
    world.hlive[A].units["cath_lab"] = [now + 25.0] * len(world.hlive[A].units.get("cath_lab", [0]))
    world.hlive[B].units["cath_lab"] = [now + 10.0] + [now + 70.0] * (len(world.hlive[B].units["cath_lab"]) - 1)
    world.hlive[C].units["cath_lab"] = [now] + [now + 50.0] * (len(world.hlive[C].units["cath_lab"]) - 1)
    world.hlive[A].script = [{"reply": "silent"}, {"reply": "silent"}]
    world.hlive[B].script = [{"reply": "ready_in", "ready_in_min": 10, "delay_s": 25},
                             {"reply": "decline", "delay_s": 12}]
    world.hlive[C].script = [{"reply": "accept", "delay_s": 15}, {"reply": "accept", "delay_s": 10}]
    # Every other cath lab in the city is mid-case for the next 40 min (SIMULATED), so it declines.
    for h in pack.hospitals:
        if h.id not in (A, B, C) and h.has("cath_lab_24x7"):
            hl = world.hlive[h.id]
            hl.mode = "script"
            hl.units["cath_lab"] = [now + 40.0] * len(hl.units.get("cath_lab", [0]))
            hl.script = [{"reply": "decline", "delay_s": 9}, {"reply": "decline", "delay_s": 9}]

    # Three ambulances parked at A's ER bay for 25+ min (passive GPS will see the dwell).
    ha = pack.hospital(A)
    parked = [world.vehicles[v] for v in ("AMB-13", "AMB-14", "AMB-15")]
    for v, dwell in zip(parked, (25.0, 26.5, 28.0)):
        v.lat, v.lon = ha.lat, ha.lon
        v.status, v.background, v.trip = "at_hospital", True, None
        v.in_geofence = A
        world.readiness.geofence_enter(A, v.id, now - dwell)

    def release_parked():
        yield world.env.timeout(14.0)
        for v in parked:
            v.background = False
            v.status = "returning"
            world.start_trip(v, v.base, "base")
    world.env.process(release_parked())

    loc1 = pack.cfg("locations", "ghatkopar_incident")
    loc2 = pack.cfg("locations", "ghatkopar_incident_2")
    inc1 = world.create_incident(loc1[0], loc1[1], dict(DEMO_TRIAGE), vehicle_id="AMB-01",
                                 family_contact={"phone": "+91 00000 00001"}, source="crew_app",
                                 incident_id="#A7F3")
    world.demo["steps"].append(f"{world.fmt(world.now_min)} #A7F3 STEMI triaged in Ghatkopar; ambulance moving")

    def script():
        if auto_flood:
            yield world.env.timeout(20 / 60)
            world.audit.append("crew:C-2201", "crew.report", "#A7F3",
                               {"type": "road_flooded", "input": "voice", "lang": "hi",
                                "transcript": "LBS Marg underpass mein paani bhara hai", "asr_confidence": 0.91,
                                "confirmed": True, "place": "LBS Marg underpass"})
            world.bus.publish("crew_report", {"report_id": "r-88f1", "crew_id": "C-2201", "type": "road_flooded",
                                              "location": {"place": "LBS Marg underpass"}, "input": "voice",
                                              "lang": "hi", "asr_confidence": 0.91, "confirmed": True})
            world.set_flood("lbs_ghatkopar_underpass", True, source="crew:C-2201")
            world.demo["steps"].append(f"{world.fmt(world.now_min)} Voice report: LBS Marg underpass flooded; routes updated")
            rest = second_after_min - 20 / 60
        else:
            rest = second_after_min
        yield world.env.timeout(rest)
        world.create_incident(loc2[0], loc2[1], dict(DEMO_TRIAGE_2), vehicle_id="AMB-02", source="crew_app",
                              incident_id="#B21C")
        world.demo["steps"].append(f"{world.fmt(world.now_min)} Second STEMI #B21C, 3 min later")
    world.env.process(script())
    world.audit.append("dispatch:D-17", "demo.scenario", None, {"roles": {"A": A, "B": B, "C": C}})
    return {"ok": True, "roles": {"A": A, "B": B, "C": C}, "incident": inc1.id, "family_token": inc1.family_token,
            "family_otp_hint": "printed to backend logs as a MOCK SMS (also returned here for the demo)",
            "family_otp": getattr(inc1, "_otp", None), "start": world.now_dt.isoformat(), "simulated": True}
