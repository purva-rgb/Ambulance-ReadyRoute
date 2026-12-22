"""PostgreSQL 16 + PostGIS: schema, seed from the city pack, audit + vault stores."""
from __future__ import annotations

import json
import logging
import threading
import time

from .audit.chain import AuditRecord

log = logging.getLogger("readyroute.db")

SCHEMA = r"""
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS hospitals (
  id text PRIMARY KEY,
  display_name text NOT NULL,
  area text,
  tier text,
  capabilities text[],
  specialists text[],
  capacity jsonb,
  location geography(Point, 4326) NOT NULL,
  er_bay_geofence geography(Polygon, 4326) NOT NULL,
  osm_ref text,
  simulated boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS flood_hotspots (
  id text PRIMARY KEY, name text, mode text, area geography(Polygon, 4326), simulated boolean DEFAULT true
);

CREATE TABLE IF NOT EXISTS incidents (
  id text PRIMARY KEY,              -- pseudonymous, e.g. #A7F3; no PII
  condition text, priority text,
  location geography(Point, 4326),
  created_at timestamptz DEFAULT now(),
  sim_created text,
  status text,
  hospital text,
  outcome text,
  call_to_treatment_min double precision,
  simulated boolean DEFAULT true
);

CREATE TABLE IF NOT EXISTS arrival_outcomes (
  id bigserial PRIMARY KEY, incident text, hospital text, outcome text, dwell_min double precision,
  sim_ts text, simulated boolean DEFAULT true
);

CREATE TABLE IF NOT EXISTS audit_log (
  seq bigint PRIMARY KEY,
  ts text NOT NULL,
  actor text NOT NULL,
  action text NOT NULL,
  incident text,
  payload jsonb NOT NULL,
  reason text,
  prev_hash char(64) NOT NULL,
  hash char(64) NOT NULL UNIQUE
);

CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only';
END; $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS audit_log_no_update ON audit_log;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();

-- sign-in: only a salted scrypt hash of the password and a hash of the session token are stored
CREATE TABLE IF NOT EXISTS accounts (
  username text PRIMARY KEY, role text NOT NULL CHECK (role IN ('dispatch','crew','hospital')),
  scope text, pw_hash text NOT NULL, created_at timestamptz DEFAULT now()
);
CREATE TABLE IF NOT EXISTS account_sessions (
  token_hash text PRIMARY KEY, username text NOT NULL REFERENCES accounts ON DELETE CASCADE,
  expires double precision NOT NULL
);

-- live mode: ambulances, emergencies and hospital updates survive a restart (no PII in here)
CREATE TABLE IF NOT EXISTS live_state (
  id int PRIMARY KEY DEFAULT 1 CHECK (id = 1), data jsonb NOT NULL, saved_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sim_runs (
  id text PRIMARY KEY, created_at timestamptz DEFAULT now(), params jsonb, results jsonb, simulated boolean DEFAULT true
);

-- PII vault: separate schema, field-level encryption (pgcrypto). Other services only see incident IDs.
CREATE SCHEMA IF NOT EXISTS pii_vault;
CREATE TABLE IF NOT EXISTS pii_vault.family_contacts (
  incident text PRIMARY KEY,
  name_enc bytea,
  phone_enc bytea NOT NULL,
  token text UNIQUE NOT NULL,
  otp_hash text,
  created_at timestamptz DEFAULT now(),
  delete_after_sim text
);
CREATE TABLE IF NOT EXISTS pii_vault.access_log (
  id bigserial PRIMARY KEY, incident text, actor text, purpose text, at timestamptz DEFAULT now()
);
"""


class Database:
    def __init__(self, url: str):
        import psycopg
        self.url = url
        last = None
        for _ in range(40):
            try:
                self.conn = psycopg.connect(url, autocommit=True)
                break
            except Exception as exc:  # DB container may still be starting
                last = exc
                time.sleep(1.5)
        else:
            raise RuntimeError(f"cannot connect to Postgres: {last}")
        self.lock = threading.Lock()

    def execute(self, sql: str, params=None):
        with self.lock, self.conn.cursor() as cur:
            cur.execute(sql, params)
            try:
                return cur.fetchall()
            except Exception:
                return None

    def init_schema(self) -> None:
        with self.lock, self.conn.cursor() as cur:
            cur.execute(SCHEMA)

    def seed(self, pack) -> int:
        for h in pack.hospitals:
            self.execute(
                """INSERT INTO hospitals (id, display_name, area, tier, capabilities, specialists, capacity,
                     location, er_bay_geofence, osm_ref)
                   VALUES (%s,%s,%s,%s,%s,%s,%s, ST_GeogFromText(%s), ST_GeogFromText(%s), %s)
                   ON CONFLICT (id) DO UPDATE SET display_name=EXCLUDED.display_name, tier=EXCLUDED.tier,
                     capabilities=EXCLUDED.capabilities, specialists=EXCLUDED.specialists,
                     capacity=EXCLUDED.capacity, location=EXCLUDED.location,
                     er_bay_geofence=EXCLUDED.er_bay_geofence""",
                (h.id, h.display_name, h.area, h.tier, h.capabilities, h.specialists, json.dumps(h.capacity),
                 f"POINT({h.lon} {h.lat})", h.geofence.wkt, h.osm_ref))
        for f in pack.flood_hotspots:
            self.execute("""INSERT INTO flood_hotspots (id, name, mode, area) VALUES (%s,%s,%s, ST_GeogFromText(%s))
                            ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, area=EXCLUDED.area""",
                         (f.id, f.name, f.mode, f.polygon.wkt))
        n = self.execute("SELECT count(*) FROM hospitals")[0][0]
        log.info("seeded %s hospitals and %s flood hotspots into PostGIS", n, len(pack.flood_hotspots))
        return n

    def hospitals_within(self, lat: float, lon: float, meters: float) -> list[str]:
        rows = self.execute("SELECT id FROM hospitals WHERE ST_DWithin(location, ST_GeogFromText(%s), %s) ORDER BY id",
                            (f"POINT({lon} {lat})", meters))
        return [r[0] for r in rows or []]


class PgAuditStore:
    """Audit store on the append-only audit_log table (UPDATE/DELETE blocked by trigger)."""

    def __init__(self, db: Database):
        self.db = db
        self._last: AuditRecord | None = None
        rows = db.execute("SELECT seq, ts, actor, action, incident, payload, reason, prev_hash, hash "
                          "FROM audit_log ORDER BY seq DESC LIMIT 1")
        if rows:
            self._last = self._row(rows[0])

    @staticmethod
    def _row(r) -> AuditRecord:
        return AuditRecord(seq=r[0], ts=r[1], actor=r[2], action=r[3], incident=r[4], payload=r[5], reason=r[6],
                           prev_hash=r[7].strip(), hash=r[8].strip())

    def last(self):
        return self._last

    def insert(self, rec: AuditRecord) -> None:
        self.db.execute("INSERT INTO audit_log (seq, ts, actor, action, incident, payload, reason, prev_hash, hash) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (rec.seq, rec.ts, rec.actor, rec.action, rec.incident, json.dumps(rec.payload, default=str),
                         rec.reason, rec.prev_hash, rec.hash))
        self._last = rec

    def all(self):
        rows = self.db.execute("SELECT seq, ts, actor, action, incident, payload, reason, prev_hash, hash "
                               "FROM audit_log ORDER BY seq")
        return [self._row(r) for r in rows or []]

    def for_incident(self, incident: str):
        rows = self.db.execute("SELECT seq, ts, actor, action, incident, payload, reason, prev_hash, hash "
                               "FROM audit_log WHERE incident=%s ORDER BY seq", (incident,))
        return [self._row(r) for r in rows or []]
