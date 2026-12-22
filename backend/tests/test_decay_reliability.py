import math
from datetime import datetime

import pytest

from app.readiness.decay import DecayPolicy, decayed_weight
from app.readiness.fusion import Observation, ReadinessModel
from app.readiness.reliability import Reliability


# ---------------------------------------------------------------- confidence decay
def test_decay_formula():
    assert decayed_weight(1.0, 0, 20) == 1.0
    assert decayed_weight(1.0, 20, 20) == pytest.approx(math.exp(-1))
    assert decayed_weight(0.6, 40, 20) == pytest.approx(0.6 * math.exp(-2))


def test_static_never_decays():
    assert decayed_weight(0.3, 10_000, None) == 0.3


def test_taus_from_city_pack(pack):
    d = DecayPolicy.from_pack(pack)
    assert d.tau == {"gps": 20, "crew": 45, "feed": 60, "static": None}
    # a 3-hour-old crew report counts for little
    assert d.weight("crew", 180) < 0.02
    # at equal age, slower-decaying feed keeps more weight than GPS
    assert d.weight("feed", 30) / d.base["feed"] > d.weight("gps", 30) / d.base["gps"]


def test_stale_feed_lowers_confidence(pack):
    m = ReadinessModel(pack)
    hid = next(h.id for h in pack.hospitals if h.has("cath_lab_24x7"))
    when = datetime(2026, 7, 14, 18, 40)
    m.add(hid, Observation("feed", 0.0, "cath_lab", 1.0, 0.0, "feed: available"))
    fresh = m.estimate(hid, "cath_lab", 1.0, when, rain=True)
    stale = m.estimate(hid, "cath_lab", 180.0, when, rain=True)
    assert fresh.confidence > stale.confidence


# ---------------------------------------------------------------- reliability
def test_beta_updates():
    r = Reliability(4, 1)
    assert r.mean == pytest.approx(0.8)
    r.update("accepted_fast")
    assert (r.alpha, r.beta) == (5, 1)
    r.update("refused")
    assert r.beta == 2.5
    r.update("redirected")
    assert r.beta == 3.5
    r.update("accepted_slow")
    assert (r.alpha, r.beta) == (5.5, 4.0)


def test_overclaiming_hospital_loses_reliability_and_confidence(pack):
    m = ReadinessModel(pack)
    hid = next(h.id for h in pack.hospitals if h.has("cath_lab_24x7"))
    when = datetime(2026, 7, 14, 18, 40)
    m.add(hid, Observation("feed", 0.0, "cath_lab", 1.0, 0.0, "feed: available"))
    before = m.estimate(hid, "cath_lab", 1.0, when, rain=False).confidence
    for _ in range(4):
        m.record_outcome(hid, "refused")
    after = m.estimate(hid, "cath_lab", 1.0, when, rain=False).confidence
    assert m.reliability[hid].mean < 0.8
    assert after < before


def test_unknown_outcome():
    with pytest.raises(ValueError):
        Reliability().update("teleported")


# ---------------------------------------------------------------- GPS dwell feeds T_ready and C
def test_er_dwell_raises_t_ready_and_lowers_confidence(pack):
    m = ReadinessModel(pack)
    hid = next(h.id for h in pack.hospitals if h.has("cath_lab_24x7"))
    when = datetime(2026, 7, 14, 18, 40)
    calm = m.estimate(hid, "cath_lab", 100.0, when, rain=True)
    for k, d in enumerate((25, 26, 28)):
        m.geofence_enter(hid, f"AMB-{k}", 100.0 - d)
    busy = m.estimate(hid, "cath_lab", 100.0, when, rain=True)
    assert busy.er_wait_min > 10
    assert busy.t_ready_min > calm.t_ready_min
    assert busy.confidence < calm.confidence
    m.geofence_exit(hid, "AMB-0", 101.0)
    assert m.gps[hid].completed[-1][1] == pytest.approx(26.0)


def test_ready_in_reply_sets_t_ready(pack):
    m = ReadinessModel(pack)
    hid = next(h.id for h in pack.hospitals if h.has("cath_lab_24x7"))
    m.ingest_readycheck_reply(hid, "cath_lab", "ready_in", 10, 50.0)
    est = m.estimate(hid, "cath_lab", 52.0, datetime(2026, 7, 14, 18, 40), rain=True)
    assert est.t_ready_min == pytest.approx(8.0, abs=0.01)   # 10 min, said 2 min ago
    assert est.confidence > 0.75
