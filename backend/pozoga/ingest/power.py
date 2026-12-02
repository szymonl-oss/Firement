"""Reanaliza MERRA-2 przez NASA POWER: pogoda w siatce ~0,5° i wilgotność gleby (dziennie, 1981+).

Uzupełnia punktowe stacje IMGW o wielkości, których stacje nie mierzą: wilgotność powierzchniowej
warstwy gleby (GWETTOP, 0–5 cm) i strefy korzeniowej (GWETROOT), oraz daje pogodę z siatki zamiast
z najbliższej stacji. (ERA5 wymaga konta w Copernicus CDS; MERRA-2 przez POWER jest otwarta.)
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta

import h3
import httpx
import numpy as np
import pandas as pd

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)
API = "https://power.larc.nasa.gov/api/temporal/daily/point"
PARAMS = {"T2M": "t2m", "T2M_MAX": "t2m_max", "RH2M": "rh2m", "WS2M": "ws2m", "PRECTOTCORR": "prec",
          "GWETTOP": "gwettop", "GWETROOT": "gwetroot"}
LAT_STEP, LON_STEP = 0.5, 0.625  # siatka MERRA-2

DDL = """
CREATE TABLE IF NOT EXISTS power_node (id text PRIMARY KEY, lat double precision, lon double precision);
CREATE TABLE IF NOT EXISTS power_daily (
  node_id text NOT NULL, date date NOT NULL,
  t2m real, t2m_max real, rh2m real, ws2m real, prec real, gwettop real, gwetroot real,
  PRIMARY KEY (node_id, date)
);
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS power_node text;
"""


def nodes() -> pd.DataFrame:
    """Węzły siatki MERRA-2 najbliższe środkom komórek H3."""
    cells = db.query_df("SELECT h3 FROM grid_cell")
    ll = np.array([h3.cell_to_latlng(c) for c in cells.h3])
    nlat = np.round(ll[:, 0] / LAT_STEP) * LAT_STEP
    nlon = np.round(ll[:, 1] / LON_STEP) * LON_STEP
    cells["power_node"] = [f"{a:.3f}_{b:.3f}" for a, b in zip(nlat, nlon)]
    db.update_df(cells, "grid_cell", "h3", ["power_node"])
    n = cells.drop_duplicates("power_node").copy()
    n["lat"] = [float(x.split("_")[0]) for x in n.power_node]
    n["lon"] = [float(x.split("_")[1]) for x in n.power_node]
    n = n.rename(columns={"power_node": "id"})[["id", "lat", "lon"]]
    db.upsert_df(n, "power_node", ["id"])
    return n


async def _fetch(client, sem, node, start: date, end: date) -> pd.DataFrame | None:
    params = {"parameters": ",".join(PARAMS), "community": "AG", "latitude": node.lat, "longitude": node.lon,
              "start": start.strftime("%Y%m%d"), "end": end.strftime("%Y%m%d"), "format": "JSON"}
    async with sem:
        for attempt in range(5):
            try:
                r = await client.get(API, params=params)
                if r.status_code == 200:
                    p = r.json()["properties"]["parameter"]
                    df = pd.DataFrame({PARAMS[k]: pd.Series(v) for k, v in p.items()})
                    df = df.replace(-999.0, np.nan)
                    df.index = pd.to_datetime(df.index, format="%Y%m%d")
                    df = df.dropna(how="all").rename_axis("date").reset_index()
                    df["node_id"] = node.id
                    return df
                log.warning("POWER %s: %s", node.id, r.status_code)
            except httpx.HTTPError as e:
                log.warning("POWER %s: %s", node.id, e)
            await asyncio.sleep(5 * (attempt + 1))
    return None


async def _run(nds: pd.DataFrame, start: date, end: date) -> int:
    sem = asyncio.Semaphore(3)
    total = 0
    async with httpx.AsyncClient(headers=HTTP_HEADERS, timeout=180) as client:
        tasks = [_fetch(client, sem, n, start, end) for n in nds.itertuples()]
        for i, fut in enumerate(asyncio.as_completed(tasks)):
            df = await fut
            if df is not None and len(df):
                db.upsert_df(df, "power_daily", ["node_id", "date"])
                total += len(df)
            if i % 10 == 0:
                log.info("POWER: %d/%d węzłów, %d wierszy", i + 1, len(nds), total)
    return total


def update(start: date | None = None, end: date | None = None) -> int:
    db.execute(DDL)
    nds = nodes()
    if start is None:
        last = db.query_rows("SELECT max(date) d FROM power_daily")[0]["d"]
        start = (last - timedelta(days=10)) if last else date(2011, 10, 1)
    end = end or date.today()
    n = asyncio.run(_run(nds, start, end))
    db.log_job("power_daily", n)
    return n


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else None
    print(update(s))
