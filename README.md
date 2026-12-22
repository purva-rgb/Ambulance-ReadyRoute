# Sanjeevani

**The right hospital, ready when the ambulance arrives.** A prototype website for golden-hour ambulance routing and hospital pre-alerts in Mumbai.

| | |
|---|---|
| ![Nearest hospital 45 minutes to treatment, chosen hospital 12 minutes](docs/images/why.jpg) | ![Control room map of Mumbai hospitals](docs/images/control-room.jpg) |
| ![Hospital screen showing the patient's vitals before arrival](docs/images/hospital.jpg) | ![Heatmap of emergencies, using sample data](docs/images/heatmap.jpg) |

*Screenshots use test and sample data.*

Singularity 2.0 · PS-01 · Mumbai city pack. Design source of truth: [`docs/ReadyRoute_Architecture_FINAL.pdf`](docs/ReadyRoute_Architecture_FINAL.pdf).

Sanjeevani (code name ReadyRoute) sends an ambulance to the hospital where the patient will be **treated soonest**, which is not always the nearest one. For each hospital it:

1. infers readiness from ambulance behaviour (dwell time at the ER bay, redirects), crew reports and status feeds;
2. forecasts that readiness for the moment the ambulance arrives;
3. confirms it with a short Ready-Check;
4. assigns hospitals city-wide, so two cardiac patients don't collide in one cath lab.

```
T_eff = ETA_P90 + max(0, T_ready − ETA) + (1 − C) × R_penalty
        travel     wait until resource ready   redirect risk
```

There is **no door-to-treatment term**. ER crowding (dwell time) acts only through `T_ready` and the confidence `C`.

It is a website with two modes:

| Mode | What it does |
|---|---|
| **Live** (default) | Starts empty and uses the real clock. People add the ambulances, emergencies and hospital statuses. Nothing is generated, and no hospital is answered for. Entries survive a restart. |
| **Demo** | A simulated city with a scripted scenario. A yellow bar is always visible, values are labelled `SIMULATED`, and the API returns `"simulated": true`. Open it from *Road conditions → Open demo*. It is blocked while a real emergency is open. |

> **Not ready for real patients.** Hospital names, departments and bed counts are sample data, and driving times come from a road model, not live traffic. Do not enter patient names or ID numbers.

---

## 1. Setup

You need Docker Desktop (or Docker Engine with Compose v2). No network access is needed at runtime, because the city pack already contains the road graph and hospital data.

```powershell
git clone https://github.com/purva-rgb/Ambulance-ReadyRoute.git
cd Ambulance-ReadyRoute
docker compose up --build
```

Then open http://localhost:8080.

| URL | What |
|---|---|
| http://localhost:8080/live | Control room: map, emergencies, ambulances (start here) |
| http://localhost:8080/heatmap | Where emergencies were recorded, and where ambulances are waiting |
| http://localhost:8080/hospitals | What each hospital has told us |
| http://localhost:8080/audit | Audit trail |
| http://localhost:8080/accounts | Add, reset and remove accounts (dispatch only) |
| http://localhost:8080/crew | Crew page for the phone in the ambulance |
| http://localhost:8080/hospital/H02 | ER screen: answer requests, see incoming patients, update status |
| http://localhost:8080/family/&lt;token&gt; | Family tracking page (link and code are shown to dispatch) |
| http://localhost:8080/simulation | Policy comparison (demo mode) |
| http://localhost:8000/docs | OpenAPI / Swagger for the `/v1` API |

Set `APP_MODE=demo` in `.env` to start in demo mode.

**Phones share location only over HTTPS** (`localhost` is the one exception). To use the crew page on a real phone, put the site behind an HTTPS address.

### Accounts

The first visit asks you to create the first dispatch account. **Do this before anyone else can reach the site**, because whoever does it first controls it. Then add the others under *Accounts*. Each new account gets a generated password that is shown once.

| Account | Can use |
|---|---|
| Dispatch | Everything, including accounts and demo mode |
| Ambulance crew | The crew page of its own ambulance, and only the emergency it is on |
| Hospital ER | Its own ER screen |

Families need no account: they open their link and enter their code. The rules are checked on the server (`backend/app/auth.py`), and an endpoint without a rule is dispatch-only. Passwords are stored as salted scrypt hashes. Dispatch stays signed in for 12 hours after last use, crews and hospitals for 7 days. Eight wrong passwords pause sign-in for that username from that address for 5 minutes.

If every dispatch password is lost, run this on the server. It removes the dispatch accounts, and the next visit asks for a first account again:

```
docker compose exec db psql -U readyroute -c "DELETE FROM accounts WHERE role='dispatch'"
```

### Using live mode

1. **Add ambulances.** *Ambulances → Add ambulance*, then click the map where it is parked.
2. **Open the crew page** on the phone in that ambulance and turn on *Share location*.
3. **Hospitals send their status** from their ER screen. Until they do, they show grey as "No status yet".
4. **Add an emergency.** Click the map, enter what the caller says and send an ambulance.
5. **The crew reaches the patient** and enters the condition. A hospital is chosen, and nearby hospitals get about 30 seconds per ring to answer on their ER screens. If nobody answers, dispatch is told to phone.
6. **Arrival and handover.** Arrival is detected from GPS or marked by hand. The wait at the door is measured until *Patient handed over*.

Dispatch can press every step for a crew that reports by radio.

On start, the backend:
- loads the city pack;
- creates the Postgres schema (PostGIS, pgcrypto, the `pii_vault` schema, an append-only audit trigger);
- seeds the 25 hospitals and 6 flood hotspots into PostGIS;
- connects to Redis.

You can check this in the logs (`docker compose logs backend`) or at `GET /v1/health`.

**Run the tests:**

```powershell
docker compose run --rm --no-deps backend python -m pytest -q
```

The suite has 92 tests. They cover:
- logins: every endpoint without an account and with the wrong account, sessions, passwords, live screens
- live mode: nothing generated, every step entered by a person, state kept across restarts
- the T_eff formula
- the capability filter
- confidence decay and reliability updates
- CP-SAT assignment, including hysteresis
- the audit hash chain, including tamper detection
- routing (P90, flood, rain, isochrones) and city-pack validation
- an end-to-end demo run
- API latency (< 3 s)
- the sandbox

**Optional components:**
- **MQTT ingest:** `docker compose --profile mqtt up` with `MQTT_URL=mqtt://mosquitto:1883`.
- **Partner gateway HMAC:** set `PARTNER_108_SECRET`.
- **PII vault key:** set `VAULT_KEY` (the default is a dev-only key).

**Rebuilding the city pack** needs network access and is only required if you want fresh OSM data. Run these on the host with Python 3.12:
- `python scripts/build_city_pack.py`
- `python scripts/gen_traffic_profiles.py`

> **Windows note:** on machines where Application Control blocks unsigned native DLLs (OR-Tools, esbuild), run the tests and the frontend build inside Docker, as shown above. Do not run them on the host.

---

## 2. Architecture summary

```
 crew app ─┐                   ┌── Postgres 16 + PostGIS: hospitals, geofences, incidents,
 ER screen ┤  REST /v1 + WS    │   outcomes, audit_log (append-only), pii_vault (pgcrypto)
 dispatch ─┼──► FastAPI ───────┼── Redis 7: Streams rr:<stream> for every event + live-state hash
 family  ──┘   (one service)   └── Mosquitto (optional) → MQTT ingest
                  │
   ┌──────────────┼──────────────────────────────────────────────┐
   │ city: SimPy env advanced by an asyncio ticker (demo mode)
   │  fleet (GPS every 5 sim-s, ER-bay geofences) · hospitals · emergencies
   │ RoutingService ── OSM graph (NetworkX), lognormal edge times, P90, floods, isochrones
   │ Readiness ─────── GPS dwell/redirects/inbound · crew reports · status feed · Ready-Check
   │                   decay w·e^(−age/τ), Beta reliability, pattern forecast at arrival
   │ Matching ──────── capability filter → T_eff → CP-SAT city-wide assignment → explain
   │ Ready-Check ───── rings ≤10/20/30 min, 30 s windows → best acceptor, backup, release
   │ Pre-alert, green corridor (mock), family notify (mock SMS), audit chain, PII vault
   └──────────────────────────────────────────────────────────────┘
```

The modules live under `backend/app/`:

| Module | What it does |
|---|---|
| `citypack.py` | Loads and validates `city-packs/<city>/`. Engine code has **no Mumbai constants**, and a test enforces this. Point `CITY_PACK` at another folder to switch cities. |
| `routing/` | `RoutingService` protocol with `route()`, `eta_p90()`, `isochrone()` and `continue_route()`. |
| `readiness/` | Fuses readiness signals into `ResourceReadiness {readiness, t_ready, er_wait, C, sources}`. |
| `matching/` | Builds the §14 recommendation with `why` and `rejected`. |
| `services/` | Ready-Check, pre-alert, corridor, voice intent, MQTT bridge and the demo script. |
| `audit/` | Hash-chained audit log, with verify and replay. |
| `vault/` | PII vault. |
| `auth.py` | Accounts, sessions and role rules. |
| `live/` | Live mode (`world.py`): the same services on real entries, GPS, real clock, saved state. |
| `sim/` | Demo city (`world.py`) and the sandbox discrete-event simulator (`sandbox.py`). |
| `api/` | REST and WebSocket endpoints. |

**Routing.** Each edge's travel time is length divided by its free-flow speed for the road class, multiplied by a traffic factor:
- The factor depends on road class, a 15-minute bucket, weekday/weekend and rain/dry, plus corridor peak factors and events.
- An active flood hotspot closes the edges it intersects. Flyovers and bridges are excluded by name.
- Each edge's time is lognormal with a CV set by road class. Trip P90 aggregates edges with correlation ρ, then fits a lognormal by moment matching.
- Isochrones are a Dijkstra cutoff plus a buffered union of nodes.
- GraphHopper is supported through the same interface (`GraphHopperRoutingService` stub).

**Readiness.** It has five layers:
- GPS behaviour: dwell times at the ER-bay geofence, redirects, inbound load (τ = 20 min).
- Crew reports (τ = 45 min).
- Status feeds and Ready-Check replies (τ = 60 min).
- A static/pattern prior (no decay).

Each hospital has a reliability score kept as a Beta(α, β) distribution. It is updated from outcomes: accepted fast, accepted slow, redirected or refused.

`C` is the product of these factors: reliability × evidence × agreement × ER factor × readiness gate × specialist factor. Long ER dwell raises `T_ready` and lowers `C`.

**Matching.** This runs on every new incident, on any major change and every 30 s:
1. A YAML capability filter removes hospitals that can't treat the condition.
2. Each remaining hospital gets a T_eff. `R_penalty` is a base of 8 min plus the mean travel time to the next-best capable hospital.
3. CP-SAT minimises Σ priority weight × T_eff, subject to:
   - per-hospital capacity on the critical resource (for example one STEMI per cath lab);
   - pinned incidents;
   - a 4-minute switch threshold, so committed ambulances don't flip-flop.

**Ready-Check.**
1. Hospitals are pinged in rings by mean ETA (≤10, 20 and 30 min). Each ring waits 30 sim-seconds, and the ping contains **no patient data**.
2. The best acceptor by T_eff (CP-SAT restricted to acceptors) is chosen and the second-best becomes the backup. The others are released.
3. If no hospital replies, the best predicted hospital is used and an escalation flag is raised.
4. The ambulance starts driving on the initial recommendation right away and never waits for Ready-Check.
5. The chosen hospital receives a pre-alert every 60 s. If it declines, the ambulance instantly reroutes to the backup.

---

## 3. Real vs simulated

In **live mode**, ambulances, their positions, emergencies, vitals, hospital statuses and Ready-Check replies are whatever people enter. SMS and the green-corridor request are not connected, so live mode does not claim to use them: dispatch gets the family link and code to send. The heatmap shows recorded emergencies; its optional sample pattern is labelled. These stay sample or modelled data in both modes: hospital tiers, departments and capacities, traffic and rain factors, and the general busy-hour pattern used when a hospital has sent nothing.

In **demo mode**:

| Item | Real or simulated | Source / note |
|---|---|---|
| Road network geometry, road names, classes | **Real** | OpenStreetMap via OSMnx (drive graph, motorway → tertiary), `road_graph.json.gz` |
| Hospital locations | **Real** | OpenStreetMap `amenity=hospital`, shown under neutral names (`Hospital 07 · Ghatkopar`) |
| Locality names, flood hotspot locations | **Real** (approximate) | Publicly known Mumbai waterlogging spots; polygons hand-drawn |
| Hospital tiers, capabilities, capacities, service times | SIMULATED | Seeded and plausible, `simulated: true` in `hospitals.geojson` |
| Hospital readiness, cath-lab cycles, ER queues, Ready-Check replies | SIMULATED | Live simulator; demo replies scripted |
| Traffic multipliers, rain factors, travel-time variance | SIMULATED | Generated profiles (`traffic_profiles.yaml`), not measured traffic |
| Ambulances, GPS traces, crews | SIMULATED | 15-vehicle fleet on routed paths |
| Emergencies, conditions, vitals, patients | SIMULATED | Ward-level demand mix; pseudonymous IDs; no real personal data |
| Family phone numbers | SIMULATED | Placeholder `+91 00000 000xx`, encrypted in `pii_vault`, auto-deleted after close |
| SMS, green corridor, partner feeds | MOCK | Logged and audited, nothing is sent |
| Sandbox outcomes | SIMULATED | Discrete-event simulation with a fixed seed. These are not clinical outcomes. |

---

## 4. Demo script (§11)

Open **/live**, choose **Road conditions → Open demo**, then **Run demo scenario**.

1. **18:40, monsoon evening, rain on.** STEMI `#A7F3` in Ghatkopar, crew AMB-01.
   - Hospital 01 · Ghatkopar (A) is the nearest cath lab, but it is overloaded.
   - Three ambulances sit in its ER bay with dwell times of 25 min or more.
   - The map colours A red or faded, and the explain panel shows "3 ambulance(s) at ER bay, avg dwell 27 min (GPS)".
2. **The LBS Marg underpass floods.** A simulated crew voice report raises it about 20 s in. Routes recompute ("Route updated … flooded").
3. **Ready-Check.**
   - Ring 1 pings A, which stays silent.
   - Ring 2 pings Hospital 02 · Powai (B), Hospital 03 · Chembur (C) and Hospital 23 · Sion.
   - Sion declines, C accepts, and B answers "ready in 10".
   - **B is chosen at T_eff ≈ 19** (16 P90 travel + 0 wait + 3 risk, C 0.89). **C is the backup** and A is released.
4. **Crew and hospital screens.**
   - /crew/AMB-01 shows *Go to Hospital 02 · Powai* with the ETA and backup.
   - /hospital/H02 shows the pre-alert: live ETA, vitals, masked patient.
   - The family page (link and OTP appear as a message on /live) shows only the destination and ETA.
5. **Second STEMI `#B21C`, three sim-minutes later.** CP-SAT sends it to a **different cath lab** (Hospital 03 · Chembur). B's cath lab is already assigned to `#A7F3`, and the rejection list says so.
6. **Crew override.** On /crew/AMB-02, click *Change hospital*, pick a hospital and give a reason. Then open /audit/B21C:
   - The override appears with its reason and actor, next to what the system had recommended.
   - Every decision is recomputed from its logged input snapshot ("replay matches log ✓").
   - The hash chain verifies.
7. **What-if tab.** Click *Run comparison* to run 500 seeded emergencies under four destination policies (results below).

`backend/scripts/smoke_demo.py` runs the same script headless and prints the timings.

### Sandbox results

500 emergencies, seed 20260714, monsoon Tuesday, floods 18:00–21:00:

| Policy | Median (min) | P90 (min) | Redirect rate | Cath-lab collisions |
|---|---|---|---|---|
| Nearest hospital | 36.7 | 96.1 | 35.2 % | 40 |
| Ask one-by-one | 30.2 | 72.8 | 10.2 % | 31 |
| Alert all | 39.8 | 71.6 | 6.6 % | **19** |
| **Sanjeevani** | **29.2** | **48.2** | 7.2 % | 24 |

Compared with nearest-hospital routing, Sanjeevani cuts the median by 7.5 min and the P90 by 47.9 min.

To be clear about the trade-offs:
- **Alert-all** has fewer cath-lab collisions and a slightly lower redirect rate, because every hospital pre-clears. It pays for this in median time and in alert fatigue.
- **Sanjeevani's** main gain is in the tail (P90).

These are simulated numbers that depend on the generated traffic and readiness models.

---

## 5. API (all under `/v1`)

| Area | Endpoints |
|---|---|
| Meta and sim control | `health`, `city`, `state`, `streams`, `POST sim/control`, `POST sim/emergency`, `POST demo/scenario` |
| Incidents | `POST/GET incidents`, `GET incidents/{id}`, `PATCH incidents/{id}/triage`, `GET incidents/{id}/recommendation` (< 3 s), `POST …/override`, `POST …/escalate`, `GET …/isochrone`, `GET …/route` |
| Sign-in | `GET auth/me`, `POST auth/setup`, `POST auth/login`, `POST auth/logout`, `POST auth/password` |
| Accounts | `GET/POST accounts`, `POST accounts/{username}/reset`, `DELETE accounts/{username}` |
| Mode (live / demo) | `POST mode` |
| Live mode | `POST vehicles`, `DELETE vehicles/{id}`, `POST vehicles/{id}/gps`, `POST incidents/{id}/step` (assign, at_patient, at_hospital, handed_over, refused, cancel) |
| Hospitals | `GET hospitals`, `GET hospitals/{id}`, `POST hospitals/{id}/status` (status feed), `POST hospitals/{id}/mode` |
| Ready-Check and pre-alert | `POST readycheck/{id}/reply`, `POST prealerts/{id}/ack` |
| Crew | `GET crew/{vehicle}`, `POST reports`, `POST reports/voice` (Hindi/English intent parse) |
| Floods, corridor, gateway | `GET floods`, `POST floods/{id}`, `GET/POST corridor/requests`, `POST gateway/{partner}/events` (HMAC) |
| Family | `GET family/{token}?otp=` |
| Audit | `GET audit/verify`, `GET audit`, `GET audit/{incident}/replay` |
| Sandbox | `POST sim/runs`, `GET sim/runs/latest` |

WebSocket endpoints:

| Endpoint | Purpose |
|---|---|
| `/v1/ws/dispatch` | City snapshot every second, plus events |
| `/v1/hospitals/{id}/alerts` | Pings and pre-alerts for one hospital |
| `/v1/ws/crew/{vehicle}` | Crew view for one vehicle |

Incident IDs can be passed with or without the `#`.

---

## 6. Repository layout

```
./
  docker-compose.yml   README.md   infra/mosquitto.conf
  docs/ReadyRoute_Architecture_FINAL.pdf
  scripts/             build_city_pack.py · gen_traffic_profiles.py
  city-packs/mumbai/   city.yaml · hospitals.geojson · road_graph.json.gz · capability_rules.yaml
                       flood_hotspots.geojson · corridors.yaml · traffic_profiles.yaml
                       wards.yaml · partners.yaml · events_calendar.yaml
  backend/             Dockerfile · requirements.txt · app/ · tests/ · scripts/smoke_demo.py
  frontend/            Dockerfile · nginx.conf · React + TS + Vite + MapLibre (src/pages, src/components)
```

The build script saves its OSMnx/Overpass downloads in `cache/`. That folder is not in the repository and is not needed at runtime.

## 7. Known limits

- Accounts have a password only, with no second step, and there is no reset by email: dispatch resets passwords. Passwords travel unencrypted unless the site is behind HTTPS.
- Change `VAULT_KEY` in `.env` before entering any real contact number.
- SMS, the traffic police and 108 are not connected.
- One backend process holds the current state; scaling it out would need the Redis Streams consumer groups the event layout already allows for.
- The readiness forecast is a rule/pattern baseline, not a trained model.
- The traffic profiles are generated, not measured.
- GraphHopper is only stubbed.
- The voice intent parser is keyword-based. The demo transcript is typed, not spoken.
- The frontend bundle is about 1 MB, mostly MapLibre, and is not code-split.
