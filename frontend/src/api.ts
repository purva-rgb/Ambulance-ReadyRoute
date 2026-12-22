/** Fired when the server says the session is over, so the sign-in page can take its place. */
export const SIGNED_OUT = "sanjeevani-signed-out";
const signedOut = () => window.dispatchEvent(new Event(SIGNED_OUT));

export async function api<T = any>(path: string, opts: { method?: string; body?: any } = {}): Promise<T> {
  const r = await fetch(`/v1${path}`, {
    method: opts.method ?? (opts.body ? "POST" : "GET"),
    headers: opts.body ? { "Content-Type": "application/json" } : undefined,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!r.ok) {
    let msg = `${r.status}`;
    try {
      const d = (await r.json()).detail;
      msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => `${x.loc?.at(-1)}: ${x.msg}`).join(". ") : msg;
    } catch { /* ignore */ }
    if (r.status === 401 && !path.startsWith("/auth/") && !path.startsWith("/family/")) signedOut();
    throw new Error(msg);
  }
  return r.json();
}

/** Incident ids look like "#A7F3"; URLs use the bare code. */
export const bare = (id: string) => id.replace(/^#/, "");

export function openWs(path: string, onMsg: (m: any) => void): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let timer: number | undefined;
  const connect = () => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/v1${path}`);
    ws.onmessage = (e) => { try { onMsg(JSON.parse(e.data)); } catch { /* ignore */ } };
    ws.onclose = () => {
      if (closed) return;
      timer = window.setTimeout(connect, 1500);
      // a refused socket gives no reason, so ask whether we are still signed in
      api("/auth/me").then((m) => { if (!m.user && !closed) signedOut(); }).catch(() => {});
    };
  };
  connect();
  return () => { closed = true; window.clearTimeout(timer); ws?.close(); };
}

export const fmtMin = (m?: number | null) => (m == null ? "–" : `${Math.round(m)} min`);
export const clock = (iso?: string) => (iso ? iso.slice(11, 19) : "--:--:--");

export const CONDITIONS: Record<string, string> = {
  STEMI: "Heart attack", Stroke: "Stroke", MajorTrauma: "Major trauma",
  Obstetric: "Pregnancy emergency", RespiratoryFailure: "Cannot breathe well", Other: "Other",
};
export const REASONS: Record<string, string> = {
  clinical_judgement: "Clinical judgement", patient_or_family_request: "Patient / family request",
  road_conditions: "Road conditions", other: "Other",
};

export const STATUS_TEXT: Record<string, string> = {
  awaiting_ambulance: "Needs an ambulance", dispatched: "Going to patient", on_scene: "With patient",
  transporting: "Going to hospital", at_hospital: "At hospital", treated: "Handed over", closed: "Closed", cancelled: "Cancelled",
};
export const isDone = (i: any) => ["treated", "closed", "cancelled"].includes(i.status);
export const VEHICLE_TEXT: Record<string, string> = {
  idle: "Free", returning: "Returning", to_scene: "Going to patient", on_scene: "With patient",
  to_hospital: "Going to hospital", at_hospital: "At hospital",
};
export const RES_LABEL: Record<string, string> = {
  cath_lab: "Cath lab", ct: "CT scanner", ot: "Operating theatre", er_bay: "ER bay", icu_bed: "ICU bed",
};
export const short = (name?: string | null) => (name ?? "").split("·").pop()?.trim() || (name ?? "");
export const step = (iid: string, s: string, extra: any = {}) =>
  api(`/incidents/${bare(iid)}/step`, { body: { step: s, ...extra } });
export const ago = (m?: number | null) =>
  m == null ? "never" : m < 1 ? "just now" : m < 60 ? `${Math.round(m)} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
/** Readiness in words. A hospital nobody has heard from is "No status yet", never "free". */
export const readyWord = (h: any): [string, "ok" | "warn" | "bad" | "none"] => {
  if (h.status_known === false) return [h.status_age_min == null ? "No status yet" : "Status is old", "none"];
  if (h.status_known && h.t_ready_min >= 3 && h.readiness >= 0.4) return [`Free in ${Math.round(h.t_ready_min)} min`, "warn"];
  return h.readiness >= 0.7 ? ["Likely free", "ok"] : h.readiness >= 0.4 ? ["Uncertain", "warn"] : ["Busy", "bad"];
};
/** The engine's explanation uses the formula's symbols; say the same thing in words. */
export const plain = (s: string) => s.replace(/T_eff/g, "time to treatment").replace(/ ?\(P90\)/g, "").replace(/time to treatment (\d+) min =/, "about $1 min to treatment =");
