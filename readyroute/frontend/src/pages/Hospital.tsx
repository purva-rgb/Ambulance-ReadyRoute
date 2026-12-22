import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { ago, api, bare, clock, CONDITIONS, openWs, RES_LABEL } from "../api";
import { SignOut } from "../components/Auth";
import { Icon } from "../components/Icon";
import { SimBadge } from "../components/Sim";

function beep(ctx: AudioContext | null, urgent = false) {
  if (!ctx) return;
  [0, 0.25, urgent ? 0.5 : -1].filter((t) => t >= 0).forEach((t) => {
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = urgent ? 880 : 660;
    g.gain.setValueAtTime(0.2, ctx.currentTime + t);
    g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + t + 0.2);
    o.connect(g).connect(ctx.destination);
    o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.2);
  });
}

export default function Hospital() {
  const { id = "" } = useParams();
  const [info, setInfo] = useState<any>(null);
  const [err, setErr] = useState("");
  const [notes, setNotes] = useState<string[]>([]);
  const audio = useRef<AudioContext | null>(null);
  const [sound, setSound] = useState(false);

  const load = useCallback(() => api(`/hospitals/${id}`).then((d) => { setInfo(d); setErr(""); }).catch((e) => setErr(e.message)), [id]);
  useEffect(() => { load(); const t = window.setInterval(load, 3000); return () => clearInterval(t); }, [load]);
  // the socket makes new requests appear (and sound) at once; the list itself always comes from the server
  useEffect(() => openWs(`/hospitals/${id}/alerts`, (m) => {
    if (m.type === "readycheck.ping") beep(audio.current);
    if (m.type === "prealert" && m.first) beep(audio.current, true);
    if (["released", "backup", "arrived"].includes(m.type)) setNotes((n) => [`${m.incident}: ${m.text ?? "Ambulance has arrived"}`, ...n].slice(0, 6));
    if (m.type !== "hello") load();
  }), [id, load]);

  const act = (p: Promise<any>) => p.then(load).catch((e) => setErr(e.message));
  if (!info) return <div className="er"><p className="muted">{err || "Loading…"}</p></div>;
  const demo = info.simulated;
  const checks: any[] = [...(info.readychecks ?? [])].reverse();
  const asking = checks.filter((c) => c.status === "running" && !c.replied);
  const past = checks.filter((c) => !asking.includes(c)).slice(0, 4);
  const incoming: any[] = (info.incoming ?? []).filter((x: any) => x.packet);

  return (
    <div className="er">
      <header>
        <div><h1>{info.display_name}</h1><p className="muted">ER screen, {clock(info.clock).slice(0, 5)} <SimBadge on={demo} /></p></div>
        <div className="controls">
          {sound ? <span className="ok with-icon"><Icon name="sound" />Sound is on</span>
            : <button className="with-icon" onClick={() => { audio.current = new AudioContext(); setSound(true); beep(audio.current); }}><Icon name="bell" />Turn on sound</button>}
          {demo && <label className="chk"><input type="checkbox" checked={info.mode === "manual"}
            onChange={(e) => act(api(`/hospitals/${id}/mode`, { body: { mode: e.target.checked ? "manual" : "auto" } }))} />
            Answer by hand</label>}
          <SignOut />
        </div>
      </header>
      {err && <p className="error" role="alert">{err}</p>}

      <div className="er-grid">
        <div>
          <section>
            <h2>Can you take this patient?</h2>
            {asking.length === 0 && <p className="muted">No requests now. New ones appear here. Each waits about 30 seconds for your answer.</p>}
            {asking.map((c) => (
              <div key={c.check_id} className="ping">
                <div className="big">{CONDITIONS[c.incident_condition] ?? c.incident_condition}</div>
                <div className="big2">About {Math.round(c.eta_min)} min away</div>
                <div className="btns">
                  <button className="primary" onClick={() => act(reply(c.check_id, id, "accept"))}>Accept now</button>
                  {[5, 10, 15].map((m) => <button key={m} onClick={() => act(reply(c.check_id, id, "ready_in", m))}>Ready in {m} min</button>)}
                  <button className="danger-btn" onClick={() => act(reply(c.check_id, id, "decline"))}>Cannot take</button>
                </div>
              </div>))}
            {past.length > 0 && <ul className="past">{past.map((c) => <li key={c.check_id}><span>{c.at?.slice(0, 5)}</span>{CONDITIONS[c.incident_condition]}
              <b>{c.replied ? ({ accept: "You accepted", decline: "You declined", ready_in: `You said ready in ${c.replied.ready_in_min} min` } as any)[c.replied.reply] : "Not answered in time"}</b></li>)}</ul>}
          </section>

          <section>
            <h2>Patients on the way</h2>
            {incoming.length === 0 && <p className="muted">Nobody is on the way to you.</p>}
            {incoming.map(({ id: iid, packet: p, status }) => (
              <div key={iid} className="prealert">
                <div className="big">{status === "at_hospital" ? "At your door now" : `Arriving about ${p.eta}`}</div>
                <div className="big2">{[CONDITIONS[p.condition], ({ M: "male", F: "female" } as any)[p.sex], p.age_band && `age ${p.age_band}`, p.priority].filter(Boolean).join(", ")}</div>
                <dl className="vit">{([["Pulse", p.vitals?.hr], ["Blood pressure", p.vitals?.bp], ["Oxygen", p.vitals?.spo2 != null ? `${p.vitals.spo2}%` : null], ["GCS", p.vitals?.gcs], ["Breaths", p.vitals?.rr]] as const)
                  .map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v ?? "–"}</dd></div>)}</dl>
                <p>Treatment given: {p.interventions?.join(", ") || "none entered"}. ECG: {p.ecg ? "attached" : "not sent"}.</p>
                <p className="muted">{iid}, ambulance {p.vehicle_id}, updated {p.updated?.slice(0, 5)}</p>
                {status === "transporting" && <Ack iid={iid} hid={id} act={act} />}
              </div>))}
          </section>
          {notes.length > 0 && <section><h2>Messages</h2><ul className="past">{notes.map((n, k) => <li key={k}>{n}</li>)}</ul></section>}
        </div>
        {demo ? <Predicted info={info} /> : <StatusForm info={info} id={id} onSaved={load} />}
      </div>
    </div>
  );
}

const reply = (check: string, hid: string, r: string, ready_in_min?: number) =>
  api(`/readycheck/${check}/reply`, { body: { hospital_id: hid, reply: r, ready_in_min } });

function Ack({ iid, hid, act }: { iid: string; hid: string; act: (p: Promise<any>) => void }) {
  const [done, setDone] = useState(false);
  const send = (action: string) => api(`/prealerts/${bare(iid)}/ack`, { body: { hospital_id: hid, action } });
  if (done) return <p className="ok with-icon"><Icon name="check" />Dispatch knows your team is getting ready</p>;
  return <div className="btns">
    <button className="primary" onClick={() => act(send("accept").then(() => setDone(true)))}>Confirm team ready</button>
    <button className="danger-btn" onClick={() => window.confirm("The ambulance will be sent to another hospital. Continue?") && act(send("decline"))}>Send elsewhere</button></div>;
}

const CAP_OF: Record<string, string> = { cath_lab: "cath_labs", ct: "ct_scanners", ot: "ots" };

/** The hospital's own numbers. Blank means "not told", and is not sent. */
function StatusForm({ info, id, onSaved }: { info: any; id: string; onSaved: () => void }) {
  const units = ["er_bay", ...Object.keys(CAP_OF).filter((r) => info.capacity?.[CAP_OF[r]] > 0)];
  const start = () => ({
    st: Object.fromEntries(units.map((r) => [r, info.reported?.[r]?.status ?? ""])) as Record<string, string>,
    wait: Object.fromEntries(units.map((r) => [r, String(info.reported?.[r]?.ready_in_min ?? "")])) as Record<string, string>,
    icu: String(info.reported?.icu_beds_free ?? ""), vent: String(info.reported?.ventilators_free ?? ""),
    spec: (info.reported?.specialists_on_call ?? null) as string[] | null,
  });
  const [f, setF] = useState(start);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const edit = (x: Partial<ReturnType<typeof start>>) => { setMsg(null); setF({ ...f, ...x }); };

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const res: any = {};
    for (const r of units) if (f.st[r]) {
      res[r] = { status: f.st[r] };
      if (f.st[r] === "busy" && f.wait[r].trim()) {
        const n = Number(f.wait[r]);
        if (!(n >= 0 && n <= 600)) return setMsg({ ok: false, text: `${RES_LABEL[r]}: write the wait in minutes, like 20` });
        res[r].ready_in_min = n;
      }
    }
    for (const [k, v, l] of [["icu_beds_free", f.icu, "ICU beds"], ["ventilators_free", f.vent, "Ventilators"]]) if (v.trim()) {
      if (!/^\d{1,3}$/.test(v.trim())) return setMsg({ ok: false, text: `${l}: write a whole number` });
      res[k] = Number(v);
    }
    if (f.spec) res.specialists_on_call = f.spec;
    if (Object.keys(res).length === 0) return setMsg({ ok: false, text: "Fill in at least one field" });
    setBusy(true);
    try { await api(`/hospitals/${id}/status`, { body: { hospital_id: id, resources: res } }); setMsg({ ok: true, text: "Saved. Dispatch sees it now" }); onSaved(); }
    catch (x: any) { setMsg({ ok: false, text: x.message }); } finally { setBusy(false); }
  };

  return (
    <section>
      <form className="form" onSubmit={save}>
        <div><h2>Your status</h2><p className="muted">{info.reported ? `Last sent ${ago(info.reported_age_min)}.` : "Not sent yet."} It counts as old after 2 hours.</p></div>
        {units.map((r) => (
          <fieldset key={r}><legend>{RES_LABEL[r]}</legend>
            <div className="seg-tabs flush">{[["available", "Free"], ["busy", "Busy"], ["unavailable", "Closed"]].map(([k, l]) =>
              <button type="button" key={k} aria-pressed={f.st[r] === k} className={f.st[r] === k ? "on" : ""} onClick={() => edit({ st: { ...f.st, [r]: f.st[r] === k ? "" : k } })}>{l}</button>)}</div>
            {f.st[r] === "busy" && <label className="side">Free again in <input inputMode="numeric" value={f.wait[r]} placeholder="20" onChange={(e) => edit({ wait: { ...f.wait, [r]: e.target.value } })} /> min</label>}
          </fieldset>))}
        <div className="two">
          <label>ICU beds free<input inputMode="numeric" value={f.icu} onChange={(e) => edit({ icu: e.target.value })} /></label>
          <label>Ventilators free<input inputMode="numeric" value={f.vent} onChange={(e) => edit({ vent: e.target.value })} /></label>
        </div>
        {info.specialists?.length > 0 && <fieldset><legend>Specialists on call</legend>
          {info.specialists.map((s: string) => <label key={s} className="chk"><input type="checkbox" checked={!!f.spec?.includes(s)}
            onChange={(e) => edit({ spec: e.target.checked ? [...(f.spec ?? []), s] : (f.spec ?? []).filter((x) => x !== s) })} />{s.replace(/_/g, " ")}</label>)}
          {!f.spec && <small>Not sent until you tick or untick one.</small>}</fieldset>}
        {msg && <p className={msg.ok ? "note" : "error"} role="status">{msg.text}</p>}
        <button className="primary big" disabled={busy}>{busy ? "Saving…" : "Save status"}</button>
        <small>The hospital name and the departments listed here are sample data.</small>
      </form>
    </section>
  );
}

function Predicted({ info }: { info: any }) {
  return (
    <section>
      <h2>Predicted readiness</h2>
      <table className="records"><thead><tr><th>Department</th><th>Ready in</th><th>Confidence</th></tr></thead><tbody>
        {Object.entries(info.readiness ?? {}).map(([k, r]: any) => <tr key={k}><td>{RES_LABEL[k] ?? k}</td><td>{Math.round(r.t_ready_min)} min</td><td>{Math.round(r.confidence * 100)}%</td></tr>)}
      </tbody></table>
    </section>
  );
}
