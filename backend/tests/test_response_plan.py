"""Plan reagowania Delty (delta/response_plan.py): składanie z rekomendacji, podstawa każdej sekcji, etykiety
„założenie” i „dane przykładowe”, fazy tylko z list działań, mapa (komórki, luki, przesunięcia)."""
from datetime import date

import h3
import pytest

from pozoga.delta import response_plan as P

D0 = date(2026, 12, 4)
C = [h3.latlng_to_cell(54.4, 17.0 + 0.1 * i, 6) for i in range(3)]

MAIN = {"id": "r1", "kind": "gotowość", "area_id": "kppsp:1", "hazard": "wind", "hazard_name": "Wichury i burze",
        "level": 4, "level_name": "bardzo wysokie", "date": "2026-12-05", "day": 1, "lat": 54.4, "lon": 17.1,
        "woj": "pomorskie", "woj_id": "woj:22", "area_name": "Komenda Powiatowa Państwowej Straży Pożarnej w Słupsku",
        "title": "Podnieś gotowość: wichury i burze — bardzo wysokie (jutro)", "people": 12000, "priority": 50.0,
        "actions": ["Gotowość zastępów z pilarkami", "Uzgodnienie z energetyką dyżurów pogotowia"],
        "reasons": ["ostrzeżenie IMGW: silny wiatr st. 3", "porywy do 110 km/h (prognoza)"],
        "evidence": {"ludność_w_strefie": 12000, "budynki_w_strefie": 5000}, "cells": C}
SPRZET = {"id": "r2", "kind": "sprzęt", "area_id": "kppsp:1", "hazard": "wind", "level": 4, "date": "2026-12-05", "day": 1,
          "lat": 54.4, "lon": 17.1, "title": "Brak w zasięgu 30 min: PIL×2", "priority": 40.0,
          "actions": ["Przesunięcie 2 pilarek z KM PSP Gdynia"],
          "units": [{"type": "PIL", "type_name": "pilarki", "unit": "JRG 1 Gdynia", "unit_id": 77, "count": 2, "minutes": 70}],
          "cells": C[:1]}
LUKA = {"id": "r3", "kind": "luka pokrycia", "area_id": "kppsp:1", "hazard": "wind", "level": 3, "date": "2026-12-04", "day": 0,
        "title": "Luka pokrycia (wichury i burze): 1 kom.", "actions": ["Prewencyjne przesunięcie zastępu: gm. Kępice"],
        "evidence": {"komórki_w_luce": 1}, "cells": C[2:]}


def _fake(sample=True, infra=None):
    cells = [{"h3": C[0], "lv": 4, "d": date(2026, 12, 5), "prob": 0.8, "d_first": D0, "d_last": date(2026, 12, 6),
              "pop": 8000, "bld": 3000, "bld_q1": 0, "t_psp": 9, "t_osp": 5, "hydrants": 4},
             {"h3": C[1], "lv": 3, "d": D0, "prob": None, "d_first": D0, "d_last": D0,
              "pop": 3000, "bld": 1500, "bld_q1": 0, "t_psp": 14, "t_osp": 8, "hydrants": 0},
             {"h3": C[2], "lv": 2, "d": D0, "prob": 0.3, "d_first": D0, "d_last": D0,
              "pop": 1000, "bld": 500, "bld_q1": 0, "t_psp": 31, "t_osp": 22, "hydrants": 1}]
    lat, lon = h3.cell_to_latlng(C[0])
    infra = infra if infra is not None else [
        {"id": "a", "kind": "dps", "name": "DPS Leśny", "lat": lat, "lon": lon, "crit": 3, "isok": 0, "attrs": {}, "osm": "n1"},
        {"id": "b", "kind": "szkola", "name": "SP 1", "lat": lat, "lon": lon, "crit": 2, "isok": 0,
         "attrs": {"uczniowie": 340, "source": "MEN — RSPO/SIO"}, "osm": None},
        {"id": "c", "kind": "seveso_zdr", "name": "Zakład X", "lat": lat, "lon": lon, "crit": 3, "isok": 0, "attrs": {}, "osm": None}]

    def q(sql, params=None):
        if "FROM delta_reco" in sql:
            return [{"payload": dict(r)} for r in (MAIN, SPRZET, LUKA)]
        if "FROM hazard_cell c JOIN grid_cell" in sql:
            return cells
        if "FROM infra" in sql:
            return infra
        if "station_reach" in sql:
            return [{"id": 1, "name": "JRG Słupsk", "kind": "PSP", "lat": lat, "lon": lon, "minutes": 8.0, "units": 3,
                     "ready": 2, "ksrg": True, "sample": sample}]
        if "s.kind = 'OSP'" in sql:
            return [{"id": 2, "name": "OSP Kępice", "kind": "OSP", "lat": lat, "lon": lon, "minutes": None, "units": 1,
                     "ready": 1, "ksrg": True, "sample": sample}]
        if "ops_equipment" in sql:
            return [{"type": "PIL", "n": 1}]
        if "FROM ops_unit WHERE id" in sql:
            return [{"id": 77, "lat": 54.5, "lon": 18.5}]
        return []
    return q


@pytest.fixture
def plan(monkeypatch):
    monkeypatch.setattr(P.db, "query_rows", _fake())
    monkeypatch.setattr(P, "_area_label", lambda a, f=None: "KP PSP w Słupsku")
    from pozoga import sources
    monkeypatch.setattr(sources, "status", lambda: {"sources": []})
    from pozoga.api import area as A
    monkeypatch.setattr(A, "with_status", lambda rows: [dict(r, status="nowa") for r in rows])
    return P.build(D0, "kppsp:1", "wind")


def test_plan_sections_have_basis(plan):
    for sec in (plan["situation"], plan["impact"], plan["forces"]):
        assert sec["basis"] and all(b.get("zrodlo") and b.get("typ") for b in sec["basis"])
    for ph in plan["phases"]:
        assert ph["basis"] and ph["items"]
    # powody z rekomendacji przypisane do źródeł: ostrzeżenie → IMGW (prognoza)
    b = {x["rekord"]: x for x in plan["situation"]["basis"] if x.get("rekord")}
    assert b["ostrzeżenie IMGW: silny wiatr st. 3"]["zrodlo"].startswith("IMGW") and b["ostrzeżenie IMGW: silny wiatr st. 3"]["typ"] == "prognoza"
    assert plan["situation"]["prob"]["max"] == 0.8 and plan["situation"]["level"] == 4
    assert plan["situation"]["peak"] == "2026-12-05" and plan["situation"]["peak_when"] == "jutro"


def test_assumptions_and_sample_labels(plan):
    f = plan["forces"]
    assert f["sample"] and "dane przykładowe" in f["labels"]
    assert any(l["label"] == "dane przykładowe" for l in plan["limits"])
    req = [b for b in f["basis"] if "REQUIRE" in b["zrodlo"]]
    assert req and req[0]["typ"] == "założenie"        # minimalny zestaw silnika to założenie, nie norma
    pil = next(x for x in f["balance"] if x["type"] == "PIL")
    assert pil["need"] == 4 and pil["ready"] == 1 and pil["short"] == 3
    assert f["n_psp"] == 1 and f["n_osp"] == 1


def test_phases_only_from_existing_actions(plan):
    ids = [p["id"] for p in plan["phases"]]
    assert ids == ["teraz", "przed", "w_trakcie"]                    # bez dopisanej z głowy fazy „po”
    assert [i["text"] for i in plan["phases"][0]["items"]] == MAIN["actions"]
    przed = {i["text"] for i in plan["phases"][1]["items"]}
    assert przed == set(SPRZET["actions"] + LUKA["actions"])
    w = " ".join(i["text"] for i in plan["phases"][2]["items"])
    assert "340 uczniów" in w and "Ludzie" in w


def test_objects_and_summary(plan):
    o = plan["impact"]["objects"]
    assert o["n"] == 3 and [c["id"] for c in o["categories"]] == ["ludzie", "materialy"]
    assert o["items"][0]["kategoria"] == "ludzie" and o["note"].startswith("OSM nie jest kompletny")
    assert any(b["zrodlo"] == "MEN — RSPO/SIO" for b in o["basis"])
    s = plan["summary"]
    assert len(s) == 3 and "bardzo wysokie" in s[0] and "12 000 mieszkańców" in s[1]
    assert s[2].startswith("Najważniejsza decyzja: Podnieś gotowość")
    assert [d["id"] for d in plan["decisions"]] == ["r1", "r2", "r3"]


def test_map_cells_gap_and_moves(plan):
    m = plan["map"]
    cells = {c["h3"]: c for c in m["cells"]}
    assert cells[C[2]].get("gap") and not cells[C[0]].get("gap")      # > 20 min PSP i > 15 min OSP
    assert cells[C[1]].get("no_water") and not cells[C[0]].get("no_water")
    mv = [f for f in m["features"]["features"] if f["properties"]["t"] == "move"]
    assert mv and mv[0]["geometry"]["coordinates"][0] == [18.5, 54.5]
    lon0, lat0, lon1, lat1 = m["bbox"]
    assert lon0 < 17.0 < lon1 and lat0 < 54.4 < lat1


def test_flood_prefers_q1_objects(monkeypatch):
    lat, lon = h3.cell_to_latlng(C[0])
    infra = [{"id": "a", "kind": "szkola", "name": "A", "lat": lat, "lon": lon, "crit": 2, "isok": 0, "attrs": {}, "osm": "x"},
             {"id": "b", "kind": "seveso_zdr", "name": "B", "lat": lat, "lon": lon, "crit": 3, "isok": 2, "attrs": {}, "osm": None}]
    monkeypatch.setattr(P.db, "query_rows", _fake(infra=infra))
    o = P._objects(C, "flood", D0)
    assert o["items"][0]["id"] == "b"           # w strefie Q 1% przed obiektem poza nią
    assert {c["id"]: c["n_q1"] for c in o["categories"]} == {"ludzie": 0, "materialy": 1}


def test_plans_index_groups_area_hazard(monkeypatch):
    monkeypatch.setattr(P.db, "query_rows", _fake())
    monkeypatch.setattr(P, "_area_label", lambda a, f=None: "KP PSP w Słupsku")
    ix = P.plans_index(D0)
    assert len(ix) == 1
    x = ix[0]
    assert x["level"] == 4 and x["kinds"] == ["gotowość", "sprzęt", "luka pokrycia"] and x["n_recs"] == 3
    assert x["date"] == "2026-12-04" and x["id"] == "delta__kppsp_1__wind" and x["woj_id"] == "woj:22"


def test_no_recs_no_plan(monkeypatch):
    monkeypatch.setattr(P.db, "query_rows", lambda *a, **k: [])
    assert P.build(D0, "kppsp:9", "heat") is None
