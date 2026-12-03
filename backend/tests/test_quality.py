"""Archiwum wydań, GloFAS, radar, kalibracja progów, Seveso, ludność — funkcje czyste (bez bazy)."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from pozoga.delta import archive, calibrate, engine, flood
from pozoga.ingest import radar, seveso


# ------------------------------------------------------------------ archiwum wydań
def _issue(iid, levels, recs, hydro):
    return {"id": iid, "issued_at": datetime(2026, 12, 2, int(iid[-5:-3]), tzinfo=timezone.utc), "levels": levels,
            "recs": recs, "hydro": hydro}


def test_changes_between_issues(monkeypatch):
    prev = _issue("2026-12-02T06:00", {"kppsp:1": {"flood": 2}, "gmi:1": {"flood": 2}},
                  [{"id": "a", "area_id": "kppsp:1", "woj_id": "woj:02"}], {})
    cur = _issue("2026-12-02T12:00", {"kppsp:1": {"flood": 3, "wind": 2}, "gmi:1": {"flood": 4}},
                 [{"id": "a", "area_id": "kppsp:1", "woj_id": "woj:02"}, {"id": "b", "area_id": "kppsp:1", "woj_id": "woj:02"},
                  {"id": "c", "area_id": "kppsp:9", "woj_id": "woj:04"}],
                 {"150": ["Kłodzko", 4, "c1"], "151": ["Daleko", 4, "zzz"]})
    monkeypatch.setattr(archive.db, "query_rows", lambda sql, p=None: [cur, prev])
    out = archive.changes("kppsp:1", ["c1", "c2"], {"gmi:1": "Kłodzko"})
    texts = [c["text"] for c in out["changes"]]
    assert out["prev"]["id"] == "2026-12-02T06:00"
    assert any("powodzie" in t and "umiarkowane → wysokie" in t for t in texts)
    assert any("wichury" in t and "niskie → umiarkowane" in t for t in texts)
    assert "1 nowe zadanie" in texts                      # „c” dotyczy innej komendy
    assert any("Kłodzko powyżej stanu alarmowego" in t for t in texts)
    assert not any("Daleko" in t for t in texts)           # wodowskaz spoza obszaru
    assert any(t.startswith("Kłodzko: umiarkowane → bardzo wysokie") for t in texts)
    assert out["changes"][0]["dir"] == "up"


def test_changes_single_issue(monkeypatch):
    monkeypatch.setattr(archive.db, "query_rows", lambda sql, p=None: [_issue("2026-12-02T06:00", {}, [], {})])
    out = archive.changes("pl", None, {})
    assert out["prev"] is None and out["changes"] == []


def test_levels_per_area():
    cells = pd.DataFrame({"h3": ["a", "b"], "woj_id": ["woj:1", "woj:1"], "kppsp_id": ["kp:1", "kp:2"], "gmi_id": ["g:1", "g:2"]})
    hz = pd.DataFrame({"h3": ["a", "a", "b"], "day": [0, 1, 0], "hazard": ["flood", "flood", "wind"], "level": [2, 4, 1]})
    lv = archive._levels(hz, cells)
    assert lv["woj:1"] == {"flood": 4} and lv["pl"] == {"flood": 4} and "kp:2" not in lv


# ------------------------------------------------------------------ GloFAS
def test_gumbel_monotonic():
    am = np.array([100, 120, 90, 150, 110, 130, 95, 170, 105, 140, 125, 115], float)
    q2, q5, q20 = (flood.gumbel(am, t) for t in (2, 5, 20))
    assert q2 < q5 < q20 and abs(q2 - np.median(am)) < 20


def test_combine_trend_and_thresholds():
    g = {"q": [100, 80, 60, 50], "q2": 120, "q5": 200, "q20": 300}
    lv = [x[0] for x in flood.combine(4, "stan alarmowy", g)]
    assert lv == [4, 3, 2, 2]                                 # spadek przepływu obniża poziom
    g = {"q": [100, 150, 250, 320], "q2": 120, "q5": 200, "q20": 300}
    out = flood.combine(0, None, g)
    assert [x[0] for x in out] == [0, 0, 2, 3]                # sam GloFAS: Q5 → umiarkowane, Q20 → wysokie
    assert any("Q20" in w for w in out[3][1])
    assert [x[0] for x in flood.combine(3, "ostrz.", None)] == [3, 3, 3, 3]   # bez GloFAS — stan utrzymany


# ------------------------------------------------------------------ radar
def _blob(shape, r, c, rad, val):
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    out = np.full(shape, np.nan)
    out[(yy - r) ** 2 + (xx - c) ** 2 <= rad ** 2] = val
    return out


def test_radar_cells_and_motion():
    a = _blob((200, 200), 100, 80, 6, 50.0)
    b = _blob((200, 200), 100, 90, 6, 58.0)                  # 10 px na wschód w 10 min
    ca, cb = radar.cells(a), radar.cells(b)
    assert len(cb) == 1 and cb[0]["dbz_max"] == 58.0
    dy, dx = radar.field_shift(a, b)
    assert (dy, dx) == (0.0, 10.0)
    radar.track(cb, ca, 10.0, (dy, dx), 1.0)
    assert cb[0]["matched"] and abs(cb[0]["v"][1] - 1.0) < 1e-6   # 1 px/min = 60 km/h


def test_radar_speed_cap_and_zr():
    c = [{"r": 0.0, "c": 0.0}]
    radar.track(c, [], 10.0, (0.0, 100.0), 1.0)               # 600 km/h → przycięte do 100 km/h
    assert abs(np.hypot(*c[0]["v"]) * 60 - radar.MAX_SPEED) < 1e-6
    assert 20 < radar.zr(45) < 30 and radar.zr(55) > 80


def test_radar_levels_hours():
    ts = datetime(2026, 7, 1, 14, 50, tzinfo=timezone.utc)
    rc = [{"ts": ts, "dbz_max": 57.0, "rain_mmh": 90.0, "speed_kmh": 40.0, "cells": {0: ["x"], 15: ["y"], 60: ["z"]}}]
    lv = radar.levels(rc, ts)
    assert set(lv[lv.h3 == "x"].ts.dt.hour) == {14} and set(lv[lv.h3 == "y"].ts.dt.hour) == {15}
    assert lv[(lv.h3 == "x") & (lv.hazard == "wind")].level.iloc[0] == 3
    assert (lv.hazard == "flood").any()


# ------------------------------------------------------------------ kalibracja
def test_best_threshold_finds_event_boundary():
    x = np.arange(0, 100, 1.0)
    ev = x >= 60
    t, s = calibrate.best_threshold(x, ev, np.arange(0, 100, 5.0))
    assert t == 60 and s["csi"] == 1.0


def test_write_thresholds_monotonic(tmp_path, monkeypatch):
    monkeypatch.setattr(calibrate, "PATH", tmp_path / "t.json")
    out = pd.DataFrame([
        {"variable": "gust_max", "level": 2, "proposed": 50.0, "csi_best": 0.3, "csi_current": 0.2},
        {"variable": "gust_max", "level": 3, "proposed": 52.0, "csi_best": 0.3, "csi_current": 0.2},
        {"variable": "precip", "level": 2, "proposed": 29.5, "csi_best": 0.21, "csi_current": 0.2},   # poprawa < 0,02 → bez zmian
    ])
    res = calibrate.write_thresholds(out, apply=True)
    g = res["levels"]["gust_max"]
    assert g == sorted(g) and g[1] == 50.0 and g[2] >= 50.0 + 10 and g[0] < g[1]
    assert res["levels"]["precip"] == [float(x) for x in engine.PRECIP_DEFAULT]
    assert res["apply"] is True


# ------------------------------------------------------------------ Seveso, ludność
def test_seveso_candidates():
    c = seveso.candidates("51-424 Wrocław ul. Kowalska 143")
    assert c[0] == ("Wrocław, Kowalska 143", "adres")
    c = seveso.candidates("87-500 Rypin Starorypin 50")
    assert ("Rypin Starorypin 50", "adres") in c and ("Starorypin", "miejscowość") in c
    assert c.index(("Rypin Starorypin 50", "adres")) < c.index(("Starorypin 50", "adres"))   # najdłuższa nazwa najpierw


def test_people_flood_uses_zone_share():
    ex = pd.DataFrame({"population": [1000, 500], "buildings": [100, 0], "bld_q1": [25, 0]})
    assert engine.people(ex, "flood") == 250
    assert engine.people(ex, "wind") == 1500
