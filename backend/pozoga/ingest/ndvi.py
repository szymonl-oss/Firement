"""NDVI z MODIS Terra (MOD13A1 v061, 500 m, kompozyty 16-dniowe) przez Microsoft Planetary Computer.

Dla każdego kompozytu liczymy średni NDVI komórki H3 r6 z 49 punktów (środki komórek r8),
czytając podgląd COG w rozdzielczości ~1 km (tylko potrzebne bajty, przez HTTP range).
Wiosną niski NDVI na łąkach = zeszłoroczna sucha trawa, czyli paliwo dla wypalania.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import h3
import httpx
import numpy as np
import pandas as pd
import rasterio
from pyproj import Transformer

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"
COLLECTION = "modis-13A1-061"
PL_BBOX = [14.0, 49.0, 24.2, 55.0]
OVERVIEW = 2  # 500 m -> 1 km

DDL = """
CREATE TABLE IF NOT EXISTS ndvi_cell (
  h3 text NOT NULL, date date NOT NULL, ndvi real, n int,
  PRIMARY KEY (h3, date)
);
"""
SINU = "+proj=sinu +lon_0=0 +x_0=0 +y_0=0 +R=6371007.181 +units=m +no_defs"


def items(start: str, end: str) -> pd.DataFrame:
    rows, body = [], {"collections": [COLLECTION], "bbox": PL_BBOX, "datetime": f"{start}/{end}", "limit": 500}
    with httpx.Client(headers=HTTP_HEADERS, timeout=120) as c:
        url = STAC
        while url:
            r = c.post(url, json=body) if body else c.get(url)
            r.raise_for_status()
            d = r.json()
            for f in d["features"]:
                if not f["id"].startswith("MOD13A1"):
                    continue
                rows.append({"id": f["id"], "date": (f["properties"].get("start_datetime") or f["properties"]["datetime"])[:10],
                             "href": f["assets"]["500m_16_days_NDVI"]["href"]})
            nxt = [l for l in d.get("links", []) if l.get("rel") == "next"]
            if nxt and nxt[0].get("method", "GET") == "POST":
                body = nxt[0]["body"]
                url = nxt[0]["href"]
            elif nxt:
                url, body = nxt[0]["href"], None
            else:
                url = None
    return pd.DataFrame(rows).drop_duplicates("id")


def cell_points() -> pd.DataFrame:
    cells = [r["h3"] for r in db.query_rows("SELECT h3 FROM grid_cell")]
    rows = [(c, *h3.cell_to_latlng(ch)) for c in cells for ch in h3.cell_to_children(c, 8)]
    pts = pd.DataFrame(rows, columns=["h3", "lat", "lon"])
    x, y = Transformer.from_crs("EPSG:4326", SINU, always_xy=True).transform(pts.lon.to_numpy(), pts.lat.to_numpy())
    pts["x"], pts["y"] = x, y
    return pts


class Signer:
    def __init__(self):
        self.c = httpx.Client(headers=HTTP_HEADERS, timeout=60)
        self.token: str | None = None
        self.n = 0

    def __call__(self, href: str) -> str:
        if self.token is None or self.n > 300:
            r = self.c.get(SIGN, params={"href": href})
            r.raise_for_status()
            self.token = r.json()["href"].split("?", 1)[1]
            self.n = 0
        self.n += 1
        return f"{href}?{self.token}"


def read_tile(url: str, pts: pd.DataFrame) -> pd.DataFrame | None:
    try:
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY=3, GDAL_HTTP_RETRY_DELAY=2):
            with rasterio.open("/vsicurl/" + url) as s:
                b = s.bounds
                sub = pts[(pts.x >= b.left) & (pts.x < b.right) & (pts.y > b.bottom) & (pts.y <= b.top)]
                if sub.empty:
                    return None
                h, w = s.height // OVERVIEW, s.width // OVERVIEW
                a = s.read(1, out_shape=(h, w))
        r = ((b.top - sub.y.to_numpy()) / (b.top - b.bottom) * h).astype(int).clip(0, h - 1)
        c = ((sub.x.to_numpy() - b.left) / (b.right - b.left) * w).astype(int).clip(0, w - 1)
        v = a[r, c].astype(float)
        v[(v < -2000) | (v > 10000)] = np.nan
        return pd.DataFrame({"h3": sub.h3.to_numpy(), "v": v / 10000.0})
    except Exception as e:  # noqa: BLE001
        log.warning("NDVI %s: %s", url.split("?")[0][-60:], e)
        return None


def update(start: str = "2011-12-01", end: str | None = None) -> int:
    db.execute(DDL)
    end = end or date.today().isoformat()
    its = items(start, end)
    done = {str(r["date"]) for r in db.query_rows("SELECT DISTINCT date FROM ndvi_cell")}
    its = its[~its.date.isin(done)]
    log.info("NDVI: %d kafli (%d kompozytów) do pobrania", len(its), its.date.nunique())
    pts = cell_points()
    sign = Signer()
    total = 0
    with ThreadPoolExecutor(4) as ex:
        for d, grp in its.groupby("date"):
            urls = [sign(h) for h in grp.href]
            parts = [p for p in ex.map(lambda u: read_tile(u, pts), urls) if p is not None]
            if not parts:
                continue
            df = pd.concat(parts).dropna()
            agg = df.groupby("h3").v.agg(["mean", "size"]).reset_index().rename(columns={"mean": "ndvi", "size": "n"})
            agg["date"] = d
            db.upsert_df(agg[["h3", "date", "ndvi", "n"]], "ndvi_cell", ["h3", "date"])
            total += len(agg)
            log.info("NDVI %s: %d komórek, średnio %.3f", d, len(agg), agg.ndvi.mean())
    db.log_job("ndvi", total)
    return total


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("rasterio").setLevel(logging.ERROR)
    print(update(*(sys.argv[1:3])))
