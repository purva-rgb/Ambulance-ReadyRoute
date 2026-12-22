import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("USE_DB", "false")
os.environ.setdefault("USE_REDIS", "false")
os.environ["APP_MODE"] = "demo"      # test_live.py builds its own live world
if "CITY_PACK" not in os.environ:
    for cand in (ROOT.parent / "city-packs" / "mumbai", Path("/srv/city-packs/mumbai")):
        if cand.exists():
            os.environ["CITY_PACK"] = str(cand)
            break

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def pack():
    from app.citypack import get_city_pack
    return get_city_pack()


@pytest.fixture(scope="session")
def routing(pack):
    from app.routing.graph_router import GraphRoutingService
    return GraphRoutingService(pack)


@pytest.fixture
def world(pack, routing):
    from app.audit.chain import AuditLog
    from app.events import EventBus, WsHub
    from app.sim.world import World
    from app.vault.vault import MemoryVault
    return World(pack, routing, EventBus(None), WsHub(), AuditLog(), MemoryVault())


TEST_PASSWORD = "test-only-password"


def sign_in(client, username="desk-1"):
    """First-run setup on the in-memory account store: `client` becomes a dispatch account."""
    r = client.post("/v1/auth/setup", json={"username": username, "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
