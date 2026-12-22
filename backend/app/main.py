"""Sanjeevani API (FastAPI). Live mode runs on real entries; demo mode hosts the simulated city."""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import auth
from .api import routes, ws
from .audit.chain import AuditLog
from .citypack import get_city_pack
from .config import get_settings
from .events import EventBus, WsHub
from .routing.graph_router import GraphRoutingService
from .live.world import LiveWorld
from .sim.world import World
from .vault.vault import MemoryVault, PgVault

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("readyroute")


class AppState:
    world: World                       # the one people see
    worlds: dict[str, World]           # "live" and/or "demo"
    bus: EventBus
    hub: WsHub
    db = None
    sim_runs: dict
    started: float


STATE = AppState()


def build_world(use_db: bool | None = None, use_redis: bool | None = None) -> AppState:
    s = get_settings()
    use_db = s.use_db if use_db is None else use_db
    use_redis = s.use_redis if use_redis is None else use_redis
    pack = get_city_pack()
    t0 = time.perf_counter()
    routing = GraphRoutingService(pack)
    log.info("city pack %s: %d hospitals, graph %d nodes / %d edges (%.1fs)", pack.name, len(pack.hospitals),
             len(routing.node_ll), routing.n_edges, time.perf_counter() - t0)
    db = None
    if use_db:
        from .db import Database, PgAuditStore
        db = Database(s.database_url)
        db.init_schema()
        db.seed(pack)
        audit_store = PgAuditStore(db)
        vault = PgVault(db, s.vault_key)
    else:
        audit_store, vault = None, MemoryVault()
    bus = EventBus(s.redis_url if use_redis else None)
    hub = WsHub()
    audit = AuditLog(audit_store, clock=lambda: STATE.world.now_dt.isoformat() if getattr(STATE, "world", None) else "")
    STATE.world, STATE.worlds = None, {}
    STATE.accounts = auth.PgAccounts(db) if db else auth.MemoryAccounts()
    STATE.bus, STATE.hub, STATE.db, STATE.sim_runs = bus, hub, db, {}
    STATE.deps = (pack, routing, bus, hub, audit, vault)
    set_mode(s.app_mode)
    STATE.started = time.time()
    return STATE


def set_mode(mode: str) -> World:
    """Show the live or the demo world. The live one is kept (and saved) while the demo is on screen."""
    if mode not in ("live", "demo"):
        raise ValueError(f"unknown mode {mode!r}")
    if mode not in STATE.worlds:
        world = (LiveWorld if mode == "live" else World)(*STATE.deps, db=STATE.db)
        world.engine.matrix.get(world.ctx)   # warm the hospital-to-hospital matrix (R_penalty)
        STATE.worlds[mode] = world
    STATE.world = STATE.worlds[mode]
    return STATE.world


async def ticker() -> None:
    s = get_settings()
    dt = s.sim_tick_real_s
    while True:
        await asyncio.sleep(dt)
        try:
            STATE.world.tick(dt)
        except Exception:
            log.exception("sim tick failed")


async def broadcaster() -> None:
    while True:
        await asyncio.sleep(1.0)
        try:
            if STATE.hub.has_subscribers("dispatch"):
                STATE.hub.send("dispatch", STATE.world.snapshot())
            for v in list(STATE.world.vehicles.values()):
                ch = f"crew:{v.id}"
                if STATE.hub.has_subscribers(ch):
                    STATE.hub.send(ch, routes.crew_view(STATE.world, v.id))
            STATE.bus.set_live("clock", {"sim": STATE.world.now_dt.isoformat(), "speed": STATE.world.speed})
            for v in list(STATE.world.vehicles.values()):
                STATE.bus.set_live(f"vehicle:{v.id}", v.public())
        except Exception:
            log.exception("broadcast failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    build_world()
    await STATE.bus.connect()
    tasks = [asyncio.create_task(ticker()), asyncio.create_task(STATE.bus.flush_forever()),
             asyncio.create_task(STATE.hub.pump_forever()), asyncio.create_task(broadcaster())]
    from .services import mqtt_bridge
    t = mqtt_bridge.start(STATE)
    if t:
        tasks.append(t)
    log.info("Sanjeevani up in %s mode, clock %s", STATE.world.mode, STATE.world.now_dt)
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="Sanjeevani API", version="0.1.0-prototype", lifespan=lifespan,
              description="Golden-hour ambulance routing & hospital pre-alert (city set by the city pack). "
                          "PROTOTYPE. Live mode uses only what people enter; demo mode is a simulated city and "
                          "labels every value `simulated: true`.")
# no CORS: the site and the API share one address, so other sites may not read it
app.include_router(auth.router)
app.include_router(routes.router)
app.include_router(ws.router)
