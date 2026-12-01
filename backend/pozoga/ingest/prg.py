"""Granice administracyjne i obszary służb z Państwowego Rejestru Granic (GUGiK, WFS).

Warstwy: województwa, powiaty, gminy, RDLP, nadleśnictwa, komendy powiatowe PSP.
Geometrie upraszczane do 25 m (EPSG:2180) i zapisywane w EPSG:4326.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import geopandas as gpd
import httpx
import pandas as pd

from .. import db
from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)

WFS = "https://mapy.geoportal.gov.pl/wss/service/PZGIK/PRG/WFS/AdministrativeBoundaries"

# level -> (warstwa, kolumna kodu, prefiks id)
LAYERS = {
    "woj": "A01_Granice_wojewodztw",
    "pow": "A02_Granice_powiatow",
    "gmi": "A03_Granice_gmin",
    "rdlp": "U07_Regionalna_dyrekcja_lasow_panstwowych",
    "nadl": "U06_Nadlesnictwo",
    "kppsp": "K07_Komenda_powiatowa_strazy_pozarnej",
}
PAGE = 100
SIMPLIFY_M = 25.0


def _download(layer: str) -> gpd.GeoDataFrame:
    out = DATA_DIR / "raw" / "prg"
    out.mkdir(parents=True, exist_ok=True)
    cache = out / f"{layer}.gpkg"
    if cache.exists():
        return gpd.read_file(cache)
    parts = []
    start = 0
    with httpx.Client(timeout=600, headers=HTTP_HEADERS) as client:
        while True:
            page_cache = out / f"{layer}.p{start:05d}.gpkg"
            if page_cache.exists():
                g = gpd.read_file(page_cache)
            else:
                for attempt in range(5):
                    try:
                        r = client.get(WFS, params={"service": "WFS", "version": "2.0.0", "request": "GetFeature",
                                                    "typeNames": f"ms:{layer}", "count": PAGE, "startIndex": start})
                        r.raise_for_status()
                        break
                    except httpx.HTTPError as e:
                        log.warning("%s od %d: %s (próba %d)", layer, start, e, attempt + 1)
                        time.sleep(10 * (attempt + 1))
                else:
                    raise RuntimeError(f"Nie udało się pobrać {layer} od {start}")
                tmp = out / f"{layer}.page.gml"
                tmp.write_bytes(r.content)
                g = gpd.read_file(tmp)
                tmp.unlink()
                if not g.empty:
                    g = g.set_crs(2180, allow_override=True)
                    g["geometry"] = g.geometry.simplify(SIMPLIFY_M, preserve_topology=True)
                    g.to_file(page_cache, driver="GPKG")
            if g.empty:
                break
            parts.append(g)
            log.info("%s: %d obiektów (od %d)", layer, len(g), start)
            if len(g) < PAGE:
                break
            start += PAGE
    gdf = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=2180)
    gdf.to_file(cache, driver="GPKG")
    for f in out.glob(f"{layer}.p*.gpkg"):
        f.unlink()
    return gdf


def _code(level: str, row) -> str:
    if level in ("woj", "pow", "gmi", "nadl", "rdlp") and row.get("JPT_KOD_JE"):
        return str(row["JPT_KOD_JE"])
    return str(row.get("JPT_ID") or row.get("IIP_IDENTY"))


def _name(level: str, row) -> str:
    name = str(row.get("JPT_NAZWA_") or "")
    if level == "nadl":
        name = name.replace("NADLEŚNICTWO ", "Nadl. ").title().replace("Nadl. ", "Nadl. ")
    if level == "rdlp":
        name = name.title()
    return name


def load(levels: list[str] | None = None) -> int:
    total = 0
    for level in levels or list(LAYERS):
        layer = LAYERS[level]
        gdf = _download(layer).to_crs(4326)
        gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]
        rows = pd.DataFrame({
            "code": [_code(level, r) for _, r in gdf.iterrows()],
            "name": [_name(level, r) for _, r in gdf.iterrows()],
            "wkt": gdf.geometry.make_valid().to_wkt(),
        })
        rows["level"] = level
        rows["id"] = level + ":" + rows["code"]
        rows = rows.drop_duplicates("id")
        n = db.upsert_df(rows, "admin_unit", key=["id"], columns=["id", "level", "code", "name", "wkt"],
                         geom_sql={"geom": "ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_GeomFromText(wkt, 4326)), 3))"})
        log.info("admin_unit[%s]: %d", level, n)
        total += n
    db.log_job("prg", total)
    return total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load()
