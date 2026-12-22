from types import SimpleNamespace

import pytest

from app.matching import capability


def H(caps, specs=()):
    return SimpleNamespace(id="HX", display_name="Hospital X", capabilities=list(caps), specialists=list(specs))


def test_stemi_requires_cath_lab_and_cardiologist(pack):
    ok, reasons = capability.check(pack.rules, "STEMI", H(["ct", "icu"]))
    assert not ok and any("cath lab" in r for r in reasons)
    ok, _ = capability.check(pack.rules, "STEMI", H(["cath_lab_24x7"], ["interventional_cardiology"]))
    assert ok


def test_stroke_needs_ct_stroke_unit_neurology(pack):
    assert not capability.check(pack.rules, "Stroke", H(["ct"], ["neurology"]))[0]
    assert capability.check(pack.rules, "Stroke", H(["ct", "stroke_unit"], ["neurology"]))[0]


def test_trauma_live_blood_check(pack):
    h = H(["trauma_centre", "blood_bank", "ot", "icu"], ["trauma_surgery"])
    assert capability.check(pack.rules, "MajorTrauma", h, live_readiness=lambda r: None)[0]
    ok, reasons = capability.check(pack.rules, "MajorTrauma", h,
                                   live_readiness=lambda r: 0.1 if r == "blood_available" else 1.0)
    assert not ok and any("blood" in r for r in reasons)


def test_respiratory_and_obstetric_rules_present(pack):
    for c in ("RespiratoryFailure", "Obstetric", "MajorTrauma", "Stroke", "STEMI"):
        assert c in pack.rules["conditions"]


def test_filter_on_real_pack(pack):
    ok, excluded = capability.filter_hospitals(pack.rules, "STEMI", pack.hospitals)
    assert ok, "pack must contain cath-lab hospitals"
    assert all("cath_lab_24x7" in h.capabilities for h in ok)
    assert all(reasons for _, reasons in excluded)
    assert len(ok) + len(excluded) == len(pack.hospitals)


def test_unknown_condition(pack):
    with pytest.raises(KeyError):
        capability.check(pack.rules, "Toothache", H([]))
