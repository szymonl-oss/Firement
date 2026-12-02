"""Dane archiwalne dla odtworzenia zdarzeń (replay) i backtestu progów Delta.

* Stany wód — dobowe archiwum IMGW (`dane_hydrologiczne/dobowe/{rok}/codz_{rok}.zip`, rok hydrologiczny
  XI–X; kolumny: kod stacji, nazwa, rzeka, rok hydr., miesiąc hydr., dzień, stan [cm], przepływ, temp., miesiąc kalendarzowy).
  Kody stacji = identyfikatory `hydro_station`. Uwaga: to średnie dobowe — kulminacje chwilowe są wyższe.
* Prognozy archiwalne — Open-Meteo Previous Runs API: dla dnia D i wyprzedzenia k wartości godzinowe
  z przebiegu modelu sprzed k dni (`*_previous_dayK`), agregowane do doby lokalnej (Europe/Warsaw):
  porywy max, opad Σ, śnieg Σ, Tmax, Tmin, najgroźniejszy kod pogody → `hazard_forecast_archive`.
* Weryfikacja — reanaliza ERA5 (Open-Meteo Historical Weather API) w tych samych węzłach → `hazard_obs_era5`.

Ostrzeżenia IMGW nie mają otwartego archiwum — odtworzenie idzie bez nich (wariant konserwatywny).
Zapytania idą sekwencyjnie, małymi paczkami punktów, z ponawianiem po 429 (limit darmowego API).
"""
from __future__ import annotations

import io
import logging
import time
import zipfile
from datetime import date

import httpx
import pandas as pd

from .. import db
from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)

HYDRO_URL = "https://danepubliczne.imgw.pl/data/dane_pomiarowo_obserwacyjne/dane_hydrologiczne/dobowe/{y}/codz_{y}.zip"
PREV_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
ERA5_URL = "https://archive-api.open-meteo.com/v1/archive"
RAW = DATA_DIR / "raw" / "imgw" / "hydro_daily"
VARS = ["wind_gusts_10m", "precipitation", "snowfall", "temperature_2m", "weather_code"]
LEADS = range(0, 4)
CHUNK = 8                 # punktów w jednym zapytaniu
PAUSE = 2.0               # s między zapytaniami

DDL = """
CREATE TABLE IF NOT EXISTS hydro_obs_daily (station_id text, date date, level_cm real, PRIMARY KEY (station_id, date));
CREATE TABLE IF NOT EXISTS hazard_forecast_archive (
  node_id text, date date, lead smallint, gust_max real, precip real, snow real, tmax real, tmin real, wcode int,
  PRIMARY KEY (node_id, date, lead));
CREATE TABLE IF NOT EXISTS hazard_obs_era5 (
  node_id text, date date, gust_max real, precip real, snow real, tmax real, tmin real, PRIMARY KEY (node_id, date));
"""


# ------------------------------------------------------------------ stany wód (IMGW, dobowe)
def parse_codz(raw: bytes) -> pd.DataFrame:
    """CSV IMGW (cp1250, CRLF, pola w cudzysłowach) → station_id, date, level_cm. Brak danych: 9999."""
    text = raw.decode("cp1250").replace('"', "")
    df = pd.read_csv(io.StringIO(text), header=None, usecols=[0, 3, 4, 5, 6, 9],
                     names=["station_id", "hyear", "hmonth", "day", "level_cm", "month"], dtype={0: str})
    df["year"] = df.hyear - (df.month >= 11).astype(int)          # XI i XII należą do poprzedniego roku kalendarzowego
    df["date"] = pd.to_datetime(dict(year=df.year, month=df.month, day=df.day), errors="coerce").dt.date
    df = df[df.date.notna() & (df.level_cm < 9999)]
    return df[["station_id", "date", "level_cm"]].astype({"level_cm": float})


def hydro_daily(years=(2024, 2025)) -> int:
    RAW.mkdir(parents=True, exist_ok=True)
    n = 0
    with httpx.Client(headers=HTTP_HEADERS, follow_redirects=True) as client:
        for y in years:
            path = RAW / f"codz_{y}.zip"
            if not path.exists():
                r = client.get(HYDRO_URL.format(y=y), timeout=300)
                r.raise_for_status()
                path.write_bytes(r.content)
            with zipfile.ZipFile(path) as z:
                df = parse_codz(z.read(z.namelist()[0]))
            n += db.upsert_df(df, "hydro_obs_daily", key=["station_id", "date"])
            log.info("hydro dobowe %s: %d wierszy", y, len(df))
    return n


# ------------------------------------------------------------------ Open-Meteo
def _get(client: httpx.Client, url: str, params: dict) -> list[dict]:
    for attempt in range(8):
        try:
            r = client.get(url, params=params, timeout=180)
        except httpx.TransportError as e:
            log.warning("Open-Meteo: %s — ponawiam", e)
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code == 429:
            log.warning("Open-Meteo 429 — czekam")
            time.sleep(60 * (attempt + 1))
            continue
        r.raise_for_status()
        js = r.json()
        return js if isinstance(js, list) else [js]
    raise RuntimeError("limit zapytań Open-Meteo")


def daily_from_hourly(h: dict, suffix: str = "") -> pd.DataFrame:
    """Godzinowe → doba lokalna: porywy max, opad Σ, śnieg Σ, Tmax, Tmin, kod pogody max."""
    df = pd.DataFrame({"time": pd.to_datetime(h["time"])})
    for v in VARS:
        key = v + suffix
        if key in h:
            df[v] = pd.to_numeric(pd.Series(h[key]), errors="coerce")
    df["date"] = df.time.dt.date
    g = df.groupby("date")
    out = pd.DataFrame({"gust_max": g.wind_gusts_10m.max(), "precip": g.precipitation.sum(min_count=18),
                        "snow": g.snowfall.sum(min_count=18), "tmax": g.temperature_2m.max(), "tmin": g.temperature_2m.min()})
    if "weather_code" in df:
        out["wcode"] = g.weather_code.max()
    return out[g.size() >= 18].reset_index()


def _nodes(step: int = 1) -> pd.DataFrame:
    return db.query_df("SELECT id, lat, lon FROM power_node ORDER BY id").iloc[::step]


def _sfx(k: int) -> str:
    """Wyprzedzenie 0 = najnowszy przebieg (zmienna bez sufiksu), k ≥ 1 = przebieg sprzed k dni."""
    return f"_previous_day{k}" if k else ""


def _done(table: str, start: str, end: str) -> set[str]:
    """Węzły, które mają już oba krańce zakresu (wznawianie przerwanego pobierania)."""
    return {r["node_id"] for r in db.query_rows(
        f"SELECT node_id FROM {table} WHERE date IN (%s, %s) GROUP BY node_id HAVING count(DISTINCT date) = 2", (start, end))}


def forecast_archive(start: str, end: str, step: int = 1, leads=LEADS) -> int:
    nodes = _nodes(step)
    done = _done("hazard_forecast_archive", start, end)
    nodes = nodes[~nodes.id.isin(done)]
    hourly = ",".join(v + _sfx(k) for v in VARS for k in leads)
    n = 0
    with httpx.Client(headers=HTTP_HEADERS) as client:
        for i in range(0, len(nodes), CHUNK):
            ch = nodes.iloc[i:i + CHUNK]
            js = _get(client, PREV_URL, {"latitude": ",".join(map(str, ch.lat)), "longitude": ",".join(map(str, ch.lon)),
                                         "hourly": hourly, "start_date": start, "end_date": end,
                                         "timezone": "Europe/Warsaw", "wind_speed_unit": "kmh"})
            rows = []
            for nid, d in zip(ch.id, js):
                for k in leads:
                    x = daily_from_hourly(d["hourly"], _sfx(k))
                    x["node_id"], x["lead"] = nid, k
                    rows.append(x)
            df = pd.concat(rows, ignore_index=True)
            df["wcode"] = df.wcode.round().astype("Int64")
            n += db.upsert_df(df, "hazard_forecast_archive", key=["node_id", "date", "lead"],
                              columns=["node_id", "date", "lead", "gust_max", "precip", "snow", "tmax", "tmin", "wcode"])
            log.info("prognozy archiwalne %s…%s: %d/%d węzłów", start, end, i + len(ch), len(nodes))
            time.sleep(PAUSE)
    return n


def era5(start: str, end: str, step: int = 1) -> int:
    nodes = _nodes(step)
    done = _done("hazard_obs_era5", start, end)
    nodes = nodes[~nodes.id.isin(done)]
    n = 0
    with httpx.Client(headers=HTTP_HEADERS) as client:
        for i in range(0, len(nodes), CHUNK):
            ch = nodes.iloc[i:i + CHUNK]
            js = _get(client, ERA5_URL, {"latitude": ",".join(map(str, ch.lat)), "longitude": ",".join(map(str, ch.lon)),
                                         "hourly": ",".join(VARS[:4]), "start_date": start, "end_date": end,
                                         "timezone": "Europe/Warsaw", "wind_speed_unit": "kmh", "models": "era5"})
            rows = []
            for nid, d in zip(ch.id, js):
                x = daily_from_hourly(d["hourly"])
                x["node_id"] = nid
                rows.append(x)
            df = pd.concat(rows, ignore_index=True)
            n += db.upsert_df(df, "hazard_obs_era5", key=["node_id", "date"],
                              columns=["node_id", "date", "gust_max", "precip", "snow", "tmax", "tmin"])
            log.info("ERA5 %s…%s: %d/%d węzłów", start, end, i + len(ch), len(nodes))
            time.sleep(PAUSE)
    return n


# zakresy: odtworzenie powodzi IX 2024 (wszystkie węzły) i backtest IX 2024 – II 2025 (co 3. węzeł)
REPLAY = ("2024-09-05", "2024-09-25")
BACKTEST = ("2024-09-01", "2025-02-28")
BACKTEST_STEP = 3


def update(what: str = "all") -> dict:
    db.execute(DDL)
    out = {}
    if what in ("all", "hydro"):
        out["hydro"] = hydro_daily()
    if what in ("all", "replay"):
        out["replay"] = forecast_archive(*REPLAY)
    if what in ("all", "backtest"):
        out["backtest_fc"] = forecast_archive(*BACKTEST, step=BACKTEST_STEP, leads=range(1, 4))
        out["backtest_era5"] = era5(*BACKTEST, step=BACKTEST_STEP)
    db.log_job("hazards_archive", sum(out.values()))
    return out


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(update(sys.argv[1] if len(sys.argv) > 1 else "all"))
