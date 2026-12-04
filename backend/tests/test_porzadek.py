"""Porządek informacji (etap Q): reguły ważności listy „Teraz”, stan źródeł, kopalnie, obrysy dużych obiektów."""
from __future__ import annotations

from datetime import date

import pytest
from shapely.geometry import Point, box

from pozoga import attention, sources
from pozoga.api.infra import shape_zoom
from pozoga.ingest.infra import KINDS, SECTORS, classify, crit, shape_cells, shape_samples


# ------------------------------------------------------------------ kopalnie i obrysy
def test_kopalnia_classify_and_crit():
    assert classify({"landuse": "quarry"}, "area") == ["kopalnia"]
    assert classify({"industrial": "mine"}, "area") == ["kopalnia"]
    assert classify({"man_made": "mineshaft"}, "node") == ["kopalnia"]
    assert classify({"man_made": "adit"}, "node") == ["kopalnia"]
    assert classify({"landuse": "quarry", "disused": "yes"}, "area") == []
    assert classify({"man_made": "mineshaft", "historic": "yes"}, "node") == []
    assert classify({"landuse": "industrial"}, "area") == []       # teren przemysłowy sam nie jest obiektem
    assert crit("kopalnia", {"industrial": "mine"}) == 3
    assert crit("kopalnia", {"resource": "lignite"}) == 3
    assert crit("kopalnia", {"resource": "sand"}) == 2
    assert KINDS["kopalnia"][1] == "górnictwo" and "górnictwo" in SECTORS


def test_shape_samples_inside_and_bounded():
    g = box(18.0, 54.0, 18.1, 54.05)
    pts = shape_samples(g, n=50)
    assert 10 <= len(pts) <= 50
    assert all(g.contains(Point(x, y)) for x, y in pts)
    ring = Point(18, 54).buffer(0.01).difference(Point(18, 54).buffer(0.00999))   # cienki pierścień: siatka chybia
    pts = shape_samples(ring, n=4)
    assert len(pts) >= 1 and all(ring.buffer(1e-9).contains(Point(x, y)) for x, y in pts)


def test_shape_cells_cover_large_lake():
    lake = box(17.85, 53.95, 18.05, 54.10)      # ~13 × 17 km: wiele komórek r6 (~36 km²)
    cells = shape_cells(lake)
    assert len(cells) >= 4
    small = box(18.0, 54.0, 18.001, 54.001)
    assert len(shape_cells(small)) == 1         # mały obiekt: komórka punktu reprezentatywnego


def test_shape_zoom_monotonic():
    assert shape_zoom(None, 52) is None and shape_zoom(0, 52) is None
    z_lake, z_airport, z_pond = shape_zoom(100, 52), shape_zoom(3, 52), shape_zoom(0.05, 52)
    assert z_lake < z_airport < z_pond
    assert 4 < z_lake < 7 and 9 < z_pond < 13


# ------------------------------------------------------------------ stan źródeł
def test_sources_classify():
    assert sources.classify(None, 60) == "brak"
    assert sources.classify(30, 60) == "aktualne"
    assert sources.classify(60, 60) == "aktualne"
    assert sources.classify(150, 60) == "opóźnione"
    assert sources.classify(181, 60) == "nieaktualne"


def test_sources_registry_layers_known():
    import re
    from pathlib import Path
    cat = (Path(__file__).parents[2] / "web/src/map/catalog.ts").read_text(encoding="utf-8")
    ids = set(re.findall(r'\{ id: "([a-z0-9_]+)", label', cat))
    for sid, (_n, _p, _sql, every, layers) in sources.SOURCES.items():
        assert every > 0
        assert set(layers) <= ids, (sid, set(layers) - ids)


# ------------------------------------------------------------------ reguły ważności
def test_tier_defaults():
    t = attention.T(1, 2, 3)
    assert t == {"kp": 1, "kw": 2, "kg": 3, "prewencja": 2, "analityk": 1}
    assert attention.T(3, 3, 3)["prewencja"] == 3


def _area(level="woj"):
    return {"issued": "2026-12-04", "area": {"level": level},
            "hazards": [
                {"hazard": "flood", "level": 4, "date": "2026-12-04", "name": "Powodzie", "level_name": "bardzo wysokie",
                 "when": "dziś", "reasons": ["wodowskaz X"], "people_3plus": 1200, "people_2plus": 3000},
                {"hazard": "wind", "level": 3, "date": "2026-12-06", "name": "Wichury", "level_name": "wysokie",
                 "when": "za 2 dni", "reasons": [], "people_3plus": 0, "people_2plus": 0},
                {"hazard": "heat", "level": 2, "date": "2026-12-05", "name": "Upał", "level_name": "umiarkowane",
                 "when": "jutro", "reasons": [], "people_3plus": 0, "people_2plus": 0}],
            "nowcast": [],
            "recommendations": {"open": 5, "top": [{"id": "r1", "title": "Podnieś gotowość", "level": 4, "status": "nowa"},
                                                   {"id": "r2", "title": "Sprawdź wały", "level": 3}]},
            "warnings": {"items": [{"event": "Burze", "level": 3, "n_areas": 4, "valid_to": "2026-12-05"},
                                   {"event": "Mgła", "level": 0, "n_areas": 1}]},
            "hydro": {"items": [{"id": "h1", "name": "Kłodzko", "river": "Nysa", "level": 4, "lat": 50.4, "lon": 16.6}]},
            "infra": {"total": 3, "crit3": 1, "by_sector": {"energetyka": 2, "woda": 1}}}


@pytest.fixture()
def fake(monkeypatch):
    from pozoga import daily, objects, readiness
    from pozoga.api import area as A
    monkeypatch.setattr(A, "area", lambda aid, scenario=None: _area())
    monkeypatch.setattr(sources, "status", lambda now=None: {"checked_at": "2026-12-04T10:00:00+00:00", "counts": {}, "sources": [
        {"id": "delta", "name": "Wydanie Delty", "provider": "silnik Delta", "at": None, "age_min": None, "every_min": 1800,
         "status": "brak", "layers": []},
        {"id": "radar", "name": "Radar", "provider": "IMGW-PIB", "at": "2026-12-04T08:00:00+00:00", "age_min": 120,
         "every_min": 30, "status": "nieaktualne", "layers": []},
        {"id": "gfm", "name": "GFM", "provider": "Copernicus", "at": None, "age_min": None, "every_min": 2880,
         "status": "brak", "layers": []}]})
    monkeypatch.setattr(readiness, "summary", lambda aid, today=None: {"units": [{"kind": "PSP", "n": 4, "ready": 1}],
                                                                       "broken": [1, 2], "overdue": [], "sample": True})
    monkeypatch.setattr(objects, "deadlines", lambda aid, today=None: {"findings": [], "planned": [], "days": 14})
    monkeypatch.setattr(daily, "summary", lambda aid, mode="real": {"report_up": [{"id": 7, "why": ["ofiara śmiertelna"]}]})


def test_attention_tiers(fake):
    d = attention.build("woj:22", today=date(2026, 12, 4))
    by = {x["id"]: x for x in d["items"]}
    assert by["hz:flood"]["tier"]["kp"] == 1 and by["hz:flood"]["tier"]["kg"] == 1       # ≥ 4 w 24 h — wszyscy działają
    assert by["hz:wind"]["tier"] == attention.T(2, 2, 3)                                # wysokie w 72 h — KG tło
    assert by["hz:heat"]["tier"]["kp"] == 3                                             # umiarkowane — tło
    assert by["rec:r1"]["tier"]["kw"] == 1 and by["rec:r2"]["tier"]["kg"] == 3
    assert by["rec:rest"]["title"].endswith("3")
    assert by["warn:0:Burze:3"]["tier"]["kg"] == 1
    assert by["warn:1:Mgła:0"]["title"].startswith("Informacja") and by["warn:1:Mgła:0"]["tier"]["kp"] == 3
    assert by["hydro:h1"]["tier"] == attention.T(1, 1, 2)
    assert by["infra:hot"]["tier"]["kp"] == 2
    assert by["ready:low"]["tier"]["kp"] == 1 and "przykładowe" in by["ready:low"]["source"]
    assert by["ready:broken"]["tier"]["kw"] == 3
    # źródła: brak wydania Delty (rdzeń) → obserwuj; radar opóźniony → tło; brak GFM (nie rdzeń) → pominięte
    assert by["src:delta"]["tier"]["kp"] == 2 and by["src:radar"]["tier"]["kp"] == 3 and "src:gfm" not in by
    assert by["src:radar"]["tier"]["analityk"] == 2
    assert d["report_up"] == [{"id": 7, "why": ["ofiara śmiertelna"]}]
    assert all(x["why"] for x in d["items"])                    # każda pozycja ma powód
    assert d["rules_version"] == attention.RULES_VERSION
