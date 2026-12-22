"""Event bus: every event goes to Redis Streams (rr:<stream>), plus a WebSocket hub for the UIs.

Publishing never blocks the simulation: events are queued and flushed by an async writer task.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict, deque

log = logging.getLogger("readyroute.events")

STREAMS = ("gps", "incident", "triage", "hospital_status", "crew_report", "readycheck", "prealert",
           "recommendation", "flood", "corridor", "gateway", "outcome")


class EventBus:
    def __init__(self, redis_url: str | None = None, maxlen: int = 20000):
        self.redis_url = redis_url
        self.redis = None
        self.maxlen = maxlen
        self.queue: deque = deque(maxlen=100000)
        self.recent: dict[str, deque] = defaultdict(lambda: deque(maxlen=200))
        self.counts: dict[str, int] = defaultdict(int)
        self.live: dict[str, dict] = {}       # Redis hash mirror of live state

    def publish(self, stream: str, event: dict) -> None:
        event = {**event, "simulated": event.get("simulated", True)}
        self.recent[stream].append(event)
        self.counts[stream] += 1
        self.queue.append((stream, event))

    def set_live(self, key: str, value: dict) -> None:
        self.live[key] = value

    async def connect(self) -> None:
        if not self.redis_url:
            return
        import redis.asyncio as aioredis
        for _ in range(30):
            try:
                self.redis = aioredis.from_url(self.redis_url, decode_responses=True)
                await self.redis.ping()
                log.info("connected to Redis %s", self.redis_url)
                return
            except Exception as exc:
                log.warning("waiting for Redis: %s", exc)
                await asyncio.sleep(1.5)
        self.redis = None

    async def flush_forever(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            if self.redis is None:
                self.queue.clear()
                continue
            try:
                if self.queue:
                    pipe = self.redis.pipeline(transaction=False)
                    n = 0
                    while self.queue and n < 2000:
                        stream, ev = self.queue.popleft()
                        pipe.xadd(f"rr:{stream}", {"data": json.dumps(ev, default=str)}, maxlen=self.maxlen,
                                  approximate=True)
                        n += 1
                    await pipe.execute()
                if self.live:
                    live, self.live = self.live, {}
                    pipe = self.redis.pipeline(transaction=False)
                    for k, v in live.items():
                        pipe.hset("rr:live", k, json.dumps(v, default=str))
                    await pipe.execute()
            except Exception as exc:  # never let Redis issues stop the city
                log.warning("redis flush failed: %s", exc)

    async def stream_lengths(self) -> dict:
        if self.redis is None:
            return {s: self.counts[s] for s in STREAMS}
        out = {}
        for s in STREAMS:
            try:
                out[s] = await self.redis.xlen(f"rr:{s}")
            except Exception:
                out[s] = None
        return out


class WsHub:
    """Channels: dispatch, hospital:<id>, crew:<vehicle>, family:<token>."""

    def __init__(self):
        self.subs: dict[str, set] = defaultdict(set)
        self.outbox: deque = deque(maxlen=50000)

    def subscribe(self, channel: str, ws) -> None:
        self.subs[channel].add(ws)

    def unsubscribe(self, ws) -> None:
        for s in self.subs.values():
            s.discard(ws)

    def has_subscribers(self, channel: str) -> bool:
        return bool(self.subs.get(channel))

    def send(self, channel: str, msg: dict) -> None:
        self.outbox.append((channel, msg))

    async def pump_forever(self) -> None:
        while True:
            await asyncio.sleep(0.1)
            while self.outbox:
                channel, msg = self.outbox.popleft()
                data = json.dumps(msg, default=str)
                for ws in list(self.subs.get(channel, ())):
                    try:
                        await ws.send_text(data)
                    except Exception:
                        self.unsubscribe(ws)
