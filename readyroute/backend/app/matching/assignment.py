"""Step 3: city-wide assignment with OR-Tools CP-SAT (§7.3).

minimise Σ_i priority_weight_i × T_eff(i, h)  +  queue penalty for over-capacity  +  switch cost
s.t.     each active incident gets exactly one hospital
         Σ_{i using resource r at h} x[i,h] ≤ free_units(h, r) + overflow(h, r)

* overflow is allowed (never infeasible: the ambulance is never blocked) but costs the service time
  of the resource per extra patient (the second STEMI at a one-lab hospital waits a whole case).
* hysteresis: an incident already committed to h0 pays `switch_threshold` (weighted) to move, so it
  only moves when the gain beats the threshold (no flip-flopping).
* pinned incidents (Ready-Check confirmed / crew override) are fixed to their hospital.
"""
from __future__ import annotations

from dataclasses import dataclass, field

SCALE = 10  # CP-SAT needs integers: tenths of a minute


@dataclass
class AssignmentIncident:
    id: str
    weight: float
    t_eff: dict[str, float]                 # candidate hospital -> T_eff total (min)
    resource: str | None = None             # capacity resource consumed (e.g. cath_lab)
    committed: str | None = None            # current destination
    pinned: bool = False


@dataclass
class AssignmentResult:
    assignment: dict[str, str]
    objective: float
    status: str
    overflow: dict[tuple[str, str], int] = field(default_factory=dict)
    moved: list[str] = field(default_factory=list)
    solve_ms: float = 0.0


def solve(incidents: list[AssignmentIncident], capacity: dict[tuple[str, str], int],
          service_min: dict[tuple[str, str], float], switch_threshold: float = 4.0,
          time_limit_s: float = 1.0) -> AssignmentResult:
    import time

    from ortools.sat.python import cp_model

    t0 = time.perf_counter()
    m = cp_model.CpModel()
    x: dict[tuple[str, str], cp_model.IntVar] = {}
    obj = []
    for inc in incidents:
        cands = dict(inc.t_eff)
        if inc.pinned and inc.committed:
            cands = {inc.committed: cands.get(inc.committed, 0.0)}
        if not cands:
            continue
        for h, te in cands.items():
            v = m.NewBoolVar(f"x_{inc.id}_{h}")
            x[(inc.id, h)] = v
            cost = inc.weight * te
            if inc.committed and h != inc.committed and not inc.pinned:
                cost += inc.weight * switch_threshold
            obj.append(int(round(cost * SCALE)) * v)
        m.AddExactlyOne(x[(inc.id, h)] for h in cands)

    overflow_vars = {}
    by_res: dict[tuple[str, str], list] = {}
    for inc in incidents:
        if inc.resource is None:
            continue
        for (iid, h), v in x.items():
            if iid == inc.id:
                by_res.setdefault((h, inc.resource), []).append((inc, v))
    for (h, r), items in by_res.items():
        cap = max(0, int(capacity.get((h, r), 1)))
        ov = m.NewIntVar(0, len(items), f"ov_{h}_{r}")
        overflow_vars[(h, r)] = ov
        m.Add(sum(v for _, v in items) <= cap + ov)
        wmax = max(inc.weight for inc, _ in items)
        obj.append(int(round(wmax * service_min.get((h, r), 30.0) * SCALE)) * ov)

    m.Minimize(sum(obj))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_s
    solver.parameters.num_workers = 4
    st = solver.Solve(m)
    status = solver.StatusName(st)
    assignment, moved = {}, []
    if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for (iid, h), v in x.items():
            if solver.Value(v):
                assignment[iid] = h
        for inc in incidents:
            if inc.committed and assignment.get(inc.id) not in (None, inc.committed):
                moved.append(inc.id)
        ovf = {k: int(solver.Value(v)) for k, v in overflow_vars.items() if solver.Value(v)}
        objective = solver.ObjectiveValue() / SCALE
    else:  # fallback: greedy by own T_eff (never block the ambulance)
        ovf, objective = {}, float("nan")
        for inc in incidents:
            if inc.t_eff:
                assignment[inc.id] = inc.committed if inc.pinned and inc.committed else min(inc.t_eff, key=inc.t_eff.get)
    return AssignmentResult(assignment=assignment, objective=objective, status=status, overflow=ovf,
                            moved=moved, solve_ms=(time.perf_counter() - t0) * 1000)
