"""Headless run of the §11 demo (in-memory audit/vault/bus). Prints timeline + recommendations."""
import json, time, logging
from app.citypack import get_city_pack
from app.routing.graph_router import GraphRoutingService
from app.events import EventBus, WsHub
from app.audit.chain import AuditLog
from app.vault.vault import MemoryVault
from app.sim.world import World
from app.services.demo import run_demo
logging.basicConfig(level=logging.WARNING)
pack = get_city_pack()
t = time.time(); R = GraphRoutingService(pack); print("routing", round(time.time()-t, 2), "s")
w = World(pack, R, EventBus(None), WsHub(), AuditLog(), MemoryVault())
t = time.time(); res = run_demo(w); print("demo setup", round(time.time()-t, 2), "s", res["roles"])
inc = w.incidents["#A7F3"]
print("initial rec:", json.dumps(inc.recommendation["t_eff"]), inc.recommendation["primary_name"], inc.recommendation["computed_ms"], "ms")
for step in range(16):
    w.advance(0.25)
for iid, i in w.incidents.items():
    print("\n==", iid, i.status, "->", i.committed_hospital, "backup", i.backup, "escalated", i.escalated)
    for e in i.timeline: print("  ", e["t"], e["text"])
    r = i.recommendation
    print("  T_eff", r["t_eff"], "C", r["confidence"], "status", r["status"])
    print("  why:", *r["why"], sep="\n     ")
    print("  rejected:", *[f'{x["id"]}: {x["reason"]}' for x in r["rejected"][:5]], sep="\n     ")
w.advance(20)
print("\nafter 20 min:", {k: (i.status, i.outcome, i.treated_min and round(i.treated_min - i.created_min,1)) for k, i in w.incidents.items()})
print("audit verify:", w.audit.verify())
print("events:", dict(w.bus.counts))
