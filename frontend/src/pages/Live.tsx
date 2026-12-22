import maplibregl, { Map as MLMap } from "maplibre-gl";
import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ago, api, bare, CONDITIONS, fmtMin, isDone, plain, readyWord, REASONS, RES_LABEL, short, STATUS_TEXT, step, VEHICLE_TEXT } from "../api";
import { Icon } from "../components/Icon";
import { emptyFc, MapView, pointFc } from "../components/MapView";
import { useLive } from "../components/Shell";
import { SimBadge, TEffBar, TEffLegend } from "../components/Sim";
import { TriageForm } from "../components/TriageForm";

const STATUS_COLOR: Record<string, string> = {
  idle: "#5f6b7a", returning: "#5f6b7a", to_scene: "#fbbc05", on_scene: "#fa7b17",
  to_hospital: "#4285f4", at_hospital: "#1a73e8",
};
const RING_RED = "#ea4335";
const esc = (s: any) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
type Spot = { lat: number; lon: number };
type Panel = null | "emergency" | "ambulance";
type Family = { id: string; url: string; otp: string };

export default function Live() {
  const { city, snap, toast, sel, setSel, demo } = useLive();
  const [busy, setBusy] = useState(false);
  const [list, setList] = useState<"emergencies" | "ambulances">("emergencies");
  const [panel, setPanel] = useState<Panel>(null);
  const [spot, setSpot] = useState<Spot | null>(null);
  const [family, setFamily] = useState<Record<string, Family>>({});   // kept only in this tab, until it is closed
  const picking = useRef(false);
  picking.current = panel !== null;
  const mapRef = useRef<{ map: MLMap; set: (n: string, fc: any) => void } | null>(null);
  const [mapReady, setMapReady] = useState(false);

  const onReady = useCallback((map: MLMap, set: (n: string, fc: any) => void) => {
    for (const s of ["floods", "rings", "route", "hospitals", "incidents", "vehicles", "spot"]) map.addSource(s, { type: "geojson", data: emptyFc() as any });
    map.addLayer({ id: "floods", type: "fill", source: "floods", filter: ["get", "active"],
      paint: { "fill-color": "#4285f4", "fill-opacity": 0.35 } });
    map.addLayer({ id: "floods-line", type: "line", source: "floods", filter: ["get", "active"],
      paint: { "line-color": "#1a73e8", "line-width": 2 } });
    // Ready-Check rings: red lines only (ring 1 solid, ring 2 dashed, ring 3 dotted)
    map.addLayer({ id: "rings", type: "line", source: "rings", layout: { "line-join": "round" }, paint: {
      "line-color": RING_RED, "line-opacity": ["match", ["get", "minutes"], 10, 0.95, 20, 0.8, 0.6],
      "line-width": ["match", ["get", "minutes"], 10, 3, 20, 2.5, 2] } });
    map.addLayer({ id: "rings-dash2", type: "line", source: "rings", filter: ["==", ["get", "minutes"], 20], paint: {
      "line-color": "#ffffff", "line-width": 2.5, "line-dasharray": [3, 3] } });
    map.addLayer({ id: "rings-dash3", type: "line", source: "rings", filter: [">=", ["get", "minutes"], 30], paint: {
      "line-color": "#ffffff", "line-width": 2, "line-dasharray": [1, 3] } });
    map.addLayer({ id: "rings-label", type: "symbol", source: "rings", layout: {
      "symbol-placement": "line", "symbol-spacing": 420, "text-field": ["concat", "Ring ", ["get", "ring"], " · ", ["get", "minutes"], " min"],
      "text-size": 13, "text-font": ["Open Sans Semibold"] },
      paint: { "text-color": RING_RED, "text-halo-color": "#fff", "text-halo-width": 2 } });
    map.addLayer({ id: "route-casing", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": "#ffffff", "line-width": 9 } });
    map.addLayer({ id: "route", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": "#4285f4", "line-width": 5 } });
    map.addLayer({ id: "hospitals-ping", type: "circle", source: "hospitals", filter: ["get", "pinged"], paint: {
      "circle-radius": 17, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": RING_RED, "circle-stroke-width": 2.5 } });
    map.addLayer({ id: "hospitals", type: "circle", source: "hospitals", paint: {
      "circle-radius": ["case", ["get", "chosen"], 13, ["match", ["get", "tier"], "tertiary", 10, "secondary", 8, 7]],
      "circle-color": ["case", ["==", ["get", "cls"], "warn"], "#fbbc05", ["get", "known"], ["interpolate", ["linear"], ["get", "readiness"], 0, "#ea4335", 0.5, "#fbbc05", 0.85, "#34a853"], "#9aa3ad"],
      "circle-stroke-color": ["case", ["get", "chosen"], "#202124", "#ffffff"], "circle-stroke-width": ["case", ["get", "chosen"], 3, 2.5],
      "circle-opacity": ["interpolate", ["linear"], ["get", "confidence"], 0, 0.45, 1, 1] } });
    map.addLayer({ id: "hosp-label", type: "symbol", source: "hospitals", minzoom: 10.5, layout: {
      "text-field": ["get", "label"], "text-size": 13, "text-offset": [0, 1.5], "text-anchor": "top", "text-font": ["Open Sans Semibold"] },
      paint: { "text-color": "#202124", "text-halo-color": "#fff", "text-halo-width": 2 } });
    map.addLayer({ id: "vehicles", type: "circle", source: "vehicles", paint: {
      "circle-radius": 6, "circle-color": ["get", "color"], "circle-stroke-color": "#fff", "circle-stroke-width": 2 } });
    map.addLayer({ id: "vehicles-label", type: "symbol", source: "vehicles", layout: {
      "text-field": ["get", "label"], "text-size": 12, "text-offset": [0, -1.4], "text-font": ["Open Sans Semibold"] },
      paint: { "text-color": "#1a73e8", "text-halo-color": "#fff", "text-halo-width": 2 } });
    map.addLayer({ id: "incidents-halo", type: "circle", source: "incidents", paint: {
      "circle-radius": ["case", ["get", "selected"], 20, 13], "circle-color": "#ea4335", "circle-opacity": 0.18 } });
    map.addLayer({ id: "incidents", type: "circle", source: "incidents", paint: {
      "circle-radius": ["case", ["get", "selected"], 9, 7], "circle-color": "#ea4335",
      "circle-stroke-color": "#fff", "circle-stroke-width": 2.5 } });
    map.addLayer({ id: "spot", type: "circle", source: "spot", paint: {
      "circle-radius": 11, "circle-color": "#ea4335", "circle-stroke-color": "#fff", "circle-stroke-width": 4 } });
    map.on("click", (e) => { if (picking.current) setSpot({ lat: +e.lngLat.lat.toFixed(6), lon: +e.lngLat.lng.toFixed(6) }); });
    map.on("click", "incidents", (e) => { if (!picking.current) setSel(e.features?.[0]?.properties?.id ?? null); });
    map.on("click", "hospitals", (e) => {
      const p: any = e.features?.[0]?.properties;
      if (!p || picking.current) return;
      new maplibregl.Popup({ closeButton: false, maxWidth: "280px" }).setLngLat(e.lngLat).setHTML(
        `<div class="pop"><b>${esc(p.name)}</b><div class="pop-state s-${p.cls}">${p.word}</div>` +
        (p.cls === "none" ? "<div>Call to check before sending a patient.</div>" : `<div>Ready in about <b>${Math.round(p.t_ready)} min</b></div>`) +
        `<div>${p.at_bay} ambulance(s) waiting, ${p.inbound} on the way</div>` +
        `<a href="/hospital/${p.id}" target="_blank">Open ER screen</a>${p.sim ? '<div class="sim-mini">SIMULATED</div>' : ""}</div>`).addTo(map);
    });
    for (const l of ["incidents", "hospitals"]) {
      map.on("mouseenter", l, () => { if (!picking.current) map.getCanvas().style.cursor = "pointer"; });
      map.on("mouseleave", l, () => { if (!picking.current) map.getCanvas().style.cursor = ""; });
    }
    mapRef.current = { map, set };
    setMapReady(true);
  }, [setSel]);

  const incidents: any[] = snap?.incidents ?? [];
  const vehicles: any[] = snap?.vehicles ?? [];
  const inc = incidents.find((i) => i.id === sel);
  const active = incidents.filter((i) => !isDone(i));

  const open = (p: Panel) => { setPanel(p); setSpot(null); if (p) setSel(null); };
  const select = (id: string) => { setPanel(null); setSpot(null); setSel(id); };
  useEffect(() => { open(null); }, [demo]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (mapReady) mapRef.current?.map.getCanvas().style.setProperty("cursor", panel ? "crosshair" : ""); }, [panel, mapReady]);

  useEffect(() => {
    const m = mapRef.current;
    if (!m || !snap) return;
    const pinged = inc?.readycheck ? Object.keys(inc.readycheck.pinged) : [];
    m.set("hospitals", pointFc(snap.hospitals, (h) => ({ id: h.id, name: h.name, label: short(h.name), tier: h.tier,
      known: h.status_known !== false, readiness: h.readiness, confidence: h.status_known === false ? 1 : h.confidence, t_ready: h.t_ready_min,
      at_bay: h.at_bay, inbound: h.inbound, word: readyWord(h)[0], cls: readyWord(h)[1], sim: !!h.simulated,
      pinged: pinged.includes(h.id), chosen: inc?.hospital === h.id })));
    m.set("vehicles", pointFc(vehicles, (v) => ({ id: v.id, label: demo ? "" : v.id, color: STATUS_COLOR[v.status] ?? "#999" })));
    m.set("incidents", pointFc(active, (i) => ({ id: i.id, selected: i.id === sel })));
  }, [snap, sel, mapReady]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (mapReady) mapRef.current?.set("spot", spot ? pointFc([spot], () => ({})) : emptyFc());
  }, [spot, mapReady]);

  const floodKey = snap?.active_floods?.join(",");
  useEffect(() => { if (mapReady) api("/floods").then((fc) => mapRef.current?.set("floods", fc)).catch(() => {}); }, [floodKey, mapReady]);

  // Ready-Check rings + route for the selected emergency
  const ring = inc?.readycheck?.ring ?? 0;
  const ringsOn = !!inc && !isDone(inc) && !!inc.triage;
  useEffect(() => {
    if (!mapReady) return;
    mapRef.current?.set("rings", emptyFc()); mapRef.current?.set("route", emptyFc());
    if (!sel || !inc || isDone(inc)) return;
    let alive = true;
    const loadRings = () => ringsOn && api(`/incidents/${bare(sel)}/isochrone?minutes=10,20,30`).then((fc) => {
      if (!alive) return;
      const feats = fc.features.map((f: any) => ({ ...f, properties: { ...f.properties, ring: [10, 20, 30].indexOf(f.properties.minutes) + 1 } }));
      mapRef.current?.set("rings", { ...fc, features: feats });
    }).catch(() => {});
    const loadRoute = () => api(`/incidents/${bare(sel)}/route`).then((r) => {
      if (alive) mapRef.current?.set("route", r.coords.length ? { type: "Feature", geometry: { type: "LineString", coordinates: r.coords } } : emptyFc());
    }).catch(() => {});
    loadRings(); loadRoute();
    const a = window.setInterval(loadRoute, 2000), b = window.setInterval(loadRings, 20000);
    return () => { alive = false; clearInterval(a); clearInterval(b); };
  }, [sel, floodKey, mapReady, ringsOn, inc?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const runDemo = async () => {
    setBusy(true);
    try {
      const r = await api("/demo/scenario", { body: { speed: 5 } });
      select(r.incident);
      mapRef.current?.map.flyTo({ center: [72.918, 19.098], zoom: 12.2, duration: 1600 });
      toast(`Demo started: heart attack ${r.incident} in Ghatkopar. Family code: ${r.family_otp}`,
        { href: `/family/${r.family_token}`, label: "Open family page" });
    } catch (e: any) { toast(e.message); } finally { setBusy(false); }
  };

  return (
    <div className="live">
      {city && <MapView center={city.center} zoom={city.zoom} onReady={onReady} className="map" />}

      <section className="float left-card">
        <div className="seg-tabs flush">
          <button className={list === "emergencies" ? "on" : ""} onClick={() => setList("emergencies")}>Emergencies ({active.length})</button>
          <button className={list === "ambulances" ? "on" : ""} onClick={() => setList("ambulances")}>Ambulances ({vehicles.length})</button>
        </div>
        {list === "emergencies" ? <>
          {demo ? <button className="primary block" disabled={busy} onClick={runDemo}>{busy ? "Setting up…" : "Run demo scenario"}</button>
            : <button className="primary block with-icon" onClick={() => open("emergency")}><Icon name="plus" size={18} />Add emergency</button>}
          {incidents.length === 0 && <p className="muted center">{demo ? "Run the scenario, or create one from Simulation." : "No emergencies yet."}</p>}
          <ul className="inc-list">
            {incidents.map((i) => (
              <li key={i.id}><button className={`inc ${i.id === sel ? "sel" : ""} ${isDone(i) ? "done" : ""}`} onClick={() => select(i.id)}>
                <span className="row1">
                  {i.triage && <span className={`pri ${i.priority}`}>{i.priority}</span>}
                  <b>{CONDITIONS[i.triage ? i.condition : i.reported_condition] ?? "Not known yet"}</b>
                  <span className="id">{i.id}</span>
                </span>
                {i.place && <span className="row2">{i.place}</span>}
                <span className="row2">
                  <span className={`pill st-${i.status}`}>{STATUS_TEXT[i.status] ?? i.status}</span>
                  {i.hospital_name && !["cancelled"].includes(i.status) && <span>{short(i.hospital_name)}</span>}
                  {(i.eta_min ?? i.scene_eta_min) != null && <span className="eta">{fmtMin(i.eta_min ?? i.scene_eta_min)}</span>}
                </span>
                {i.escalated && !isDone(i) && <span className="row2"><span className="flag">Call the hospital</span></span>}
              </button></li>))}
          </ul>
        </> : <>
          {!demo && <button className="primary block with-icon" onClick={() => open("ambulance")}><Icon name="plus" size={18} />Add ambulance</button>}
          {vehicles.length === 0 && <p className="muted center">No ambulances yet. Add one so you can send it to a patient.</p>}
          <ul className="inc-list">{vehicles.map((v) => <VehicleRow key={v.id} v={v} demo={demo}
            onShow={() => mapRef.current?.map.flyTo({ center: [v.lon, v.lat], zoom: 14, duration: 900 })} />)}</ul>
        </>}
      </section>

      <section className="float right-card">
        {panel === "emergency" ? <AddEmergency spot={spot} vehicles={vehicles} onClose={() => open(null)}
            onDone={(r) => { select(r.id); if (r.family) setFamily((f) => ({ ...f, [r.id]: { id: r.id, url: `${location.origin}/family/${r.family.token}`, otp: r.family.otp } })); }} />
          : panel === "ambulance" ? <AddAmbulance spot={spot} onClose={() => open(null)} onDone={() => { open(null); setList("ambulances"); }} />
          : inc ? <Detail key={inc.id} inc={inc} hospitals={city?.hospitals ?? []} vehicles={vehicles} demo={demo}
              family={isDone(inc) ? null : family[inc.id] ?? null} />
          : <Welcome demo={demo} snap={snap} busy={busy} onDemo={runDemo} onEmergency={() => open("emergency")} onAmbulance={() => { setList("ambulances"); open("ambulance"); }} />}
      </section>

      <div className="float legend-card">
        <span><i style={{ background: "#34a853" }} />Likely free</span>
        <span><i style={{ background: "#fbbc05" }} />Uncertain</span>
        <span><i style={{ background: "#ea4335" }} />Busy</span>
        {!demo && <span><i style={{ background: "#9aa3ad" }} />No status yet</span>}
        <span><i className="line" style={{ background: "#4285f4" }} />Ambulance route</span>
        <span><i className="ring" />Hospitals asked (10, 20, 30 min away)</span>
        {(snap?.active_floods?.length ?? 0) > 0 && <span><i className="sq" style={{ background: "rgba(66,133,244,.4)" }} />Flooded</span>}
        {ring > 0 && inc?.readycheck?.status === "running" && <span className="ring-now">Asking ring {ring}</span>}
      </div>
    </div>
  );
}

function VehicleRow({ v, demo, onShow }: { v: any; demo: boolean; onShow: () => void }) {
  const { toast } = useLive();
  const remove = () => {
    if (window.confirm(`Remove ${v.id} from the ambulance list?`))
      api(`/vehicles/${v.id}`, { method: "DELETE" }).catch((e) => toast(e.message));
  };
  return (
    <li className="veh">
      <div className="row1"><b>{v.id}</b><span className={`pill v-${v.status}`}>{VEHICLE_TEXT[v.status] ?? v.status}</span></div>
      {!demo && <small>{v.gps_live ? "Sharing live location" : v.gps_age_min == null ? "Shown at its base. The crew phone is not sharing location" : `Last location ${ago(v.gps_age_min)}`}</small>}
      <div className="veh-links">
        <button className="link" onClick={onShow}>Show on map</button>
        <Link to={`/crew/${v.id}`} target="_blank">Open crew page</Link>
        {!demo && v.status === "idle" && <button className="link danger" onClick={remove}>Remove</button>}
      </div>
    </li>
  );
}

function PanelHead({ title, onClose }: { title: string; onClose: () => void }) {
  return <div className="panel-head"><h2>{title}</h2><button className="x" aria-label="Close" onClick={onClose}><Icon name="close" /></button></div>;
}

function SpotField({ spot, label }: { spot: Spot | null; label: string }) {
  return <div className={`spot ${spot ? "set" : ""}`} role="status"><Icon name={spot ? "check" : "pin"} />
    <span>{spot ? <><b>Place set.</b> Click the map again to move it.</> : <><b>Click the map</b> {label}</>}</span></div>;
}

function AddEmergency({ spot, vehicles, onClose, onDone }: { spot: Spot | null; vehicles: any[]; onClose: () => void; onDone: (r: any) => void }) {
  const [cond, setCond] = useState("");
  const [place, setPlace] = useState("");
  const [vid, setVid] = useState("");
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const free = vehicles.filter((v) => v.status === "idle");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!spot) return setErr("Click the map to show where the patient is");
    if (phone && !/^\+?[\d ]{8,16}$/.test(phone.trim())) return setErr("Check the family phone number");
    setBusy(true); setErr("");
    try {
      onDone(await api("/incidents", { body: { ...spot, source: "dispatch", at_scene: false, reported_condition: cond || null,
        place: place.trim() || null, vehicle_id: vid || null, family_contact: phone.trim() ? { phone: phone.trim() } : null } }));
    } catch (x: any) { setErr(x.message); setBusy(false); }
  };
  return (
    <form className="form" onSubmit={submit}>
      <PanelHead title="Add emergency" onClose={onClose} />
      <SpotField spot={spot} label="where the patient is." />
      <label>Landmark or address<input value={place} maxLength={120} placeholder="Near Ghatkopar station, east side" onChange={(e) => setPlace(e.target.value)} /></label>
      <label>What the caller says<select value={cond} onChange={(e) => setCond(e.target.value)}>
        <option value="">Not known yet</option>{Object.entries(CONDITIONS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label>Ambulance<select value={vid} onChange={(e) => setVid(e.target.value)} disabled={free.length === 0}>
        <option value="">{free.length ? "Nearest free ambulance" : "None free. You can assign one later"}</option>
        {free.map((v) => <option key={v.id}>{v.id}</option>)}</select></label>
      <label>Family phone (optional)<input inputMode="tel" autoComplete="off" value={phone} onChange={(e) => setPhone(e.target.value)} />
        <small>Stored encrypted. You get a tracking link to send them.</small></label>
      {err && <p className="error" role="alert">{err}</p>}
      <button className="primary big" disabled={busy}>{busy ? "Adding…" : free.length ? "Send ambulance" : "Add emergency"}</button>
    </form>
  );
}

function AddAmbulance({ spot, onClose, onDone }: { spot: Spot | null; onClose: () => void; onDone: () => void }) {
  const [id, setId] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!/^[A-Za-z0-9][A-Za-z0-9-]{1,15}$/.test(id.trim())) return setErr("Use 2 to 16 letters, numbers or dashes, like AMB-01");
    if (!spot) return setErr("Click the map to show where it is parked");
    setBusy(true); setErr("");
    try { await api("/vehicles", { body: { id: id.trim(), ...spot } }); onDone(); }
    catch (x: any) { setErr(x.message); setBusy(false); }
  };
  return (
    <form className="form" onSubmit={submit}>
      <PanelHead title="Add ambulance" onClose={onClose} />
      <label>Ambulance number<input autoFocus value={id} placeholder="AMB-01" onChange={(e) => setId(e.target.value)} /></label>
      <SpotField spot={spot} label="where it is parked." />
      {err && <p className="error" role="alert">{err}</p>}
      <button className="primary big" disabled={busy}>{busy ? "Adding…" : "Add ambulance"}</button>
      <p className="muted">Then open its crew page on the phone in the ambulance, so its real location shows here.</p>
    </form>
  );
}

function Welcome({ demo, snap, busy, onDemo, onEmergency, onAmbulance }: {
  demo: boolean; snap: any; busy: boolean; onDemo: () => void; onEmergency: () => void; onAmbulance: () => void;
}) {
  if (demo) return (
    <div className="welcome">
      <h2>How Sanjeevani picks a hospital</h2>
      <ol className="steps">
        <li><b>Checks who is ready</b><span>It looks at hospital updates and how long ambulances wait at each ER.</span></li>
        <li><b>Asks nearby hospitals</b><span>Red rings show who is asked: within 10, then 20, then 30 minutes.</span></li>
        <li><b>Picks the fastest treatment</b><span>It adds up driving, waiting and the risk of being sent elsewhere.</span></li>
        <li><b>Alerts the hospital</b><span>The ER team gets the vitals before the ambulance arrives.</span></li>
      </ol>
      <button className="primary block" disabled={busy} onClick={onDemo}>{busy ? "Setting up…" : "Run demo scenario"}</button>
    </div>);
  const v = snap?.vehicles?.length ?? 0;
  const live = (snap?.vehicles ?? []).filter((x: any) => x.gps_live).length;
  const total = snap?.hospitals?.length ?? 0;
  const known = (snap?.hospitals ?? []).filter((h: any) => h.status_known).length;
  return (
    <div className="welcome">
      <h2>{v ? "Ready for calls" : "Set up the control room"}</h2>
      <ul className="setup">
        <li><Icon name="ambulance" size={24} /><div><b>{v ? `${v} ambulance${v === 1 ? "" : "s"}` : "Add your ambulances"}</b>
          <span>{v ? `${live} sharing live location` : "Give each one a number and mark where it is parked."}</span>
          <button className="link" onClick={onAmbulance}>Add ambulance</button></div></li>
        <li><Icon name="hospital" size={24} /><div><b>{known} of {total} hospitals sent a status</b>
          <span>{known === total ? "All are up to date." : "The rest show grey on the map. Their ER desk can update it in a minute."}</span>
          <Link to="/hospitals">See hospitals</Link></div></li>
        <li><Icon name="phone" size={24} /><div><b>Got a call?</b>
          <span>Mark the place on the map and send an ambulance.</span>
          <button className="link" onClick={onEmergency}>Add emergency</button></div></li>
      </ul>
      <p className="muted small">Driving times are estimates from a road model, not live traffic. Hospital names, departments and bed counts are sample data.</p>
    </div>
  );
}

function Detail({ inc, hospitals, vehicles, demo, family }: { inc: any; hospitals: any[]; vehicles: any[]; demo: boolean; family: Family | null }) {
  const [tab, setTab] = useState<"overview" | "asked" | "timeline" | "actions">("overview");
  const rec = inc.recommendation;
  const rc = inc.readycheck;
  const name = (id: string) => hospitals.find((h) => h.id === id)?.display_name ?? id;
  const gps = vehicles.find((v) => v.id === inc.vehicle)?.gps_live;
  const going = inc.status === "transporting";
  return (
    <div className="detail">
      <div className="detail-head">
        <div className="row1">{inc.triage && <span className={`pri ${inc.priority}`}>{inc.priority}</span>}
          <h2>{CONDITIONS[inc.triage ? inc.condition : inc.reported_condition] ?? "Condition not known yet"}</h2></div>
        <div className="muted">{inc.id}{inc.vehicle ? ` · ${inc.vehicle}` : ""} · {STATUS_TEXT[inc.status] ?? inc.status}</div>
        {inc.place && <div>{inc.place}</div>}
      </div>

      {!demo && <NextStep inc={inc} vehicles={vehicles} />}

      {rec && inc.hospital && inc.status !== "cancelled" && (
        <div className="goto-card">
          <div className="lbl">{going ? "Going to" : inc.status === "at_hospital" ? "At" : "Taken to"} <SimBadge on={demo} /></div>
          <div className="big">{short(inc.hospital_name)}</div>
          {going && <div className="stats">
            <div><b>{inc.eta_min != null ? Math.round(inc.eta_min) : "–"}</b><span>min away</span></div>
            <div><b>{Math.round(rec.t_eff.total)}</b><span>min to treatment</span></div>
            <div><b>{Math.round(rec.confidence * 100)}%</b><span>confidence</span></div>
          </div>}
          {going && !demo && !gps && <div className="backup">Estimated time. The crew phone is not sharing its location.</div>}
          {going && inc.backup_name && <div className="backup">Backup: {short(inc.backup_name)}</div>}
        </div>)}
      {family && <div className="share"><b>Send this to the family</b>
        <span>SMS is not connected, so please send it yourself. The code disappears when you reload this page.</span>
        <code>{family.url}</code><span>Code <b className="otp">{family.otp}</b></span>
        <button onClick={() => navigator.clipboard?.writeText(`Track the ambulance: ${family.url} Code: ${family.otp}`)}>Copy link and code</button></div>}
      {inc.escalated && !isDone(inc) && <div className="flag big">No hospital has confirmed. Call {inc.hospital_name ? short(inc.hospital_name) : "a hospital"} by phone.</div>}

      <div className="seg-tabs">
        {([["overview", "Why"], ["asked", `Asked${rc ? ` (${Object.keys(rc.pinged).length})` : ""}`], ["timeline", "Timeline"], ["actions", "Change"]] as const)
          .map(([k, l]) => <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      {tab === "overview" && (rec ? <Why rec={rec} name={name} /> : <p className="muted">A hospital is chosen once the crew is with the patient and says what is wrong.</p>)}
      {tab === "asked" && (rc ? <Asked rc={rc} name={name} /> : <p className="muted">No hospitals asked yet.</p>)}
      {tab === "timeline" && <ul className="timeline">{[...inc.timeline].reverse().map((e: any, k: number) => <li key={k}><span>{e.t.slice(0, 5)}</span>{plain(e.text)}</li>)}</ul>}
      {tab === "actions" && <Actions inc={inc} hospitals={hospitals} demo={demo} />}
    </div>
  );
}

/** The one thing to do next. Dispatch can press it for a crew that reports by radio. */
function NextStep({ inc, vehicles }: { inc: any; vehicles: any[] }) {
  const [vid, setVid] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const run = async (fn: () => Promise<any>) => { setBusy(true); setErr(""); try { await fn(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };
  const free = vehicles.filter((v) => v.status === "idle");
  let body: React.ReactNode = null;
  if (inc.status === "awaiting_ambulance") body = free.length ? <div className="inline">
      <select aria-label="Ambulance" value={vid} onChange={(e) => setVid(e.target.value)}><option value="">Choose ambulance…</option>{free.map((v) => <option key={v.id}>{v.id}</option>)}</select>
      <button className="primary" disabled={!vid || busy} onClick={() => run(() => step(inc.id, "assign", { vehicle_id: vid }))}>Send ambulance</button></div>
    : <p className="flag big">No ambulance is free. Add one, or wait for one to finish.</p>;
  if (inc.status === "dispatched") body = <>
      <p>{inc.vehicle} is about <b>{fmtMin(inc.scene_eta_min)}</b> from the patient.</p>
      <button className="primary" disabled={busy} onClick={() => run(() => step(inc.id, "at_patient"))}>Mark at patient</button></>;
  if (inc.status === "on_scene" && !inc.triage) body = <TriageForm reported={inc.reported_condition}
      onSubmit={(t) => api(`/incidents/${bare(inc.id)}/triage`, { method: "PATCH", body: t })} />;
  if (inc.status === "transporting") body = <button disabled={busy} onClick={() => run(() => step(inc.id, "at_hospital"))}>Mark at hospital</button>;
  if (inc.status === "at_hospital") body = <div className="inline">
      <button className="primary" disabled={busy} onClick={() => run(() => step(inc.id, "handed_over"))}>Mark handed over</button>
      <button className="danger-btn" disabled={busy} onClick={() => run(() => step(inc.id, "refused"))}>Hospital refused</button></div>;
  if (!body) return null;
  return <div className="next">{body}{err && <p className="error" role="alert">{err}</p>}</div>;
}

function Why({ rec, name }: { rec: any; name: (id: string) => string }) {
  const ranked = [{ id: rec.primary, name: rec.primary_name, t_eff: rec.t_eff }, ...rec.rejected.filter((r: any) => r.t_eff)];
  const max = Math.max(30, ...ranked.map((r: any) => r.t_eff.total));
  return (
    <div className="why-tab">
      <ul className="why">{rec.why.map((w: string, k: number) => <li key={k}>{plain(w)}</li>)}</ul>
      <h4>Minutes until treatment starts</h4>
      <TEffLegend />
      <table className="teff-table"><tbody>
        {ranked.slice(0, 6).map((r: any) => (
          <tr key={r.id} className={r.id === rec.primary ? "chosen" : ""}>
            <td className="hn">{short(r.name ?? name(r.id))}</td>
            <td><TEffBar t={r.t_eff} max={max} /></td></tr>))}
      </tbody></table>
      <details>
        <summary>Why not the others?</summary>
        <ul className="rej">{rec.rejected.slice(0, 8).map((r: any) => <li key={r.id}><b>{short(r.name ?? r.id)}</b>: {plain(r.reason)}</li>)}</ul>
      </details>
    </div>
  );
}

const RC_TEXT: Record<string, string> = {
  running: "Waiting for replies", confirmed: "A hospital confirmed", no_answer: "Nobody confirmed", cancelled: "Stopped", overridden: "Hospital chosen by hand",
};
function Asked({ rc, name }: { rc: any; name: (id: string) => string }) {
  const word = (rep: any) => !rep ? (rc.status === "running" ? "Waiting" : "No reply") : rep.reply === "accept" ? "Accepted" : rep.reply === "decline" ? "Declined" : `Ready in ${rep.ready_in_min} min`;
  return (
    <div>
      <p className="muted"><b>{RC_TEXT[rc.status] ?? rc.status}.</b> Hospitals see only the condition and arrival time, for {RES_LABEL[rc.resource]?.toLowerCase() ?? rc.resource}.</p>
      <ul className="asked">
        {Object.entries(rc.pinged).map(([h, p]: any) => {
          const rep = rc.replies[h];
          return <li key={h}><span className="ring-no" title={`Ring ${p.ring}`}>{p.ring}</span><div><b>{short(name(h))}</b><small>{p.eta_min} min drive</small></div>
            <span className={`rep ${rep ? `rep-${rep.reply}` : "rep-none"}`}>{word(rep)}</span></li>;
        })}
      </ul>
    </div>
  );
}

function Actions({ inc, hospitals, demo }: { inc: any; hospitals: any[]; demo: boolean }) {
  const [hid, setHid] = useState("");
  const [reason, setReason] = useState("clinical_judgement");
  const [why, setWhy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const run = (fn: () => Promise<any>, ok: string) => fn().then(() => setMsg({ ok: true, text: ok })).catch((e) => setMsg({ ok: false, text: e.message }));
  const canChange = demo || ["on_scene", "transporting"].includes(inc.status);
  return (
    <div className="actions form">
      {canChange ? <>
        <label>Send to a different hospital<select value={hid} onChange={(e) => setHid(e.target.value)}>
          <option value="">Choose hospital…</option>
          {hospitals.map((h) => <option key={h.id} value={h.id}>{h.display_name}</option>)}</select></label>
        <label>Reason<select value={reason} onChange={(e) => setReason(e.target.value)}>
          {Object.entries(REASONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <button className="primary" disabled={!hid} onClick={() => run(() => api(`/incidents/${bare(inc.id)}/override`, { body: { hospital_id: hid, reason, actor: "dispatch" } }), "Hospital changed and saved in the audit trail")}>Change hospital</button>
      </> : !isDone(inc) && <p className="muted">You can change the hospital after the crew reaches the patient, until they arrive at the hospital.</p>}
      {!demo && !isDone(inc) && <>
        <label>Cancel this emergency<input value={why} maxLength={200} placeholder="Reason, like false alarm" onChange={(e) => setWhy(e.target.value)} /></label>
        <button className="danger-btn" disabled={!why.trim()} onClick={() => run(() => step(inc.id, "cancel", { reason: why.trim() }), "Emergency cancelled")}>Cancel emergency</button></>}
      {msg && <p className={msg.ok ? "note" : "error"} role="status">{msg.text}</p>}
      <div className="link-grid">
        {inc.vehicle && <Link to={`/crew/${inc.vehicle}`} target="_blank">Open crew page</Link>}
        {inc.hospital && <Link to={`/hospital/${inc.hospital}`} target="_blank">Open ER screen</Link>}
        <Link to={`/audit/${bare(inc.id)}`}>Open audit trail</Link>
      </div>
      {demo && inc.corridor && <p className="muted small">Green corridor request {inc.corridor.request_id}: {inc.corridor.status} (mock)</p>}
    </div>
  );
}
