/** Shown on demo-mode values and on the few things that are still sample data in live mode. */
export function SimBadge({ on = true, text = "SIMULATED" }: { on?: boolean; text?: string }) {
  if (!on) return null;
  return <span className="sim-badge" title="This does not come from real hospitals or patients">{text}</span>;
}

export function TEffBar({ t, max = 50 }: { t: { eta_p90: number; wait: number; risk: number; total: number }; max?: number }) {
  const w = (v: number) => `${Math.max(0, (v / max) * 100)}%`;
  return (
    <div className="teff" title={`Drive ${t.eta_p90} + wait ${t.wait} + redirect risk ${t.risk} = ${t.total} min`}>
      <div className="teff-bar">
        <span className="seg travel" style={{ width: w(t.eta_p90) }} />
        <span className="seg wait" style={{ width: w(t.wait) }} />
        <span className="seg risk" style={{ width: w(t.risk) }} />
      </div>
      <span className="teff-total">{Math.round(t.total)}</span>
    </div>
  );
}

export function TEffLegend() {
  return (
    <div className="teff-legend">
      <span><i className="travel" />Drive (slow-traffic estimate)</span>
      <span><i className="wait" />Wait until ready</span>
      <span><i className="risk" />Risk of being sent elsewhere</span>
    </div>
  );
}
