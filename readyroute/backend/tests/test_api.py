import time

import pytest
from fastapi.testclient import TestClient

from conftest import sign_in


@pytest.fixture(scope="module")
def client():
    from app.main import app
    with TestClient(app) as c:
        sign_in(c)
        yield c


def test_health_and_city(client):
    assert client.get("/v1/health").json()["simulated"] is True
    c = client.get("/v1/city").json()
    assert c["name"] and len(c["hospitals"]) >= 20
    assert all(h["simulated"] for h in c["hospitals"])


def test_recommendation_under_3s(client):
    client.post("/v1/demo/scenario", json={})
    t = time.perf_counter()
    r = client.get("/v1/incidents/A7F3/recommendation?fresh=true")
    assert r.status_code == 200
    assert time.perf_counter() - t < 3.0
    rec = r.json()
    assert rec["simulated"] is True and rec["incident"] == "#A7F3"
    assert set(rec["t_eff"]) == {"eta_p90", "wait", "risk", "total"}
    assert rec["why"] and rec["rejected"]


def test_override_then_replay(client):
    from app.main import STATE
    client.post("/v1/demo/scenario", json={})
    STATE.world.advance(1.2)
    r = client.post("/v1/incidents/A7F3/override", json={"hospital_id": "H03", "reason": "road_conditions",
                                                         "actor": "crew"})
    assert r.status_code == 200
    rep = client.get("/v1/audit/A7F3/replay").json()
    assert rep["overrides"] and rep["overrides"][0]["reason"] == "road_conditions"
    assert rep["decisions"] and all(d["replay_consistent"] for d in rep["decisions"])
    assert rep["chain"]["ok"] and rep["contains_pii"] is False
    assert client.get("/v1/audit/verify").json()["ok"] is True


def test_family_page_is_otp_gated(client):
    from app.main import STATE
    res = client.post("/v1/demo/scenario", json={}).json()
    STATE.world.advance(1.2)
    tok = res["family_token"]
    assert client.get(f"/v1/family/{tok}").json() == {"otp_required": True}
    assert client.get(f"/v1/family/{tok}?otp=999999x").status_code == 401
    ok = client.get(f"/v1/family/{tok}?otp={res['family_otp']}").json()
    assert set(ok) == {"destination", "area", "eta", "status", "simulated"}   # destination + ETA only


def test_gateway_and_corridor_audited(client):
    r = client.post("/v1/gateway/108/events", json={"type": "incident.created", "lat": 19.07, "lon": 72.88,
                                                    "message_id": "m-1"})
    assert r.status_code == 200 and r.json()["incident"].startswith("#")
    assert client.post("/v1/gateway/unknown/events", json={}).status_code == 404
    actions = {a["action"] for a in client.get("/v1/audit?limit=500").json()}
    assert "gateway.event" in actions and "corridor.request" in actions


def test_crew_flood_report_closes_hotspot(client):
    r = client.post("/v1/reports", json={"crew_id": "C-2205", "type": "road_flooded",
                                         "location": {"place": "Milan Subway"}, "input": "tap"})
    assert "closed" in r.json()["effect"]
    floods = client.get("/v1/floods").json()
    assert any(f["properties"]["id"] == "milan_subway" and f["properties"]["active"] for f in floods["features"])


def test_voice_intent_needs_confirmation(client):
    r = client.post("/v1/reports/voice", json={"transcript": "Milan subway mein paani bhara hai"}).json()
    assert r["needs_confirmation"] and r["parsed"]["type"] == "road_flooded"
    assert r["parsed"]["place"].startswith("Milan Subway") and r["parsed"]["lang"] == "hi"


def test_readycheck_manual_reply_validation(client):
    assert client.post("/v1/readycheck/rc-nope/reply", json={"hospital_id": "H01", "reply": "accept"}).status_code == 404


def test_heatmap_layers(client):
    client.post("/v1/demo/scenario", json={})
    em = client.get("/v1/heatmap?kind=emergencies").json()
    assert em["simulated"] is True and len(em["features"]) > 100 and em["top"]
    waits = client.get("/v1/heatmap?kind=waits").json()
    # demo parks three ambulances at hospital A's ER bay -> it must rank first
    assert waits["top"] and waits["top"][0]["id"] == "H01"
    assert client.get("/v1/heatmap?kind=nope").status_code == 422
