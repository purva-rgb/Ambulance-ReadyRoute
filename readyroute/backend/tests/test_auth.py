"""Who may do what. Every endpoint is checked, so a new one that forgets its rule fails here."""
import re

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conftest import TEST_PASSWORD, sign_in

PLACE = {"lat": 19.0860, "lon": 72.9080}
TRIAGE = {"condition": "STEMI", "vitals": {}}


@pytest.fixture
def desk():
    from app import auth
    from app.main import STATE, app, set_mode
    auth.login_limit.fails.clear()
    auth.family_limit.fails.clear()
    with TestClient(app) as c:
        sign_in(c)
        set_mode("live")
        for vid in ("AMB-1", "AMB-2"):
            assert c.post("/v1/vehicles", json={"id": vid, "lat": 19.09, "lon": 72.9}).status_code == 200
        yield c
        STATE.worlds.pop("live", None)


def other(desk, role=None, scope=None):
    """A second browser, signed in as a new account (or not signed in at all)."""
    c = TestClient(desk.app)
    if role:
        a = desk.post("/v1/accounts", json={"username": f"{role}-{scope}", "role": role, "scope": scope}).json()
        r = c.post("/v1/auth/login", json={"username": a["username"], "password": a["password"]})
        assert r.status_code == 200, r.text
    return c


def every_endpoint(app):
    fill = {"hid": "H01", "vid": "AMB-1", "iid": "FFFF", "check_id": "rc-1", "token": "t", "partner": "108",
            "username": "desk-1"}
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            yield method.upper(), path, re.sub(r"{(\w+)}", lambda m: fill[m[1]], path)


def test_nothing_works_without_signing_in(desk):
    from app.auth import PUBLIC
    anon, checked = other(desk), 0
    for method, path, url in every_endpoint(desk.app):
        if (method, path) in PUBLIC or path.startswith("/v1/auth/"):
            continue
        assert anon.request(method, url, json={}).status_code == 401, (method, path)
        checked += 1
    assert checked > 40
    assert anon.post("/v1/gateway/108/events", json={"type": "incident.created", **PLACE}).status_code == 401


@pytest.mark.parametrize("role,scope", [("crew", "AMB-2"), ("hospital", "H02")])
def test_other_roles_are_denied_by_default(desk, role, scope):
    """Accounts for AMB-2 / H02 reach none of dispatch's endpoints, nor those of AMB-1 / H01."""
    from app.auth import PUBLIC, SCOPED
    c = other(desk, role, scope)
    for method, path, url in every_endpoint(desk.app):
        if (method, path) in PUBLIC or path.startswith("/v1/auth/") or path == "/v1/city":
            continue
        rule = SCOPED.get((method, path), {})
        if role in rule and rule[role] is None:
            continue                          # depends on the body: covered below
        assert c.request(method, url, json={}).status_code == 403, (role, method, path)


def test_crew_only_touches_its_own_case(desk):
    a, b = other(desk, "crew", "AMB-1"), other(desk, "crew", "AMB-2")
    case = desk.post("/v1/incidents", json={**PLACE, "source": "dispatch", "at_scene": False, "vehicle_id": "AMB-1"}).json()
    url = f"/v1/incidents/{case['id'][1:]}"
    assert a.get("/v1/crew/AMB-1").json()["incident"]["id"] == case["id"]
    assert b.post(f"{url}/step", json={"step": "at_patient"}).status_code == 403
    assert b.patch(f"{url}/triage", json=TRIAGE).status_code == 403
    assert b.post(f"{url}/override", json={"hospital_id": "H01", "reason": "other"}).status_code == 403
    assert a.post(f"{url}/step", json={"step": "cancel", "reason": "x"}).status_code == 403
    assert a.post(f"{url}/step", json={"step": "at_patient"}).status_code == 200
    assert a.patch(f"{url}/triage", json=TRIAGE).status_code == 200
    assert a.post("/v1/incidents", json={**PLACE, "triage": TRIAGE}).status_code == 409      # already on a case
    # a crew cannot start a case, or report, in another ambulance's name
    own = b.post("/v1/incidents", json={**PLACE, "vehicle_id": "AMB-1", "triage": TRIAGE}).json()
    assert own["vehicle"] == "AMB-2"
    rep = b.post("/v1/reports", json={"crew_id": "C-AMB-1", "type": "road_blocked", "location": PLACE}).json()
    assert rep["report"]["crew_id"] == "C-AMB-2"
    far = next(h["id"] for h in desk.get("/v1/hospitals").json() if h["id"] != own["hospital"])
    assert b.post("/v1/reports", json={"type": "er_crowded", "hospital_id": far}).status_code == 403


def test_hospital_only_answers_for_itself(desk):
    h1 = other(desk, "hospital", "H01")
    assert h1.get("/v1/hospitals/H01").status_code == 200
    ok = {"hospital_id": "H01", "resources": {"icu_beds_free": 2}}
    assert h1.post("/v1/hospitals/H01/status", json=ok).status_code == 200
    assert h1.post("/v1/hospitals/H01/status", json={**ok, "hospital_id": "H02"}).status_code == 400
    assert h1.post("/v1/readycheck/rc-1/reply", json={"hospital_id": "H02", "reply": "accept"}).status_code == 403
    case = desk.post("/v1/incidents", json={**PLACE, "source": "dispatch"}).json()
    assert h1.post(f"/v1/prealerts/{case['id'][1:]}/ack", json={"hospital_id": "H02", "action": "decline"}).status_code == 403


def test_live_screens_need_the_right_account(desk):
    crew = other(desk, "crew", "AMB-1")
    with crew.websocket_connect("/v1/ws/crew/AMB-1") as ws:
        assert ws.receive_json()["type"] == "crew"
    for c, path in ((crew, "/v1/ws/crew/AMB-2"), (crew, "/v1/ws/dispatch"), (crew, "/v1/hospitals/H01/alerts"),
                    (other(desk), "/v1/ws/dispatch")):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(path):
                pass
    with pytest.raises(WebSocketDisconnect):
        with desk.websocket_connect("/v1/ws/dispatch", headers={"origin": "https://evil.example"}):
            pass


def test_open_screen_closes_when_account_is_removed(desk, monkeypatch):
    from app.api import ws as ws_mod
    monkeypatch.setattr(ws_mod, "RECHECK_S", 0.2)
    h = other(desk, "hospital", "H01")
    with h.websocket_connect("/v1/hospitals/H01/alerts") as s:
        assert s.receive_json()["type"] == "hello"
        assert desk.delete("/v1/accounts/hospital-h01").status_code == 200
        with pytest.raises(WebSocketDisconnect):
            while True:
                s.receive_json()
    assert h.get("/v1/hospitals/H01").status_code == 401


def test_setup_works_once(desk):
    anon = other(desk)
    assert anon.get("/v1/auth/me").json() == {"user": None, "setup": False}
    assert anon.post("/v1/auth/setup", json={"username": "intruder", "password": TEST_PASSWORD}).status_code == 409


def test_wrong_password_is_vague_and_limited(desk):
    c = other(desk)
    no_user = c.post("/v1/auth/login", json={"username": "nobody", "password": "x"})
    bad = c.post("/v1/auth/login", json={"username": "desk-1", "password": "x"})
    assert (no_user.status_code, no_user.json()) == (bad.status_code, bad.json()) and bad.status_code == 401
    for _ in range(7):
        c.post("/v1/auth/login", json={"username": "desk-1", "password": "x"})
    assert c.post("/v1/auth/login", json={"username": "desk-1", "password": TEST_PASSWORD}).status_code == 429


def test_passwords_and_sessions(desk):
    from app.main import STATE
    first, second = other(desk, "crew", "AMB-1"), TestClient(desk.app)
    new = desk.post("/v1/accounts/crew-amb-1/reset").json()["password"]
    assert first.get("/v1/crew/AMB-1").status_code == 401                          # a reset signs everyone out
    for c in (first, second):
        assert c.post("/v1/auth/login", json={"username": "crew-amb-1", "password": new}).status_code == 200
    assert first.post("/v1/auth/password", json={"old": "nope", "new": "another-long-one"}).status_code == 403
    assert first.post("/v1/auth/password", json={"old": new, "new": "short"}).status_code == 422
    assert first.post("/v1/auth/password", json={"old": new, "new": "another-long-one"}).status_code == 200
    assert first.get("/v1/crew/AMB-1").status_code == 200 and second.get("/v1/crew/AMB-1").status_code == 401
    cookie = first.cookies.get("sanjeevani_session")
    first.post("/v1/auth/logout")
    first.cookies.set("sanjeevani_session", cookie)
    assert first.get("/v1/crew/AMB-1").status_code == 401                          # the old cookie is dead too
    stored = repr(STATE.accounts.users) + repr(STATE.accounts.sessions)
    assert new not in stored and "another-long-one" not in stored and cookie not in stored
    assert desk.delete("/v1/accounts/desk-1").status_code == 409


def test_session_expires(desk):
    from app.main import STATE
    th, (user, _) = next(iter(STATE.accounts.sessions.items()))
    STATE.accounts.sessions[th] = (user, 0.0)
    assert desk.get("/v1/state").status_code == 401


def test_cookie_flags(desk):
    def login(**h):
        return other(desk).post("/v1/auth/login", json={"username": "desk-1", "password": TEST_PASSWORD}, headers=h).headers["set-cookie"]
    plain, tls = login(), login(**{"x-forwarded-proto": "https"})
    assert "HttpOnly" in plain and "SameSite=lax" in plain and "Secure" not in plain
    assert "Secure" in tls


def test_audit_names_the_account(desk):
    desk.post("/v1/hospitals/H01/status", json={"hospital_id": "H01", "resources": {"icu_beds_free": 1}})
    other(desk, "hospital", "H02").post("/v1/hospitals/H02/status", json={"hospital_id": "H02", "resources": {"icu_beds_free": 1}})
    log = desk.get("/v1/audit?limit=200").json()
    actors = [a["actor"] for a in log if a["action"] == "hospital.status"]
    assert actors == ["dispatch:desk-1 for hospital:H01", "hospital:H02"]
    assert "dispatch:desk-1" in [a["actor"] for a in log if a["action"] == "vehicle.added"]
    assert TEST_PASSWORD not in repr(log)
    assert desk.get("/v1/audit/verify").json()["ok"]


def test_family_code_cannot_be_guessed(desk):
    r = desk.post("/v1/incidents", json={**PLACE, "source": "dispatch", "family_contact": {"phone": "+91 00000 00001"}}).json()
    anon, url = other(desk), f"/v1/family/{r['family']['token']}"
    seen = anon.get(f"{url}?otp={r['family']['otp']}")
    assert seen.status_code == 200 and seen.json()["status"] == "ambulance going to the patient"
    for _ in range(8):
        assert anon.get(f"{url}?otp=wrong1").status_code == 401
    assert anon.get(f"{url}?otp={r['family']['otp']}").status_code == 429
