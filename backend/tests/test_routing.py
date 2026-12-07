"""Trasowanie na grafie węzłowym — grafy syntetyczne (bez bazy i bez pliku PBF)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from pozoga.routing import graph as G
from pozoga.routing.route import Router

D = 0.001   # ~111 m szerokości, ~68 m długości na 52°N


def grid(n: int = 6, lat0: float = 52.0, lon0: float = 19.0, cls: str = "residential", overrides: dict | None = None,
         d: float = D):
    """Siatka n×n ulic: drogi poziome i pionowe, każda jako osobna droga OSM.

    `overrides`: {indeks drogi: {"oneway":1, "mw":5, "flags":…, "cls": "primary"}}."""
    ids, lon, lat, start = [], [], [], [0]
    way = {k: [] for k in ("cls", "oneway", "flags", "mw", "mh", "name")}
    names = []
    nid = lambda i, j: 1000 + i * n + j   # noqa: E731
    k = 0
    for i in range(n):                       # poziome: wiersz i
        for j in range(n):
            ids.append(nid(i, j)); lon.append(lon0 + j * d); lat.append(lat0 + i * d)
        start.append(len(ids))
        names.append(f"Pozioma {i}")
        k += 1
    for j in range(n):                       # pionowe: kolumna j
        for i in range(n):
            ids.append(nid(i, j)); lon.append(lon0 + j * d); lat.append(lat0 + i * d)
        start.append(len(ids))
        names.append(f"Pionowa {j}")
        k += 1
    for w in range(k):
        o = (overrides or {}).get(w, {})
        way["cls"].append(G.CLS[o.get("cls", cls)])
        way["oneway"].append(o.get("oneway", 0))
        way["flags"].append(o.get("flags", 0))
        way["mw"].append(o.get("mw", 0.0))
        way["mh"].append(o.get("mh", 0.0))
        way["name"].append(w)
    return G.assemble(ids, lon, lat, start, way, names)


def test_assemble_nodes_edges():
    g = grid(4)
    assert len(g["node_lon"]) == 16                     # każde skrzyżowanie jest węzłem
    assert len(g["e_u"]) == 2 * 4 * 3                   # 4 drogi × 3 odcinki × 2 kierunki siatki
    assert abs(float(g["e_len"][0]) - 68.5) < 1.0       # 0,001° długości na 52°N


def test_route_straight_and_time():
    r = Router(grid(6))
    res = r.route((19.0, 52.0), (19.005, 52.0), "sredni")
    p = res["properties"]
    assert abs(p["length_m"] - 5 * 68.5) < 5
    assert abs(p["time_s"] - p["length_m"] / (30 / 3.6)) < 1.0       # residential 30 km/h
    assert p["streets"][0]["name"] == "Pozioma 0"
    c = res["geometry"]["coordinates"]
    assert c[0] == pytest.approx([19.0, 52.0]) and c[-1] == pytest.approx([19.005, 52.0])


def test_snap_partial_edge():
    r = Router(grid(6))
    # punkt w połowie odcinka i lekko obok drogi
    s = r.snap(19.0005, 52.00001)
    assert s.dist_m < 2 and abs(s.d_u - 34.25) < 1 and abs(s.plon - 19.0005) < 1e-6 and abs(s.plat - 52.0) < 1e-6
    mid = r.route((19.0005, 52.00001), (19.0045, 52.0), "sredni")
    assert mid["properties"]["length_m"] == pytest.approx(4 * 68.5, abs=3)
    same = r.route((19.0002, 52.0), (19.0007, 52.0), "sredni")       # ten sam odcinek
    assert same["properties"]["length_m"] == pytest.approx(0.0005 * 68_500, abs=3)
    res = r.route((19.0, 52.0), (19.003, 52.002), "sredni")
    assert res and res["properties"]["length_m"] == pytest.approx(3 * 68.5 + 2 * 111.2, abs=5)


def test_oneway_forces_detour():
    # droga 0 (Pozioma 0) jednokierunkowa „pod prąd” (-1: tylko od końca do początku)
    r = Router(grid(6, overrides={0: {"oneway": -1}}))
    res = r.route((19.0, 52.0), (19.005, 52.0), "sredni")
    assert res["properties"]["length_m"] > 5 * 68.5 + 200      # objazd przez Poziomą 1
    back = r.route((19.005, 52.0), (19.0, 52.0), "sredni")
    assert back["properties"]["length_m"] == pytest.approx(5 * 68.5, abs=5)


def test_weight_limit_blocks_heavy_only():
    # Pozioma 0 z mostem 7,5 t: lekki jedzie prosto, ciężki objeżdża
    r = Router(grid(6, overrides={0: {"mw": 7.5, "flags": G.F_BRIDGE}}))
    light = r.route((19.0, 52.0), (19.005, 52.0), "lekki")
    heavy = r.route((19.0, 52.0), (19.005, 52.0), "ciezki")
    assert light["properties"]["length_m"] < heavy["properties"]["length_m"] - 100
    assert any(w["kind"] == "most" for w in light["properties"]["warnings"])


def test_closure_inf_and_alternatives():
    r = Router(grid(6))
    w = r.weights("sredni").copy()
    nodes = r.nodes_in_polygon({"type": "Polygon", "coordinates": [[[19.0015, 51.9995], [19.0035, 51.9995],
                                                                    [19.0035, 52.0005], [19.0015, 52.0005], [19.0015, 51.9995]]]})
    assert len(nodes) == 2
    w[r.entries_touching(nodes)] = np.inf
    res = r.route((19.0, 52.0), (19.005, 52.0), "sredni", w)
    xs = [c for c in res["geometry"]["coordinates"] if 19.0015 < c[0] < 19.0035]
    assert all(c[1] > 52.0005 for c in xs)                   # objazd omija zamknięte węzły
    alts = r.alternatives((19.0, 52.0), (19.005, 52.005), "sredni", n=2)
    assert alts and all(a["properties"]["time_s"] >= 0 for a in alts)


def test_dijkstra_reverse_matches_forward():
    r = Router(grid(5))
    w = r.weights("sredni")
    d_fwd, _, _ = r.sssp(w, [(0, 0.0)])
    d_rev, _, _ = r.sssp(w, [(0, 0.0)], reverse=True)
    assert np.allclose(d_fwd, d_rev)                          # graf symetryczny


def test_subgraph_roundtrip():
    g = grid(6)
    sub = G.subgraph(g, (18.9995, 51.9995, 19.0025, 52.0025))
    r = Router(sub)
    res = r.route((19.0, 52.0), (19.002, 52.002), "sredni")
    assert res and math.isclose(res["properties"]["length_m"], 2 * 68.5 + 2 * 111.2, abs_tol=5)


def test_subgraph_mask_and_drop_classes():
    """Graf województwa (karta wyjazdowa): maska węzłów zamiast prostokąta, bez dróg wewnętrznych (service)."""
    g = grid(6, overrides={0: {"cls": "service"}})          # droga pozioma 0 — wewnętrzna
    mask = g["node_lon"] <= 19.0 + 3 * D + 1e-9                  # kolumny 0–3
    sub = G.subgraph(g, None, node_mask=mask, drop_classes=("service",))
    assert sub["node_lon"].max() <= 19.0 + 3 * D + 1e-9
    cls = g["classes"] if isinstance(g["classes"], list) else __import__("json").loads(str(g["classes"]))
    assert "service" not in {cls[c] for c in sub["w_cls"]}
    r = Router(sub)
    res = r.route((19.0, 52.0 + D), (19.0 + 3 * D, 52.0 + 4 * D), "ciezki")
    assert res and res["properties"]["length_m"] > 0


def test_parse_limits():
    assert G.parse_weight("7.5") == 7.5 and G.parse_weight("3500 kg") == 3.5 and G.parse_weight("none") == 0
    assert G.parse_height("3,8 m") == 3.8 and G.parse_height("default") == 0 and abs(G.parse_height("12'6\"") - 3.81) < 0.01


def test_to_target_matches_single_routes():
    r = Router(grid(6, overrides={2: {"oneway": 1}}))
    origins = [(19.0, 52.0), (19.005, 52.005), (19.0002, 52.0031)]
    many = r.to_target(origins, (19.003, 52.002), "sredni")
    for o, m in zip(origins, many):
        one = r.route(o, (19.003, 52.002), "sredni")
        assert m and abs(m["properties"]["time_s"] - one["properties"]["time_s"]) < 0.5
        assert m["geometry"]["coordinates"][0] == pytest.approx(list(o), abs=2e-4)
        assert m["geometry"]["coordinates"][-1] == pytest.approx([19.003, 52.002], abs=1e-5)


def test_browser_export_roundtrip(tmp_path):
    """Wycinek dla przeglądarki: nagłówek + tablice w zadeklarowanej kolejności, sąsiedztwo jak w Router."""
    import json
    import struct
    from pozoga.routing import browser
    g = grid(5, overrides={0: {"oneway": 1}, 6: {"mw": 7.5}})
    info = browser.export("t", None, tmp_path / "t.bin", g=g)
    raw = (tmp_path / "t.bin").read_bytes()
    magic, hl = struct.unpack("<II", raw[:8])
    assert magic == browser.MAGIC and info["nodes"] == 25
    head = json.loads(raw[8:8 + hl])
    off, arr = 8 + hl, {}
    for name, dt, size in head["arrays"]:
        a = np.frombuffer(raw, dtype=np.dtype(dt).newbyteorder("<"), count=size, offset=off)
        arr[name] = a
        off += a.nbytes + (-a.nbytes % 4)
    assert off == len(raw)
    r = Router(g)
    assert np.array_equal(arr["indptr"], r.indptr) and np.array_equal(arr["adj_dst"], r.dst)
    assert arr["g_start"][-1] == head["g"] and len(arr["g_start"]) == head["m"] + 1
    k6 = np.flatnonzero(g["e_way"] == 6)
    assert set(arr["e_mw"][k6]) == {15}                       # 7,5 t w jednostkach 0,5 t
    assert {p["id"] for p in head["profiles"]} >= {"lekki", "sredni", "ciezki"}
