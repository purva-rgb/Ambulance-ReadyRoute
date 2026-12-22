import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, bare, CONDITIONS, fmtMin, isDone, openWs, plain, REASONS, short, step } from "../api";
import { SignOut, useAuth } from "../components/Auth";
import { Icon } from "../components/Icon";
import { SimBadge } from "../components/Sim";
import { TriageForm } from "../components/TriageForm";

const SEND_EVERY_MS = 10_000;

/** /crew: pick which ambulance this phone is in. */
export function CrewPick() {
  const [list, setList] = useState<any[] | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api("/state").then((s) => setList(s.vehicles)).catch((e) => setErr(e.message)); }, []);
  return (
    <div className="crew">
      <h1>Which ambulance are you in?</h1>
      {err && <p className="error">{err}</p>}
      {list?.length === 0 && <p className="muted">No ambulances yet. Ask dispatch to add yours.</p>}
      <div className="pick">{list?.map((v) => <Link key={v.id} to={`/crew/${v.id}`}><Icon name="ambulance" size={24} />{v.id}</Link>)}</div>
    </div>
  );
}

/** Sends this phone's position while the page is open. Off until the crew turns it on. */
function useGps(vid: string) {
  const [on, setOn] = useState(false);
  const [note, setNote] = useState("");
  const [at, setAt] = useState<{ lat: number; lon: number } | null>(null);
  const last = useRef(0);
  useEffect(() => {
    if (!on) return;
    if (!window.isSecureContext || !navigator.geolocation) {
      setNote("This browser blocks location here. Open the site with an https:// address."); setOn(false); return;
    }
    setNote("Finding your location…");
    const id = navigator.geolocation.watchPosition((p) => {
      const pos = { lat: p.coords.latitude, lon: p.coords.longitude };
      setAt(pos);
      if (Date.now() - last.current < SEND_EVERY_MS) return;
      last.current = Date.now();
      api(`/vehicles/${vid}/gps`, { body: pos }).then(() => setNote("Dispatch can see where you are."))
        .catch((e) => setNote(`Location not sent. ${e.message}`));
    }, (e) => {
      if (e.code === e.PERMISSION_DENIED) { setOn(false); setNote("Location is blocked. Allow it for this site in your browser settings."); }
      else setNote("No location signal right now. Still trying.");
    }, { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
    return () => navigator.geolocation.clearWatch(id);
  }, [on, vid]);
  return { on, setOn, note, at };
}

export default function Crew() {
  const { vehicleId = "" } = useParams();
  const { user } = useAuth();
  const [view, setView] = useState<any>(null);
  const [missing, setMissing] = useState(false);
  const [showWhy, setShowWhy] = useState(false);
  const [changing, setChanging] = useState(false);
  const [selfStart, setSelfStart] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const gps = useGps(vehicleId);
  useEffect(() => {
    let stop = () => {};
    let alive = true;
    api(`/crew/${vehicleId}`).then((v) => { if (alive) { setView(v); stop = openWs(`/ws/crew/${vehicleId}`, (m) => m.type === "crew" && setView(m)); } })
      .catch(() => alive && setMissing(true));
    return () => { alive = false; stop(); };
  }, [vehicleId]);

  const flash = (t: string) => { setMsg(t); window.setTimeout(() => setMsg(""), 5000); };
  const act = async (fn: () => Promise<any>, ok?: string) => {
    setBusy(true);
    try { const r = await fn(); flash(ok ?? r?.effect ?? "Saved"); } catch (e: any) { flash(e.message); } finally { setBusy(false); }
  };

  if (missing) return <div className="crew"><h1>{vehicleId} is not on the list</h1><p className="muted">Ask dispatch to add it, or check the number.</p>{user.role === "dispatch" ? <Link to="/crew">Choose another ambulance</Link> : <SignOut />}</div>;
  if (!view) return <div className="crew"><p className="muted">Loading…</p></div>;

  const demo = view.simulated;
  const v = view.vehicle;
  const inc = view.incident && !isDone(view.incident) ? view.incident : null;
  const rec = inc?.recommendation;
  const here = gps.at ?? { lat: v.lat, lon: v.lon };
  const report = (type: string, extra: any) => act(() => api("/reports", { body: { crew_id: v.crew_id, type, ...extra } }));
  const go = (s: string, ok: string) => act(() => step(inc.id, s, { by: "crew" }), ok);
  const target = inc?.status === "dispatched" ? { lat: inc.lat, lon: inc.lon }
    : inc?.status === "transporting" ? view.hospital_at : null;

  return (
    <div className="crew">
      <header><Icon name="ambulance" size={26} /><b>{vehicleId}</b><SimBadge on={demo} /><SignOut /></header>

      {!demo && <section className="gps"><div><b>{gps.on ? "Sharing location" : "Share location"}</b>
        <small>{gps.note || "Dispatch and the hospital need it for the arrival time."}</small></div>
        <button role="switch" aria-checked={gps.on} aria-label="Share location" className={`switch ${gps.on ? "on" : ""}`} onClick={() => gps.setOn(!gps.on)}><span /></button></section>}

      {!inc && !demo && !selfStart && <section className="panel"><h2>Waiting for a call</h2>
        <p className="muted">New emergencies from dispatch appear here.</p>
        <button disabled={!gps.at} onClick={() => setSelfStart(true)}>Start a case here</button>
        {!gps.at && <small>Turn on location to start a case where you are.</small>}</section>}
      {!inc && (demo || selfStart) && <section className="panel"><h2>New patient at my location</h2>
        <TriageForm onSubmit={async (t) => {
          await api("/incidents", { body: { ...here, vehicle_id: vehicleId, triage: t } }); setSelfStart(false); flash("Finding a hospital");
        }} /></section>}

      {inc?.status === "dispatched" && <section className="panel">
        <h2>Go to the patient</h2>
        <p className="lead">{inc.place ?? "Place marked on the map"}</p>
        <p>{CONDITIONS[inc.reported_condition] ? `Caller says: ${CONDITIONS[inc.reported_condition]}. ` : ""}About {fmtMin(inc.scene_eta_min)} away.</p>
        {target && <Directions to={target} />}
        <button className="primary big" disabled={busy} onClick={() => go("at_patient", "Marked at patient")}>I am with the patient</button>
      </section>}

      {inc?.status === "on_scene" && !inc.triage && <section className="panel"><h2>Check the patient</h2>
        <TriageForm reported={inc.reported_condition} onSubmit={(t) => api(`/incidents/${bare(inc.id)}/triage`, { method: "PATCH", body: t })} /></section>}

      {inc && rec && inc.hospital && (
        <>
          <section className="goto">
            <div className="lbl">{CONDITIONS[inc.condition]}, {inc.priority}</div>
            <div className="dest">{inc.status === "at_hospital" ? "At " : "Go to "}{short(inc.hospital_name)}</div>
            {inc.status !== "at_hospital" && <div className="eta">About {fmtMin(inc.eta_min)} away</div>}
            <div>{inc.status === "at_hospital" ? "" : inc.readycheck?.status === "confirmed" ? "The hospital has confirmed" : inc.readycheck?.status === "running" ? "Asking hospitals. Keep driving" : inc.escalated ? "Not confirmed yet. Dispatch is calling them" : ""}</div>
            {inc.backup_name && inc.status !== "at_hospital" && <div className="backup">Backup: {short(inc.backup_name)}</div>}
          </section>
          {!demo && inc.status === "transporting" && <>
            {target && <Directions to={target} />}
            <button className="primary big" disabled={busy} onClick={() => go("at_hospital", "Marked at hospital")}>I am at the hospital</button></>}
          {inc.status === "at_hospital" && !demo && <div className="crew-actions">
            <button className="primary" disabled={busy} onClick={() => go("handed_over", "Case finished")}>Patient handed over</button>
            <button className="danger-btn" disabled={busy} onClick={() => go("refused", "Finding another hospital")}>Hospital refused</button></div>}
          {inc.status !== "at_hospital" && <div className="crew-actions">
            <button aria-expanded={showWhy} onClick={() => setShowWhy((s) => !s)}>Why this hospital?</button>
            <button aria-expanded={changing} onClick={() => setChanging((s) => !s)}>Change hospital</button></div>}
          {showWhy && <ul className="why panel">{rec.why.map((w: string, k: number) => <li key={k}>{plain(w)}</li>)}</ul>}
          {changing && <ChangeHospital inc={inc} hospitals={view.hospitals} onDone={(t) => { setChanging(false); flash(t); }} />}
        </>
      )}

      {inc && (
        <section className="panel">
          <h2>Report a problem</h2>
          <div className="crew-actions">
            <button className="with-icon" disabled={busy || (!demo && !gps.at)} onClick={() => report("road_flooded", { location: here })}><Icon name="water" />Road flooded</button>
            <button className="with-icon" disabled={busy || (!demo && !gps.at)} onClick={() => report("road_blocked", { location: here })}><Icon name="block" />Road blocked</button>
            <button className="with-icon" disabled={busy || !inc.hospital} onClick={() => report("er_crowded", { hospital_id: inc.hospital })}><Icon name="people" />ER crowded</button>
            {demo && <button disabled={!inc.hospital} onClick={() => report("patient_refused", { hospital_id: inc.hospital })}>Refused</button>}
          </div>
          {!demo && !gps.at && <small>Turn on location to report a road.</small>}
          {demo && <Voice crewId={v.crew_id} onDone={flash} />}
        </section>
      )}
      {msg && <div className="toast" role="status"><span>{msg}</span></div>}
    </div>
  );
}

function Directions({ to }: { to: { lat: number; lon: number } }) {
  return <a className="btn with-icon" target="_blank" rel="noreferrer"
    href={`https://www.google.com/maps/dir/?api=1&destination=${to.lat},${to.lon}&travelmode=driving`}><Icon name="arrow" />Open in Google Maps</a>;
}

function ChangeHospital({ inc, hospitals, onDone }: { inc: any; hospitals: any[]; onDone: (t: string) => void }) {
  const [hid, setHid] = useState(inc.backup ?? "");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState("");
  return (
    <section className="panel form">
      <label>New hospital<select value={hid} onChange={(e) => setHid(e.target.value)}>
        <option value="">Choose hospital…</option>
        {hospitals.map((h) => <option key={h.id} value={h.id}>{h.name}</option>)}</select></label>
      <label>Reason<select value={reason} onChange={(e) => setReason(e.target.value)}>
        <option value="">Choose reason…</option>{Object.entries(REASONS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      {err && <p className="error">{err}</p>}
      <button className="primary" disabled={!hid || !reason} onClick={() => api(`/incidents/${bare(inc.id)}/override`, { body: { hospital_id: hid, reason, actor: "crew" } })
        .then(() => onDone(`Changed to ${short(hospitals.find((h) => h.id === hid)?.name)}`)).catch((e) => setErr(e.message))}>Change hospital</button>
    </section>
  );
}

function Voice({ crewId, onDone }: { crewId: string; onDone: (t: string) => void }) {
  const [text, setText] = useState("Milan subway mein paani bhara hai");
  const [parsed, setParsed] = useState<any>(null);
  return (
    <div className="form">
      <label>Voice report (demo: type what was said)<input value={text} onChange={(e) => setText(e.target.value)} /></label>
      <button onClick={async () => setParsed((await api("/reports/voice", { body: { transcript: text } })).parsed)}>Read report</button>
      {parsed && <div className="parsed">
        Understood: <b>{parsed.type?.replace(/_/g, " ") ?? "nothing"}</b>{parsed.place ? ` at ${parsed.place}` : ""}
        {parsed.type && <button className="primary" onClick={async () => {
          const r = await api("/reports/voice", { body: { transcript: text, confirm: true, crew_id: crewId } });
          setParsed(null); onDone(r.effect);
        }}>Confirm report</button>}
      </div>}
    </div>
  );
}
