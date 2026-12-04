"""Etap W: skutki zimowe z KSRG, mechanizmy zimy, potwierdzanie ostrzeżeń 1. stopnia, mgła poza mapą, ocena przed/po."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pozoga.delta import engine, winter_eval
from pozoga.ingest import psp_izz


def _chunk(rows):
    cols = psp_izz.COLS
    return pd.DataFrame([{c: r.get(c, "N") for c in cols} for r in rows], dtype=str)


def test_psp_winter_categories():
    ch = _chunk([
        {"RODZAJ": "MZ", "DATA_ZAU": "2024-01-10 08:00", "F_MZ_RODZ_10": "Y", "OBIEKT_KOD_1": "504", "PRZYCZYNA_KOD": "18"},
        {"RODZAJ": "P", "DATA_ZAU": "2024-01-10 09:00", "OBIEKT_KOD_1": "208", "PRZYCZYNA_KOD": "16"},     # sadza / piec
        {"RODZAJ": "P", "DATA_ZAU": "2024-01-10 09:00", "OBIEKT_KOD_1": "208", "PRZYCZYNA_KOD": "1"},      # papieros
        {"RODZAJ": "MZ", "DATA_ZAU": "2024-01-10 10:00", "F_MZ_RODZ_5": "Y", "OBIEKT_KOD_1": "209", "PRZYCZYNA_KOD": "9"},
        {"RODZAJ": "MZ", "DATA_ZAU": "2024-01-10 10:00", "F_MZ_RODZ_5": "Y", "OBIEKT_KOD_1": "811", "PRZYCZYNA_KOD": "16"},  # wyciek, nie czad
        {"RODZAJ": "MZ", "DATA_ZAU": "2024-01-11 12:00", "F_MZ_RODZ_13": "Y", "OBIEKT_KOD_1": "812"},     # lód, zima
        {"RODZAJ": "MZ", "DATA_ZAU": "2024-07-11 12:00", "F_MZ_RODZ_13": "Y", "OBIEKT_KOD_1": "812"},     # woda latem
        {"RODZAJ": "P", "DATA_ZAU": "2024-01-10 09:00", "PRZYCZYNA_KOD": "20.0"},                        # gaz, zapis z .0
    ])
    k = psp_izz.categorize(ch)
    assert k["road"].tolist() == [True] + [False] * 7
    assert k["heating"].tolist() == [False, True, False, False, False, False, False, True]
    assert k["co"].tolist() == [False, False, False, True, False, False, False, False]
    assert k["ice"].tolist() == [False] * 5 + [True, False, False]


@pytest.mark.parametrize("event,mech", [("Opady marznące", "golo"), ("Marznący deszcz", "golo"), ("Gołoledź", "golo"),
                                        ("Oblodzenie", "golo"), ("Intensywne opady śniegu", "snieg"),
                                        ("Zawieje / zamiecie śnieżne", "snieg"), ("Silny mróz", "mroz"),
                                        ("Tmin ≤ -15 °C: P = 80% (ECMWF ENS)", "mroz"), ("opad śniegu 12 cm", "snieg"),
                                        ("opady marznące (gołoledź)", "golo"), ("Silny wiatr", None)])
def test_cold_mech(event, mech):
    assert engine.cold_mech(event) == mech


@pytest.mark.parametrize("event", ["Gęsta mgła", "Mgła intensywnie osadzająca szadź", "Przymrozki"])
def test_fog_and_ground_frost_not_hazards(event):
    assert engine.warning_hazard(event) is None


def test_confirm_warning():
    lab = "ostrzeżenie IMGW: Opady marznące (st. 1)"
    assert engine.confirm_warning("cold", 2, "golo", 1, lab) == (2, lab)                 # prognoza potwierdza
    lv, why = engine.confirm_warning("cold", 2, "golo", 0, lab)                          # brak potwierdzenia
    assert lv == 1 and why.endswith("bez potwierdzenia w prognozie")
    assert engine.confirm_warning("cold", 3, "golo", 0, lab)[0] == 3                     # stopień 2: bez zmian
    assert engine.confirm_warning("wind", 2, None, 0, lab)[0] == 2                       # inne zjawiska: bez zmian
    assert engine.confirm_warning("cold", 2, None, 0, lab)[0] == 2                       # nierozpoznany mechanizm


def test_freezing_level(monkeypatch):
    monkeypatch.setattr(engine, "FREEZING_RULE", {"level": 1, "precip_hi": 2.0, "level_hi": 2})
    assert engine.freezing_level(0.5) == 1 and engine.freezing_level(3.0) == 2 and engine.freezing_level(None) == 1
    monkeypatch.setattr(engine, "FREEZING_RULE", dict(engine.FREEZING_DEFAULT))
    assert engine.freezing_level(10) == 2


def test_dominant_mech():
    assert engine.dominant_mech(["Tmin -16 °C", "ostrzeżenie IMGW: Silny mróz (st. 2)", "opady marznące (gołoledź)"]) == "mroz"
    assert engine.dominant_mech(["opady marznące (gołoledź)", "opad śniegu 12 cm"]) == "golo"     # remis → gołoledź
    assert engine.dominant_mech(["porywy wiatru do 80 km/h"]) is None


def _rec(area, level, mech, woj="woj:02"):
    return {"area_id": area, "area_name": f"Komenda Powiatowa Państwowej Straży Pożarnej w {area}", "woj_id": woj,
            "hazard": "cold", "kind": "gotowość", "level": level, "day": 0, "date": "2026-12-02", "priority": 20.0,
            "actions": ["a"], "reasons": ["r"], "evidence": {"budynki_w_strefie": 10}, "cells": [f"c{area}"], "units": [],
            "mech": mech, "mech_name": engine.COLD_MECH[mech]}


def test_merge_regional_keeps_mechanisms_apart():
    recs = [_rec(f"g{i}", 2, "golo") for i in range(4)] + [_rec(f"m{i}", 2, "mroz") for i in range(3)]
    out = engine.merge_regional(recs, {"woj:02": "dolnośląskie"})
    merged = [r for r in out if r.get("regional")]
    assert len(merged) == 2
    assert {r["title"].split(":")[1].split("—")[0].strip() for r in merged} == {"gołoledź", "mróz"}


def test_winter_levels_and_eval():
    df = pd.DataFrame({"tmin": [-5.0, -11.0, -16.0, 0.0], "snow": [0, 0, 7.0, 0], "precip": [0, 0, 0, 3.0],
                       "glaze": [False, False, False, True]})
    old = winter_eval.levels(df, winter_eval.OLD["tmin"], [3.7, 6.2, 12.1, 30], winter_eval.OLD["freezing"])
    assert old.lv_mroz.tolist() == [0, 1, 2, 0] and old.lv_golo.tolist() == [0, 0, 0, 2] and old.lv_cold.tolist() == [0, 1, 2, 2]
    new = winter_eval.levels(df, [-12.0, -15.0, -20.0, -25.0], [3.7, 6.2, 12.1, 30], {"level": 1, "precip_hi": 5.0, "level_hi": 2})
    assert new.lv_mroz.tolist() == [0, 0, 2, 0] and new.lv_golo.tolist() == [0, 0, 0, 1]
    days = pd.DataFrame({f"ev_{m}_{L}": [False, False, True, False] for m in ["golo", "mroz", "snieg", "any"] for L in (2, 3)})
    rows = winter_eval.evaluate(days, new, "pomiary", "nowa", "test")
    r = next(x for x in rows if x["mech"] == "mroz" and x["level"] == 2)
    assert r["hits"] == 1 and r["false_alarms"] == 0 and r["csi"] == 1.0 and r["pofd"] == 0.0
    o = winter_eval.evaluate(days, old, "pomiary", "dawna", "test")
    oc = next(x for x in o if x["mech"] == "cold" and x["level"] == 2)
    assert oc["false_alarms"] == 1 and abs(oc["pofd"] - 1 / 3) < 1e-9


def test_event_thresholds_match_snow_frequency():
    rng = np.random.default_rng(0)
    ex = pd.Series(rng.normal(0, 1, 10_000))
    snow = pd.Series(np.r_[np.full(9_500, 0.0), np.full(400, 3.0), np.full(100, 12.0)])   # 5% ≥ 2, 1% ≥ 10
    th = winter_eval.event_thresholds(ex, snow)
    assert abs((ex >= th[2]).mean() - 0.05) < 0.005 and abs((ex >= th[3]).mean() - 0.01) < 0.003
