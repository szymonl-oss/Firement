"""Pulpit obszaru (api/area.py): hierarchia szczebli, zakres rekomendacji, agregaty."""
from datetime import date

import h3
import pytest

from pozoga.api import area as A


@pytest.fixture
def fake_hierarchy(monkeypatch):
    """Dwie komendy w jednym województwie; gmina g1 w dwóch komórkach, g3 mała (bez komórki)."""
    c1, c2, c3 = (h3.latlng_to_cell(50.0, 17.0 + 0.1 * i, 6) for i in range(3))
    grid = [
        {"h3": c1, "woj_id": "woj:02", "kppsp_id": "kppsp:1", "gmi_id": "gmi:0000011"},
        {"h3": c2, "woj_id": "woj:02", "kppsp_id": "kppsp:1", "gmi_id": "gmi:0000011"},
        {"h3": c3, "woj_id": "woj:02", "kppsp_id": "kppsp:2", "gmi_id": "gmi:0000022"},
    ]
    lat3, lon3 = h3.cell_to_latlng(c2)
    units = [
        {"id": "woj:02", "level": "woj", "name": "dolnośląskie", "lat": 50.0, "lon": 17.1},
        {"id": "kppsp:1", "level": "kppsp", "name": "Komenda Powiatowa Państwowej Straży Pożarnej w Kłodzku", "lat": 50.0, "lon": 17.0},
        {"id": "kppsp:2", "level": "kppsp", "name": "Komenda Miejska Państwowej Straży Pożarnej we Wrocławiu", "lat": 50.0, "lon": 17.2},
        {"id": "gmi:0000011", "level": "gmi", "name": "Kłodzko", "lat": 50.0, "lon": 17.0},
        {"id": "gmi:0000022", "level": "gmi", "name": "Wrocław", "lat": 50.0, "lon": 17.2},
        {"id": "gmi:0000031", "level": "gmi", "name": "Małe Miasteczko", "lat": lat3, "lon": lon3},
    ]

    def q(sql, params=None):
        return grid if "FROM grid_cell" in sql else units
    monkeypatch.setattr(A.db, "query_rows", q)
    A._H.clear()
    yield {"c1": c1, "c2": c2, "c3": c3}
    A._H.clear()


def test_hierarchy_parents_children_and_small_gmina(fake_hierarchy):
    H = A.hierarchy()
    assert H["parent"]["kppsp:1"] == "woj:02" and H["parent"]["woj:02"] == "pl"
    assert H["parent"]["gmi:0000011"] == "kppsp:1"
    # mała gmina bez środka komórki: komórka jej punktu, rodzic z tej komórki, oznaczona jako przybliżona
    assert H["cells"]["gmi:0000031"] == [fake_hierarchy["c2"]] and "gmi:0000031" in H["approx"]
    assert H["parent"]["gmi:0000031"] == "kppsp:1"
    assert sorted(H["children"]["kppsp:1"]) == ["gmi:0000011", "gmi:0000031"]
    assert sorted(H["children"]["pl"]) == ["woj:02"]


def test_unit_chain_and_names(fake_hierarchy):
    u = A.unit("gmi:0000011")
    assert [p["id"] for p in u["parents"]] == ["pl", "woj:02", "kppsp:1"]
    assert u["parents"][2]["short"] == "KP PSP w Kłodzku" and u["type"] == "gmina miejska"
    assert A.unit("kppsp:2")["short"] == "KM PSP we Wrocławiu"
    assert A.unit("pl")["level"] == "pl" and len(A.unit("pl")["cells"]) == 3
    assert A.ancestors("gmi:0000011") == ["kppsp:1", "woj:02"]
    with pytest.raises(Exception):
        A.unit("gmi:nie-ma")


def test_at_cell(fake_hierarchy):
    r = A.at_cell(fake_hierarchy["c3"])
    assert [x["id"] for x in r] == ["gmi:0000022", "kppsp:2", "woj:02"]
    assert r[1]["short"] == "KM PSP we Wrocławiu"
    with pytest.raises(Exception):
        A.at_cell("86000000fffffff")


def test_static_paths_for_areas():
    """Musi odpowiadać staticPath() w web/src/api.ts — bez dwukropków w nazwach plików."""
    from pozoga.export_static import static_path
    assert static_path("/api/area/kppsp:1331814") == "area/kppsp_1331814.json"
    assert static_path("/api/area/woj:02/children?scenario=orkan") == "area/woj_02/children__scenario-orkan.json"
    assert static_path("/api/delta/briefing?scenario=orkan&scope=woj:02") == "delta/briefing__scenario-orkan_scope-woj_02.json"


def test_when_labels():
    d0 = date(2026, 12, 2)
    assert [A._when(date(2026, 12, 2 + k), d0) for k in range(4)] == ["dziś", "jutro", "pojutrze", "05.12"]
    assert A._when(None, d0) == ""


def test_area_search(fake_hierarchy):
    r = A.search_areas(q="kłodzk")
    assert [x["id"] for x in r] == ["kppsp:1", "gmi:0000011"]          # wyższy szczebel pierwszy
    assert r[1]["parents"] == ["KP PSP w Kłodzku", "woj. dolnośląskie"]
    assert all(x["level"] == "gmi" for x in A.search_areas(level="gmi"))


# ------------------------------------------------------------------ integracja z bazą (pomijane bez danych)
def _db_ready() -> bool:
    try:
        from pozoga import db
        return db.query_rows("SELECT count(*) n FROM grid_cell")[0]["n"] > 0 and \
            db.query_rows("SELECT count(*) n FROM delta_reco")[0]["n"] > 0
    except Exception:  # noqa: BLE001
        return False


db_only = pytest.mark.skipif(not _db_ready(), reason="brak bazy z danymi Delty")


@pytest.fixture
def real():
    A._H.clear()
    from pozoga.api.delta import _issued
    yield _issued("")
    A._H.clear()


@db_only
def test_country_children_and_status_consistency(real):
    kids = A.build_children("pl", "", real)
    assert len(kids) == 16 and all(k["level"] == "woj" for k in kids)
    assert [k["level_max"] for k in kids] == sorted((k["level_max"] for k in kids), reverse=True)
    pl = A.build("pl", "", real)
    assert pl["status"]["level"] == max(max(k["level_max"] for k in kids), 1)


@db_only
def test_recommendation_scope_nesting(real):
    allr = {r["id"] for r in A.scoped_recommendations("pl", "", real, 1000)}
    for woj in A.hierarchy()["children"]["pl"]:
        wr = A.scoped_recommendations(woj, "", real, 1000)
        assert {r["id"] for r in wr} <= allr
        for kp in A.hierarchy()["children"].get(woj, [])[:5]:
            kr = A.scoped_recommendations(kp, "", real, 1000)
            # komenda: własne + z poziomu województwa obejmujące komendę
            assert all(r["area_id"] == kp or r.get("scope_from") == "województwo" for r in kr)
            for g in A.hierarchy()["children"].get(kp, [])[:3]:
                gr = A.scoped_recommendations(g, "", real, 1000)
                assert {r["id"] for r in gr} <= {r["id"] for r in kr} | allr
                cells = set(A.unit(g)["cells"])
                assert all(cells & set(r.get("cells", [])) for r in gr)


@db_only
def test_exercise_does_not_leak_into_live(real):
    from pozoga.api.delta import _issued
    live = {r["id"] for r in A.scoped_recommendations("pl", "", real, 1000)}
    ex = {r["id"] for r in A.scoped_recommendations("pl", "orkan", _issued("orkan"), 1000)}
    assert not (live & ex)
