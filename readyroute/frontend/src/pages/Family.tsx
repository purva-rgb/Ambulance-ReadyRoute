import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";
import { SimBadge } from "../components/Sim";

export default function Family() {
  const { token = "" } = useParams();
  const [otp, setOtp] = useState("");
  const [ok, setOk] = useState(false);
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState("");

  const load = async (code = otp) => {
    try { setData(await api(`/family/${token}?otp=${encodeURIComponent(code)}`)); setOk(true); setErr(""); }
    catch (e: any) { setErr(e.message === "401" || e.message.includes("OTP") ? "Wrong code" : e.message); }
  };
  useEffect(() => { if (!ok) return; const t = window.setInterval(() => load(), 15000); return () => clearInterval(t); }, [ok]);

  return (
    <div className="family">
      <h2 className="wordmark sm">Sanjeevani <SimBadge on={!!data?.simulated} /></h2>
      {!ok ? (
        <form onSubmit={(e) => { e.preventDefault(); load(); }}>
          <p>Enter the 6-digit code you got with this link.</p>
          <input inputMode="numeric" maxLength={6} value={otp} onChange={(e) => setOtp(e.target.value)} aria-label="6-digit code" autoComplete="one-time-code" />
          <button className="primary" disabled={otp.length < 6}>Track ambulance</button>
          {err && <div className="flag">{err}</div>}
          <p className="muted">Lost the code? Ask the ambulance control room.</p>
        </form>
      ) : (
        <div className="fam-card">
          <div className="muted">{data.status === "arrived" ? "Your family member has arrived at" : data.area ? "Your family member is being taken to" : "Hospital"}</div>
          <div className="big">{data.area ? data.destination : data.status === "closed" ? "None" : "Not chosen yet"}</div>
          <div>{data.eta ? <>Expected at <b>{data.eta}</b></> : `Status: ${data.status}`}</div>
          <p className="muted">Destination and arrival time only. No medical details are shared here.</p>
        </div>
      )}
    </div>
  );
}
