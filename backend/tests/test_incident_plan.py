"""Plan działań zdarzenia (incident_plan.py): składanie z karty zdarzenia i obrazu taktycznego, podstawa sekcji,
etykiety (ćwiczenie, dane przykładowe, założenie), braki sił wg wytycznych, mapa z kadrem na miejsce zdarzenia."""
import pytest

from pozoga import incident_plan as I

INC = {"id": 7, "kind": "pozar_lasu", "kind_label": "pożar lasu / traw", "title": "Pożar lasu — Wdzydze", "address": None,
       "status": "w toku", "priority_label": "pilne", "mode": "exercise", "lat": 54.0, "lon": 17.9, "created_at": "2026-12-06T10:00",
       "ewid": {"label": "P · Trawy, torfowiska, lasy"},
       "dispatches": [{"unit_name": "JRG Kościerzyna", "unit_kind": "PSP", "status": "na miejscu", "minutes": 12, "staff": 6,
                       "equipment": {"GBA": 1}}],
       "wym": {"row": {"id": "P-3", "tab": "P", "nr": "3", "obiekt": "las do 1 ha"}, "auto": True, "ok": False,
               "summary": "2 GBA + 1 GCBA, min. 12 ratowników — brakuje: 1 GBA",
               "requirement": {"rescuers": 12}, "cover": {"missing": {"GBA": 1}, "groups_missing": [], "kits_missing": [],
                                                          "rescuers_missing": 0}},
       "actions": {"done": [{"code": "10"}], "suggested": ["10", "1", "29"], "special": None},
       "cas": {"stats": {"total": 0}}}
ZONE = {"type": "Polygon", "coordinates": [[[17.89, 53.99], [17.91, 53.99], [17.91, 54.01], [17.89, 53.99]]]}
TAC = {"conditions": {"source": "prognoza siatkowa", "date": "2026-12-06", "wind_kmh": 55.0, "wind_from": 270, "isi": 9.1},
       "features": [{"id": 1, "kind": "strefa", "label": "strefa zagrożenia", "geom": ZONE,
                     "analysis": {"ha": 40.0, "population": 120, "buildings": 30, "objects": [{"label": "szkoła", "name": "SP Wdzydze"}],
                                  "roads": [{"name": "DW214", "label": "droga"}]}}],
       "spread": [{"type": "Feature", "geometry": ZONE, "properties": {"hours": 1, "exposure": {"ha": 5, "population": 0,
                                                                                                    "buildings": 0, "objects": []}}}],
       "spread_model": "siatka", "spread_note": "Poglądowo: siatka 30 m…",
       "warnings": [{"code": "spread1", "level": "critical", "text": "W ciągu 1 h ogień może dojść do zabudowy."}],
       "water": [{"id": "hyd:1", "kind": "hydrant", "lat": 54.001, "lon": 17.901, "m": 150}], "seveso": [], "hazmat": None,
       "terrain": {"available": True, "graph": "koscierzyna", "computed_at": "2026-12-06T10:05", "assumptions": {"prep_min": 30},
                   "approach": {"routes": [{"unit_name": "JRG", "eta_min": 14.2, "geometry": {"type": "LineString",
                                                                                         "coordinates": [[18.5, 54.3], [17.9, 54.0]]},
                                            "streets": [{"name": "DW214", "named": True}]}]},
                   "sites": {"sd": [{"lat": 54.004, "lon": 17.905, "rank": 1, "dist_m": 500, "drive_min": 1.0, "why": ["widok"]}],
                             "pps": []}, "evacuation": {}}}


@pytest.fixture
def plan(monkeypatch):
    monkeypatch.setattr(I.db, "query_rows", lambda sql, p=None: [{"s": True}])
    from pozoga import objects_psp
    monkeypatch.setattr(objects_psp, "near", lambda lat, lon, km, limit=25: {
        "liczba": 1, "uwaga": objects_psp.NOTE, "obiekty": [{"lat": 54.002, "lon": 17.902, "kategoria": "ludzie",
                                                              "nazwa_rodzaju": "Szkoła", "nazwa": "SP Wdzydze", "zrodlo": "OSM"}]})
    monkeypatch.setattr(I, "_decisions", lambda iid: [])
    return I.build(7, detail=INC, tac=TAC)


def test_sections_and_labels(plan):
    for k in ("recon", "conditions", "hazards", "forces", "people", "water", "terrain", "actions"):
        assert plan[k]["basis"], k
    labels = {l["label"] for l in plan["limits"]}
    assert {"ćwiczenie", "dane przykładowe", "założenie", "dane niekompletne"} <= labels
    spread = [b for b in plan["hazards"]["basis"] if b["zrodlo"].startswith("model rozprzestrzeniania")]
    assert spread and spread[0]["typ"] == "założenie"
    assert plan["forces"]["basis"][0]["zrodlo"].startswith("Ramowe wytyczne") and plan["forces"]["missing"] == ["1 GBA"]


def test_actions_from_dictionary(plan):
    items = plan["actions"]["items"]
    assert [a["code"] for a in items] == ["10", "1", "29"] and items[0]["done"] and not items[1]["done"]
    assert items[0]["text"].startswith("Zabezpieczenie miejsca")


def test_summary_and_map(plan):
    s = plan["summary"]
    assert len(s) == 3 and "pożar lasu" in s[0] and "wiatr 55 km/h" in s[1] and "ok. 120 osób" in s[1]
    assert s[2] == "Najważniejsza decyzja: dysponowanie brakujących sił (1 GBA)."
    ts = [f["properties"]["t"] for f in plan["map"]["features"]["features"]]
    assert ts[0] == "incident" and {"zone", "spread", "water", "obj", "route", "sd"} <= set(ts)
    lon0, lat0, lon1, lat1 = plan["map"]["bbox"]
    assert lon1 < 18.0          # długa trasa dojazdu nie rozciąga kadru — kadr na miejsce zdarzenia


def test_closed_incident_summary(monkeypatch, plan):
    p = I.build(7, detail={**INC, "status": "zakończone"}, tac=TAC)
    assert p["summary"][2].startswith("Zdarzenie zakończone")
