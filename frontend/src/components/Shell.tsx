import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { api, clock, openWs } from "../api";
import { Icon } from "./Icon";
import { SimBadge } from "./Sim";

type Live = {
  city: any; snap: any;
  toast: (text: string, link?: { href: string; label: string }) => void;
  sel: string | null; setSel: (id: string | null) => void;
  openDrawer: () => void;
  demo: boolean; setMode: (mode: "live" | "demo") => Promise<boolean>;
};
const Ctx = createContext<Live>(null as any);
export const useLive = () => useContext(Ctx);

const TABS = [
  { to: "/live", label: "Live map", icon: "map" },
  { to: "/heatmap", label: "Heatmap", icon: "heat" },
  { to: "/hospitals", label: "Hospitals", icon: "hospital" },
  { to: "/simulation", label: "What-if", icon: "flask", demoOnly: true },
  { to: "/audit", label: "Audit trail", icon: "list" },
  { to: "/accounts", label: "Accounts", icon: "people" },
];

export function Splash({ done }: { done: boolean }) {
  return (
    <div className={`splash ${done ? "out" : ""}`} aria-hidden={done}>
      <div className="splash-inner">
        <div className="splash-mark"><Icon name="plus" size={46} /></div>
        <h1 className="wordmark">Sanjeevani</h1>
        <p>The right hospital, ready when the ambulance arrives.</p>
        <div className="splash-bar"><span /></div>
      </div>
    </div>
  );
}

export default function Shell() {
  const [city, setCity] = useState<any>(null);
  const [snap, setSnap] = useState<any>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [toasts, setToasts] = useState<{ id: number; text: string; link?: { href: string; label: string } }[]>([]);
  const [drawer, setDrawer] = useState(false);
  const [seen] = useState(() => sessionStorage.getItem("sanjeevani-splash") === "1");
  const [splash, setSplash] = useState(!seen);
  const [splashGone, setSplashGone] = useState(seen);

  useEffect(() => {
    if (seen) return;
    sessionStorage.setItem("sanjeevani-splash", "1");
    const a = window.setTimeout(() => setSplash(false), 1900);
    const b = window.setTimeout(() => setSplashGone(true), 2600);
    return () => { clearTimeout(a); clearTimeout(b); };
  }, [seen]);
  useEffect(() => { api("/city").then(setCity).catch(() => {}); }, []);
  const toast = useCallback((text: string, link?: { href: string; label: string }) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [{ id, text, link }, ...t].slice(0, 3));
    window.setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), link ? 30000 : 8000);
  }, []);
  useEffect(() => openWs("/ws/dispatch", (m) => {
    if (m.type === "snapshot") setSnap(m);
    if (m.type === "escalation") toast(m.text);
  }), [toast]);

  const demo = snap?.mode === "demo";
  const setMode = useCallback(async (mode: "live" | "demo") => {
    try { await api("/mode", { body: { mode } }); setSel(null); setDrawer(false); setSnap(await api("/state")); return true; }
    catch (e: any) { toast(e.message); return false; }
  }, [toast]);
  const floods = snap?.active_floods?.length ?? 0;
  return (
    <Ctx.Provider value={{ city, snap, toast, sel, setSel, openDrawer: () => setDrawer(true), demo, setMode }}>
      <div className="app">
        {demo && <div className="demo-bar" role="status"><span><b>Demo mode.</b> This is a simulated city. No real patients, hospitals or ambulances.</span>
          <button onClick={() => setMode("live")}>Leave demo</button></div>}
        <header className="nav">
          <div className="brand"><span className="logo"><Icon name="plus" size={22} /></span><span className="wordmark sm">Sanjeevani</span></div>
          <nav className="tabs">
            {TABS.filter((t) => demo || !t.demoOnly).map((t) => (
              <NavLink key={t.to} to={t.to} className={({ isActive }) => `tab ${isActive ? "active" : ""}`}>
                <Icon name={t.icon} size={18} />{t.label}
              </NavLink>))}
          </nav>
          <div className="nav-right">
            <div className="status-chip" title={demo ? "Clock of the simulated city" : "Time now"}>
              <b>{clock(snap?.clock).slice(0, 5)}</b>
              {snap?.rain && <span>· Raining</span>}
              {floods > 0 && <span className="danger">· {floods} flooded</span>}
            </div>
            <button className="ghost with-icon" onClick={() => setDrawer(true)}><Icon name={demo ? "flask" : "road"} size={18} />{demo ? "Simulation" : "Road conditions"}</button>
          </div>
        </header>
        <main className="content"><Outlet /></main>
        <div className="toasts">
          {toasts.map((t) => (
            <div key={t.id} className="toast">
              <span>{t.text}</span>
              {t.link && <a href={t.link.href} target="_blank" rel="noreferrer">{t.link.label}</a>}
              <button className="x" onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))} aria-label="Dismiss"><Icon name="close" size={16} /></button>
            </div>))}
        </div>
        <SimDrawer open={drawer} onClose={() => setDrawer(false)} />
      </div>
      {!splashGone && <Splash done={!splash} />}
    </Ctx.Provider>
  );
}

function Switch({ on, onChange }: { on: boolean; onChange: (v: boolean) => void }) {
  return <button role="switch" aria-checked={on} className={`switch ${on ? "on" : ""}`} onClick={() => onChange(!on)}><span /></button>;
}

function SimDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { city, snap, toast, setSel, demo, setMode } = useLive();
  const ctl = (body: any) => api("/sim/control", { body }).catch((e) => toast(e.message));
  const flood = (id: string, active: boolean) => api(`/floods/${id}`, { body: { active } }).catch((e) => toast(e.message));
  const newEmergency = async () => {
    try { const r = await api("/sim/emergency", { body: {} }); setSel(r.id); toast(`New emergency ${r.id} created`); onClose(); }
    catch (e: any) { toast(e.message); }
  };
  return (
    <>
      <div className={`scrim ${open ? "show" : ""}`} onClick={onClose} />
      <aside className={`drawer ${open ? "open" : ""}`} aria-hidden={!open}>
        <div className="drawer-head">
          <div><h3>{demo ? "Simulation controls" : "Road conditions"}</h3><SimBadge on={demo} /></div>
          <button className="x" aria-label="Close" onClick={onClose}><Icon name="close" /></button>
        </div>
        <p className="muted">{demo ? "These change the simulated city." : "Turn on what is happening now. Routes and arrival times change at once."}</p>

        <section className="dsec">
          {demo && <div className="drow"><div><b>City clock</b><small>Freeze or continue time</small></div>
            <button onClick={() => ctl({ paused: !snap?.paused })}>{snap?.paused ? "Resume" : "Pause"}</button></div>}
          <div className="drow"><div><b>Heavy rain</b><small>Adds time to every road</small></div>
            <Switch on={!!snap?.rain} onChange={(v) => ctl({ rain: v })} /></div>
          {demo && <><div className="drow"><div><b>Random emergencies</b><small>Background calls across the city</small></div>
            <Switch on={!!snap?.auto_emergencies} onChange={(v) => ctl({ auto_emergencies: v })} /></div>
          <div className="drow"><div><b>One emergency now</b><small>Random place and condition</small></div>
            <button onClick={newEmergency}>Create</button></div></>}
        </section>

        <h4>Flooded roads</h4>
        <section className="dsec">
          {city?.hotspots?.map((h: any) => (
            <div key={h.id} className="drow"><div><b>{h.name}</b></div>
              <Switch on={!!snap?.active_floods?.includes(h.id)} onChange={(v) => flood(h.id, v)} /></div>))}
        </section>
        {!demo && <><h4>Training</h4>
          <section className="dsec"><div className="drow"><div><b>Demo mode</b><small>Practise on a simulated city. Your real entries are kept.</small></div>
            <button onClick={() => setMode("demo")}>Open demo</button></div></section></>}
      </aside>
    </>
  );
}
