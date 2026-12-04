"""Substancje niebezpieczne (Kemler, UN, strefy od KDR z wiatrem), sektory poszukiwań i lista działań (pkt 16).
Część bez bazy (dekoder, geometria) i część na prawdziwych warstwach siatki/infrastruktury (bez nich pomijana)."""
from __future__ import annotations

import math

import pytest

from pozoga import hazmat, search
from pozoga.ai import observer

from test_live import KOSCIERZYNA, _client, ldb  # noqa: F401 — fixture
from test_tactical import tdb  # noqa: F401 — fixture


# ------------------------------------------------------------------ bez bazy
@pytest.mark.parametrize("code,valid,frag", [
    ("33", True, "zapalność materiałów ciekłych"), ("30", True, "brak zagrożenia dodatkowego"),
    ("268", True, "dodatkowo: działanie żrące"), ("X423", True, "reaguje niebezpiecznie z wodą"),
    ("886", True, "żrące — nasilone; dodatkowo: działanie trujące"), ("22", True, "schłodzony"),
    ("90", True, "klasa 9"), ("539", True, "samorzutną"),
    ("03", False, "pierwsza cyfra"), ("300", False, "zero tylko"), ("2", False, "2–3 cyfry"), ("X", False, "2–3 cyfry"),
])
def test_kemler(code, valid, frag):
    k = hazmat.kemler(code)
    assert k["valid"] is valid and frag in k["text"]
    assert k["water"] is (valid and code.startswith("X"))


def test_un_info():
    assert hazmat.un_info("1203")["kemler"] == "33" and hazmat.un_info("1016")["source"].startswith("Zasady")
    assert hazmat.un_info("2222") == {"un": "2222", "name": None}       # spoza listy — bez nazwy z niezweryfikowanej bazy
    assert hazmat.un_info("") is None
    with pytest.raises(ValueError):
        hazmat.un_info("12a4")


def _dist(lat, lon, p):
    return math.hypot((p[1] - lat) * 111320, (p[0] - lon) * 111320 * math.cos(math.radians(lat)))


def test_zones_geometry():
    lat, lon = KOSCIERZYNA
    c = hazmat.circle(lat, lon, 500)["coordinates"][0]
    assert c[0] == c[-1] and all(abs(_dist(lat, lon, p) - 500) < 2 for p in c)
    # wiatr z zachodu (270°) → sektor ewakuacji na wschód (90°)
    w = hazmat.wedge(lat, lon, 2000, 90, 60)["coordinates"][0]
    arc = w[1:-1]
    assert all(p[0] > lon for p in arc) and all(abs(_dist(lat, lon, p) - 2000) < 5 for p in arc)
    assert hazmat.wedge(lat, lon, 100, 0, 360)["coordinates"][0][0] != [lon, lat]     # 360° = okrąg


def test_search_sectors_geometry():
    lat, lon = KOSCIERZYNA
    rings = search.sectors(lat, lon, 1500, "pierscienie", 3)
    assert [x[0] for x in rings][:3] == ["A", "B-N", "B-E"] and len(rings) == 1 + 4 * 2
    area = sum(search._area(g) for _, g in rings)
    assert abs(area - math.pi * 1500 ** 2) / (math.pi * 1500 ** 2) < 0.02         # pierścienie pokrywają koło
    grid = search.sectors(lat, lon, 1000, "siatka", cell_m=500)
    assert len(grid) == 16 and grid[0][0] == "A1" and grid[-1][0] == "D4"
    assert abs(search._area(grid[0][1]) - 500 ** 2) < 500
    with pytest.raises(ValueError):
        search.sectors(lat, lon, 5000, "siatka", cell_m=100)                     # za dużo sektorów
    with pytest.raises(ValueError):
        search.sectors(lat, lon, 10, "pierscienie")
    feats = [{"kind": "sektor_p", "label": l, "geom": g, "props": {"status": "przeszukany" if l == "A" else "nieprzeszukany",
                                                                    "pct": 100 if l == "A" else 0, "team": None}} for l, g in rings]
    s = search.summary(feats)
    assert s["n"] == 9 and s["by_status"]["przeszukany"] == 1 and 9 <= s["pct"] <= 13 and "A" not in s["unassigned"]


# ------------------------------------------------------------------ API na warstwach
def test_hazmat_zones_and_evacuation(tdb):
    a = _client("dyz")
    r = a.post("/api/live/incidents", json={"kind": "mz_drogowe", "lat": KOSCIERZYNA[0], "lon": KOSCIERZYNA[1],
                                            "note": "Cysterna, wyciek", "mode": "exercise"})
    iid = r.json()["id"]
    a.post(f"/api/live/incidents/{iid}/conditions", json={"wind_kmh": 20, "wind_from": 270})
    assert a.post(f"/api/live/incidents/{iid}/hazmat", json={"un": "1203", "kemler": "3a"}).status_code == 400
    assert a.post(f"/api/live/incidents/{iid}/hazmat", json={"un": "1203", "zone_m": 900, "evac_m": 300}).status_code == 400
    assert a.post(f"/api/live/incidents/{iid}/hazmat", json={"un": "1203", "smell": "x"}).status_code == 422
    r = a.post(f"/api/live/incidents/{iid}/hazmat", json={"un": "1203", "zone_m": 300, "evac_m": 2500, "sector_deg": 60})
    assert r.status_code == 200, r.text
    hz = r.json()["hazmat"]
    assert hz["kemler"] == "33" and hz["adr_class"] == "3" and hz["name"] == "benzyna"            # uzupełnione z listy
    zone, evac = hz["zones"]
    assert zone["kind"] == "hz_zone" and evac["kind"] == "hz_evac" and evac["toward"] == 90
    assert evac["analysis"]["ha"] > zone["analysis"]["ha"] and evac["analysis"]["population"] > 0
    d = a.get(f"/api/live/incidents/{iid}").json()
    assert any(l["text"].startswith("Substancja niebezpieczna: UN 1203, benzyna") for l in d["log"])
    assert "subst" in d["ewid"]["auto"]["circ"]                                    # okoliczność dla wytycznych
    assert a.get(f"/api/live/incidents/{iid}/report").json()["values"]["p20_un"] == "1203"
    objs = [o for z in hz["zones"] for o in z["analysis"]["objects"] if o["kind"] in hazmat.EVAC_KINDS]
    observer.run()
    ps = [p for p in a.get(f"/api/ai/proposals?incident_id={iid}").json() if p["kind"] == "ewakuacja_strefy"]
    if objs:
        assert ps and ps[0]["source"] == "hazmat" and all(o["label"] in ("szkoła", "szpital", "DPS", "przedszkole", "pogotowie")
                                                           for o in ps[0]["params"]["objects"])
        assert a.post(f"/api/ai/proposals/{ps[0]['id']}/decide", json={"accept": True}).status_code == 200
        d = a.get(f"/api/live/incidents/{iid}").json()
        assert any(l["text"].startswith("Polecenie: ewakuacja obiektów") for l in d["log"])
        observer.run()   # obiekty z poleceniem — bez nowej propozycji dla tej samej strefy
        left = [p for p in a.get(f"/api/ai/proposals?incident_id={iid}").json()
                if p["kind"] == "ewakuacja_strefy" and p["status"] == "oczekuje" and p["params"]["zone"] == ps[0]["params"]["zone"]]
        assert not left
    else:
        assert not ps
    # usunięcie
    t = a.post(f"/api/live/incidents/{iid}/hazmat", json={}).json()
    assert t["hazmat"] is None
    assert a.get("/api/live/hazmat/meta").json()["un"]["1017"]["kemler"] == "265"


def test_search_sectors_and_actions(tdb):
    a, obs = _client("dyz"), _client("obs")
    r = a.post("/api/live/incidents", json={"kind": "poszukiwania", "lat": KOSCIERZYNA[0], "lon": KOSCIERZYNA[1],
                                            "note": "Zaginiony grzybiarz", "mode": "exercise"})
    iid = r.json()["id"]
    lkp = {"type": "Point", "coordinates": [17.99, 54.13]}
    assert a.post(f"/api/live/incidents/{iid}/features", json={"kind": "lkp", "geom": lkp}).status_code == 200
    t = a.post(f"/api/live/incidents/{iid}/search", json={"radius_m": 1200, "rings": 2}).json()
    secs = [f for f in t["features"] if f["kind"] == "sektor_p"]
    assert len(secs) == 5 and t["search"]["n"] == 5 and t["search"]["pct"] == 0
    a_ = next(f for f in secs if f["label"] == "A")
    assert abs(a_["geom"]["coordinates"][0][0][0] - 17.99) < 0.01                    # wokół LKP, nie miejsca zgłoszenia
    assert a.post(f"/api/live/incidents/{iid}/sectors/{a_['id']}", json={"status": "zły"}).status_code == 400
    assert obs.post(f"/api/live/incidents/{iid}/sectors/{a_['id']}", json={"pct": 50}).status_code == 403
    t = a.post(f"/api/live/incidents/{iid}/sectors/{a_['id']}", json={"team": "OSP Wąglikowice + pies", "pct": 100}).json()
    s = next(f for f in t["features"] if f["id"] == a_["id"])
    assert s["props"] == {"status": "przeszukany", "team": "OSP Wąglikowice + pies", "pct": 100}
    assert 20 <= t["search"]["pct"] <= 30 and "A" not in t["search"]["unassigned"]
    t = a.post(f"/api/live/incidents/{iid}/search", json={"radius_m": 1000, "mode": "siatka", "cell_m": 500, "replace": True}).json()
    assert t["search"]["n"] == 16
    # lista działań → oś czasu i pkt 16 IzZ
    d = a.get(f"/api/live/incidents/{iid}").json()
    assert d["actions"]["suggested"][0] == "44" and d["actions"]["special"]["groups"] == ["SGPR"]
    assert a.post(f"/api/live/incidents/{iid}/actions", json={"code": "99"}).status_code == 400
    a.post(f"/api/live/incidents/{iid}/actions", json={"code": "44"})
    d = a.post(f"/api/live/incidents/{iid}/actions", json={"code": "10"}).json()
    assert [x["code"] for x in d["actions"]["done"]] == ["44", "10"]
    assert any(l["text"] == "Działanie (pkt 16) 44. Poszukiwanie osób zaginionych" for l in d["log"])
    d = a.post(f"/api/live/incidents/{iid}/actions", json={"code": "10", "on": False}).json()
    assert [x["code"] for x in d["actions"]["done"]] == ["44"]
    rep = a.get(f"/api/live/incidents/{iid}/report").json()
    assert rep["values"]["p16_dzialania"] == ["44"] and rep["origin"]["p16_dzialania"] == "z listy działań"
    # wpis ręczny w IzZ ma pierwszeństwo
    rep = a.post(f"/api/live/incidents/{iid}/report", json={"fields": {"p16_dzialania": ["44", "9"]}}).json()
    assert rep["values"]["p16_dzialania"] == ["44", "9"]


def test_web_copy_identical():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    assert (root / "backend/pozoga/data/hazmat.json").read_text() == (root / "web/src/live/data/hazmat.json").read_text()
