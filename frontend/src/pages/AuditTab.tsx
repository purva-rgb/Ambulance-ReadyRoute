import { NavLink, useParams } from "react-router-dom";
import { bare, CONDITIONS } from "../api";
import { useLive } from "../components/Shell";
import Audit from "./Audit";

export default function AuditTab() {
  const { snap } = useLive();
  const { id } = useParams();
  const incidents: any[] = snap?.incidents ?? [];
  return (
    <div className="page wide audit-wrap">
      <aside className="audit-list">
        <h2>Audit trail</h2>
        <p className="muted">Every decision, hospital reply and change is saved in a log that shows if anyone edits it.</p>
        {incidents.length === 0 && <p className="muted">No emergencies yet.</p>}
        {incidents.map((i) => (
          <NavLink key={i.id} to={`/audit/${bare(i.id)}`} className={({ isActive }) => `audit-item ${isActive ? "on" : ""}`}>
            <b>{i.id}</b><span>{CONDITIONS[i.triage ? i.condition : i.reported_condition] ?? "Not known"}</span>{i.override && <span className="flag ov">changed</span>}
          </NavLink>))}
      </aside>
      <section className="audit-body">{id ? <Audit /> : <div className="empty-state">Select an emergency on the left.</div>}</section>
    </div>
  );
}
