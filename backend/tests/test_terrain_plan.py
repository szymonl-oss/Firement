"""Plan terenowy: ewakuacja (przydział z pojemnością, kolizje z dojazdem), miejsce SD/PPS (wykluczenia, wzniesienie),
propozycje (przyjęcie → obiekt na mapie). Grafy syntetyczne; propozycje na bazie testowej (bez niej pomijane)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from pozoga.routing import command_site, evacuation
from pozoga.routing.route import Router

from test_routing import grid


def _poi(rows):
    return pd.DataFrame(rows, columns=["id", "kind", "label", "name", "lon", "lat", "area_m2"])


def _circle(lon, lat, r_deg, n=24):
    return {"type": "Polygon", "coordinates": [[[lon + r_deg * 1.6 * math.cos(2 * math.pi * k / n),
                                                lat + r_deg * math.sin(2 * math.pi * k / n)] for k in range(n + 1)]]}


@pytest.fixture()
def evac_world(monkeypatch):
    d = 0.002
    r = Router(grid(12, d=d), "test")
    c = (19.0 + 5 * d, 52.0 + 5 * d)
    zone = _circle(c[0], c[1], 0.003)
    src = [{"id": f"s{k}", "pop": 40, "buildings": 10, "lon": c[0] + dx, "lat": c[1] + dy}
           for k, (dx, dy) in enumerate([(0, 0), (d, 0), (0, d)])]
    poi = _poi([(1, "zbiorka", "remiza", "Mała", 19.0, 52.0, 100.0),            # 100 m² / 2 m² na os. = 50 miejsc
                (2, "zbiorka", "szkoła", "Duża", 19.0 + 11 * d, 52.0 + 11 * d, 1000.0),
                (3, "zbiorka", "szkoła", "W strefie", c[0], c[1] + d, 5000.0)])  # w strefie — odrzucona
    monkeypatch.setattr(evacuation, "sources", lambda zone: [dict(s) for s in src])
    monkeypatch.setattr(evacuation, "_poi", lambda router: poi)
    return r, zone, c


def test_evacuation_capacity_and_assumptions(evac_world):
    r, zone, c = evac_world
    ev = evacuation.plan(r, zone, "strefa testowa", c, None, [], [], [])
    assert ev["population"] == 120 and ev["unreached"] == 0
    names = {g["shelter"]["name"]: g for g in ev["groups"]}
    assert "W strefie" not in names
    assert sum(g["pop"] for g in ev["groups"]) == 120
    assert all(not g["over_capacity"] for g in ev["groups"])          # mała (50) nie dostaje 120 osób
    assert names["Mała"]["pop"] <= 50 and names["Duża"]["pop"] >= 70
    for g in ev["groups"]:
        lo, hi = g["clearance_min"]
        assert ev["assumptions"]["prep_min"] * 0.67 <= lo < hi
    assert ev["corridors"]["features"] and all(f["properties"]["pop"] > 0 for f in ev["corridors"]["features"])


def test_evacuation_conflict_with_approach(evac_world):
    r, zone, c = evac_world
    all_edges = list(range(len(r.g["e_u"])))
    ev = evacuation.plan(r, zone, "strefa", c, None, [], [], [{"unit_id": "u1", "unit_name": "GBA 1", "edges": all_edges}])
    assert ev["conflicts"] and ev["conflicts"][0]["unit_id"] == "u1" and "pod prąd ewakuacji" in ev["conflicts"][0]["text"]


def test_command_site_upwind_and_high_ground():
    d = 0.003
    r = Router(grid(30, d=d), "test")
    lon0, lat0 = 19.0 + 15 * d, 52.0 + 15 * d
    hill = (lon0 - 0.012, lat0)                    # ~820 m na zachód (pod wiatr przy wietrze z 270°)

    def elev(lons, lats):
        dx = (np.asarray(lons) - hill[0]) * 68_500
        dy = (np.asarray(lats) - hill[1]) * 111_000
        return 100 + 30 * np.exp(-(dx ** 2 + dy ** 2) / 300 ** 2)

    inc = {"lon": lon0, "lat": lat0, "kind": "pozar_lasu"}
    out = command_site.suggest(r, inc, {"wind_from": 270}, [], [], {"routes": []}, None, _poi([]), elev)
    assert len(out["sd"]) == 3 and len(out["pps"]) >= 1
    for o in out["sd"] + out["pps"]:
        brg = (math.degrees(math.atan2((o["lon"] - lon0) * 68_500, (o["lat"] - lat0) * 111_000)) + 360) % 360
        assert abs((brg - 90 + 180) % 360 - 180) > 45 or o["dist_m"] < 150     # nic w sektorze z wiatrem (na wschód)
    for o in out["sd"]:
        assert command_site.SD_RING_M[0] - 80 <= o["dist_m"] <= command_site.SD_RING_M[1] + 80
    best = out["sd"][0]
    assert math.hypot((best["lon"] - hill[0]) * 68_500, (best["lat"] - hill[1]) * 111_000) < 450
    assert best["rel_m"] > 10 and any("względem miejsca zdarzenia" in w for w in best["why"])
    for o in out["pps"]:
        assert command_site.PPS_RING_M[0] - 120 <= o["dist_m"] <= command_site.PPS_RING_M[1] + 120


def test_plan_via_names():
    from pozoga.routing import plan
    st = [{"name": "droga bez nazwy", "m": 900, "named": False}, {"name": "Lipowa", "m": 120, "named": True},
          {"name": "Kościerska (235)", "m": 2400, "named": True}, {"name": "Kościerska (235)", "m": 300, "named": True}]
    assert plan.via(st) == ["Kościerska (235)"]
    assert plan.via([{"name": "droga lokalna", "m": 500, "named": False}]) == ["drogami lokalnymi"]
    # najdłuższe odcinki, w kolejności przejazdu (krótkie ulice miasta startu nie wypierają drogi krajowej)
    st2 = [{"name": "Wybickiego", "m": 400}, {"name": "Przemysłowa", "m": 600}, {"name": "Zamkowa", "m": 300},
           {"name": "droga nr 20", "m": 25000}, {"name": "Kościerska (235)", "m": 9000}]
    assert plan.via(st2) == ["Przemysłowa", "droga nr 20", "Kościerska (235)"]


# ------------------------------------------------------------------ propozycje (baza testowa)
from test_live import ldb  # noqa: E402,F401 — fixture
from test_tactical import tdb  # noqa: E402,F401 — fixture

EV_T = {"sources": [{"zrodlo": "test", "metoda": "propozycja testowa"}]}   # jawna podstawa (kontrakt „Na podstawie”)


def test_site_proposal_accept_creates_feature(tdb):
    from pozoga import live, tactical
    from pozoga.ai import proposals
    from pozoga.routing import plan
    plan._register()
    inc = live.create(None, "pozar_lasu", 54.088, 17.8, mode="exercise")
    opts = [{"rank": k, "lon": 17.79 + k * 0.001, "lat": 54.09, "score": 5.0 - k, "why": [f"powód {k}"]} for k in (1, 2, 3)]
    p = proposals.create("miejsce_sd", {"incident_id": inc["id"], "option": 1, "options": opts}, "test",
                         incident_id=inc["id"], source="dowodzenie", dedup=f"t:sd:{inc['id']}", evidence=EV_T)
    assert p and "Stanowisko dowodzenia" in p["title"]
    r = proposals.decide(p["id"], None, True, params={"option": 2})
    assert r["status"] == "przyjęta"
    sd = [f for f in tactical.features(inc["id"]) if f["kind"] == "sd"]
    assert len(sd) == 1 and abs(sd[0]["geom"]["coordinates"][0] - 17.792) < 1e-9 and "wariant 2" in sd[0]["label"]
    # kolejna propozycja SD dla tego zdarzenia jest zbędna (SD już wyznaczone)
    assert proposals.create("miejsce_sd", {"incident_id": inc["id"], "option": 1, "options": opts}, "test",
                            incident_id=inc["id"], dedup=f"t:sd2:{inc['id']}", evidence=EV_T) is None


def test_evacuation_proposal_accept(tdb):
    from pozoga import live, tactical
    from pozoga.ai import proposals
    from pozoga.routing import plan
    plan._register()
    inc = live.create(None, "pozar_lasu", 54.088, 17.8, mode="exercise")
    line = {"type": "LineString", "coordinates": [[17.80, 54.088], [17.81, 54.09]]}
    params = {"incident_id": inc["id"], "zone_label": "strefa", "population": 55, "clearance_min": [24, 50], "conflicts": [],
              "groups": [{"shelter": {"label": "szkoła", "name": "SP Lipusz", "lon": 17.81, "lat": 54.09, "capacity": 300},
                          "pop": 55, "clearance_min": [24, 50], "streets": ["Lipowa"], "route": line}]}
    p = proposals.create("plan_ewakuacji", params, "test", incident_id=inc["id"], dedup=f"t:ew:{inc['id']}", evidence=EV_T)
    assert p and "SP Lipusz" in p["title"]
    proposals.decide(p["id"], None, True)
    kinds = sorted(f["kind"] for f in tactical.features(inc["id"]))
    assert kinds == ["ewakuacja", "zbiorka"]
