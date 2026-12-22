"""Ready-Check (§8.1): ring-wise, no-PII capability ping; 30 s windows (sim time); best acceptor by T_eff.

The ambulance is already driving towards the best-scored hospital while this runs (never blocked).
"""
from __future__ import annotations

import logging

log = logging.getLogger("readyroute.readycheck")


def run(world, inc):
    """SimPy process."""
    cfg = world.pack.cfg("ready_check", default={})
    rings = cfg.get("rings_min", [10, 20, 30])
    window = float(cfg.get("window_s", 30)) / 60.0
    world.readychecks_seq = getattr(world, "readychecks_seq", 5520) + 1
    check_id = f"rc-{world.readychecks_seq}"
    cond = world.pack.condition(inc.condition)
    resource = cond.get("gating_resource", "er_bay")
    rc = {"check_id": check_id, "status": "running", "ring": 0, "pinged": {}, "replies": {},
          "acceptors": [], "started": world.fmt(world.now_min), "resource": resource, "simulated": world.simulated}
    inc.readycheck = rc
    world.readychecks[check_id] = {"incident": inc.id, "rc": rc}
    cands, _ = world.engine.candidates(world, inc)
    world.note(inc, f"Ready-Check {check_id} started (no patient details shared)")

    for ring_no, limit in enumerate(rings, start=1):
        if inc.status not in ("transporting", "on_scene"):
            break
        new = [c for c in cands if c.eta <= limit and c.hospital_id not in rc["pinged"]]
        if not new:
            continue
        rc["ring"] = ring_no
        for c in new:
            ping = {"check_id": check_id, "condition": inc.condition, "eta_min": round(c.eta),
                    "ring": ring_no, "expires_in_s": int(cfg.get("window_s", 30)), "simulated": world.simulated}
            rc["pinged"][c.hospital_id] = {"ring": ring_no, "eta_min": round(c.eta, 1), "at": world.fmt(world.now_min)}
            world.hub.send(f"hospital:{c.hospital_id}", {"type": "readycheck.ping", "ping": ping,
                                                         "hospital": c.hospital_id})
            world.bus.publish("readycheck", {"type": "ping", **ping, "hospital": c.hospital_id})
            world.audit.append("system", "readycheck.ping", inc.id, {**ping, "hospital": c.hospital_id})
            world.env.process(_auto_reply(world, inc, check_id, c.hospital_id, resource))
        world.note(inc, f"Ring {ring_no} (≤{limit} min): pinged " + ", ".join(
            world.pack.hospital(c.hospital_id).display_name for c in new))
        deadline = world.now_min + window
        ring_ids = {c.hospital_id for c in new}
        while world.now_min < deadline:
            yield world.env.timeout(1 / 60)
            if ring_ids <= set(rc["replies"]):
                break
        if rc["acceptors"]:
            break

    yield world.env.timeout(0)
    _decide(world, inc, rc)


def _auto_reply(world, inc, check_id, hid, resource):
    hl = world.hlive[hid]
    if hl.mode == "manual":
        return
    if hl.mode == "script":
        if not hl.script:
            return
        step = hl.script.pop(0)
        if step.get("reply") == "silent":
            return
        yield world.env.timeout(step.get("delay_s", 15) / 60)
        reply(world, check_id, hid, step["reply"], step.get("ready_in_min"), actor="sim-hospital")
        return
    r = world.rng
    yield world.env.timeout(r.uniform(6, 26) / 60)
    gps = world.readiness.gps_signal(hid, world.now_min) or {}
    overloaded = gps.get("long_dwellers", 0) >= 2
    if r.random() < 0.10 + 0.45 * overloaded:
        return  # silent (busy ER)
    wait = world.unit_wait(hid, resource)
    if wait <= 1:
        ans, rin = ("accept", None) if r.random() < 0.88 else ("decline", None)
    elif wait <= 25:
        ans, rin = "ready_in", float(round(wait))
    else:
        ans, rin = "decline", None
    reply(world, check_id, hid, ans, rin, actor="sim-hospital")


def reply(world, check_id: str, hid: str, ans: str, ready_in: float | None, actor: str = "hospital") -> dict:
    entry = world.readychecks.get(check_id)
    if entry is None:
        raise KeyError(check_id)
    rc = entry["rc"]
    inc = world.incidents[entry["incident"]]
    if hid not in rc["pinged"]:
        raise ValueError("hospital was not pinged in this check")
    if hid in rc["replies"]:
        return rc
    rc["replies"][hid] = {"reply": ans, "ready_in_min": ready_in, "at": world.fmt(world.now_min), "by": actor}
    if ans in ("accept", "ready_in") and rc["status"] == "running":
        rc["acceptors"].append(hid)
    world.readiness.ingest_readycheck_reply(hid, rc["resource"], ans, ready_in, world.now_min)
    world.bus.publish("readycheck", {"type": "reply", "check_id": check_id, "hospital_id": hid, "reply": ans,
                                     "ready_in_min": ready_in})
    world.audit.append(f"hospital:{hid}", "readycheck.reply", inc.id,
                       {"check_id": check_id, "reply": ans, "ready_in_min": ready_in})
    label = {"accept": "accepted", "ready_in": f"ready in {ready_in:g} min" if ready_in else "ready soon",
             "decline": "declined"}[ans]
    world.note(inc, f"{world.pack.hospital(hid).display_name}: {label}")
    return rc


def _decide(world, inc, rc):
    if inc.status not in ("transporting", "on_scene"):
        rc["status"] = "cancelled"
        return
    acceptors = list(rc["acceptors"])
    if inc.override and not inc.override.get("superseded"):
        # a person already chose the hospital while we were asking: never overrule them
        rc["status"] = "overridden"
        chosen, backup = inc.committed_hospital, next((h for h in acceptors if h != inc.committed_hospital), None)
        inc.backup = backup or inc.backup
        world.note(inc, "Ready-Check ended: keeping the hospital chosen by hand")
    elif acceptors:
        inc.allowed = set(acceptors)
        assignment, meta, cand_map = world.engine.solve_city(world)
        cands = cand_map.get(inc.id, ([], []))[0]
        acc = [c for c in cands if c.hospital_id in acceptors]
        chosen = assignment.get(inc.id) or (acc[0].hospital_id if acc else acceptors[0])
        backup = next((c.hospital_id for c in acc if c.hospital_id != chosen), None)
        rc["status"] = "confirmed"
        rc["chosen"], rc["backup"] = chosen, backup
        inc.backup = backup
        world._commit(inc, chosen, pinned=True, why="Ready-Check confirmed")
        world.note(inc, f"Ready-Check: {world.pack.hospital(chosen).display_name} chosen (lowest T_eff)"
                   + (f", backup {world.pack.hospital(backup).display_name}" if backup else ""))
    else:
        rc["status"] = "no_answer"
        inc.escalated = True
        inc.allowed = None
        world._commit(inc, inc.committed_hospital, pinned=True, why="no Ready-Check answer: best predicted")
        world.note(inc, "No hospital answered Ready-Check: proceeding to best predicted, flagged for manual escalation")
        world.hub.send("dispatch", {"type": "escalation", "incident": inc.id,
                                    "text": f"{inc.id}: no Ready-Check answer — phone the hospital"})
        chosen, backup = inc.committed_hospital, inc.backup

    for hid in rc["pinged"]:
        if hid == chosen:
            continue
        kind = "backup" if hid == backup else "released"
        world.hub.send(f"hospital:{hid}", {"type": kind, "check_id": rc["check_id"], "incident": inc.id,
                                          "text": "You are the pre-confirmed backup" if kind == "backup"
                                          else "Released: hold cleared, no action needed"})
        if kind == "released":
            inc.released.append(hid)
    rec, snap = world.recommend(inc)
    world.audit.append("system", "readycheck.decision", inc.id,
                       {"check_id": rc["check_id"], "status": rc["status"], "chosen": chosen, "backup": backup,
                        "replies": rc["replies"], "released": inc.released, "t_eff": rec["t_eff"]})
    world.send_prealert(inc, reason="hospital confirmed")
    world.notify_family(inc)
    world.env.process(_prealert_updates(world, inc))
    world.resolve(reason="ready-check decision")


def _prealert_updates(world, inc):
    every = float(world.pack.cfg("ready_check", "prealert_update_s", default=60)) / 60.0
    while inc.status == "transporting":
        yield world.env.timeout(every)
        if inc.status == "transporting":
            world.send_prealert(inc, reason="periodic (60 s)")


def prealert_ack(world, inc, hid: str, action: str) -> dict:
    world.audit.append(f"hospital:{hid}", f"prealert.{action}", inc.id, {"hospital": hid})
    if action == "accept":
        inc.escalated = False
        world.note(inc, f"{world.pack.hospital(hid).display_name} accepted the pre-alert; team activating")
        return {"ok": True}
    world.note(inc, f"{world.pack.hospital(hid).display_name} DECLINED mid-route: rerouting to backup")
    if inc.override:
        inc.override["superseded"] = True
    backup = inc.backup if inc.backup and inc.backup != hid else None
    if backup:
        inc.backup = None
        world._commit(inc, backup, pinned=True, why="pre-alert declined: instant reroute to backup")
        world.send_prealert(inc, reason="rerouted after decline")
        world.notify_family(inc)
    else:
        inc.pinned = False
        inc.escalated = True
        world.decide(inc, exclude={hid}, redirect=True)
    world.recommend(inc)
    return {"ok": True, "rerouted_to": inc.committed_hospital}
