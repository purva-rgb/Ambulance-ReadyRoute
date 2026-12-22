from app.sim.sandbox import POLICIES, run_sandbox


def test_sandbox_reproducible_and_labelled(pack, routing):
    a = run_sandbox(pack, routing, n=80, seed=11)
    b = run_sandbox(pack, routing, n=80, seed=11)
    assert a["simulated"] is True and "SIMULATED" in a["label"]
    assert set(a["policies"]) == set(POLICIES)
    for p in POLICIES:
        assert a["policies"][p]["median_call_to_treatment"] == b["policies"][p]["median_call_to_treatment"]
        assert a["policies"][p]["n"] == 80


def test_readyroute_not_worse_than_nearest(pack, routing):
    r = run_sandbox(pack, routing, n=300, seed=20260714)
    rr, near = r["policies"]["readyroute"], r["policies"]["nearest"]
    assert rr["p90_call_to_treatment"] <= near["p90_call_to_treatment"]
    assert rr["redirect_rate"] <= near["redirect_rate"]
