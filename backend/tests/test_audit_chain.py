import copy

from app.audit.chain import GENESIS, AuditLog, compute_hash, verify_chain


def make_log(n=5):
    log = AuditLog(clock=lambda: "2026-07-14T18:40:00")
    for i in range(n):
        log.append("system", "recommendation", "#A7F3", {"i": i, "primary": "H02"})
    return log


def test_chain_links_and_verifies():
    log = make_log()
    recs = log.store.all()
    assert recs[0].prev_hash == GENESIS
    for a, b in zip(recs, recs[1:]):
        assert b.prev_hash == a.hash
        assert b.seq == a.seq + 1
    assert log.verify()["ok"] is True
    assert log.verify()["checked"] == 5


def test_hash_is_sha256_of_prev_plus_body():
    log = make_log(1)
    r = log.store.all()[0]
    assert r.hash == compute_hash(GENESIS, r.body())
    assert len(r.hash) == 64


def test_tampered_payload_detected():
    log = make_log()
    recs = copy.deepcopy(log.store.all())
    recs[2].payload["primary"] = "H01"
    res = verify_chain(recs)
    assert res["ok"] is False and res["broken_at_seq"] == 3


def test_deleted_record_detected():
    recs = make_log().store.all()
    del recs[1]
    res = verify_chain(recs)
    assert res["ok"] is False and res["error"] == "prev_hash mismatch"


def test_override_reason_recorded():
    log = AuditLog()
    r = log.append("crew:C-2201", "override", "#A7F3", {"from": "H02", "to": "H03"}, reason="clinical_judgement")
    assert r.reason == "clinical_judgement" and r.actor == "crew:C-2201"
    assert log.for_incident("#A7F3")[0].action == "override"
