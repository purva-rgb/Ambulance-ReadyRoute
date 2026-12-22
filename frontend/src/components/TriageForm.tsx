import { useState } from "react";
import { CONDITIONS } from "../api";

const AGE_BANDS = ["0-15", "15-25", "25-35", "35-45", "45-55", "55-60", "60-65", "65-75", "75+"];
const VITALS = [
  { k: "hr", label: "Pulse", hint: "per min", min: 0, max: 300 },
  { k: "bp", label: "Blood pressure", hint: "120/80", min: 0, max: 0 },
  { k: "spo2", label: "Oxygen", hint: "%", min: 0, max: 100 },
  { k: "gcs", label: "GCS", hint: "3 to 15", min: 3, max: 15 },
  { k: "rr", label: "Breaths", hint: "per min", min: 0, max: 100 },
] as const;

/** Starts blank: a value is sent only if someone typed it. */
export function TriageForm({ reported, submitLabel = "Find hospital", onSubmit }: {
  reported?: string | null; submitLabel?: string; onSubmit: (t: any) => Promise<void>;
}) {
  const [c, setC] = useState(reported ?? "");
  const [age, setAge] = useState("");
  const [sex, setSex] = useState("");
  const [v, setV] = useState<Record<string, string>>({});
  const [given, setGiven] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!c) return setErr("Choose what is wrong");
    const vitals: Record<string, any> = {};
    for (const f of VITALS) {
      const raw = (v[f.k] ?? "").trim();
      if (!raw) continue;
      if (f.k === "bp") {
        if (!/^\d{2,3}\/\d{2,3}$/.test(raw)) return setErr("Write blood pressure like 120/80");
        vitals.bp = raw;
      } else {
        const n = Number(raw);
        if (!Number.isInteger(n) || n < f.min || n > f.max) return setErr(`${f.label} must be a whole number from ${f.min} to ${f.max}`);
        vitals[f.k] = n;
      }
    }
    setBusy(true); setErr("");
    try {
      await onSubmit({ condition: c, age_band: age || null, sex: sex || null, vitals,
        interventions: given.split(",").map((x) => x.trim()).filter(Boolean) });
    } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };

  return (
    <form className="form" onSubmit={submit}>
      <fieldset>
        <legend>What is wrong?</legend>
        <div className="choice-grid">{Object.entries(CONDITIONS).map(([k, l]) => (
          <button type="button" key={k} aria-pressed={c === k} className={`choice ${c === k ? "on" : ""}`} onClick={() => setC(k)}>{l}</button>))}</div>
        {reported && <small>The caller said: {CONDITIONS[reported]}. Change it if you see something else.</small>}
      </fieldset>
      <div className="two">
        <label>Age<select value={age} onChange={(e) => setAge(e.target.value)}><option value="">Not known</option>{AGE_BANDS.map((a) => <option key={a}>{a}</option>)}</select></label>
        <label>Sex<select value={sex} onChange={(e) => setSex(e.target.value)}><option value="">Not known</option><option value="M">Male</option><option value="F">Female</option><option value="X">Other</option></select></label>
      </div>
      <fieldset>
        <legend>Vitals <small>leave blank if not measured</small></legend>
        <div className="vitals">{VITALS.map((f) => (
          <label key={f.k}>{f.label}<input inputMode={f.k === "bp" ? "text" : "numeric"} placeholder={f.hint} value={v[f.k] ?? ""}
            onChange={(e) => setV({ ...v, [f.k]: e.target.value })} /></label>))}</div>
      </fieldset>
      <label>Treatment given <input value={given} placeholder="aspirin 300mg, oxygen" onChange={(e) => setGiven(e.target.value)} /></label>
      {err && <p className="error" role="alert">{err}</p>}
      <button className="primary big" disabled={busy}>{busy ? "Finding hospital…" : submitLabel}</button>
      <small>Do not enter the patient's name or any ID number.</small>
    </form>
  );
}
