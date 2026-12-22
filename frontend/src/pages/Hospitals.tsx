import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ago, readyWord, RES_LABEL } from "../api";
import { useLive } from "../components/Shell";
import { SimBadge } from "../components/Sim";

const CAP: Record<string, string> = {
  cath_lab_24x7: "Cath lab", stroke_unit: "Stroke unit", ct: "CT", trauma_l1: "Trauma centre", trauma_center: "Trauma centre",
  obstetrics: "Maternity", nicu: "NICU", icu: "ICU", ventilator: "Ventilators", neurosurgeon: "Neurosurgeon",
  cardiologist: "Cardiologist", ot: "Operating theatre",
};

export default function Hospitals() {
  const { city, snap, demo } = useLive();
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<"all" | "cath" | "busy">("all");
  const caps = useMemo(() => Object.fromEntries((city?.hospitals ?? []).map((h: any) => [h.id, h.capabilities ?? []])), [city]);
  const list = (snap?.hospitals ?? [])
    .filter((h: any) => h.name.toLowerCase().includes(q.toLowerCase()))
    .filter((h: any) => filter === "all" || (filter === "cath" ? (caps[h.id] ?? h.capabilities ?? []).includes("cath_lab_24x7") : (h.status_known !== false && h.readiness < 0.4) || h.at_bay > 0))
    .sort((a: any, b: any) => demo ? a.readiness - b.readiness
      : Number(!!b.status_known) - Number(!!a.status_known) || a.name.localeCompare(b.name));
  return (
    <div className="page wide">
      <div className="page-head">
        <div><h1>Hospitals</h1><p className="muted">{demo ? <>Predicted readiness, updated live. <SimBadge /></> : "What each hospital has told us. Names and departments are sample data."}</p></div>
        <div className="filters">
          <input placeholder="Search hospital or area…" value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="seg-tabs inline">
            <button className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>All</button>
            <button className={filter === "cath" ? "on" : ""} onClick={() => setFilter("cath")}>Cath lab</button>
            <button className={filter === "busy" ? "on" : ""} onClick={() => setFilter("busy")}>Busy now</button>
          </div>
        </div>
      </div>
      <div className="hosp-grid">
        {list.map((h: any) => {
          const [word, cls] = readyWord(h);
          const known = cls !== "none";
          const c: string[] = caps[h.id] ?? h.capabilities ?? [];
          return (
            <article key={h.id} className="hcard">
              <div className="hc-top"><div><h3>{h.name.split("·").pop()?.trim()}</h3><small>{demo ? h.tier : h.status_age_min == null ? "Has not sent a status" : `Updated ${ago(h.status_age_min)}`}</small></div>
                <span className={`state ${cls}`}>{word}</span></div>
              {known && <div className="meter"><span className={cls} style={{ width: `${Math.round(h.readiness * 100)}%` }} /></div>}
              <div className="hc-stats">
                <div><b>{known ? Math.round(h.t_ready_min) : "–"}</b><span>min until {RES_LABEL[h.resource]?.toLowerCase()} is ready</span></div>
                <div><b>{h.at_bay}</b><span>ambulances waiting</span></div>
                <div><b>{h.inbound}</b><span>on the way</span></div>
                {demo ? <div><b>{Math.round(h.confidence * 100)}%</b><span>confidence</span></div>
                  : <div><b>{h.reported?.icu_beds_free ?? "–"}</b><span>ICU beds free</span></div>}
              </div>
              <div className="chips">{c.slice(0, 5).map((x) => <span key={x}>{CAP[x] ?? x.replace(/_/g, " ")}</span>)}</div>
              <Link className="hc-link" to={`/hospital/${h.id}`} target="_blank">{demo ? "Open ER screen" : "Open ER screen to update"}</Link>
            </article>);
        })}
      </div>
      {snap && list.length === 0 && <p className="empty-state">No hospital matches. Clear the search or choose All.</p>}
    </div>
  );
}
