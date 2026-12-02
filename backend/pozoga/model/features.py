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
FEATURES_V1 = STATIC_COLS + WEATHER_COLS + CAL_COLS + HIST_COLS

# --- v2: stan wolnozmienny, dostępny co najmniej 7 dni przed dniem docelowym (prognoza do 7 dni bez przecieku)
BDL_COLS = ["bdl_pine", "bdl_conif", "bdl_young", "bdl_dry_site", "bdl_age"]
SOIL_COLS = ["gwettop", "gwetroot", "gwettop_anom", "prec30_power", "t2m_max_anom"]
NDVI_COLS = ["ndvi", "ndvi_anom"]
FIRE_COLS = ["days_since_fire", "fire_days_365"]
SLOW_COLS = SOIL_COLS + NDVI_COLS + FIRE_COLS
FEATURES = FEATURES_V1 + BDL_COLS + SLOW_COLS

SLOW_LAG = 10      # dni: wilgotność gleby i opad z MERRA-2 (POWER ma 2–4 dni opóźnienia + 7 dni horyzontu)
NDVI_LAG = 28      # dni: kompozyt 16-dniowy MOD13A1 publikowany ok. 3 tyg. po dacie początkowej
FIRE_LAG = 8       # dni: tylko pożary znane w dniu wydania prognozy na 7 dni
CLIM_YEARS = (2012, 2021)  # klimatologia anomalii liczona wyłącznie z lat treningowych

PL_HOLIDAYS = holidays.Poland(years=range(2000, 2031))


def season(month: pd.Series | np.ndarray) -> np.ndarray:
    m = np.asarray(month)
    return np.where(np.isin(m, [3, 4, 5]), 1, np.where(np.isin(m, [7, 8, 9]), 2, 0))


def static_table() -> pd.DataFrame:
    df = db.query_df(f"""
        SELECT h3, weather_point, power_node, {', '.join(c for c in STATIC_COLS if c not in ('lat', 'lon'))},
               {', '.join(BDL_COLS)}, ST_Y(centroid) lat, ST_X(centroid) lon FROM grid_cell""")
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


def assemble(cells_days: pd.DataFrame, static: pd.DataFrame, weather: pd.DataFrame, hist, hist_s,
             slow: "SlowState | None" = None) -> pd.DataFrame:
    df = cells_days.merge(static, on="h3", how="left")
    df = df.merge(weather, on=["weather_point", "date"], how="inner")
    df["year"] = df.date.dt.year
    df["season"] = season(df.date.dt.month)
    df = df.merge(hist, on=["h3", "year"], how="left").merge(hist_s, on=["h3", "year", "season"], how="left")
    df[HIST_COLS] = df[HIST_COLS].fillna(0)
    df = add_calendar(df)
    if slow is not None:
        df = slow.attach(df)
    return df


class SlowState:
    """Cechy wolnozmienne (gleba, roślinność, historia pożarów) z opóźnieniem względem dnia docelowego."""

    def __init__(self, start=None, end=None):
        lo = pd.Timestamp(start or "2011-01-01") - pd.Timedelta(days=420)
        hi = pd.Timestamp(end or "2031-01-01")
        # --- MERRA-2 (NASA POWER): wilgotność gleby, opad 30 dni, anomalie
        p = db.query_df("""SELECT node_id AS power_node, date, gwettop, gwetroot, prec, t2m_max FROM power_daily
                           ORDER BY node_id, date""")
        p["date"] = pd.to_datetime(p["date"]).astype("datetime64[ns]")
        p["prec30_power"] = p.groupby("power_node")["prec"].transform(lambda s: s.rolling(30, min_periods=20).sum())
        p["t2m_max7"] = p.groupby("power_node")["t2m_max"].transform(lambda s: s.rolling(7, min_periods=5).mean())
        p["woy"] = p.date.dt.dayofyear // 7
        clim = p[p.date.dt.year.between(*CLIM_YEARS)].groupby(["power_node", "woy"])[["gwettop", "t2m_max7"]].mean()
        p = p.join(clim.rename(columns={"gwettop": "c_gw", "t2m_max7": "c_t"}), on=["power_node", "woy"])
        p["gwettop_anom"] = p.gwettop - p.c_gw
        p["t2m_max_anom"] = p.t2m_max7 - p.c_t
        p["date"] = p["date"] + pd.Timedelta(days=SLOW_LAG)  # wartość z D-10 przypisana do dnia D
        self.power = p[["power_node", "date", "gwettop", "gwetroot", "gwettop_anom", "prec30_power", "t2m_max_anom"]]
        # --- NDVI MODIS (kompozyty 16-dniowe)
        n = db.query_df("SELECT h3, date, ndvi FROM ndvi_cell WHERE date BETWEEN %s AND %s", (lo.date(), hi.date()))
        n["date"] = pd.to_datetime(n["date"]).astype("datetime64[ns]")
        n["cdoy"] = n.date.dt.dayofyear
        nclim = db.query_df("""SELECT h3, extract(doy FROM date)::int cdoy, avg(ndvi) c FROM ndvi_cell
                               WHERE extract(year FROM date) BETWEEN %s AND %s GROUP BY 1, 2""", CLIM_YEARS)
        n = n.merge(nclim, on=["h3", "cdoy"], how="left")
        n["ndvi_anom"] = n.ndvi - n.c
        self.ndvi = n[["h3", "date", "ndvi", "ndvi_anom"]].sort_values("date")
        # --- historia pożarów (MODIS + VIIRS, bez źródeł statycznych)
        f = db.query_df("""SELECT DISTINCT h3_r6 AS h3, acq_date AS date FROM hotspot
                           WHERE NOT is_static AND NOT excluded AND firms_type IS DISTINCT FROM 3""")
        f["date"] = pd.to_datetime(f["date"]).astype("datetime64[ns]")
        f = f.sort_values(["h3", "date"])
        f["cum"] = f.groupby("h3").cumcount() + 1
        self.fires = f.sort_values("date")

    def attach(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.assign(date=pd.to_datetime(df["date"]).astype("datetime64[ns]"))
        df = df.merge(self.power, on=["power_node", "date"], how="left")
        df["_k"] = np.arange(len(df))
        # NDVI: ostatni kompozyt z datą <= D-28
        q = df[["_k", "h3", "date"]].assign(t=df.date - pd.Timedelta(days=NDVI_LAG)).sort_values("t")
        m = pd.merge_asof(q, self.ndvi.rename(columns={"date": "t"}), on="t", by="h3", direction="backward",
                          tolerance=pd.Timedelta(days=40))
        df = df.merge(m[["_k", "ndvi", "ndvi_anom"]], on="_k", how="left")
        # pożary: dni od ostatniego (<= D-8) i liczba dni z pożarem w oknie 365 dni przed D-8
        fr = self.fires.rename(columns={"date": "t"})
        q = df[["_k", "h3", "date"]].assign(t=df.date - pd.Timedelta(days=FIRE_LAG)).sort_values("t")
        a = pd.merge_asof(q, fr.assign(last=fr.t), on="t", by="h3", direction="backward")
        q2 = q.assign(t=q.t - pd.Timedelta(days=365)).sort_values("t")
        b = pd.merge_asof(q2, fr, on="t", by="h3", direction="backward")
        a = a.set_index("_k")
        b = b.set_index("_k")
        out = pd.DataFrame(index=a.index)
        out["days_since_fire"] = (a["date"] - a["last"]).dt.days.fillna(9999).clip(upper=9999)
        out["fire_days_365"] = a["cum"].fillna(0) - b["cum"].reindex(a.index).fillna(0)
        df = df.merge(out, left_on="_k", right_index=True, how="left").drop(columns="_k")
        return df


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
    slow = SlowState(f"{min(years)}-01-01", f"{max(years)}-12-31")
    df = assemble(cd, static, weather.drop(columns="is_forecast"), hist, hist_s, slow)
    log.info("Zbiór treningowy: %d wierszy (%d pozytywów)", len(df), int(df.label.sum()))
    return df
