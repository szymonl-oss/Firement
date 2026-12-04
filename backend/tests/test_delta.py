"""Testy systemu Delta: progi zagrożeń, ostrzeżenia, wodowskazy, scalanie rekomendacji, graf dojazdów,
rejestr (import CSV), furtka LLM i scenariusze ćwiczebne. Bez bazy danych."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from pozoga.delta import engine, llm, resources, scenarios
from pozoga.delta.coverage import Graph, nearest


def test_level_thresholds():
    assert engine._lvl(54, engine.GUST_DEFAULT) == 0
    assert engine._lvl(70, engine.GUST_DEFAULT) == 2
    assert engine._lvl(130, engine.GUST_DEFAULT) == 4
    assert engine._lvl(-9, engine.TMIN_DEFAULT, reverse=True) == 0
    assert engine._lvl(-15, engine.TMIN_DEFAULT, reverse=True) == 2
    assert engine._lvl(None, engine.GUST_DEFAULT) == 0
    assert engine._lvl(float("nan"), engine.GUST_DEFAULT) == 0


@pytest.mark.parametrize("event,hz", [("Silny wiatr", "wind"), ("Burze z gradem", "wind"), ("Upał", "heat"),
                                      ("Susza hydrologiczna", "heat"), ("Opady marznące", "cold"),
                                      ("Intensywne opady deszczu", "flood"), ("Gwałtowne wzrosty stanów wody", "flood"),
                                      ("Mgła intensywnie osadzająca szadź", None)])
def test_warning_hazard(event, hz):
    assert engine.warning_hazard(event) == hz


def test_warning_level():
    assert engine.warning_level("meteo", 1, "Silny wiatr") == 2
    assert engine.warning_level("meteo", 3, "Silny wiatr") == 4
    assert engine.warning_level("hydro", -1, "Susza hydrologiczna") == 1


def _st(level, warn=300.0, alarm=350.0, prev=None):
    return SimpleNamespace(level_cm=level, warn_cm=warn, alarm_cm=alarm, prev_cm=np.nan if prev is None else prev)


def test_hydro_level():
    assert engine.hydro_level(_st(360))[0] == 4
    assert engine.hydro_level(_st(310))[0] == 3
    assert engine.hydro_level(_st(275, prev=250))[0] == 2      # 92% ostrzegawczego i rośnie
    assert engine.hydro_level(_st(150, prev=100))[0] == 2      # gwałtowny wzrost
    assert engine.hydro_level(_st(245))[0] == 1
    assert engine.hydro_level(_st(100))[0] == 0
    assert engine.hydro_level(_st(500, warn=np.nan, alarm=np.nan))[0] == 0


def _rec(area, level, kind="gotowość", hazard="cold", woj="woj:02", prio=20.0):
    return {"area_id": area, "area_name": f"Komenda Powiatowa Państwowej Straży Pożarnej w {area}", "woj_id": woj,
            "hazard": hazard, "kind": kind, "level": level, "day": 0, "date": "2026-12-02", "priority": prio,
            "actions": ["a"], "reasons": ["r"], "evidence": {"budynki_w_strefie": 100, "komórki_zagrożone": 2},
            "cells": [f"c{area}"], "units": []}


def test_merge_regional():
    names = {"woj:02": "dolnośląskie"}
    recs = [_rec(f"k{i}", 2) for i in range(4)] + [_rec("x", 4)] + [_rec(f"m{i}", 3) for i in range(3)]
    out = engine.merge_regional(recs, names)
    merged = [r for r in out if r.get("regional")]
    assert len(merged) == 1 and merged[0]["evidence"]["komendy_powiatowe"] == 4
    assert merged[0]["evidence"]["budynki_w_strefie"] == 400
    assert sum(1 for r in out if r["level"] == 4) == 1               # bardzo wysokie: zawsze per komenda
    assert sum(1 for r in out if r["level"] == 3) == 3               # 3 < 6 komend → bez scalania
    many = engine.merge_regional([_rec(f"k{i}", 2) for i in range(20)], names)[0]
    few = engine.merge_regional([_rec(f"k{i}", 2) for i in range(3)], names)[0]
    assert many["priority"] > few["priority"]


def test_graph_travel_times():
    import h3
    a = h3.latlng_to_cell(52.0, 21.0, 8)
    b, c = [x for x in h3.grid_ring(a, 1)][:2]
    d = h3.latlng_to_cell(52.3, 21.3, 8)
    e = pd.DataFrame({"a": [a, b, a], "b": [b, c, d], "minutes": [1.0, 2.0, 10.0]})  # skierowane
    g = Graph(e)
    dist = nearest(g, np.array([g.idx[a]]))
    assert dist[g.idx[c]] == pytest.approx(3.0)
    assert dist[g.idx[d]] == pytest.approx(10.0)
    back = nearest(g, np.array([g.idx[c]]))
    assert np.isinf(back[g.idx[a]])                                   # jednokierunkowe krawędzie
    assert g.snap(52.0, 21.0) == g.idx[a]


def test_sample_rnd_deterministic():
    assert resources._rnd("psp-1") == resources._rnd("psp-1")
    assert 0 <= resources._rnd("osp-7") < 1


def test_display_name():
    assert resources.display_name("Jednostka Ratowniczo-Gaśnicza", "PSP", "gmina Śrem") == "Jednostka Ratowniczo-Gaśnicza (Śrem)"
    assert resources.display_name("Komenda Powiatowa PSP w Śremie", "PSP", "Śrem") == "Komenda Powiatowa PSP w Śremie"
    assert resources.display_name(float("nan"), "OSP", None) == "OSP"


def test_import_csv(monkeypatch):
    saved = []
    monkeypatch.setattr(resources, "upsert_unit", lambda u: saved.append(u) or u)
    text = ("id;name;kind;lat;lon;ksrg;staff_ready;status;GBA;PNP\n"
            "jrg-1;JRG 1;psp;52,1;21,0;1;12;gotowa;2;1\n"
            "osp-x;OSP X;OSP;40.0;21.0;tak;;gotowa;1;\n"
            "osp-y;OSP Y;OSP;52.0;21.0;nie;4;na urlopie;1;\n")
    r = resources.import_csv(text)
    assert r["imported"] == 1 and len(r["errors"]) == 2
    assert saved[0]["kind"] == "PSP" and saved[0]["lat"] == pytest.approx(52.1) and saved[0]["equipment"] == {"GBA": 2, "PNP": 1}
    assert {e["line"] for e in r["errors"]} == {3, 4}


def test_llm_template_default(monkeypatch):
    monkeypatch.delenv("POZOGA_LLM_PROVIDER", raising=False)
    ctx = {"issued": "2026-12-02", "hazard_summary": [{"hazard": "wind", "name": "Wichury", "max_level": 3,
                                                       "level_name": "wysokie", "cells_2plus": 10, "peak_date": "2026-12-03",
                                                       "top_reasons": ["porywy"]}],
           "recommendations": [{"rank": 1, "kind": "gotowość", "area_name": "KP X", "title": "T", "actions": ["A"]}],
           "warnings": ["Silny wiatr"], "sample_resources": True, "exercise": "Orkan"}
    out = llm.briefing(ctx)
    assert out["provider"] == "template" and not out["fallback"]
    assert "ĆWICZENIE" in out["text"] and "KP X" in out["text"] and "przykładowe" in out["text"]


def test_llm_fallback_on_error(monkeypatch):
    class Broken:
        name = "broken"

        def brief(self, ctx):
            raise RuntimeError("brak sieci")

    llm.register("broken", Broken)
    monkeypatch.setenv("POZOGA_LLM_PROVIDER", "broken")
    out = llm.briefing({"issued": "2026-12-02", "hazard_summary": [], "recommendations": []})
    assert out["provider"] == "template" and out["fallback"] and "brak sieci" in out["error"]
    monkeypatch.setenv("POZOGA_LLM_PROVIDER", "nieznany")
    assert llm.briefing({"issued": "x"})["fallback"]


def test_scenarios_do_not_mutate_inputs():
    d0 = date(2026, 12, 2)
    fc = pd.DataFrame({"node_id": ["n1", "n2"], "date": [date(2026, 12, 3)] * 2, "lat": [54.0, 50.5], "lon": [18.0, 16.5],
                       "gust_max": [30.0, 30.0], "precip": [1.0, 1.0], "wcode": [3, 3], "precip_prob": [10, 10]})
    before = fc.copy()
    o = scenarios.ORKAN.forecast(fc, d0)
    pd.testing.assert_frame_equal(fc, before)
    assert o.gust_max.iloc[0] >= 110 and o.gust_max.iloc[1] < 90
    w = scenarios.ODRA.forecast(fc, d0)
    assert w.precip.iloc[1] >= 80 and w.precip.iloc[0] == 1.0
    hs = pd.DataFrame({"river": ["Nysa Kłodzka", "Wisła"], "lat": [50.4, 52.0], "lon": [16.7, 21.0],
                       "warn_cm": [300.0, 300.0], "alarm_cm": [350.0, 350.0], "level_cm": [100.0, 100.0], "prev_cm": [np.nan] * 2})
    h2 = scenarios.ODRA.hydro(hs)
    assert hs.level_cm.tolist() == [100.0, 100.0]
    assert engine.hydro_level(h2.iloc[0])[0] == 4 and engine.hydro_level(h2.iloc[1])[0] == 0
    assert all(x["event"].startswith(scenarios.TAG) for x in scenarios.ORKAN.warnings(d0))
    with pytest.raises(KeyError):
        scenarios.get("brak")
    assert scenarios.get("") is None
