import { useCallback, useEffect, useRef, useState } from "react";
import { api, short } from "../api";
import { useAuth, type User } from "../components/Auth";
import { useLive } from "../components/Shell";

const ROLE: Record<User["role"], string> = { dispatch: "Dispatch", crew: "Ambulance crew", hospital: "Hospital ER" };
const CAN: Record<User["role"], string> = {
  dispatch: "Sees and does everything, and manages accounts.",
  crew: "Sees only the page of its own ambulance.",
  hospital: "Sees only its own ER screen.",
};

export default function Accounts() {
  const { user, signOut } = useAuth();
  const { city, snap, toast } = useLive();
  const [list, setList] = useState<User[] | null>(null);
  const [fresh, setFresh] = useState<(User & { password: string }) | null>(null);
  const load = useCallback(() => api("/accounts").then(setList).catch((e) => toast(e.message)), [toast]);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (fresh) box.current?.scrollIntoView({ block: "center" }); }, [fresh]);
  const place = (u: User) => u.role === "hospital" ? short(city?.hospitals?.find((h: any) => h.id === u.scope)?.display_name) || u.scope : u.scope ?? "Control room";
  const reset = (u: User) => window.confirm(`Give ${u.username} a new password? It is signed out on all devices.`) &&
    api(`/accounts/${u.username}/reset`, { method: "POST" }).then(setFresh).catch((e) => toast(e.message));
  const remove = (u: User) => window.confirm(`Remove ${u.username}? It is signed out and cannot sign in again.`) &&
    api(`/accounts/${u.username}`, { method: "DELETE" }).then(() => { if (fresh?.username === u.username) setFresh(null); load(); }).catch((e) => toast(e.message));

  return (
    <div className="page wide">
      <div className="page-head"><div><h1>Accounts</h1><p className="muted">You are signed in as {user.username}.</p></div>
        <button onClick={signOut}>Sign out</button></div>
      {fresh && <div ref={box} className="share" role="status"><b>New password for {fresh.username}</b>
        <span>Give it to them now. It is not shown again.</span><code className="otp">{fresh.password}</code>
        <div className="inline"><button onClick={() => navigator.clipboard?.writeText(fresh.password).then(() => toast("Password copied"))}>Copy password</button>
          <button onClick={() => setFresh(null)}>Hide password</button></div></div>}
      <div className="acc-grid">
        <section className="card">
          <h2>Who can sign in</h2>
          {!list && <p className="muted">Loading…</p>}
          <ul className="acc-list">{list?.map((u) => (
            <li key={u.username}><div><b>{u.username}</b><small>{ROLE[u.role]}, {place(u)}</small></div>
              {u.username === user.username ? <small>This is you</small> : <>
                <button className="link" onClick={() => reset(u)}>Reset password</button>
                <button className="link danger" onClick={() => remove(u)}>Remove account</button></>}
            </li>))}</ul>
        </section>
        <div>
          <AddAccount vehicles={snap?.vehicles ?? []} hospitals={city?.hospitals ?? []} onDone={(a) => { setFresh(a); load(); }} />
          <ChangePassword />
        </div>
      </div>
    </div>
  );
}

function AddAccount({ vehicles, hospitals, onDone }: { vehicles: any[]; hospitals: any[]; onDone: (a: any) => void }) {
  const [role, setRole] = useState<User["role"]>("crew");
  const [scope, setScope] = useState("");
  const [username, setUsername] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(""); setBusy(true);
    try { onDone(await api("/accounts", { body: { username, role, scope: scope || null } })); setUsername(""); setScope(""); }
    catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  return (
    <form className="card form" onSubmit={submit}>
      <h2>Add account</h2>
      <label>For<select value={role} onChange={(e) => { setRole(e.target.value as User["role"]); setScope(""); }}>
        {Object.entries(ROLE).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select><small>{CAN[role]}</small></label>
      {role === "crew" && <label>Ambulance<select required value={scope} disabled={!vehicles.length} onChange={(e) => setScope(e.target.value)}>
        <option value="">{vehicles.length ? "Choose ambulance…" : "Add an ambulance on the live map first"}</option>{vehicles.map((v) => <option key={v.id}>{v.id}</option>)}</select></label>}
      {role === "hospital" && <label>Hospital<select required value={scope} onChange={(e) => setScope(e.target.value)}>
        <option value="">Choose hospital…</option>{hospitals.map((h) => <option key={h.id} value={h.id}>{h.display_name}</option>)}</select></label>}
      <label>Username<input required autoComplete="off" autoCapitalize="none" value={username} placeholder={role === "crew" ? "crew-amb-01" : role === "hospital" ? "er-powai" : "desk-2"} onChange={(e) => setUsername(e.target.value)} />
        <small>Use a desk or team name, not a person's name.</small></label>
      {err && <p className="error" role="alert">{err}</p>}
      <button className="primary" disabled={busy}>Add account</button>
      <small>You get a password to pass on.</small>
    </form>
  );
}

function ChangePassword() {
  const [old, setOld] = useState("");
  const [next, setNext] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    api("/auth/password", { body: { old, new: next } }).then(() => { setOld(""); setNext(""); setMsg({ ok: true, text: "Password changed. Your other devices are signed out" }); })
      .catch((x) => setMsg({ ok: false, text: x.message }));
  };
  return (
    <form className="card form" onSubmit={submit}>
      <h2>Change your password</h2>
      <label>Current password<input required type="password" autoComplete="current-password" value={old} onChange={(e) => setOld(e.target.value)} /></label>
      <label>New password<input required type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /><small>At least 10 characters.</small></label>
      {msg && <p className={msg.ok ? "note" : "error"} role="status">{msg.text}</p>}
      <button>Change password</button>
    </form>
  );
}
