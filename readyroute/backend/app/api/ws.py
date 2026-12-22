"""WebSockets: dispatch live map, hospital ER alerts (§15 WS /v1/hospitals/{id}/alerts), crew app."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..auth import same_site, ws_allowed

RECHECK_S = 20      # a removed account or a sign-out also ends open screens

router = APIRouter(prefix="/v1")


def S():
    from ..main import STATE
    return STATE


async def _serve(ws: WebSocket, channel: str, hello) -> None:
    """`hello` is a function, so nothing is read before the account is checked."""
    role, _, scope = channel.partition(":")
    if not same_site(ws) or not ws_allowed(ws, role, scope or None):
        await ws.close(code=4401)
        return
    await ws.accept()
    hub = S().hub
    hub.subscribe(channel, ws)
    try:
        await ws.send_json(hello())
        incoming = asyncio.ensure_future(ws.receive_text())    # keep-alive / ignore client messages
        while True:
            done, _ = await asyncio.wait({incoming}, timeout=RECHECK_S)
            if done:
                incoming.result()
                incoming = asyncio.ensure_future(ws.receive_text())
            elif not ws_allowed(ws, role, scope or None):
                incoming.cancel()
                await ws.close(code=4401)
                return
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.unsubscribe(ws)


@router.websocket("/ws/dispatch")
async def ws_dispatch(ws: WebSocket):
    await _serve(ws, "dispatch", lambda: S().world.snapshot())


@router.websocket("/hospitals/{hid}/alerts")
async def ws_hospital(ws: WebSocket, hid: str):
    await _serve(ws, f"hospital:{hid}", lambda: {"type": "hello", "hospital": hid, "simulated": S().world.simulated})


@router.websocket("/ws/crew/{vid}")
async def ws_crew(ws: WebSocket, vid: str):
    from .routes import crew_view
    await _serve(ws, f"crew:{vid}", lambda: crew_view(S().world, vid))
