"""Mapa taktyczna: warunki z prognozy i z meldunku, elipsy 1/3/6 h z ekspozycją, rysunek (walidacja, obszar konta,
dziennik), analiza strefy, ostrzeżenie AI jako propozycja wpisu. Na prawdziwych warstwach siatki/infrastruktury —
bez nich pomijane."""
from __future__ import annotations

import pytest

from pozoga import db, tactical
from pozoga.ai import observer, proposals, store

from test_live import PW, _client, ldb  # noqa: F401 — fixture

WDZYDZE = (54.02, 17.93)
BOX = {"type": "Polygon", "coordinates": [[[17.90, 54.00], [17.97, 54.00], [17.97, 54.04], [17.90, 54.04]]]}


@pytest.fixture()
def tdb(ldb, monkeypatch):
    if not db.query_rows("SELECT 1 FROM public.grid_cell WHERE population > 0 LIMIT 1"):
        pytest.skip("brak siatki z ludnością")
    monkeypatch.setattr(store, "_DONE", False)
    monkeypatch.setattr(tactical, "_DONE", False)
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    yield


def _fire(c):
    r = c.post("/api/live/incidents", json={"kind": "pozar_lasu", "lat": WDZYDZE[0], "lon": WDZYDZE[1], "note": "Pożar lasu",
                                            "mode": "exercise"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_spread_conditions_and_warning(tdb):
    a = _client("dyz")
    iid = _fire(a)
    t = a.get(f"/api/live/incidents/{iid}/tactical").json()
    assert t["conditions"]["source"] == "prognoza siatkowa" and t["conditions"]["landcover"].startswith("las")
    assert [f["properties"]["hours"] for f in t["spread"]] == [1, 3, 6]
    areas = [f["properties"]["exposure"]["ha"] for f in t["spread"]]
    assert areas == sorted(areas)
    # silny wiatr z meldunku → większe elipsy, zabudowa w zasięgu 3 h → ostrzeżenie
    r = a.post(f"/api/live/incidents/{iid}/conditions", json={"wind_kmh": 35, "wind_from": 250, "isi": 14, "note": "KDR"})
    assert r.status_code == 200, r.text
    t2 = r.json()
    assert t2["conditions"]["override"] and t2["conditions"]["wind_kmh"] == 35
    assert t2["spread"][1]["properties"]["exposure"]["ha"] > areas[1]
    assert any(w["code"].startswith("spread") for w in t2["warnings"])
    observer.run()
    # wpis to czynność niskiego ryzyka — rój (agent Taktyka) wykonuje ją sam, z możliwością cofnięcia
    q = "SELECT * FROM ai_proposal WHERE incident_id = %s AND source = 'mapa taktyczna'"
    ps = db.query_rows(q, (iid,))
    assert len(ps) == 1 and ps[0]["kind"] == "wpis" and "ogień może dojść" in ps[0]["params"]["text"]
    assert ps[0]["auto"] and ps[0]["status"] == "przyjęta" and ps[0]["agent"] == "taktyka"
    observer.run()   # bez zmian warunków — bez duplikatu
    assert len(db.query_rows(q, (iid,))) == 1
    d = a.get(f"/api/live/incidents/{iid}").json()
    w = [l for l in d["log"] if l["text"].startswith("Ostrzeżenie:")]
    assert w and w[0]["author_kind"] == "ai" and not w[0].get("retracted_at")
    assert any("Warunki z miejsca akcji" in l["text"] for l in d["log"])
    # powrót do prognozy
    t3 = a.post(f"/api/live/incidents/{iid}/conditions", json={}).json()
    assert t3["conditions"]["override"] is None


def test_features_and_zone(tdb):
    a, krk, obs = _client("dyz"), _client("krk"), _client("obs")
    iid = _fire(a)
    r = a.post(f"/api/live/incidents/{iid}/features", json={"kind": "strefa", "geom": BOX, "label": "A"})
    assert r.status_code == 200, r.text
    f = next(x for x in r.json()["features"] if x["kind"] == "strefa")
    assert f["analysis"]["population"] > 0 and f["analysis"]["buildings"] > 0 and f["analysis"]["ha"] > 100
    pps = a.post(f"/api/live/incidents/{iid}/features", json={"kind": "pps", "geom": {"type": "Point", "coordinates": [17.95, 54.03]}})
    assert pps.status_code == 200
    # walidacja geometrii i rodzaju
    assert a.post(f"/api/live/incidents/{iid}/features", json={"kind": "pps", "geom": BOX}).status_code == 400
    assert a.post(f"/api/live/incidents/{iid}/features", json={"kind": "xx", "geom": BOX}).status_code == 400
    assert a.post(f"/api/live/incidents/{iid}/features", json={"kind": "linia", "geom": {"type": "LineString",
                                                                                         "coordinates": [[17.9, 54.0]]}}).status_code == 400
    assert a.post(f"/api/live/incidents/{iid}/features", json={"kind": "sd", "geom": {"type": "Point",
                                                                                      "coordinates": [2.0, 41.0]}}).status_code == 400
    # obszar konta i rola
    assert krk.post(f"/api/live/incidents/{iid}/features", json={"kind": "pps", "geom": {"type": "Point",
                                                                                         "coordinates": [17.95, 54.03]}}).status_code == 403
    assert obs.delete(f"/api/live/incidents/{iid}/features/{f['id']}").status_code == 403
    # usunięcie
    t = a.delete(f"/api/live/incidents/{iid}/features/{f['id']}").json()
    assert [x["kind"] for x in t["features"]] == ["pps"]
    assert a.delete(f"/api/live/incidents/{iid}/features/{f['id']}").status_code == 404
    log = [l["text"] for l in a.get(f"/api/live/incidents/{iid}").json()["log"]]
    assert any("dodano strefa zagrożenia „A”" in x for x in log) and any("usunięto strefa" in x for x in log)
    assert db.query_rows("SELECT count(*) n FROM audit_log WHERE action LIKE 'tactical_%'")[0]["n"] >= 3


def test_tactical_no_spread_for_other_kinds(tdb):
    a = _client("dyz")
    r = a.post("/api/live/incidents", json={"kind": "mz_drogowe", "lat": WDZYDZE[0], "lon": WDZYDZE[1], "mode": "exercise"})
    t = a.get(f"/api/live/incidents/{r.json()['id']}/tactical").json()
    assert t["spread"] == [] and isinstance(t["water"], list)
