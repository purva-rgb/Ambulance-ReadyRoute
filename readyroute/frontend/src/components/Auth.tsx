import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { Navigate, Outlet, useLocation } from "react-router-dom";
import { api, SIGNED_OUT } from "../api";
import { Icon } from "./Icon";

export type User = { username: string; role: "dispatch" | "crew" | "hospital"; scope: string | null };
const Ctx = createContext<{ user: User; signOut: () => void }>(null as any);
export const useAuth = () => useContext(Ctx);

const home = (u: User) => u.role === "crew" ? `/crew/${u.scope}` : u.role === "hospital" ? `/hospital/${u.scope}` : "/live";

/** Everything except the family page sits behind this. The server checks every request as well. */
export function Gate() {
  const [me, setMe] = useState<{ user: User | null; setup: boolean } | null>(null);
  const [note, setNote] = useState("");
  const { pathname } = useLocation();
  const check = useCallback(() => api("/auth/me").then((m) => { setMe(m); setNote(""); })
    .catch(() => setNote("Cannot reach the server. Trying again…")), []);
  useEffect(() => { check(); }, [check]);
  useEffect(() => { if (!note) return; const t = window.setTimeout(check, 3000); return () => clearTimeout(t); });
  useEffect(() => {
    const out = () => setMe((m) => (m?.user ? { user: null, setup: false } : m));
    window.addEventListener(SIGNED_OUT, out);
    return () => window.removeEventListener(SIGNED_OUT, out);
  }, []);

  if (!me) return <div className="signin"><p className="muted" role="status">{note || "Loading…"}</p></div>;
  if (!me.user) return <SignIn setup={me.setup} onDone={(user) => setMe({ user, setup: false })} />;
  const u = me.user;
  const signOut = () => { api("/auth/logout", { method: "POST" }).then(() => setMe({ user: null, setup: false })).catch(() => window.alert("Could not sign out. Check the connection and try again.")); };
  if (u.role !== "dispatch" && pathname !== home(u)) return <Navigate to={home(u)} replace />;
  return <Ctx.Provider value={{ user: u, signOut }}><Outlet /></Ctx.Provider>;
}

function SignIn({ setup, onDone }: { setup: boolean; onDone: (u: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (setup && password !== again) return setErr("The two passwords are different");
    setBusy(true); setErr("");
    try { onDone(await api(setup ? "/auth/setup" : "/auth/login", { body: { username, password } })); }
    catch (x: any) { setErr(x.message); setBusy(false); }
  };
  return (
    <main className="signin">
      <form className="form" onSubmit={submit}>
        <div className="brand"><span className="logo"><Icon name="plus" size={22} /></span><span className="wordmark sm">Sanjeevani</span></div>
        <div><h1>{setup ? "Create the first account" : "Sign in"}</h1>
          <p className="muted">{setup ? "This is the control room account. It can add accounts for crews and hospitals." : "Use the account your control room gave you."}</p></div>
        <label>Username<input autoFocus required autoComplete="username" autoCapitalize="none" spellCheck={false} value={username} onChange={(e) => setUsername(e.target.value)} />
          {setup && <small>Use a desk name like desk-1, not a person's name. It is saved in the audit trail.</small>}</label>
        <label>Password<input required type={show ? "text" : "password"} autoComplete={setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} />
          {setup && <small>At least 10 characters.</small>}</label>
        {setup && <label>Password again<input required type={show ? "text" : "password"} autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></label>}
        <label className="chk"><input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />Show password</label>
        {err && <p className="error" role="alert">{err}</p>}
        <button className="primary big" disabled={busy}>{busy ? "Please wait…" : setup ? "Create account" : "Sign in"}</button>
        {!setup && <small>Forgot it? Ask the control room to reset it.</small>}
      </form>
    </main>
  );
}

export function SignOut() {
  const { user, signOut } = useAuth();
  if (user.role === "dispatch") return null;       // dispatch opened this screen from the control room
  return <button className="ghost" onClick={() => window.confirm("Sign out on this device?") && signOut()}>Sign out</button>;
}
