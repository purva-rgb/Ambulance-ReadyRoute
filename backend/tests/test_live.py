"""Live mode: nothing is generated, every step comes from a person."""
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import sign_in

GHATKOPAR = (19.0860, 72.9080)
TRIAGE = {"condition": "STEMI", "age_band": "55-60", "sex": "M", "vitals": {"hr": 110}}


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 22, 10, 0)

    def __call__(self):
        return self.t


def build(pack, routing, clock):
    from app.audit.chain import AuditLog
    from app.events import EventBus, WsHub
    from app.live.world import LiveWorld
    from app.vault.vault import MemoryVault
    return LiveWorld(pack, routing, EventBus(None), WsHub(), AuditLog(), MemoryVault(), now=clock)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def live(pack, routing, clock):
    return build(pack, routing, clock)


def later(w, clock, minutes):
    clock.t += timedelta(minutes=minutes)
    w.tick(0.5)


def call(w, **kw):
    return w.create_incident(*GHATKOPAR, None, source="dispatch", at_scene=False, condition_hint="STEMI", **kw)


def on_way(w, clock):
    """An emergency with a confirmed hospital."""
    w.add_vehicle("AMB-1", 19.09, 72.90)
    inc = call(w)
    w.arrive_scene(inc, "dispatch")
    w.set_triage(inc, dict(TRIAGE))
    later(w, clock, 0.05)
    from app.services import readycheck
    rc = inc.readycheck
    hid = next(iter(rc["pinged"]))
    readycheck.reply(w, rc["check_id"], hid, "accept", None)
    later(w, clock, 1)
    assert rc["status"] == "confirmed" and inc.committed_hospital == hid
    return inc, hid


def test_starts_empty_and_stays_empty(live, clock):
    later(live, clock, 240)
    s = live.snapshot()
    assert s["mode"] == "live" and s["simulated"] is False
    assert s["vehicles"] == [] and s["incidents"] == []
    assert s["clock"].startswith("2026-12-22T14:00")
    assert all(h["status_known"] is False and h["reported"] is None for h in s["hospitals"])


def test_ambulance_does_not_move_or_arrive_by_itself(live, clock):
    v = live.add_vehicle("AMB-1", 19.09, 72.90)
    inc = call(live)
    assert inc.status == "dispatched" and inc.triage is None and inc.reported_condition == "STEMI"
    later(live, clock, 90)
    assert (v.lat, v.lon) == (19.09, 72.90) and inc.status == "dispatched" and inc.triage is None


def test_no_free_ambulance_then_assign(live):
    inc = call(live)
    assert inc.vehicle_id is None and inc.status == "awaiting_ambulance"
    live.add_vehicle("AMB-1", 19.09, 72.90)
    live.assign(inc, "AMB-1")
    assert inc.status == "dispatched"


def test_hospitals_are_never_answered_for(live, clock):
    live.add_vehicle("AMB-1", 19.09, 72.90)
    inc = call(live)
    live.arrive_scene(inc, "dispatch")
    live.set_triage(inc, dict(TRIAGE))
    later(live, clock, 5)
    assert inc.readycheck["replies"] == {} and inc.readycheck["status"] == "no_answer" and inc.escalated
    assert inc.prealert["ecg"] is None and inc.prealert["simulated"] is False
    assert any("sent no status" in w for w in inc.recommendation["why"])      # an assumption is called one
    assert inc.corridor is None                       # no police link, so none is claimed


def test_full_case(live, clock):
    inc, hid = on_way(live, clock)
    h = live.pack.hospital(hid)
    before = inc.public(live)["eta_min"]
    live.gps_update(live.vehicles["AMB-1"], (h.lat + GHATKOPAR[0]) / 2, (h.lon + GHATKOPAR[1]) / 2)
    assert inc.public(live)["eta_min"] != before
    live.gps_update(live.vehicles["AMB-1"], h.lat, h.lon)
    assert inc.status == "at_hospital"
    later(live, clock, 12)
    assert live.readiness.gps_signal(hid, live.now_min)["current"] == 1
    live.handover(inc, "crew:AMB-1")
    assert inc.status == "treated" and live.vehicles["AMB-1"].status == "idle"
    assert live.readiness.gps_signal(hid, live.now_min)["current"] == 0


def test_closed_case_does_not_show_the_next_patients_trip(live, clock):
    first, hid = on_way(live, clock)
    live.arrive_hospital(first, "dispatch")
    live.handover(first, "dispatch")
    second = call(live)
    assert second.public(live)["scene_eta_min"] is not None
    live.arrive_scene(second, "dispatch")
    live.set_triage(second, dict(TRIAGE))
    assert second.public(live)["eta_min"] is not None
    assert first.public(live)["eta_min"] is None and first.public(live)["scene_eta_min"] is None


def test_refusal_finds_another_hospital(live, clock):
    inc, hid = on_way(live, clock)
    live.arrive_hospital(inc, "crew:AMB-1")
    live.refuse(inc, "crew:AMB-1")
    assert inc.status == "transporting" and inc.committed_hospital != hid


def test_hand_picked_hospital_is_not_overruled(live, clock):
    live.add_vehicle("AMB-1", 19.09, 72.90)
    inc = call(live)
    live.arrive_scene(inc, "dispatch")
    live.set_triage(inc, dict(TRIAGE))
    later(live, clock, 0.05)
    from app.services import readycheck
    rc = inc.readycheck
    asked = next(iter(rc["pinged"]))
    mine = next(h.id for h in live.pack.hospitals if h.id not in rc["pinged"] and h.has("cath_lab_24x7"))
    live.override(inc, mine, "clinical_judgement", "dispatch")
    readycheck.reply(live, rc["check_id"], asked, "accept", None)
    later(live, clock, 3)
    assert inc.committed_hospital == mine and rc["status"] == "overridden"


def test_status_goes_stale(live, clock):
    live.hospital_status("H01", {"icu_beds_free": 2, "cath_lab": {"status": "available"}})
    assert live.status_info("H01")["status_known"] is True
    later(live, clock, 180)
    assert live.status_info("H01")["status_known"] is False and live.status_info("H01")["reported"]


def test_state_survives_restart(pack, routing, live, clock):
    live.hospital_status("H01", {"icu_beds_free": 2})
    inc, hid = on_way(live, clock)
    saved = json.loads(json.dumps(live.dump(), default=str))
    clock.t += timedelta(minutes=3)
    again = build(pack, routing, clock)
    again.restore(saved)
    i2 = again.incidents[inc.id]
    assert i2.status == "transporting" and i2.committed_hospital == hid
    assert i2.public(again)["created"] == inc.public(live)["created"]
    assert again.reports["H01"]["resources"] == {"icu_beds_free": 2}
    again.arrive_hospital(i2, "dispatch")
    again.handover(i2, "dispatch")
    assert i2.status == "treated"


@pytest.fixture
def client():
    from app.main import STATE, app, set_mode
    with TestClient(app) as c:
        sign_in(c)
        set_mode("live")
        yield c
        STATE.worlds.pop("live", None)


def test_api_live_flow(client):
    assert client.post("/v1/demo/scenario", json={}).status_code == 409
    assert client.post("/v1/sim/emergency", json={}).status_code == 409
    assert client.post("/v1/vehicles", json={"id": "amb-1", "lat": 19.09, "lon": 72.9}).json()["id"] == "AMB-1"
    assert client.post("/v1/vehicles", json={"id": "AMB-1", "lat": 19.09, "lon": 72.9}).status_code == 409
    assert client.post("/v1/vehicles", json={"id": "AMB-2", "lat": 28.6, "lon": 77.2}).status_code == 422
    body = {"lat": GHATKOPAR[0], "lon": GHATKOPAR[1], "source": "dispatch", "at_scene": False,
            "reported_condition": "STEMI", "vehicle_id": "AMB-1", "family_contact": {"phone": "+91 00000 00001"}}
    r = client.post("/v1/incidents", json=body).json()
    assert r["status"] == "dispatched" and r["simulated"] is False and len(r["family"]["otp"]) == 6
    assert client.get(f"/v1/family/{r['family']['token']}?otp={r['family']['otp']}").status_code == 200
    assert client.post("/v1/incidents", json=body).status_code == 409           # ambulance is busy
    iid = r["id"].strip("#")
    assert "family" not in client.get(f"/v1/incidents/{iid}").json()             # the code is shown once
    assert client.post(f"/v1/incidents/{iid}/override", json={"hospital_id": "H01", "reason": "other"}).status_code == 409
    assert client.post(f"/v1/incidents/{iid}/step", json={"step": "handed_over"}).status_code == 409
    assert client.post("/v1/mode", json={"mode": "demo"}).status_code == 409     # real emergency still open
    assert client.post(f"/v1/incidents/{iid}/step", json={"step": "at_patient"}).json()["status"] == "on_scene"
    done = client.patch(f"/v1/incidents/{iid}/triage", json=TRIAGE).json()
    assert done["status"] == "transporting" and done["recommendation"]["simulated"] is False
    assert client.post(f"/v1/incidents/{iid}/step", json={"step": "cancel"}).status_code == 422
    assert client.post(f"/v1/incidents/{iid}/step", json={"step": "cancel", "reason": "false alarm"}).status_code == 200
    assert client.post("/v1/mode", json={"mode": "demo"}).json()["mode"] == "demo"
    assert client.post("/v1/mode", json={"mode": "live"}).json()["mode"] == "live"
    assert len(client.get("/v1/state").json()["incidents"]) == 1                 # real entries kept through the demo


def test_api_hospital_status_and_heatmap(client):
    assert client.get("/v1/heatmap").json()["features"] == []
    assert client.get("/v1/heatmap?sample=true").json()["simulated"] is True
    ok = client.post("/v1/hospitals/H01/status", json={"hospital_id": "H01", "resources": {"icu_beds_free": 3}})
    assert ok.status_code == 200
    assert client.post("/v1/hospitals/H01/status", json={"hospital_id": "H01", "resources": {}}).status_code == 422
    assert client.post("/v1/hospitals/H01/status",
                       json={"hospital_id": "H01", "resources": {"icu_beds_free": -1}}).status_code == 422
    h = client.get("/v1/hospitals/H01").json()
    assert h["reported"] == {"icu_beds_free": 3} and h["status_known"] and h["simulated"] is False
    assert client.get("/v1/hospitals/H02").json()["status_known"] is False
