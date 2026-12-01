"""Pokrycie terenu z ESA WorldCover 2021 (10 m) zagregowane do komórek H3.

Raster czytamy z decymacją do ~100 m (próbkowanie najbliższym sąsiadem), komórki
H3 rasteryzujemy na tę samą siatkę i liczymy udziały klas metodą bincount.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.transform import Affine
from shapely import wkt as swkt

from .. import db
from ..config import DATA_DIR

log = logging.getLogger(__name__)

DECIMATE = 10  # 10 m -> 100 m
# klasy WorldCover -> grupy
GROUPS = {
    "lc_forest": [10],
    "lc_grass": [20, 30, 60, 100],
    "lc_crop": [40],
    "lc_urban": [50],
    "lc_water": [80],
    "lc_wetland": [90, 95],
}


def aggregate(tiles_dir: Path | None = None) -> int:
    tiles_dir = tiles_dir or DATA_DIR / "raw" / "worldcover"
    cells = db.query_df("SELECT h3, ST_AsText(geom) wkt FROM grid_cell ORDER BY h3")
    geoms = [swkt.loads(w) for w in cells["wkt"]]
    n_cells = len(cells)
    counts = np.zeros((n_cells + 1, 256), dtype=np.int64)

    for tif in sorted(tiles_dir.glob("*.tif")):
        with rasterio.open(tif) as src:
            h, w = src.height // DECIMATE, src.width // DECIMATE
            data = src.read(1, out_shape=(h, w), resampling=Resampling.nearest)
            t = src.transform
            transform = Affine(t.a * DECIMATE, t.b, t.c, t.d, t.e * DECIMATE, t.f)
            bounds = rasterio.transform.array_bounds(h, w, transform)
        minx, miny, maxx, maxy = bounds[0], bounds[1], bounds[2], bounds[3]
        sel = [(g, i + 1) for i, g in enumerate(geoms)
               if g.bounds[2] >= minx and g.bounds[0] <= maxx and g.bounds[3] >= miny and g.bounds[1] <= maxy]
        if not sel:
            continue
        idx = rasterize(sel, out_shape=(h, w), transform=transform, fill=0, dtype="int32")
        mask = idx > 0
        flat = idx[mask].astype(np.int64) * 256 + data[mask].astype(np.int64)
        bc = np.bincount(flat, minlength=(n_cells + 1) * 256)
        counts += bc.reshape(n_cells + 1, 256)
        log.info("%s: %d komórek", tif.name, len(sel))

    counts = counts[1:]
    total = counts.sum(axis=1)
    total = np.where(total == 0, 1, total)
    out = pd.DataFrame({"h3": cells["h3"]})
    for col, classes in GROUPS.items():
        out[col] = (counts[:, classes].sum(axis=1) / total).round(4)
    db.update_df(out, "grid_cell", key="h3", columns=list(GROUPS.keys()))
    db.log_job("landcover", len(out))
    log.info("Pokrycie terenu: %d komórek, średni udział lasu %.1f%%", len(out), 100 * out.lc_forest.mean())
    return len(out)


def sample_points(pts: pd.DataFrame, half_window: int = 3, tiles_dir: Path | None = None) -> pd.DataFrame:
    """Udziały pokrycia terenu w oknie (2*half_window+1)² pikseli 100 m wokół punktów.

    pts: kolumny id, lat, lon. Zwraca id + lc_forest, lc_grass, lc_crop, lc_wetland, lc_urban.
    """
    tiles_dir = tiles_dir or DATA_DIR / "raw" / "worldcover"
    results = []
    for tif in sorted(tiles_dir.glob("*.tif")):
        with rasterio.open(tif) as src:
            b = src.bounds
            sub = pts[(pts.lon >= b.left) & (pts.lon < b.right) & (pts.lat > b.bottom) & (pts.lat <= b.top)]
            if sub.empty:
                continue
            h, w = src.height // DECIMATE, src.width // DECIMATE
            data = src.read(1, out_shape=(h, w), resampling=Resampling.nearest)
        k = half_window
        padded = np.pad(data, k, constant_values=0)
        offs = np.arange(-k, k + 1)
        for start in range(0, len(sub), 500_000):
            chunk = sub.iloc[start:start + 500_000]
            rows = ((b.top - chunk.lat.to_numpy()) / (b.top - b.bottom) * h).astype(int).clip(0, h - 1) + k
            cols = ((chunk.lon.to_numpy() - b.left) / (b.right - b.left) * w).astype(int).clip(0, w - 1) + k
            win = padded[rows[:, None, None] + offs[None, :, None], cols[:, None, None] + offs[None, None, :]]
            win = win.reshape(len(chunk), -1)
            valid = (win > 0).sum(axis=1).clip(min=1)
            part = pd.DataFrame({"id": chunk.id.to_numpy()})
            for col, classes in GROUPS.items():
                if col != "lc_water":
                    part[col] = (np.isin(win, classes).sum(axis=1) / valid).round(3)
            results.append(part)
        log.info("%s: %d punktów", tif.name, len(sub))
    if not results:
        return pd.DataFrame(columns=["id", "lc_forest", "lc_grass", "lc_crop", "lc_wetland", "lc_urban"])
    return pd.concat(results).drop_duplicates("id")


def sample_hotspots(only_missing: bool = True) -> int:
    where = "WHERE lc_forest IS NULL" if only_missing else ""
    hs = db.query_df(f"SELECT id, lat, lon FROM hotspot {where}")
    if hs.empty:
        return 0
    out = sample_points(hs)
    n = db.update_df(out, "hotspot", key="id", columns=["lc_forest", "lc_grass", "lc_crop", "lc_wetland", "lc_urban"])
    log.info("Pokrycie terenu dla %d hotspotów", n)
    return n


def landcover_class(forest: float, grass: float, crop: float, wetland: float, urban: float) -> str:
    """Klasa incydentu wg dominującego pokrycia w otoczeniu."""
    if wetland >= 0.2:
        return "torfowisko/mokradło"
    if urban >= 0.4:
        return "zabudowa"
    if forest >= 0.5:
        return "las"
    if grass >= 0.35 and grass >= crop:
        return "łąki/nieużytki"
    if crop >= 0.5:
        return "uprawy"
    if forest >= 0.25:
        return "las/mozaika"
    return "mozaika rolna"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    aggregate()
