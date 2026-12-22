import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { SimBadge } from "../components/Sim";

const HIGHLIGHT = "var(--series-1)";
const BASE = "var(--neutral-bar)";

type Tip = { x: number; y: number; text: string } | null;

function BarChart({ title, unit, data, fmt = (v: number) => String(v), lowerBetter = true }: {
  title: string; unit: string; data: { key: string; label: string; value: number }[];
  fmt?: (v: number) => string; lowerBetter?: boolean;
}) {
  const [tip, setTip] = useState<Tip>(null);
  const W = 340, H = 190, padL = 8, padB = 34, padT = 22;
  const max = Math.max(...data.map((d) => d.value), 1e-9) * 1.12;
  const bw = (W - padL * 2) / data.length;
  const best = lowerBetter ? Math.min(...data.map((d) => d.value)) : Math.max(...data.map((d) => d.value));
  return (
    <figure className="chart" onMouseLeave={() => setTip(null)}>
      <figcaption>{title} <span className="muted">({unit}{lowerBetter ? ", lower is better" : ""})</span></figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        <line x1={padL} x2={W - padL} y1={H - padB} y2={H - padB} className="axis" />
        {data.map((d, i) => {
          const h = ((H - padB - padT) * d.value) / max;
          const x = padL + i * bw + bw * 0.22, w = bw * 0.56, y = H - padB - h;
          const rr = d.key === "readyroute";
          return (
            <g key={d.key}>
              {/* generous hit target */}
              <rect x={padL + i * bw} y={padT} width={bw} height={H - padB - padT} fill="transparent"
                onMouseMove={(e) => setTip({ x: e.nativeEvent.offsetX, y: e.nativeEvent.offsetY, text: `${d.label}: ${fmt(d.value)} ${unit}` })} />
              <path d={`M${x},${H - padB} V${y + 4} a4,4 0 0 1 4,-4 H${x + w - 4} a4,4 0 0 1 4,4 V${H - padB} Z`}
                fill={rr ? HIGHLIGHT : BASE} pointerEvents="none" />
              <text x={x + w / 2} y={y - 6} textAnchor="middle" className={`val ${d.value === best ? "best" : ""}`}>{fmt(d.value)}</text>
              <text x={x + w / 2} y={H - padB + 15} textAnchor="middle" className="cat">{d.label.split(" ")[0]}</text>
              <text x={x + w / 2} y={H - padB + 27} textAnchor="middle" className="cat">{d.label.split(" ").slice(1).join(" ")}</text>
            </g>);
        })}
      </svg>
      {tip && <div className="tip" style={{ left: tip.x + 12, top: tip.y - 8 }}>{tip.text}</div>}
    </figure>
  );
}

function Histograms({ res }: { res: any }) {
  const max = Math.max(...res.policy_order.flatMap((p: string) => res.policies[p].histogram.map((b: any) => b.count)));
  return (
    <div className="hists">
      {res.policy_order.map((p: string) => {
        const r = res.policies[p];
        const W = 260, H = 110, n = r.histogram.length, bw = W / n;
        return (
          <figure key={p} className="chart small">
            <figcaption>{r.label.replace("ReadyRoute", "Sanjeevani")}</figcaption>
            <svg viewBox={`0 0 ${W} ${H + 16}`}>
              {r.histogram.map((b: any, i: number) => {
                const h = (H * b.count) / max;
                return <rect key={i} x={i * bw + 1} y={H - h} width={bw - 2} height={h} rx={2}
                  fill={p === "readyroute" ? HIGHLIGHT : BASE}><title>{`${b.from}${b.to ? `–${b.to}` : "+"} min: ${b.count} patients`}</title></rect>;
              })}
              <line x1={0} x2={W} y1={H} y2={H} className="axis" />
              {[0, 30, 60, 90].map((m) => <text key={m} x={(m / 5) * bw} y={H + 13} className="cat">{m}{m === 90 ? "+" : ""}</text>)}
            </svg>
          </figure>);
      })}
    </div>
  );
}

export default function SimPage() {
  const [res, setRes] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [n, setN] = useState(500);
  const [err, setErr] = useState("");
  useEffect(() => { api("/sim/runs/latest").then(setRes).catch(() => {}); }, []);
  const run = async () => {
    setBusy(true); setErr("");
    try { setRes(await api("/sim/runs", { body: { emergencies: n, seed: 20260714 } })); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const order: string[] = res?.policy_order ?? [];
  const series = (k: string, f = (v: number) => v) => order.map((p) => ({ key: p, label: res.policies[p].label.replace("ReadyRoute", "Sanjeevani"), value: f(res.policies[p][k]) }));

  return (
    <div className="page sim viz-root">
      <h2>What-if simulation <SimBadge text="SIMULATED RESULTS" /></h2>
      <p className="muted">Same synthetic emergencies, same simulated hospitals and traffic, four destination policies. Fixed seed, reproducible. Not real outcomes.</p>
      <div className="row">
        <label>Emergencies <input type="number" min={100} max={2000} step={100} value={n} onChange={(e) => setN(Number(e.target.value))} /></label>
        <button className="primary" disabled={busy} onClick={run}>{busy ? "Running (≈15 s)…" : "Run comparison"}</button>
        {err && <span className="flag">{err}</span>}
      </div>
      {res && <>
        <div className="headline">
          <div><b>{res.headline.median_saved_min} min</b><span>median call-to-treatment saved vs nearest</span></div>
          <div><b>{res.headline.p90_saved_min} min</b><span>P90 saved vs nearest</span></div>
          <div><b>{res.headline.redirects_avoided_pct} pts</b><span>fewer redirects</span></div>
          <div><b>{res.headline.collisions.nearest} → {res.headline.collisions.readyroute}</b><span>cath-lab collisions</span></div>
        </div>
        <div className="muted">{res.emergencies} emergencies · seed {res.seed} · {res.scenario} · run {res.runtime_s}s</div>
        <div className="charts">
          <BarChart title="Median call-to-treatment" unit="min" data={series("median_call_to_treatment")} />
          <BarChart title="P90 call-to-treatment" unit="min" data={series("p90_call_to_treatment")} />
          <BarChart title="Redirect rate" unit="%" data={series("redirect_rate", (v) => Math.round(v * 1000) / 10)} />
          <BarChart title="Cath-lab collisions" unit="patients waiting >10 min" data={series("cath_lab_collisions")} />
          <BarChart title="Load imbalance (CV across hospitals)" unit="CV" data={series("load_balance_cv")} fmt={(v) => v.toFixed(2)} />
        </div>
        <h3>Call-to-treatment distribution (patients per 5-min bin)</h3>
        <Histograms res={res} />
        <h3>Table view</h3>
        <table className="records">
          <thead><tr><th>Policy</th><th>Median</th><th>P90</th><th>STEMI median</th><th>STEMI P90</th><th>Redirect rate</th><th>Collisions</th><th>Mean resource wait</th><th>Load CV</th></tr></thead>
          <tbody>{order.map((p) => { const r = res.policies[p]; return (
            <tr key={p} className={p === "readyroute" ? "chosen" : ""}><td>{r.label.replace("ReadyRoute", "Sanjeevani")}</td><td>{r.median_call_to_treatment}</td><td>{r.p90_call_to_treatment}</td>
              <td>{r.stemi_median}</td><td>{r.stemi_p90}</td><td>{(r.redirect_rate * 100).toFixed(1)}%</td><td>{r.cath_lab_collisions}</td>
              <td>{r.mean_resource_wait}</td><td>{r.load_balance_cv}</td></tr>); })}</tbody>
        </table>
        <ul className="muted">{res.notes.map((t: string, k: number) => <li key={k}>{t}</li>)}</ul>
      </>}
      {!res && !busy && <p>No run yet. Press <b>Run comparison</b>.</p>}
    </div>
  );
}
