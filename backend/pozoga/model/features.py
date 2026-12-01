"""Budowa cech dla modelu ryzyka (komórka H3 r6 × dzień).

Etykieta: >= 1 wykrycie roślinne VIIRS S-NPP w komórce danego dnia (jeden sensor przez cały okres
2012–2025, aby dołączenie kolejnych satelitów nie zawyżało liczby pożarów w późniejszych latach).

Historia pożarów liczona wyłącznie z lat WCZEŚNIEJSZYCH niż rok obserwacji (bez przecieku informacji).
"""
from __future__ import annotations

import logging

import holidays
import numpy as np
import pandas as pd

from .. import db

log = logging.getLogger(__name__)

STATIC_COLS = ["lc_forest", "lc_grass", "lc_crop", "lc_wetland", "lc_urban", "lc_water", "buildings", "buildings_wui",
               "road_km", "rail_km", "station_km", "lat", "lon"]
WEATHER_COLS = ["fwi", "ffmc", "dmc", "dc", "isi", "bui", "t_noon", "rh_noon", "wind_noon", "precip", "dry_days"]
CAL_COLS = ["doy_sin", "doy_cos", "month", "dow", "is_holiday", "is_weekend"]
HIST_COLS = ["hist_rate", "hist_rate_season"]
FEATURES = STATIC_COLS + WEATHER_COLS + CAL_COLS + HIST_COLS

PL_HOLIDAYS = holidays.Poland(years=range(2000, 2031))


def season(month: pd.Series | np.ndarray) -> np.ndarray:
    m = np.asarray(month)
    return np.where(np.isin(m, [3, 4, 5]), 1, np.where(np.isin(m, [7, 8, 9]), 2, 0))


def static_table() -> pd.DataFrame:
    df = db.query_df(f"""
        SELECT h3, weather_point, {', '.join(c for c in STATIC_COLS if c not in ('lat', 'lon'))},
               ST_Y(centroid) lat, ST_X(centroid) lon FROM grid_cell""")
    df["buildings"] = np.log1p(df["buildings"].fillna(0))
    df["buildings_wui"] = np.log1p(df["buildings_wui"].fillna(0))
    return df


def fire_days(source_filter: str = "source = 'VIIRS_SNPP'") -> pd.DataFrame:
    return db.query_df(f"""
        SELECT DISTINCT h3_r6 AS h3, acq_date AS date FROM hotspot
        WHERE NOT is_static AND firms_type IS DISTINCT FROM 3 AND {source_filter}""")


def history_table() -> pd.DataFrame:
    """Częstość dni z pożarem w komórce w latach poprzedzających (MODIS 2001+ i VIIRS), ogólna i sezonowa."""
    fd = db.query_df("""
        SELECT DISTINCT h3_r6 AS h3, acq_date AS date FROM hotspot
        WHERE NOT is_static AND firms_type IS DISTINCT FROM 3 AND source IN ('MODIS', 'VIIRS_SNPP')""")
    fd["date"] = pd.to_datetime(fd["date"])
    fd["year"] = fd.date.dt.year
    fd["season"] = season(fd.date.dt.month)
    per_year = fd.groupby(["h3", "year"]).size().rename("n").reset_index()
    per_year_s = fd.groupby(["h3", "year", "season"]).size().rename("n").reset_index()
    years = range(2002, 2031)
    out = []
    for y in years:
        prior = per_year[per_year.year < y].groupby("h3")["n"].sum() / (y - 2001)
        prior_s = per_year_s[per_year_s.year < y].groupby(["h3", "season"])["n"].sum() / (y - 2001)
        a = prior.rename("hist_rate").reset_index()
        b = prior_s.rename("hist_rate_season").reset_index()
        a["year"] = y
        b["year"] = y
        out.append((a, b))
    hist = pd.concat([a for a, _ in out])
    hist_s = pd.concat([b for _, b in out])
    return hist, hist_s


def weather_table(start=None, end=None) -> pd.DataFrame:
    where, params = [], []
    if start:
        where.append("date >= %s")
        params.append(start)
    if end:
        where.append("date <= %s")
        params.append(end)
    w = db.query_df(f"""SELECT point_id AS weather_point, date, {', '.join(WEATHER_COLS)}, is_forecast
                        FROM weather_daily {('WHERE ' + ' AND '.join(where)) if where else ''}""", params)
    w["date"] = pd.to_datetime(w["date"])
    return w


def add_calendar(df: pd.DataFrame) -> pd.DataFrame:
    d = df["date"]
    doy = d.dt.dayofyear
    df["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
    df["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
    df["month"] = d.dt.month
    df["dow"] = d.dt.dayofweek
    df["is_weekend"] = (df["dow"] >= 5).astype(int)
    hol = {pd.Timestamp(x) for x in PL_HOLIDAYS}
    df["is_holiday"] = d.isin(hol).astype(int)
    return df


def assemble(cells_days: pd.DataFrame, static: pd.DataFrame, weather: pd.DataFrame, hist, hist_s) -> pd.DataFrame:
    df = cells_days.merge(static, on="h3", how="left")
    df = df.merge(weather, on=["weather_point", "date"], how="inner")
    df["year"] = df.date.dt.year
    df["season"] = season(df.date.dt.month)
    df = df.merge(hist, on=["h3", "year"], how="left").merge(hist_s, on=["h3", "year", "season"], how="left")
    df[HIST_COLS] = df[HIST_COLS].fillna(0)
    return add_calendar(df)


def training_set(years=range(2012, 2026), neg_rate: float = 0.01, seed: int = 42) -> pd.DataFrame:
    """Wszystkie pozytywy + losowa próbka negatywów (z wagą 1/neg_rate)."""
    rng = np.random.default_rng(seed)
    static = static_table()
    cells = static["h3"].to_numpy()
    pos = fire_days()
    pos["date"] = pd.to_datetime(pos["date"])
    pos = pos[pos.date.dt.year.isin(list(years)) & pos.h3.isin(set(cells))]
    pos["label"] = 1
    days = pd.date_range(f"{min(years)}-01-01", f"{max(years)}-12-31", freq="D")
    n_total = len(cells) * len(days)
    n_neg = int(n_total * neg_rate)
    neg = pd.DataFrame({"h3": cells[rng.integers(0, len(cells), n_neg)],
                        "date": days[rng.integers(0, len(days), n_neg)]})
    neg = neg.merge(pos[["h3", "date"]], on=["h3", "date"], how="left", indicator=True)
    neg = neg[neg["_merge"] == "left_only"].drop(columns="_merge").drop_duplicates()
    neg["label"] = 0
    neg["weight"] = 1.0 / neg_rate
    pos["weight"] = 1.0
    cd = pd.concat([pos, neg], ignore_index=True)
    hist, hist_s = history_table()
    weather = weather_table(f"{min(years)}-01-01", f"{max(years)}-12-31")
    df = assemble(cd, static, weather.drop(columns="is_forecast"), hist, hist_s)
    log.info("Zbiór treningowy: %d wierszy (%d pozytywów)", len(df), int(df.label.sum()))
    return df
