"""NASA FIRMS — aktywne pożary (hotspoty) z satelitów VIIRS i MODIS.

* Archiwum: roczne pliki krajowe (bez klucza API) — zawierają pole `type`
  (0 = prawdopodobny pożar roślinności, 2 = inne statyczne źródło lądowe, np. przemysł).
* NRT: pliki 24h/7d dla Europy, odświeżane co kilka godzin (bez pola `type`).
* Opcjonalnie: luka między końcem archiwum a NRT uzupełniana przez API `area`
  (wymaga darmowego klucza FIRMS_MAP_KEY).
"""
from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from io import StringIO

import h3
import httpx
import numpy as np
import pandas as pd

from .. import db
from ..config import (DATA_DIR, H3_FINE, H3_GRID, HTTP_HEADERS, MODIS_YEARS, NOAA20_YEARS, PL_BBOX,
                      VIIRS_YEARS)

log = logging.getLogger(__name__)

BASE = "https://firms.modaps.eosdis.nasa.gov"
ARCHIVE = {
    # source -> (katalog, lata)
    "VIIRS_SNPP": ("viirs-snpp", VIIRS_YEARS),
    "VIIRS_NOAA20": ("viirs-jpss1", NOAA20_YEARS),
    "MODIS": ("modis", MODIS_YEARS),
}
NRT = {
    "VIIRS_SNPP": "active_fire/suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Europe_{w}.csv",
    "VIIRS_NOAA20": "active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Europe_{w}.csv",
    "VIIRS_NOAA21": "active_fire/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Europe_{w}.csv",
    "MODIS": "active_fire/modis-c6.1/csv/MODIS_C6_1_Europe_{w}.csv",
}
API_SOURCES = {"VIIRS_SNPP": "VIIRS_SNPP_NRT", "VIIRS_NOAA20": "VIIRS_NOAA20_NRT", "MODIS": "MODIS_NRT"}

COLUMNS = ["source", "acq_ts", "acq_date", "lat", "lon", "frp", "confidence", "daynight", "firms_type",
           "h3_r6", "h3_r8"]


def _poland_cells() -> set[str]:
    return set(db.query_df("SELECT h3 FROM grid_cell")["h3"])


def normalize(raw: pd.DataFrame, source: str, cells: set[str] | None = None) -> pd.DataFrame:
    """Ujednolica format CSV FIRMS i przypisuje komórki H3."""
    if raw.empty:
        return pd.DataFrame(columns=COLUMNS)
    df = raw.rename(columns={"latitude": "lat", "longitude": "lon"})
    minlon, minlat, maxlon, maxlat = PL_BBOX
    df = df[(df.lon.between(minlon, maxlon)) & (df.lat.between(minlat, maxlat))].copy()
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)
    t = df["acq_time"].astype(int).astype(str).str.zfill(4)
    df["acq_ts"] = pd.to_datetime(df["acq_date"] + " " + t.str[:2] + ":" + t.str[2:], utc=True)
    df["acq_date"] = df["acq_ts"].dt.date.astype(str)
    df["source"] = source
    df["confidence"] = df["confidence"].astype(str)
    df["firms_type"] = df["type"].astype("Int64") if "type" in df else pd.NA
    df["h3_r6"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(df.lat, df.lon)]
    if cells is not None:
        df = df[df.h3_r6.isin(cells)].copy()
    df["h3_r8"] = [h3.latlng_to_cell(a, b, H3_FINE) for a, b in zip(df.lat, df.lon)]
    df["acq_ts"] = df["acq_ts"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df["lat"] = df["lat"].round(5)
    df["lon"] = df["lon"].round(5)
    return df[COLUMNS]


def store(df: pd.DataFrame) -> int:
    if df.empty:
        return 0
    return db.upsert_df(df, "hotspot", key=["source", "acq_ts", "lat", "lon"], columns=COLUMNS,
                        geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"},
                        do_update=False)


def _get_csv(client: httpx.Client, url: str) -> pd.DataFrame:
    r = client.get(url)
    if r.status_code == 404:
        return pd.DataFrame()
    r.raise_for_status()
    if not r.text.strip() or r.text.count("\n") < 1:
        return pd.DataFrame()
    return pd.read_csv(StringIO(r.text))


def backfill(sources: list[str] | None = None, years: list[int] | None = None) -> int:
    """Pobiera archiwum roczne (pliki krajowe dla Polski)."""
    cells = _poland_cells()
    raw_dir = DATA_DIR / "raw" / "firms"
    raw_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    with httpx.Client(timeout=300, headers=HTTP_HEADERS, follow_redirects=True) as client:
        for source in sources or list(ARCHIVE):
            folder, yrs = ARCHIVE[source]
            for year in years or list(yrs):
                if year not in yrs:
                    continue
                cache = raw_dir / f"{folder}_{year}_Poland.csv"
                if cache.exists():
                    raw = pd.read_csv(cache)
                else:
                    raw = _get_csv(client, f"{BASE}/data/country/{folder}/{year}/{folder}_{year}_Poland.csv")
                    if raw.empty:
                        log.warning("Brak archiwum %s %s", source, year)
                        continue
                    raw.to_csv(cache, index=False)
                n = store(normalize(raw, source, cells))
                log.info("FIRMS %s %d: %d nowych", source, year, n)
                total += n
    db.log_job("firms_backfill", total)
    return total


def fill_gap_api(days_back: int = 400) -> int:
    """Uzupełnia okres między archiwum a NRT przez API FIRMS (wymaga FIRMS_MAP_KEY)."""
    key = os.environ.get("FIRMS_MAP_KEY")
    if not key:
        log.info("FIRMS_MAP_KEY nieustawiony — pomijam uzupełnianie luki przez API")
        return 0
    cells = _poland_cells()
    last = db.query_df("SELECT max(acq_date) d FROM hotspot WHERE firms_type IS NOT NULL")["d"].iloc[0]
    start = max(last + timedelta(days=1), date.today() - timedelta(days=days_back)) if last else date.today() - timedelta(days=days_back)
    bbox = ",".join(map(str, PL_BBOX))
    total = 0
    with httpx.Client(timeout=120, headers=HTTP_HEADERS) as client:
        for source, api_name in API_SOURCES.items():
            d = start
            while d < date.today():
                url = f"{BASE}/api/area/csv/{key}/{api_name}/{bbox}/10/{d.isoformat()}"
                total += store(normalize(_get_csv(client, url), source, cells))
                d += timedelta(days=10)
    db.log_job("firms_api_gap", total)
    return total


def update_nrt(window: str = "7d") -> int:
    """Pobiera bieżące hotspoty (24h lub 7d) dla Europy i zapisuje te z Polski."""
    cells = _poland_cells()
    total = 0
    with httpx.Client(timeout=120, headers=HTTP_HEADERS) as client:
        for source, path in NRT.items():
            try:
                df = normalize(_get_csv(client, f"{BASE}/data/{path.format(w=window)}"), source, cells)
                n = store(df)
                log.info("NRT %s: %d w Polsce, %d nowych", source, len(df), n)
                total += n
            except httpx.HTTPError as e:
                log.warning("NRT %s: %s", source, e)
    db.log_job("firms_nrt", total)
    return total


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "backfill"
    if cmd == "backfill":
        yrs = [int(y) for y in sys.argv[2:]] or None
        backfill(years=yrs)
    elif cmd == "nrt":
        update_nrt()
    elif cmd == "gap":
        fill_gap_api()
