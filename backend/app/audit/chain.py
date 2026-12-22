"""Tamper-evident audit log (§9.2): append-only, each record stores SHA-256 of the previous record.

hash_n = SHA256(prev_hash || canonical_json(seq, ts, actor, action, incident, payload, reason))
Contains no PII: incidents are referenced by pseudonymous ID only.
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

GENESIS = "0" * 64


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


@dataclass
class AuditRecord:
    seq: int
    ts: str
    actor: str
    action: str
    incident: str | None
    payload: dict
    reason: str | None
    prev_hash: str
    hash: str = ""

    def body(self) -> dict:
        return {"seq": self.seq, "ts": self.ts, "actor": self.actor, "action": self.action,
                "incident": self.incident, "payload": self.payload, "reason": self.reason}

    def as_dict(self) -> dict:
        return asdict(self)


def compute_hash(prev_hash: str, body: dict) -> str:
    return hashlib.sha256((prev_hash + canonical(body)).encode("utf-8")).hexdigest()


def verify_chain(records: list[AuditRecord]) -> dict:
    prev = GENESIS
    for i, r in enumerate(records):
        if r.prev_hash != prev:
            return {"ok": False, "broken_at_seq": r.seq, "error": "prev_hash mismatch", "checked": i}
        if compute_hash(r.prev_hash, r.body()) != r.hash:
            return {"ok": False, "broken_at_seq": r.seq, "error": "hash mismatch (record altered)", "checked": i}
        prev = r.hash
    return {"ok": True, "checked": len(records), "head": prev}


class MemoryAuditStore:
    def __init__(self):
        self.records: list[AuditRecord] = []

    def last(self) -> AuditRecord | None:
        return self.records[-1] if self.records else None

    def insert(self, rec: AuditRecord) -> None:
        self.records.append(rec)

    def all(self) -> list[AuditRecord]:
        return list(self.records)

    def for_incident(self, incident: str) -> list[AuditRecord]:
        return [r for r in self.records if r.incident == incident]


class AuditLog:
    def __init__(self, store=None, clock=None):
        self.store = store or MemoryAuditStore()
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        self._lock = threading.Lock()

    def append(self, actor: str, action: str, incident: str | None = None, payload: dict | None = None,
               reason: str | None = None) -> AuditRecord:
        from ..auth import audit_actor
        actor = audit_actor(actor)
        with self._lock:
            last = self.store.last()
            prev = last.hash if last else GENESIS
            rec = AuditRecord(seq=(last.seq + 1) if last else 1, ts=self.clock(), actor=actor, action=action,
                              incident=incident, payload=json.loads(canonical(payload or {})), reason=reason,
                              prev_hash=prev)
            rec.hash = compute_hash(prev, rec.body())
            self.store.insert(rec)
            return rec

    def verify(self) -> dict:
        return verify_chain(self.store.all())

    def for_incident(self, incident: str) -> list[AuditRecord]:
        return self.store.for_incident(incident)
