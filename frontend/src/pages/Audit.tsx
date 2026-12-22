import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, plain } from "../api";
import { useLive } from "../components/Shell";
import { SimBadge, TEffBar } from "../components/Sim";

export default function Audit() {
  const { id = "" } = useParams();
  const { demo } = useLive();
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState("");
  useEffect(() => { setErr(""); setD(null); api(`/audit/${id}/replay`).then(setD).catch((e) => setErr(e.message)); }, [id]);
  if (err) return <div className="page"><h2>Audit replay #{id}</h2><div className="flag">{err}</div></div>;
  if (!d) return <div className="page">Loading…</div>;
  return (
    <div className="page audit">
      <h2>What happened in {d.incident} <SimBadge on={demo} /></h2>
      <div className={d.chain.ok ? "ok" : "flag"}>Hash chain {d.chain.ok ? `checked: all ${d.chain.checked} records are unchanged` : `BROKEN at record ${d.chain.broken_at_seq}`}. No names or phone numbers are stored here.</div>
      {d.overrides.length > 0 && <>
        <h3>Overrides</h3>
        {d.overrides.map((o: any) => <div key={o.seq} className="card">
          <b>seq {o.seq}</b> · {o.ts?.slice(11, 19)} · <b>{o.actor}</b> changed {o.from} → <b>{o.to}</b> · reason <b>{o.reason}</b>{o.note ? ` (“${o.note}”)` : ""}
          <div className="muted">System had recommended {o.system_recommendation?.primary_name}, {o.system_recommendation?.t_eff?.total} min to treatment</div>
        </div>)}
      </>}
      <h3>Decisions</h3>
      <p className="muted">Each one is worked out again from the saved inputs to check it matches.</p>
      {d.decisions.length === 0 && <p>No hospital was chosen in this emergency.</p>}
      {d.decisions.map((x: any) => <div key={x.seq} className="card">
        <div><b>seq {x.seq}</b> · {x.ts?.slice(11, 19)} · primary <b>{x.primary}</b> · backup {x.backup ?? "–"} · status {x.status} ·
          {x.replay_consistent ? <span className="ok"> replay matches log ✓</span> : <span className="flag"> replay differs</span>}</div>
        <div className="muted">inputs: clock {x.input_snapshot.clock?.slice(11, 19)} · rain {String(x.input_snapshot.rain)} · floods [{x.input_snapshot.active_floods.join(", ")}] · solver {x.input_snapshot.solver?.status} ({x.input_snapshot.solver?.solve_ms} ms)</div>
        <table className="teff-table"><tbody>{x.replayed_candidates.slice(0, 5).map((c: any) =>
          <tr key={c.hospital}><td className="hn">{c.hospital}</td><td><TEffBar t={c.t_eff} max={60} /></td><td>{c.matches_log ? "✓" : "✗"}</td></tr>)}</tbody></table>
        <ul className="why">{x.why.map((w: string, k: number) => <li key={k}>{plain(w)}</li>)}</ul>
      </div>)}
      <h3>All records</h3>
      <table className="records"><thead><tr><th>seq</th><th>time</th><th>actor</th><th>action</th><th>reason</th><th>hash</th></tr></thead>
        <tbody>{d.records.map((r: any) => <tr key={r.seq}><td>{r.seq}</td><td>{r.ts?.slice(11, 19)}</td><td>{r.actor}</td><td>{r.action}</td><td>{r.reason ?? ""}</td><td className="mono">{r.hash.slice(0, 10)}… ← {r.prev_hash.slice(0, 6)}</td></tr>)}</tbody></table>
    </div>
  );
}
