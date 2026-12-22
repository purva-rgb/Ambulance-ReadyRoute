"""Constrained intent parser for push-to-talk crew reports (Hindi / Marathi / English, romanised).

"Milan subway mein paani bhara hai" -> {type: road_flooded, place: Milan Subway}. Never auto-applied:
the crew confirms the parsed result with one tap. (ASR itself — Whisper — is a stretch goal; the
API accepts the transcript.)
"""
from __future__ import annotations

import re

INTENTS = [
    ("road_flooded", ["paani", "pani", "flood", "waterlog", "bhara", "bharla", "doob", "submerged"]),
    ("road_blocked", ["block", "jam", "band hai", "accident", "rasta band", "tree fell"]),
    ("er_crowded", ["crowd", "bheed", "gardi", "queue", "line lambi", "full hai"]),
    ("patient_refused", ["refuse", "mana", "nahi le", "nakar", "not taking"]),
    ("specialist_unavailable", ["doctor nahi", "cardiologist nahi", "specialist", "no doctor"]),
    ("equipment_unavailable", ["machine band", "ct band", "ventilator nahi", "equipment"]),
]
LANG_HINTS = {"hi": ["mein", "hai", "nahi", "bhara", "paani"], "mr": ["madhe", "aahe", "bharla", "nahi"]}


def parse_voice(transcript: str, pack) -> dict:
    t = transcript.lower().strip()
    if not t:
        return {"type": None, "confidence": 0.0}
    intent, score = None, 0
    for name, kws in INTENTS:
        s = sum(1 for k in kws if k in t)
        if s > score:
            intent, score = name, s
    place = None
    for hs in pack.flood_hotspots:
        names = [hs.name.lower().split(" (")[0]] + hs.aliases
        if any(n and re.search(r"\b" + re.escape(n.split()[0]) + r"\b", t) and all(w in t for w in n.split()[:2])
               for n in names):
            place = hs.name
            break
    hospital_id = None
    m = re.search(r"hospital\s*(\d{1,2})", t)
    if m:
        hospital_id = f"H{int(m.group(1)):02d}"
    lang = "en"
    for code, hints in LANG_HINTS.items():
        if sum(h in t for h in hints) >= 2:
            lang = code
    conf = min(0.95, 0.45 + 0.2 * score + (0.2 if place or hospital_id else 0))
    return {"type": intent, "place": place, "hospital_id": hospital_id, "lang": lang,
            "confidence": round(conf, 2), "transcript": transcript,
            "options": [n for n, _ in INTENTS][:4] if conf < 0.6 else []}
