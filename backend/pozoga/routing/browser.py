"""Wycinek grafu drogowego dla przeglądarki (narzędzie „Trasa A→B” w demo bez serwera): binarny plik z węzłami, listą
sąsiedztwa (jak `Router`: po jednym wpisie na parę węzłów), atrybutami odcinków i uproszczoną geometrią.

Format (little-endian): u32 magia 'PZRG', u32 długość nagłówka JSON, nagłówek (wyrównany do 4 B), potem tablice w kolejności
`ARRAYS` z nagłówka. Profile pojazdów, prędkości klas i znaczenie flag są w nagłówku — przeglądarka liczy czasy tak jak serwer
(`Router._base_time`), więc trasa w demo = trasa z API (poza dociąganiem do węzła zamiast do punktu na odcinku).
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

from . import graph as G
from .profiles import listing
from .route import Router

MAGIC = 0x47525A50          # 'PZRG'
VERSION = 1
SIMPLIFY_DEG = 0.00004       # ~3–4 m


def _simplified(g: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    import shapely
    ga, gb = g["e_ga"], g["e_gb"]
    lon, lat = g["g_lon"].astype(np.float64), g["g_lat"].astype(np.float64)
    k = np.cos(np.radians(float(lat.mean()) if len(lat) else 52.0))
    xs, ys, start = [], [], [0]
    for e in range(len(ga)):
        a, b = int(ga[e]), int(gb[e])
        if b - a >= 2:
            ls = shapely.LineString(np.c_[lon[a:b + 1] * k, lat[a:b + 1]]).simplify(SIMPLIFY_DEG, preserve_topology=False)
            c = np.asarray(ls.coords)
            x, y = c[:, 0] / k, c[:, 1]
        else:
            x, y = lon[a:b + 1], lat[a:b + 1]
        xs.append(x)
        ys.append(y)
        start.append(start[-1] + len(x))
    return (np.concatenate(xs).astype(np.float32) if xs else np.zeros(0, np.float32),
            np.concatenate(ys).astype(np.float32) if ys else np.zeros(0, np.float32), np.asarray(start, np.uint32))


def export(name: str, bbox: tuple[float, float, float, float] | None, out: Path, g: dict | None = None) -> dict:
    """Zapisz `out` (np. web/public/data/routing/koscierzyna.bin) z grafu regionalnego `name` przyciętego do `bbox`."""
    if g is None:
        g = G.load(G.ROADS_DIR / "regions" / f"{name}.npz")
    if bbox:
        g = G.subgraph(g, bbox)
    r = Router(g, name)
    gx, gy, gstart = _simplified(g)
    w = g["e_way"]
    mw = np.clip(np.round(g["w_mw"][w] * 2), 0, 255).astype(np.uint8)          # 0,5 t
    mh = np.clip(np.round(g["w_mh"][w] * 10), 0, 255).astype(np.uint8)         # 0,1 m
    arrays = [
        ("node_lon", g["node_lon"].astype(np.float32)), ("node_lat", g["node_lat"].astype(np.float32)),
        ("indptr", r.indptr.astype(np.uint32)), ("adj_dst", r.dst.astype(np.uint32)), ("adj_edge", r.edge.astype(np.uint32)),
        ("e_len", g["e_len"].astype(np.float32)), ("e_name", g["w_name"][w].astype(np.int32)), ("g_start", gstart),
        ("g_lon", gx), ("g_lat", gy),
        ("adj_dir", (r.dirn > 0).astype(np.uint8)), ("e_cls", g["w_cls"][w].astype(np.uint8)),
        ("e_flags", g["w_flags"][w].astype(np.uint8)), ("e_mw", mw), ("e_mh", mh),
    ]
    names = g["names"] if isinstance(g["names"], list) else json.loads(str(g["names"]))
    classes = g["classes"] if isinstance(g["classes"], list) else json.loads(str(g["classes"]))
    head = {"version": VERSION, "name": name, "bbox": list(r.bbox), "n": int(r.n), "m": int(len(g["e_u"])), "k": int(len(r.dst)),
            "g": int(len(gx)), "names": names, "classes": classes, "class_pl": {c: G.CLASS_PL.get(c, c) for c in classes},
            "speed": [float(x) for x in r.speed], "profiles": listing(),
            "flags": {"bridge": G.F_BRIDGE, "tunnel": G.F_TUNNEL, "ford": G.F_FORD, "access": G.F_ACCESS, "unpaved": G.F_UNPAVED},
            "arrays": [[k, str(a.dtype), int(a.size)] for k, a in arrays],
            "note": "OpenStreetMap (ODbL) — graf dróg Pożoga; czasy jak w API (profil pojazdu, typowe wartości)"}
    hb = json.dumps(head, ensure_ascii=False, separators=(",", ":")).encode()
    hb += b" " * (-len(hb) % 4)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as f:
        f.write(struct.pack("<II", MAGIC, len(hb)))
        f.write(hb)
        for _, a in arrays:
            b = np.ascontiguousarray(a).astype(a.dtype.newbyteorder("<"), copy=False).tobytes()
            f.write(b)
            f.write(b"\0" * (-len(b) % 4))
    return {"name": name, "file": out.name, "bbox": [round(x, 4) for x in r.bbox], "nodes": int(r.n), "edges": head["m"],
            "bytes": out.stat().st_size}


if __name__ == "__main__":
    import sys
    nm, x0, y0, x1, y1, path = sys.argv[1], *map(float, sys.argv[2:6]), sys.argv[6]
    print(export(nm, (x0, y0, x1, y1), Path(path)))
