"""The §11 worked example, headless: the decision story must hold end to end."""
import pytest

from app.services.demo import run_demo


@pytest.fixture
def demo(world):
    res = run_demo(world)
    world.advance(4.5)     # past both Ready-Checks (sim minutes)
    return world, res["roles"]


def test_initial_recommendation_is_fast_and_ambulance_moves(world):
    run_demo(world)
    inc = world.incidents["#A7F3"]
    assert inc.recommendation["computed_ms"] < 3000
    assert inc.status == "transporting" and world.vehicles["AMB-01"].trip is not None


def test_b_chosen_c_backup_a_released(demo):
    w, roles = demo
    inc = w.incidents["#A7F3"]
    rc = inc.readycheck
    assert rc["status"] == "confirmed"
    assert rc["replies"][roles["B"]]["reply"] == "ready_in"
    assert rc["replies"][roles["C"]]["reply"] == "accept"
    assert roles["A"] in rc["pinged"] and roles["A"] not in rc["replies"]       # A silent
    assert inc.committed_hospital == roles["B"] and inc.backup == roles["C"]
    assert roles["A"] in inc.released
    te = inc.recommendation["t_eff"]
    assert te["total"] == pytest.approx(19, abs=3)
    assert set(te) == {"eta_p90", "wait", "risk", "total"}
    assert inc.prealert_hospital == roles["B"] and inc.prealert["incident"] == "#A7F3"


def test_flood_reroute_and_a_rejected_with_reason(demo):
    w, roles = demo
    assert "lbs_ghatkopar_underpass" in w.active_floods
    rej = {r["id"]: r["reason"] for r in w.incidents["#A7F3"].recommendation["rejected"]}
    assert "ER queue" in rej[roles["A"]] or "low confidence" in rej[roles["A"]]
    assert any("excluded" in r for r in rej.values())


def test_second_stemi_goes_to_a_different_cath_lab(demo):
    w, roles = demo
    a, b = w.incidents["#A7F3"], w.incidents["#B21C"]
    assert b.committed_hospital != a.committed_hospital
    assert b.committed_hospital == roles["C"]


def test_prealert_contains_no_pii(demo):
    w, roles = demo
    pkt = w.incidents["#A7F3"].prealert
    assert "name" not in pkt and "phone" not in pkt and pkt["crew_contact"] == "masked"


def test_override_is_audited_with_reason(demo):
    w, roles = demo
    inc = w.incidents["#B21C"]
    w.override(inc, roles["B"], "clinical_judgement", "crew:C-2202", "patient deteriorating")
    recs = [r for r in w.audit.for_incident("#B21C") if r.action == "override"]
    assert recs and recs[-1].reason == "clinical_judgement"
    assert inc.committed_hospital == roles["B"] and inc.pinned
    assert w.audit.verify()["ok"]


def test_family_otp_and_auto_delete(demo):
    w, _ = demo
    inc = w.incidents["#A7F3"]
    otp = w.demo["family"]["#A7F3"]["otp"]
    assert w.vault.incident_for(inc.family_token, otp) == "#A7F3"
    assert w.vault.incident_for(inc.family_token, "000000" if otp != "000000" else "111111") is None
    w.advance(60)          # treated, closed, retention elapsed
    assert inc.status == "treated"
    assert w.vault.count() == 0
