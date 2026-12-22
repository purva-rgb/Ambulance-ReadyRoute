import { Map as MLMap } from "maplibre-gl";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { emptyFc, MapView, pointFc } from "../components/MapView";
import { useLive } from "../components/Shell";
import { SimBadge } from "../components/Sim";

type Kind = "emergencies" | "waits";
// classic density heatmap: faint blue haze -> cyan -> green -> yellow -> orange -> red at the peaks
const SPECTRUM = ["rgba(60,70,220,0)", "rgba(70,80,230,0.45)", "#3f6ff2", "#1fc0e8", "#38c95a", "#f5e61f", "#fb8c00", "#e53935"];
const STOPS = [0, 0.06, 0.2, 0.38, 0.55, 0.7, 0.85, 1];
const RAMP: Record<Kind, string[]> = { emergencies: SPECTRUM, waits: SPECTRUM };
const heatColor = (r: string[]): any => ["interpolate", ["linear"], ["heatmap-density"], ...STOPS.flatMap((s, i) => [s, r[i]])];
// emergencies has hundreds of overlapping demand points; waits has only a handful per hospital
const INTENSITY: Record<Kind, any> = {
  emergencies: ["interpolate", ["linear"], ["zoom"], 9, 0.05, 11, 0.075, 13, 0.15, 15, 0.32],
  waits: ["interpolate", ["linear"], ["zoom"], 9, 0.8, 11, 1.2, 13, 1.6, 15, 2.2],
};

const COPY: Record<Kind, { title: string; text: string; top: string }> = {
  emergencies: {
    title: "Emergency hotspots",
    text: "Where serious emergencies (heart attacks, strokes, road accidents) are most likely right now, from the call-demand model and today's emergencies. Flooded spots count more when it rains.",
    top: "Busiest areas at this hour",
  },
  waits: {
    title: "Ambulance waiting",
    text: "Where ambulances are stuck waiting to hand over patients at the ER door. Red means the longest queues. Sanjeevani steers new patients away from these.",
    top: "Longest waits now",
  },
};

export default function Heatmap() {
  const { city, snap, demo } = useLive();
  const [sample, setSample] = useState(false);
  const [kind, setKind] = useState<Kind>("emergencies");
  const [data, setData] = useState<any>(null);
  const mapRef = useRef<{ map: MLMap; set: (n: string, fc: any) => void } | null>(null);
  const [ready, setReady] = useState(false);

  const onReady = useCallback((map: MLMap, set: (n: string, fc: any) => void) => {
    map.addSource("heat", { type: "geojson", data: emptyFc() as any });
    map.addSource("hosp", { type: "geojson", data: emptyFc() as any });
    map.addLayer({ id: "heat", type: "heatmap", source: "heat", paint: {
      "heatmap-weight": ["get", "weight"],
      "heatmap-intensity": INTENSITY.emergencies,
      "heatmap-radius": ["interpolate", ["linear"], ["zoom"], 9, 60, 11, 95, 13, 150, 15, 240],
      "heatmap-opacity": 0.62,
      "heatmap-color": heatColor(RAMP.emergencies),
    } });
    map.addLayer({ id: "hosp", type: "circle", source: "hosp", paint: {
      "circle-radius": 5, "circle-color": "#ffffff", "circle-stroke-color": "#202124", "circle-stroke-width": 1.5 } });
    mapRef.current = { map, set };
    setReady(true);
  }, []);

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    mapRef.current?.map.setPaintProperty("heat", "heatmap-color", heatColor(RAMP[kind]));
    // real entries are few points, so each one has to be visible on its own
    mapRef.current?.map.setPaintProperty("heat", "heatmap-intensity", INTENSITY[demo || sample ? kind : "waits"]);
    const load = () => api(`/heatmap?kind=${kind}${sample ? "&sample=true" : ""}`).then((d) => { if (alive) { setData(d); mapRef.current?.set("heat", d); } }).catch(() => {});
    load();
    const t = window.setInterval(load, 10000);
    return () => { alive = false; clearInterval(t); };
  }, [kind, ready, sample, demo]);

  useEffect(() => {
    if (ready && snap) mapRef.current?.set("hosp", kind === "waits" ? pointFc(snap.hospitals, (h) => ({ id: h.id })) : emptyFc());
  }, [snap, kind, ready]);

  const flyTo = (a: any) => {
    if (a.at) mapRef.current?.map.flyTo({ center: [a.at[1], a.at[0]], zoom: 13.5, duration: 1200 });
  };
  const top: any[] = data?.top ?? [];
  const recorded = !demo && !sample && kind === "emergencies";
  const maxScore = Math.max(1, ...top.map((a) => a.score));

  return (
    <div className="live heat">
      {city && <MapView center={city.center} zoom={city.zoom - 0.3} onReady={onReady} className="map" />}
      <section className="float left-card">
        <div className="card-head"><h2>Heatmap</h2><SimBadge on={demo || (sample && kind === "emergencies")} text={demo ? "SIMULATED" : "SAMPLE DATA"} /></div>
        <div className="seg-tabs">
          <button className={kind === "emergencies" ? "on" : ""} onClick={() => setKind("emergencies")}>Emergency hotspots</button>
          <button className={kind === "waits" ? "on" : ""} onClick={() => setKind("waits")}>Ambulance waiting</button>
        </div>
        <h3>{COPY[kind].title}</h3>
        <p className="muted">{recorded ? "Where the emergencies entered on this site happened. The map fills in as you add them."
          : !demo && kind === "emergencies" ? "An invented example of where serious emergencies cluster. Do not plan with it." : COPY[kind].text}</p>
        {!demo && kind === "emergencies" && <button onClick={() => setSample(!sample)}>{sample ? "Show recorded emergencies" : "Show sample pattern"}</button>}
        <div className="ramp">
          <div className="ramp-bar" style={{ background: `linear-gradient(90deg, ${RAMP[kind].slice(1).join(",")})` }} />
          <div className="ramp-lbl"><span>Low</span><span>High</span></div>
        </div>
        <h4>{recorded ? "Areas with most emergencies" : COPY[kind].top}</h4>
        {top.length === 0 && <p className="muted">{!data ? "Loading…" : kind === "waits" ? "No ambulance is waiting at an ER right now." : "No emergencies recorded yet."}</p>}
        <ol className="rank">
          {top.map((a, k) => (
            <li key={a.name}><button onClick={() => flyTo(a)} title="Zoom to this area">
              <span className="rk">{k + 1}</span>
              <div className="rk-body"><b>{a.name}</b><small>{a.detail}</small>
                <div className="rk-bar"><span style={{ width: `${(a.score / maxScore) * 100}%`, background: "#fb8c00" }} /></div></div>
            </button></li>))}
        </ol>
      </section>
    </div>
  );
}
