"""Sieć wodna całej Polski z BDOT10k (GUGiK): rzeki i strumienie (OT_SWRS_L), kanały (OT_SWKN_L) oraz wody
powierzchniowe — jeziora, zbiorniki, stawy, szerokie odcinki rzek, wody morskie (OT_PTWP_A).

Kroki:
* `python -m pozoga.ingest.bdot fetch-hydro` — warstwy z paczek powiatowych (zakresy HTTP, ~330 MB);
* `python -m pozoga.ingest.hydro build` — parsowanie, usunięcie duplikatów na granicach powiatów (lokalnyId) →
  `DATA_DIR/derived/hydro_{lines,areas}.parquet` (EPSG:2180) + statystyka;
* `python -m pozoga.ingest.hydro tiles <katalog>` — kafle wektorowe MVT `{z}/{x}/{y}.pbf` (z 5–11, warstwy
  `woda`, `cieki`, `woda_n`), rysowane przez MapLibre; wyżej niż 11 mapa powiększa kafle 11 (dokładność ~3 m).

Kafle koduje własny, mały koder MVT (protobuf) — bez dodatkowych narzędzi. Każdy obiekt ma próg przybliżenia
(`minzoom`) zależny od wielkości: duże jeziora i rzeki od skali kraju, stawy i strumienie dopiero z bliska.
"""
from __future__ import annotations

import gzip
import json
import logging
import math
import re
import struct
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import DATA_DIR
from .bdot import RAW

log = logging.getLogger(__name__)
OUT_LINES = DATA_DIR / "derived" / "hydro_lines.parquet"
OUT_AREAS = DATA_DIR / "derived" / "hydro_areas.parquet"
STATS = DATA_DIR / "derived" / "hydro_stats.json"
MINZ, MAXZ = 5, 11
EXTENT = 4096

_FEAT = re.compile(r"<ot:(OT_SWRS_L|OT_SWKN_L|OT_PTWP_A)\b.*?</ot:\1>", re.S)
_POS = re.compile(r"<gml:posList[^>]*>([^<]+)</gml:posList>")
_RING = re.compile(r"<gml:(exterior|interior)>.*?<gml:posList[^>]*>([^<]+)</gml:posList>.*?</gml:\1>", re.S)
RODZAJ_W = {"woda stojąca": "s", "woda płynąca": "p", "woda morska": "m"}
RODZAJ_C = {"rzeka": "rzeka", "strumień, potok lub struga": "strumien"}


def _tag(x: str, t: str) -> str | None:
    m = re.search(rf"<ot:{t}\b[^>]*>([^<]*)</ot:{t}>", x)
    return m.group(1).strip() if m else None


def _xy(s: str) -> np.ndarray:
    return np.array(s.split(), dtype=float).reshape(-1, 2)


def parse(path: Path) -> tuple[list[dict], list[dict]]:
    """Plik HYDRO powiatu → (cieki, wody). Geometria shapely w EPSG:2180."""
    from shapely import LineString, MultiLineString, MultiPolygon, Polygon
    text = gzip.open(path, "rt", encoding="utf-8").read()
    lines, areas = [], []
    for m in _FEAT.finditer(text):
        x, lay = m.group(0), m.group(1)
        if (_tag(x, "kategoriaIstnienia") or "eksploatowany") != "eksploatowany":
            continue
        lid, name = _tag(x, "lokalnyId"), _tag(x, "nazwa")
        if lay == "OT_PTWP_A":
            polys, cur = [], None
            for kind, pos in _RING.findall(x):
                c = _xy(pos)
                if len(c) < 4:
                    continue
                if kind == "exterior":
                    cur = [c, []]
                    polys.append(cur)
                elif cur is not None:
                    cur[1].append(c)
            if not polys:
                continue
            g = Polygon(polys[0][0], polys[0][1]) if len(polys) == 1 else MultiPolygon([Polygon(a, b) for a, b in polys])
            areas.append({"id": lid, "r": RODZAJ_W.get(_tag(x, "rodzaj") or "", "s"), "n": name, "geom": g})
        else:
            segs = [_xy(p) for p in _POS.findall(x)]
            segs = [s for s in segs if len(s) >= 2]
            if not segs:
                continue
            g = LineString(segs[0]) if len(segs) == 1 else MultiLineString(segs)
            w = _tag(x, "szerokosc")
            lines.append({"id": lid, "k": "kanal" if lay == "OT_SWKN_L" else RODZAJ_C.get(_tag(x, "rodzaj") or "", "strumien"),
                          "n": name, "s": float(w) if w and re.match(r"^\d+(\.\d+)?$", w) else None,
                          "mphp": _tag(x, "identyfikatorMPHP"), "geom": g})
    return lines, areas


def merge_named(areas):
    """BDOT10k dzieli duże jeziora na kawałki (Śniardwy, Mikołajskie): stykające się kawałki tej samej nazwy i rodzaju
    → jeden wielokąt (jedna nazwa na mapie, bez linii w poprzek jeziora). Morze terytorialne („Morze Bałtyckie”)
    pomijamy — morze rysuje podkład, a granica 12 Mm to nie brzeg; zalewy i zatoki zostają."""
    import pandas as pd
    areas = areas[~((areas.r == "m") & areas.n.fillna("").str.startswith("Morze"))]
    named = areas[areas.n.notna()]
    if not len(named):
        return areas
    d = named.dissolve(by=["r", "n"], as_index=False, aggfunc={"id": "first", "teryt": "first"}).explode(index_parts=False)
    d["id"] = d["id"] + ":" + d.groupby("id").cumcount().astype(str)
    return pd.concat([areas[areas.n.isna()], d[areas.columns]], ignore_index=True).set_geometry("geom")


def build(only: list[str] | None = None) -> dict:
    import geopandas as gpd
    from shapely import make_valid
    files = sorted(p for p in RAW.glob("*_HYDRO.xml.gz") if not only or p.name[:4] in only)
    t0 = time.time()
    L, A = [], []
    for i, p in enumerate(files, 1):
        a, b = parse(p)
        for r in a:
            r["teryt"] = p.name[:4]
        for r in b:
            r["teryt"] = p.name[:4]
        L += a
        A += b
        if i % 50 == 0:
            log.info("  %d/%d powiatów (%d cieków, %d wód)", i, len(files), len(L), len(A))
    lines = gpd.GeoDataFrame(L, geometry="geom", crs=2180).drop_duplicates("id")
    areas = gpd.GeoDataFrame(A, geometry="geom", crs=2180).drop_duplicates("id")
    areas["geom"] = make_valid(areas.geom.values)
    areas = areas[areas.geom.geom_type.isin(["Polygon", "MultiPolygon"])]
    areas = merge_named(areas)
    areas["ha"] = areas.geom.area / 1e4
    lines["km"] = lines.geom.length / 1e3
    OUT_LINES.parent.mkdir(parents=True, exist_ok=True)
    lines.to_parquet(OUT_LINES)
    areas.to_parquet(OUT_AREAS)
    st = {"powiaty": len(files), "pobrano": time.strftime("%Y-%m-%d"),
          "cieki": {k: {"odcinki": int(len(g)), "km": round(float(g.km.sum()))} for k, g in lines.groupby("k")},
          "wody": {k: {"obiekty": int(len(g)), "ha": round(float(g.ha.sum()))} for k, g in areas.groupby("r")},
          "jeziora_zbiorniki_ge_1ha": int(((areas.r == "s") & (areas.ha >= 1)).sum()),
          "jeziora_zbiorniki_ge_100ha": int(((areas.r == "s") & (areas.ha >= 100)).sum()),
          "nazwane": {"cieki": int(lines.n.notna().sum()), "wody": int(areas.n.notna().sum())}}
    STATS.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    log.info("sieć wodna: %s (%.0f s)", st, time.time() - t0)
    return st


# ---------------------------------------------------------------- progi przybliżenia (założenie: czytelność)
def area_minzoom(r: str, ha: float) -> int:
    if r == "m" or ha >= 300:
        return 5
    return 6 if ha >= 100 else 8 if ha >= 10 else 10 if ha >= 1 else 11


def line_minzoom(k: str, s: float | None, km: float) -> int:
    if k == "rzeka":
        return 5 if (s or 0) >= 40 else 6 if (s or 0) >= 15 else 8 if (s or 0) >= 5 or km >= 5 else 9
    return 9 if k == "kanal" else 10


# ---------------------------------------------------------------- koder MVT (protobuf, specyfikacja 2.1)
def _varint(n: int, out: bytearray) -> None:
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def _zz(n: int) -> int:
    return (n << 1) ^ (n >> 31)


def _field(num: int, wt: int, out: bytearray) -> None:
    _varint((num << 3) | wt, out)


def _bytes(num: int, b: bytes | bytearray, out: bytearray) -> None:
    _field(num, 2, out)
    _varint(len(b), out)
    out += b


def _packed(num: int, vals: list[int], out: bytearray) -> None:
    buf = bytearray()
    for v in vals:
        _varint(v, buf)
    _bytes(num, buf, out)


def _geom_cmds(parts: list[np.ndarray], close: bool) -> list[int]:
    cmds: list[int] = []
    cx = cy = 0
    for p in parts:
        x0, y0 = int(p[0, 0]), int(p[0, 1])
        cmds += [(1 & 0x7) | (1 << 3), _zz(x0 - cx), _zz(y0 - cy)]
        cx, cy = x0, y0
        rest = p[1:]
        cmds.append((2 & 0x7) | (len(rest) << 3))
        for x, y in rest.tolist():
            cmds += [_zz(x - cx), _zz(y - cy)]
            cx, cy = x, y
        if close:
            cmds.append((7 & 0x7) | (1 << 3))
    return cmds


class _Layer:
    def __init__(self, name: str):
        self.name, self.keys, self.vals, self.feats = name, {}, {}, bytearray()
        self.n = 0

    def _tags(self, props: dict) -> list[int]:
        t = []
        for k, v in props.items():
            if v is None or (isinstance(v, float) and math.isnan(v)):
                continue
            ki = self.keys.setdefault(k, len(self.keys))
            vk = (type(v).__name__, v)
            vi = self.vals.setdefault(vk, len(self.vals))
            t += [ki, vi]
        return t

    def add(self, gtype: int, cmds: list[int], props: dict) -> None:
        f = bytearray()
        _packed(2, self._tags(props), f)
        _field(3, 0, f)
        _varint(gtype, f)
        _packed(4, cmds, f)
        _bytes(2, f, self.feats)
        self.n += 1

    def encode(self) -> bytes:
        out = bytearray()
        _field(15, 0, out)
        _varint(2, out)
        _bytes(1, self.name.encode(), out)
        out += self.feats
        for k in self.keys:
            _bytes(3, k.encode(), out)
        for (t, v) in self.vals:
            vb = bytearray()
            if t == "str":
                _bytes(1, v.encode(), vb)
            elif t == "int" and v >= 0:
                _field(5, 0, vb)
                _varint(v, vb)
            else:
                _field(3, 1, vb)
                vb += struct.pack("<d", float(v))
            _bytes(4, vb, out)
        _field(5, 0, out)
        _varint(EXTENT, out)
        return bytes(out)


def _ring_area(r: np.ndarray) -> float:
    x, y = r[:, 0], r[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def _poly_parts(g, tx) -> list[np.ndarray]:
    """Pierścienie wielokąta w układzie kafla: zewnętrzny z polem dodatnim (y w dół), wewnętrzne ujemne."""
    from shapely import get_parts
    out = []
    for p in get_parts(g):
        if p.geom_type != "Polygon" or p.is_empty:
            continue
        rings = [np.asarray(p.exterior.coords)] + [np.asarray(i.coords) for i in p.interiors]
        for j, r in enumerate(rings):
            q = tx(r)
            q = q[np.r_[True, np.any(np.diff(q, axis=0) != 0, axis=1)]][:-1]   # bez powtórzeń i punktu zamykającego
            if len(q) < 3:
                if j == 0:
                    break
                continue
            a = _ring_area(q)
            if a == 0:
                if j == 0:
                    break
                continue
            if (j == 0) != (a > 0):
                q = q[::-1]
            out.append(q)
    return out


def _line_parts(g, tx) -> list[np.ndarray]:
    from shapely import get_parts
    out = []
    for p in get_parts(g):
        if p.geom_type != "LineString" or p.is_empty:
            continue
        q = tx(np.asarray(p.coords))
        q = q[np.r_[True, np.any(np.diff(q, axis=0) != 0, axis=1)]]
        if len(q) >= 2:
            out.append(q)
    return out


R = 6378137.0
WORLD = 2 * math.pi * R


def _prep(z: int, g3857: np.ndarray, minz: np.ndarray):
    """Geometrie widoczne na z, uproszczone do ~0,5 px kafla."""
    import shapely
    sel = np.flatnonzero(minz <= z)
    tol = WORLD / (2 ** z) / EXTENT * (0.5 if z >= MAXZ else 1.0)
    return sel, shapely.simplify(g3857[sel], tol, preserve_topology=True)


def tiles(out_dir: Path, minz: int = MINZ, maxz: int = MAXZ) -> dict:
    """Kafle MVT {z}/{x}/{y}.pbf całej sieci wodnej (bez kompresji — serwer i tak kompresuje odpowiedź)."""
    import geopandas as gpd
    import shapely
    t0 = time.time()
    L = gpd.read_parquet(OUT_LINES).to_crs(3857)
    A = gpd.read_parquet(OUT_AREAS).to_crs(3857)
    L["mz"] = [line_minzoom(k, s, km) for k, s, km in zip(L.k, L.s, L.km)]
    A["mz"] = [area_minzoom(r, ha) for r, ha in zip(A.r, A.ha)]
    named = A[A.n.notna()].copy()
    named["pt"] = shapely.point_on_surface(named.geometry.values)
    lg, ag = L.geometry.values, A.geometry.values
    lprops = [{"k": k, "n": n, "s": (round(s) if s and s == s else None)} for k, n, s in zip(L.k, L.n, L.s)]
    aprops = [{"r": r, "n": n, "ha": (round(h) if h >= 1 else round(h, 2))} for r, n, h in zip(A.r, A.n, A.ha)]
    nprops = [{"n": n, "r": r, "ha": round(h)} for n, r, h in zip(named.n, named.r, named.ha)]
    npts = np.array([[p.x, p.y] for p in named.pt]) if len(named) else np.zeros((0, 2))
    nmz = named.mz.to_numpy()
    x0, y0 = np.minimum(L.total_bounds[:2], A.total_bounds[:2])
    x1, y1 = np.maximum(L.total_bounds[2:], A.total_bounds[2:])
    stats = {"tiles": 0, "bytes": 0, "by_z": {}}
    out_dir.mkdir(parents=True, exist_ok=True)
    for z in range(minz, maxz + 1):
        ts = WORLD / 2 ** z
        tx0, tx1 = int((x0 + WORLD / 2) // ts), int((x1 + WORLD / 2) // ts)
        ty0, ty1 = int((WORLD / 2 - y1) // ts), int((WORLD / 2 - y0) // ts)
        lsel, lsim = _prep(z, lg, L.mz.to_numpy())
        asel, asim = _prep(z, ag, A.mz.to_numpy())
        ltree, atree = shapely.STRtree(lsim), shapely.STRtree(asim)
        nz = np.flatnonzero(nmz <= z)
        nb, nbytes = 0, 0
        buf = ts / EXTENT * 64
        min_area = (ts / EXTENT) ** 2 * 4          # < ~4 px² po uproszczeniu — pomijamy (poza najbliższym z)
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                bx0, by1 = tx * ts - WORLD / 2, WORLD / 2 - ty * ts
                bx1, by0 = bx0 + ts, by1 - ts
                box = (bx0 - buf, by0 - buf, bx1 + buf, by1 + buf)
                q = shapely.box(*box)

                def tx_(c, bx0=bx0, by1=by1):
                    return np.rint(np.c_[(c[:, 0] - bx0) / ts * EXTENT, (by1 - c[:, 1]) / ts * EXTENT]).astype(np.int64)

                layers = []
                ai = atree.query(q)
                if len(ai):
                    lay = _Layer("woda")
                    clipped = shapely.clip_by_rect(asim[ai], *box)
                    for j, g in zip(ai, clipped):
                        if g.is_empty or (z < maxz and g.area < min_area):
                            continue
                        parts = _poly_parts(g, tx_)
                        if parts:
                            lay.add(3, _geom_cmds(parts, True), aprops[asel[j]])
                    if lay.n:
                        layers.append(lay)
                li = ltree.query(q)
                if len(li):
                    lay = _Layer("cieki")
                    clipped = shapely.clip_by_rect(lsim[li], *box)
                    for j, g in zip(li, clipped):
                        if g.is_empty:
                            continue
                        parts = _line_parts(g, tx_)
                        if parts:
                            lay.add(2, _geom_cmds(parts, False), lprops[lsel[j]])
                    if lay.n:
                        layers.append(lay)
                if len(nz):
                    m = nz[(npts[nz, 0] >= bx0) & (npts[nz, 0] < bx1) & (npts[nz, 1] > by0) & (npts[nz, 1] <= by1)]
                    if len(m):
                        lay = _Layer("woda_n")
                        for j in m:
                            p = tx_(npts[j:j + 1])
                            lay.add(1, [(1 & 0x7) | (1 << 3), _zz(int(p[0, 0])), _zz(int(p[0, 1]))], nprops[j])
                        layers.append(lay)
                if not layers:
                    continue
                data = b"".join(_bytes_layer(lay.encode()) for lay in layers)
                p = out_dir / str(z) / str(tx) / f"{ty}.pbf"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
                nb += 1
                nbytes += len(data)
        stats["by_z"][z] = {"tiles": nb, "mb": round(nbytes / 1e6, 1)}
        stats["tiles"] += nb
        stats["bytes"] += nbytes
        log.info("kafle wód z%d: %d kafli, %.1f MB (%.0f s)", z, nb, nbytes / 1e6, time.time() - t0)
    meta = {"minzoom": minz, "maxzoom": maxz, "kafle": stats["tiles"], "layers": ["woda", "cieki", "woda_n"], "zrodlo": "BDOT10k (GUGiK)",
            "statystyka": json.loads(STATS.read_text()) if STATS.exists() else None,
            "progi": {"woda": "morze i ≥ 300 ha od z5, ≥ 100 ha z6, ≥ 10 ha z8, ≥ 1 ha z10, mniejsze z11",
                      "cieki": "rzeki ≥ 40 m z5, ≥ 15 m z6, ≥ 5 m lub ≥ 5 km z8, pozostałe rzeki z9, kanały z9, strumienie z10"}}
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False))
    stats["mb"] = round(stats.pop("bytes") / 1e6, 1)
    log.info("kafle wód: %s", stats)
    return stats


def _bytes_layer(b: bytes) -> bytes:
    out = bytearray()
    _bytes(3, b, out)
    return bytes(out)


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "build":
        print(build())
    elif cmd == "tiles":
        print(tiles(Path(sys.argv[2]), *(int(a) for a in sys.argv[3:5])))
