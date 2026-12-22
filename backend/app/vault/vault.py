"""Consent & PII vault (§9.1). Family contact lives ONLY here, encrypted with pgcrypto
(pgp_sym_encrypt, key from settings / KMS). Every other service sees the pseudonymous incident ID.
Identifying fields are deleted automatically after incident close (retention from the city pack)."""
from __future__ import annotations

import hashlib
import logging
import secrets

log = logging.getLogger("readyroute.vault")


def _otp_hash(token: str, otp: str) -> str:
    return hashlib.sha256(f"{token}:{otp}".encode()).hexdigest()


class PgVault:
    def __init__(self, db, key: str):
        self.db, self.key = db, key

    def store(self, incident: str, phone: str, name: str | None) -> tuple[str, str]:
        token, otp = secrets.token_urlsafe(9), f"{secrets.randbelow(10**6):06d}"
        self.db.execute(
            """INSERT INTO pii_vault.family_contacts (incident, name_enc, phone_enc, token, otp_hash)
               VALUES (%s, CASE WHEN %s::text IS NULL THEN NULL ELSE pgp_sym_encrypt(%s::text, %s) END,
                       pgp_sym_encrypt(%s, %s), %s, %s)
               ON CONFLICT (incident) DO UPDATE SET phone_enc=EXCLUDED.phone_enc, token=EXCLUDED.token,
                 otp_hash=EXCLUDED.otp_hash""",
            (incident, name, name, self.key, phone, self.key, token, _otp_hash(token, otp)))
        return token, otp

    def phone_for_sms(self, incident: str, actor: str = "notification-service") -> str | None:
        self.db.execute("INSERT INTO pii_vault.access_log (incident, actor, purpose) VALUES (%s,%s,%s)",
                        (incident, actor, "family SMS"))
        rows = self.db.execute("SELECT pgp_sym_decrypt(phone_enc, %s) FROM pii_vault.family_contacts "
                               "WHERE incident=%s", (self.key, incident))
        return rows[0][0] if rows else None

    def incident_for(self, token: str, otp: str) -> str | None:
        rows = self.db.execute("SELECT incident, otp_hash FROM pii_vault.family_contacts WHERE token=%s", (token,))
        if not rows or rows[0][1] != _otp_hash(token, otp):
            return None
        return rows[0][0]

    def token_exists(self, token: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM pii_vault.family_contacts WHERE token=%s", (token,)))

    def schedule_delete(self, incident: str, after_sim_iso: str) -> None:
        self.db.execute("UPDATE pii_vault.family_contacts SET delete_after_sim=%s WHERE incident=%s",
                        (after_sim_iso, incident))

    def purge(self, now_sim_iso: str) -> int:
        rows = self.db.execute("DELETE FROM pii_vault.family_contacts WHERE delete_after_sim IS NOT NULL "
                               "AND delete_after_sim <= %s RETURNING incident", (now_sim_iso,))
        n = len(rows or [])
        if n:
            log.info("PII vault auto-delete: removed %d family contact(s) after incident close", n)
        return n

    def count(self) -> int:
        return self.db.execute("SELECT count(*) FROM pii_vault.family_contacts")[0][0]


class MemoryVault:
    """Test/dev fallback with the same interface (no Postgres). Values are NOT stored in clear in other services."""

    def __init__(self):
        self.rows: dict[str, dict] = {}

    def store(self, incident, phone, name):
        token, otp = secrets.token_urlsafe(9), f"{secrets.randbelow(10**6):06d}"
        self.rows[incident] = {"phone": phone, "name": name, "token": token, "otp": _otp_hash(token, otp),
                               "delete_after": None}
        return token, otp

    def phone_for_sms(self, incident, actor="notification-service"):
        r = self.rows.get(incident)
        return r["phone"] if r else None

    def incident_for(self, token, otp):
        for inc, r in self.rows.items():
            if r["token"] == token and r["otp"] == _otp_hash(token, otp):
                return inc
        return None

    def token_exists(self, token):
        return any(r["token"] == token for r in self.rows.values())

    def schedule_delete(self, incident, after_sim_iso):
        if incident in self.rows:
            self.rows[incident]["delete_after"] = after_sim_iso

    def purge(self, now_sim_iso):
        gone = [k for k, r in self.rows.items() if r["delete_after"] and r["delete_after"] <= now_sim_iso]
        for k in gone:
            del self.rows[k]
        return len(gone)

    def count(self):
        return len(self.rows)
