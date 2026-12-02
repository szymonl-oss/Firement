"""Strefy zagrożenia powodziowego ISOK (Wody Polskie, mapy zagrożenia powodziowego MZP) → ekspozycja.

Usługa WFS (INSPIRE NZ HazardArea) zwraca pełne poligony, ok. 1 MB na obiekt (7,7 tys. obiektów,
kilka GB GML) — zbyt ciężko. Zamiast tego rastrujemy usługę WMS z własnym stylem (SLD_BODY):
wypełnienie poligonów w trzech warstwach malowanych kolejno Q 0,2% → Q 1% → Q 10%
(strefy są zagnieżdżone, więc kolor piksela = najczęstszy scenariusz obejmujący ten punkt).

* kafle 2048 × 2048 px, 10 m/px (20,5 km), EPSG:2180 (WMS wymaga skali ≤ 1:50 000);
  pobierane są tylko kafle z zabudową; puste kafle zapamiętywane, więc przebieg można wznowić;
* budynki w strefie: każda komórka zabudowy H3 r9 (`building_cell`) próbkowana w 7 punktach
  (środek + 6 punktów w odl. 90 m) — udział punktów w strefie × liczba budynków;
* wynik na siatce r6: `grid_cell.bld_q10`, `bld_q1`, `bld_q02` (oczekiwana liczba budynków
  w strefie danego scenariusza; strefa Q10 ⊂ Q1 ⊂ Q0,2) oraz `flood_q1_km2` (pow. strefy Q 1%).

Mapy MZP obejmują rzeki o znaczącym ryzyku powodziowym (II cykl planistyczny), nie wszystkie cieki.
Źródło: Wody Polskie / KZGW, ISOK — usługa INSPIRE „Mapy zagrożenia powodziowego i mapy ryzyka powodziowego”.
"""
from __future__ import annotations

import io
import logging
import time

import h3
import httpx
import numpy as np
import pandas as pd
from PIL import Image
from pyproj import Transformer

from .. import db
from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)

WMS = "https://wody.isok.gov.pl/wss/INSPIRE/INSPIRE_NZ_HY_MZPMRP_WMS"
LAYER = "NZ.Fluvial"
SCEN = [("q02", "scenariusz Q 0,2% (raz na 500 lat)", "#0000ff"),
        ("q1", "scenariusz Q 1% (raz na 100 lat)", "#00ff00"),
        ("q10", "scenariusz Q 10% (raz na 10 lat)", "#ff0000")]
SIZE, RES = 2048, 10.0
SPAN = SIZE * RES
CACHE = DATA_DIR / "raw" / "isok"
OFFSET = 90.0  # m — punkty próbkowania wokół środka komórki r9 (krawędź r9 ≈ 174 m)

DDL = """
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bld_q10 real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bld_q1 real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bld_q02 real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS flood_q1_km2 real;
"""

TO_PL = Transformer.from_crs("EPSG:4326", "EPSG:2180", always_xy=True)   # lon, lat → E, N
TO_WGS = Transformer.from_crs("EPSG:2180", "EPSG:4326", always_xy=True)


def sld() -> str:
    fts = "".join(
        "<FeatureTypeStyle><Rule><ogc:Filter><ogc:PropertyIsEqualTo><ogc:PropertyName>loo_qualitativelikelihood"
        f"</ogc:PropertyName><ogc:Literal>{lit}</ogc:Literal></ogc:PropertyIsEqualTo></ogc:Filter><PolygonSymbolizer>"
        f'<Fill><CssParameter name="fill">{col}</CssParameter></Fill></PolygonSymbolizer></Rule></FeatureTypeStyle>'
        for _, lit, col in SCEN)
    return ('<?xml version="1.0" encoding="UTF-8"?><StyledLayerDescriptor version="1.0.0" '
            'xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc">'
            f"<NamedLayer><Name>{LAYER}</Name><UserStyle>{fts}</UserStyle></NamedLayer></StyledLayerDescriptor>")


def classify(rgba: np.ndarray) -> np.ndarray:
    """Piksel → klasa: 0 brak, 1 tylko Q 0,2%, 2 Q 1%, 3 Q 10% (zagnieżdżenie stref)."""
    on = rgba[..., 3] > 128
    cls = np.zeros(rgba.shape[:2], dtype=np.uint8)
    cls[on & (rgba[..., 2] > 128)] = 1
    cls[on & (rgba[..., 1] > 128)] = 2
    cls[on & (rgba[..., 0] > 128)] = 3
    return cls


def _tile(client: httpx.Client, i: int, j: int) -> np.ndarray | None:
    """Kafel (i, j): północ N0 = i·SPAN, wschód E0 = j·SPAN. Zwraca macierz klas (wiersz 0 = północ) albo None (pusty)."""
    path = CACHE / f"{i}_{j}.npz"
    if path.exists():
        z = np.load(path)
        return z["cls"] if "cls" in z else None
    n0, e0 = i * SPAN, j * SPAN
    params = dict(SERVICE="WMS", VERSION="1.3.0", REQUEST="GetMap", LAYERS=LAYER, CRS="EPSG:2180",
                  BBOX=f"{n0},{e0},{n0 + SPAN},{e0 + SPAN}", WIDTH=SIZE, HEIGHT=SIZE, FORMAT="image/png",
                  TRANSPARENT="true", SLD_BODY=sld(), FORMAT_OPTIONS="antialiasing:none")
    for attempt in range(6):
        try:
            r = client.post(WMS, data=params, timeout=180)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/"):
                cls = classify(np.array(Image.open(io.BytesIO(r.content)).convert("RGBA")))
                if cls.any():
                    np.savez_compressed(path, cls=cls)
                    return cls
                np.savez_compressed(path, empty=np.zeros(1))
                return None
            log.warning("ISOK %s,%s: HTTP %s %s", i, j, r.status_code, r.text[:160])
        except (httpx.TransportError, OSError) as e:
            log.warning("ISOK %s,%s: %s", i, j, e)
        time.sleep(5 * 2 ** attempt)
    raise RuntimeError(f"ISOK: kafel {i},{j} niedostępny")


def sample_points(lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """7 punktów próbkowania na komórkę (E, N w EPSG:2180), kształt (n, 7)."""
    e, n = TO_PL.transform(lon, lat)
    ang = np.deg2rad(np.arange(6) * 60 + 30)
    de = np.concatenate([[0.0], OFFSET * np.cos(ang)])
    dn = np.concatenate([[0.0], OFFSET * np.sin(ang)])
    return e[:, None] + de[None, :], n[:, None] + dn[None, :]


def lookup(cls: np.ndarray, i: int, j: int, e: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Klasa piksela dla punktów (E, N) w kaflu (i, j); punkty poza kaflem → 0."""
    col = np.floor((e - j * SPAN) / RES).astype(int)
    row = np.floor(((i + 1) * SPAN - n) / RES).astype(int)
    ok = (col >= 0) & (col < SIZE) & (row >= 0) & (row < SIZE)
    out = np.zeros(e.shape, dtype=np.uint8)
    out[ok] = cls[row[ok], col[ok]]
    return out


def _zone_area(cls: np.ndarray, i: int, j: int, block: int = 8) -> pd.Series:
    """Powierzchnia strefy Q 1% [km²] wg komórek r6 (bloki 80 × 80 m)."""
    q1 = (cls >= 2).reshape(SIZE // block, block, SIZE // block, block).mean(axis=(1, 3))
    r, c = np.nonzero(q1)
    if not len(r):
        return pd.Series(dtype=float)
    e = j * SPAN + (c + 0.5) * block * RES
    n = (i + 1) * SPAN - (r + 0.5) * block * RES
    lon, lat = TO_WGS.transform(e, n)
    cells = [h3.latlng_to_cell(a, b, 6) for a, b in zip(lat, lon)]
    return pd.Series(q1[r, c] * (block * RES) ** 2 / 1e6, index=cells).groupby(level=0).sum()


def update(limit: int | None = None) -> dict:
    db.execute(DDL)
    CACHE.mkdir(parents=True, exist_ok=True)
    bc = db.query_df("SELECT h3, h3_r6, n, ST_Y(geom) lat, ST_X(geom) lon FROM building_cell")
    e, n = sample_points(bc.lat.to_numpy(), bc.lon.to_numpy())
    ti, tj = np.floor(n[:, 0] / SPAN).astype(int), np.floor(e[:, 0] / SPAN).astype(int)
    bc["tile"] = list(zip(ti, tj))
    tiles = sorted(set(bc.tile))
    if limit:
        tiles = tiles[:limit]
    log.info("ISOK: %d kafli z zabudową, %d komórek r9", len(tiles), len(bc))

    frac = np.zeros((len(bc), 3))        # udział punktów w strefie q10, q1, q02
    area = []
    t0 = time.time()
    with httpx.Client(headers=HTTP_HEADERS, follow_redirects=True) as client:
        for k, (i, j) in enumerate(tiles):
            cls = _tile(client, i, j)
            if cls is not None:
                # komórki z punktami w tym kaflu (także sąsiedzi z punktami na krawędzi)
                near = np.nonzero((np.abs(ti - i) <= 1) & (np.abs(tj - j) <= 1))[0]
                v = lookup(cls, i, j, e[near], n[near])
                for col, thr in enumerate((3, 2, 1)):
                    frac[near, col] += (v >= thr).mean(axis=1)
                area.append(_zone_area(cls, i, j))
            if k % 50 == 0:
                log.info("ISOK %d/%d kafli, %.0f s", k + 1, len(tiles), time.time() - t0)

    frac = np.clip(frac, 0, 1)
    for col, name in enumerate(("bld_q10", "bld_q1", "bld_q02")):
        bc[name] = frac[:, col] * bc.n.to_numpy()
    agg = bc.groupby("h3_r6")[["bld_q10", "bld_q1", "bld_q02"]].sum()
    km2 = pd.concat(area).groupby(level=0).sum() if area else pd.Series(dtype=float)
    agg = agg.join(km2.rename("flood_q1_km2"), how="outer").fillna(0.0).round(2)
    agg.index.name = "h3"
    db.execute("UPDATE grid_cell SET bld_q10 = 0, bld_q1 = 0, bld_q02 = 0, flood_q1_km2 = 0")
    agg = agg.reset_index()
    db.update_df(agg, "grid_cell", key="h3", columns=["bld_q10", "bld_q1", "bld_q02", "flood_q1_km2"])
    out = {"tiles": len(tiles), "cells_r6_with_zone": int((agg.flood_q1_km2 > 0).sum()),
           "bld_q10": int(agg.bld_q10.sum()), "bld_q1": int(agg.bld_q1.sum()), "bld_q02": int(agg.bld_q02.sum())}
    db.log_job("isok", len(agg), message=str(out))
    log.info("ISOK: %s", out)
    return out


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(update(int(sys.argv[1]) if len(sys.argv) > 1 else None))
