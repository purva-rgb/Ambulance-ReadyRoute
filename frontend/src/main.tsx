import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Gate } from "./components/Auth";
import Shell from "./components/Shell";
import Accounts from "./pages/Accounts";
import AuditTab from "./pages/AuditTab";
import Crew, { CrewPick } from "./pages/Crew";
import Family from "./pages/Family";
import Heatmap from "./pages/Heatmap";
import Hospital from "./pages/Hospital";
import Hospitals from "./pages/Hospitals";
import Live from "./pages/Live";
import SimPage from "./pages/SimPage";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <Routes>
        {/* opened by families with a link and code, without an account */}
        <Route path="/family/:token" element={<Family />} />
        <Route element={<Gate />}>
          <Route element={<Shell />}>
            <Route path="/live" element={<Live />} />
            <Route path="/heatmap" element={<Heatmap />} />
            <Route path="/hospitals" element={<Hospitals />} />
            <Route path="/simulation" element={<div className="page wide"><SimPage /></div>} />
            <Route path="/audit" element={<AuditTab />} />
            <Route path="/audit/:id" element={<AuditTab />} />
            <Route path="/accounts" element={<Accounts />} />
          </Route>
          <Route path="/crew" element={<CrewPick />} />
          <Route path="/crew/:vehicleId" element={<Crew />} />
          <Route path="/hospital/:id" element={<Hospital />} />
          {/* old addresses */}
          <Route path="/dispatch" element={<Navigate to="/live" replace />} />
          <Route path="/sim" element={<Navigate to="/simulation" replace />} />
          <Route path="*" element={<Navigate to="/live" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  </React.StrictMode>,
);
