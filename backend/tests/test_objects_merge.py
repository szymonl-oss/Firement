"""Łączenie wpisów jednego obiektu z wielu źródeł: najbliższe pary, ten sam rodzaj/rodzina, ≤ 1 wpis na źródło."""
from __future__ import annotations

import json

import pandas as pd

from pozoga import objects_merge as M


def _df(rows):
    return pd.DataFrame(rows, columns=["fam", "src", "x", "y"])


def test_cluster_pairs_and_source_limit():
    df = _df([("szpital", "OSM", 0, 0), ("szpital", "BDOT10k", 30, 0), ("szpital", "OSM", 70, 0),
              ("szkola", "SIO", 0, 0), ("szpital", "NID", 1000, 0)])
    g = M.cluster(df, 150)
    assert g[0] == g[1]                 # najbliższa para OSM–BDOT10k
    assert g[2] != g[0]                 # drugi wpis OSM nie wchodzi do grupy z OSM
    assert g[3] != g[0]                 # inny rodzaj
    assert g[4] != g[0]                 # za daleko


def test_cluster_family():
    fam = M.FAMILY.get("drewniany_obiekt_sakralny")
    assert fam and fam == M.FAMILY.get("obiekt_sakralny")
    g = M.cluster(_df([(fam, "OSM", 0, 0), (fam, "NID", 40, 0)]), 150)
    assert g[0] == g[1]


def test_group_position_name_kind():
    rows = [
        {"id": "osm:1", "src": "OSM", "kind": "obiekt_sakralny", "name": "Kościół św. Jana", "osm": "way/1", "ref": None,
         "attrs": {}, "crit": 2, "lat": 54.0, "lon": 18.0, "isok": None, "t_psp": float("nan")},
        {"id": "nid:9", "src": "NID", "kind": "drewniany_obiekt_sakralny", "name": "kościół par. pw. św. Jana", "osm": None,
         "ref": "A-123", "attrs": {"drewniany": True, "pobrano": "2026-12-05"}, "crit": 3, "lat": 54.0003, "lon": 18.0002,
         "isok": 1, "t_psp": 9.5},
    ]
    o = M._group(rows, {"drewniany_obiekt_sakralny": "dziedzictwo"})
    assert o["kind"] == "drewniany_obiekt_sakralny" and o["kategoria"] == "dziedzictwo"
    assert o["lat"] == 54.0003                     # położenie z rejestru (adres PRG) przed OSM
    assert o["name"] == "kościół par. pw. św. Jana"
    assert o["sources"] == ["NID", "OSM"] and o["confirmed"] and o["crit"] == 3 and o["t_psp"] == 9.5
    mem = json.loads(o["members"])
    assert [m["zrodlo"] for m in mem] == ["NID", "OSM"] and mem[0]["dane_z"] == "2026-12-05"


def test_kat_from_floors():
    assert M._kat({"kondygnacje": 12}).startswith("W — ")
    assert M._kat({"kat_wysokosci": "SW"}).startswith("SW — ")
    assert M._kat({}) is None


def test_enc_ring_roundtrip():
    from pozoga.api.objects_pl import _enc_ring
    ring = [[18.6, 54.35], [18.601, 54.35], [18.601, 54.351], [18.6, 54.351], [18.6, 54.35]]
    e = _enc_ring(ring)
    assert e[:2] == [1860000, 5435000] and len(e) == 8           # bez punktu zamykającego
    x = y = 0
    pts = []
    for i in range(0, len(e), 2):
        x += e[i]
        y += e[i + 1]
        pts.append((x / 1e5, y / 1e5))
    assert pts[2] == (18.601, 54.351)
    assert _enc_ring([[1, 1], [1, 1], [1, 1], [1, 1]]) == []      # zdegenerowany
