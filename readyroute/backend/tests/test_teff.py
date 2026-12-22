import pytest

from app.matching.teff import r_penalty, t_eff
from app.models.schemas import TEff


def test_formula_terms_and_total():
    # T_eff = ETA_P90 + max(0, T_ready - ETA) + (1 - C) * R_penalty
    te = t_eff(eta_p90=16, eta=12, t_ready=10, confidence=0.82, r_penalty=17)
    assert te.wait == 0.0                       # ready before the ambulance arrives
    assert te.risk == pytest.approx(3.1, abs=0.05)
    assert te.total == pytest.approx(16 + 0 + 0.18 * 17, abs=0.05)


def test_wait_only_when_ready_after_arrival():
    te = t_eff(eta_p90=9, eta=7, t_ready=25, confidence=0.9, r_penalty=20)
    assert te.wait == pytest.approx(18)
    assert te.total == pytest.approx(9 + 18 + 2)


def test_no_door_term_in_breakdown():
    fields = set(TEff.model_fields)
    assert fields == {"eta_p90", "wait", "risk", "total"}
    assert "door" not in t_eff(10, 8, 0, 1.0, 10).model_dump()


def test_full_confidence_has_no_risk():
    assert t_eff(10, 8, 0, 1.0, 30).risk == 0.0
    assert t_eff(10, 8, 0, 0.0, 30).risk == 30.0


def test_confident_far_hospital_beats_unreliable_near_one():
    near = t_eff(eta_p90=7, eta=5, t_ready=0, confidence=0.3, r_penalty=25)
    far = t_eff(eta_p90=12, eta=9, t_ready=0, confidence=0.95, r_penalty=25)
    assert far.total < near.total


@pytest.mark.parametrize("c", [-0.1, 1.1])
def test_rejects_bad_confidence(c):
    with pytest.raises(ValueError):
        t_eff(10, 8, 0, c, 10)


def test_rejects_negative_times():
    with pytest.raises(ValueError):
        t_eff(-1, 8, 0, 0.5, 10)


def test_r_penalty():
    assert r_penalty(8, 12) == 20
    assert r_penalty(8, None) == 28
