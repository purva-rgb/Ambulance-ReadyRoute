from app.matching.assignment import AssignmentIncident, solve


def stemi(iid, teff, committed=None, pinned=False):
    return AssignmentIncident(iid, weight=3.0, t_eff=teff, resource="cath_lab", committed=committed, pinned=pinned)


CAP1 = {("X", "cath_lab"): 1, ("Y", "cath_lab"): 1}
SVC = {("X", "cath_lab"): 60.0, ("Y", "cath_lab"): 60.0}


def test_two_stemis_go_to_two_cath_labs():
    # one-at-a-time would send both to X (best for each); city-wide sends #2 to Y (4 min further)
    res = solve([stemi("#1", {"X": 18, "Y": 22}), stemi("#2", {"X": 19, "Y": 23})], CAP1, SVC)
    assert res.status in ("OPTIMAL", "FEASIBLE")
    assert sorted(res.assignment.values()) == ["X", "Y"]
    assert not res.overflow


def test_capacity_two_allows_same_hospital():
    cap = {("X", "cath_lab"): 2, ("Y", "cath_lab"): 1}
    res = solve([stemi("#1", {"X": 18, "Y": 22}), stemi("#2", {"X": 19, "Y": 23})], cap, SVC)
    assert res.assignment == {"#1": "X", "#2": "X"}


def test_priority_weight_decides_who_gets_the_lab():
    p1 = AssignmentIncident("#P1", 3.0, {"X": 10, "Y": 30}, "cath_lab")
    p3 = AssignmentIncident("#P3", 1.0, {"X": 10, "Y": 30}, "cath_lab")
    res = solve([p1, p3], CAP1, SVC)
    assert res.assignment["#P1"] == "X"


def test_overflow_never_infeasible():
    cap = {("X", "cath_lab"): 1}
    res = solve([stemi("#1", {"X": 10}), stemi("#2", {"X": 12})], cap, {("X", "cath_lab"): 60.0})
    assert res.assignment == {"#1": "X", "#2": "X"}
    assert res.overflow == {("X", "cath_lab"): 1}


def test_hysteresis_keeps_committed_when_gain_small():
    # committed to Y; X is 2 min better, threshold 4 -> stay
    res = solve([stemi("#1", {"X": 20, "Y": 22}, committed="Y")], CAP1, SVC, switch_threshold=4)
    assert res.assignment["#1"] == "Y" and not res.moved


def test_hysteresis_moves_when_gain_beats_threshold():
    res = solve([stemi("#1", {"X": 12, "Y": 22}, committed="Y")], CAP1, SVC, switch_threshold=4)
    assert res.assignment["#1"] == "X" and res.moved == ["#1"]


def test_pinned_incident_is_fixed_and_others_route_around_it():
    res = solve([stemi("#1", {"X": 18, "Y": 22}, committed="Y", pinned=True),
                 stemi("#2", {"X": 25, "Y": 20})], CAP1, SVC)
    assert res.assignment == {"#1": "Y", "#2": "X"}


def test_solves_fast_for_city_scale_batch():
    incs = [stemi(f"#{i}", {h: 10 + (i * 7 + j * 3) % 20 for j, h in enumerate("ABCDEFGH")}) for i in range(30)]
    cap = {(h, "cath_lab"): 2 for h in "ABCDEFGH"}
    res = solve(incs, cap, {k: 60.0 for k in cap})
    assert len(res.assignment) == 30
    assert res.solve_ms < 1500
