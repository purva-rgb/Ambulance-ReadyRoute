"""Canonical data contracts (§14). D_door removed from the T_eff breakdown by design."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SIM = Field(default=True, description="Every value produced by the simulator is SIMULATED")

Condition = Literal["STEMI", "Stroke", "MajorTrauma", "Obstetric", "RespiratoryFailure", "Other"]
Priority = Literal["P1", "P2", "P3"]


class Vitals(BaseModel):
    hr: int | None = None
    bp: str | None = None
    spo2: int | None = None
    gcs: int | None = None
    rr: int | None = None
    temp_c: float | None = None


class Triage(BaseModel):
    condition: Condition
    age_band: str | None = None
    sex: Literal["M", "F", "X"] | None = None
    vitals: Vitals = Vitals()
    ecg: str | None = None
    interventions: list[str] = []
    note: str | None = None


class FamilyContact(BaseModel):
    """Only ever stored in the PII vault (encrypted)."""
    name: str | None = None
    phone: str


class IncidentCreate(BaseModel):
    lat: float
    lon: float
    triage: Triage | None = None
    vehicle_id: str | None = None
    family_contact: FamilyContact | None = None
    source: str = "crew_app"
    at_scene: bool = True                       # False: send the ambulance to the patient first
    reported_condition: Condition | None = None  # what the caller says, before the crew has checked
    place: str | None = Field(default=None, max_length=120)


class VehicleCreate(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{1,15}$")
    lat: float
    lon: float


class GpsFix(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class CaseStep(BaseModel):
    step: Literal["assign", "at_patient", "at_hospital", "handed_over", "refused", "cancel"]
    vehicle_id: str | None = None
    reason: str | None = Field(default=None, max_length=200)
    by: Literal["crew", "dispatch"] = "dispatch"


class ResourceStatus(BaseModel):
    status: Literal["available", "busy", "unavailable"]
    ready_in_min: float | None = None


class HospitalResources(BaseModel):
    """What a hospital tells us about itself. Leave a field out if you do not know it."""
    model_config = {"extra": "allow"}
    cath_lab: ResourceStatus | None = None
    ct: ResourceStatus | None = None
    ot: ResourceStatus | None = None
    er_bay: ResourceStatus | None = None
    icu_beds_free: int | None = Field(default=None, ge=0, le=500)
    ventilators_free: int | None = Field(default=None, ge=0, le=500)
    specialists_on_call: list[str] | None = None


class HospitalStatusFeed(BaseModel):
    """Hospital readiness feed: typed in by the hospital (live) or generated (demo)."""
    hospital_id: str
    ts: str | None = None
    source: str = "status_app"
    resources: HospitalResources
    simulated: bool = SIM


class CrewReport(BaseModel):
    report_id: str | None = None
    ts: str | None = None
    crew_id: str = "C-0000"
    type: Literal["road_flooded", "road_blocked", "er_crowded", "specialist_unavailable",
                  "patient_refused", "equipment_unavailable", "handover_fast", "handover_slow"]
    location: dict | None = None             # {"lat","lon","place"}
    hospital_id: str | None = None
    input: Literal["tap", "voice"] = "tap"
    lang: str | None = None
    asr_confidence: float | None = None
    confirmed: bool = True
    simulated: bool = SIM


class ReadyCheckPing(BaseModel):
    check_id: str
    condition: str
    eta_min: float
    ring: int
    expires_in_s: int
    simulated: bool = SIM


class ReadyCheckReply(BaseModel):
    check_id: str | None = None
    hospital_id: str
    reply: Literal["accept", "ready_in", "decline"]
    ready_in_min: float | None = None


class PreAlert(BaseModel):
    incident: str
    condition: str
    priority: Priority
    age_band: str | None
    sex: str | None
    vitals: dict
    ecg: str | None
    interventions: list[str]
    eta: str
    eta_p90_min: float
    updated: str
    crew_contact: str = "masked"
    vehicle_id: str | None = None
    simulated: bool = SIM


class TEff(BaseModel):
    eta_p90: float
    wait: float
    risk: float
    total: float


class Rejected(BaseModel):
    id: str
    name: str | None = None
    reason: str
    t_eff: TEff | None = None


class Recommendation(BaseModel):
    incident: str
    primary: str
    primary_name: str | None = None
    backup: str | None = None
    backup_name: str | None = None
    t_eff: TEff
    confidence: float
    why: list[str]
    rejected: list[Rejected]
    status: str = "recommended"          # recommended | confirmed | escalated | overridden
    computed_ms: float | None = None
    simulated: bool = SIM


class OverrideRequest(BaseModel):
    hospital_id: str
    reason: Literal["clinical_judgement", "patient_or_family_request", "road_conditions", "other"]
    actor: str = "crew"
    note: str | None = None


class PreAlertAck(BaseModel):
    hospital_id: str
    action: Literal["accept", "decline"]
