"""Pogoda pożarowa: obserwacje IMGW (historia), met.no (prognoza).

Punkty pogodowe = stacje synoptyczne IMGW (~60, rozstaw ~70 km) — tak jak w krajowym
systemie prognozowania zagrożenia pożarowego lasów. Komórka siatki dostaje dane z najbliższej
stacji nizinnej (z pominięciem stacji wysokogórskich i platformy morskiej).

Dane dzienne do FWI (termin 12 UTC ≈ 13–14 czasu lokalnego):
  temperatura, wilgotność względna, prędkość wiatru (km/h), opad 24 h (suma WO6G z terminów 18, 00, 06, 12).
"""
from __future__ import annotations

import logging
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

from .. import db
from ..analytics.fwi import compute_series
from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)

RAW = DATA_DIR / "raw" / "imgw"
EXCLUDE = {"KASPROWY WIERCH", "ŚNIEŻKA", "PLATFORMA", "PETROBALTIC"}  # nie reprezentują terenu nizinnego

# pozycje kolumn w plikach s_t_*.csv (wg s_t_format.txt)
COL = {"nsp": 0, "name": 1, "y": 2, "m": 3, "d": 4, "h": 5, "wdir": 23, "wind": 25, "temp": 29, "rh": 37,
       "p6": 48, "p6_status": 49}


# ---------------------------------------------------------------- stacje
def load_stations() -> pd.DataFrame:
    """Współrzędne stacji z listy NOAA ISD (indeks WMO 12xxx)."""
    isd = pd.read_csv(RAW / "isd-history.csv", dtype=str)
    isd = isd[(isd["CTRY"] == "PL") & isd["USAF"].str.match(r"^12\d{3}0$")].copy()
    isd["wmo"] = isd["USAF"].str[:5].astype(int)
    isd["lat"] = isd["LAT"].astype(float)
    isd["lon"] = isd["LON"].astype(float)
    isd["end"] = pd.to_datetime(isd["END"], format="%Y%m%d", errors="coerce")
    isd = isd.sort_values("end").drop_duplicates("wmo", keep="last")
    return isd[["wmo", "STATION NAME", "lat", "lon"]].rename(columns={"STATION NAME": "isd_name"})


# ---------------------------------------------------------------- archiwum IMGW
def _read_term_csv(fp) -> pd.DataFrame:
    df = pd.read_csv(fp, header=None, encoding="cp1250", usecols=list(COL.values()), dtype=str, low_memory=False)
    df.columns = list(COL.keys())
    return df


def parse_archive(years: list[int] | None = None) -> pd.DataFrame:
    """Czyta pliki zip IMGW i zwraca dzienne wartości z terminu 12 UTC."""
    frames = []
    for zp in sorted(RAW.glob("*_s.zip")):
        year = int(zp.name[:4])
        if years and year not in years:
            continue
        with zipfile.ZipFile(zp) as z:
            for name in z.namelist():
                with z.open(name) as fp:
                    frames.append(_read_term_csv(fp))
    raw = pd.concat(frames, ignore_index=True)
    raw = raw[raw.h.isin(["00", "06", "12", "18"])]
    for c in ("wdir", "wind", "temp", "rh", "p6"):
        raw[c] = pd.to_numeric(raw[c], errors="coerce")
    # status 9 = brak zjawiska -> 0 mm; status 8 = brak pomiaru -> NaN
    raw.loc[raw.p6_status == "9", "p6"] = 0.0
    raw.loc[raw.p6_status == "8", "p6"] = np.nan
    raw["ts"] = pd.to_datetime(raw.y + "-" + raw.m + "-" + raw.d + " " + raw.h + ":00", utc=True)
    raw["wmo"] = 12000 + raw.nsp.str[-3:].astype(int)
    raw = raw.sort_values(["wmo", "ts"]).drop_duplicates(["wmo", "ts"])
    return raw[["wmo", "name", "ts", "wdir", "wind", "temp", "rh", "p6"]]


def to_daily(raw: pd.DataFrame) -> pd.DataFrame:
    """Termin 12 UTC + opad za 24 h przed terminem (18, 00, 06, 12)."""
    raw = raw.copy()
    # opad przypisujemy do "dnia FWI": terminy 18 UTC należą do dnia następnego
    raw["fwi_day"] = (raw.ts + pd.Timedelta(hours=6)).dt.floor("D").dt.date  # 18->D+1 00, 00,06,12 -> D
    rain = raw.groupby(["wmo", "fwi_day"])["p6"].agg(lambda s: s.sum(min_count=1)).rename("precip")
    noon = raw[raw.ts.dt.hour == 12].copy()
    noon["fwi_day"] = noon.ts.dt.date
    noon = noon.set_index(["wmo", "fwi_day"])[["temp", "rh", "wind", "wdir", "name"]]
    daily = noon.join(rain, how="left").reset_index().rename(columns={"wmo": "point_id", "fwi_day": "date"})
    daily["wind"] = daily["wind"] * 3.6  # m/s -> km/h
    daily = daily.rename(columns={"temp": "t_noon", "rh": "rh_noon", "wind": "wind_noon", "wdir": "wdir_noon"})
    return daily


# ---------------------------------------------------------------- zapis
def upsert_points(names: pd.DataFrame) -> pd.DataFrame:
    st = load_stations()
    pts = names.merge(st, left_on="point_id", right_on="wmo", how="inner")
    pts = pts[~pts["name"].str.upper().isin(EXCLUDE)]
    db.upsert_df(pts.rename(columns={"point_id": "id"}), "weather_point", key=["id"], columns=["id", "lat", "lon"],
                 geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})
    db.upsert_df(pts.assign(id=pts.point_id.astype(str)).rename(columns={"name": "nm"}).assign(name=lambda d: d.nm.str.title()),
                 "imgw_station", key=["id"], columns=["id", "name", "lat", "lon"],
                 geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})
    log.info("Punkty pogodowe (stacje IMGW): %d", len(pts))
    return pts


def map_grid() -> None:
    """Każda komórka -> najbliższa stacja."""
    db.execute("""
        UPDATE grid_cell g SET weather_point = s.id FROM (
            SELECT g2.h3, (SELECT w.id FROM weather_point w ORDER BY w.geom <-> g2.centroid LIMIT 1) id
            FROM grid_cell g2) s WHERE g.h3 = s.h3""")


WEATHER_COLS = ["point_id", "date", "t_noon", "rh_noon", "wind_noon", "wdir_noon", "precip", "ffmc", "dmc", "dc",
                "isi", "bui", "fwi", "dry_days", "is_forecast"]


def recompute_fwi(daily: pd.DataFrame) -> pd.DataFrame:
    """Uzupełnia brakujące dni (interpolacja krótkich luk) i liczy FWI."""
    out = []
    for pid, g in daily.groupby("point_id"):
        g = g.set_index(pd.to_datetime(g["date"])).sort_index()
        idx = pd.date_range(g.index.min(), g.index.max(), freq="D")
        g = g.reindex(idx)
        g["point_id"] = pid
        for c in ("t_noon", "rh_noon", "wind_noon", "wdir_noon"):
            g[c] = g[c].interpolate(limit=5, limit_direction="both")
        g["precip"] = g["precip"].fillna(0.0)
        g["is_forecast"] = g.get("is_forecast", False)
        g["is_forecast"] = g["is_forecast"].fillna(False).astype(bool)
        g["date"] = g.index.date
        out.append(g.reset_index(drop=True))
    df = pd.concat(out, ignore_index=True)
    df = compute_series(df)
    for c in ("ffmc", "dmc", "dc", "isi", "bui", "fwi", "t_noon", "rh_noon", "wind_noon", "precip"):
        df[c] = df[c].astype(float).round(2)
    return df


def store(df: pd.DataFrame) -> int:
    valid = set(db.query_df("SELECT id FROM weather_point")["id"])
    df = df[df.point_id.isin(valid)]
    df = df.assign(date=pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d"))
    return db.upsert_df(df, "weather_daily", key=["point_id", "date"], columns=WEATHER_COLS)


def backfill(years: list[int] | None = None) -> int:
    raw = parse_archive(years)
    daily = to_daily(raw)
    names = daily.groupby("point_id")["name"].agg(lambda s: s.mode().iat[0]).reset_index()
    upsert_points(names)
    map_grid()
    df = recompute_fwi(daily.drop(columns=["name"]))
    n = store(df)
    (DATA_DIR / "derived").mkdir(exist_ok=True)
    df.to_parquet(DATA_DIR / "derived" / "weather_daily.parquet")
    log.info("weather_daily: %d wierszy, %d stacji, %s – %s", n, df.point_id.nunique(), df.date.min(), df.date.max())
    db.log_job("weather_backfill", n)
    return n


# ---------------------------------------------------------------- bieżące dane i prognoza
def _metno_daily(client: httpx.Client, lat: float, lon: float) -> pd.DataFrame:
    r = client.get("https://api.met.no/weatherapi/locationforecast/2.0/compact",
                   params={"lat": round(lat, 3), "lon": round(lon, 3)})
    r.raise_for_status()
    rows = []
    for t in r.json()["properties"]["timeseries"]:
        ts = pd.Timestamp(t["time"])
        inst = t["data"]["instant"]["details"]
        p1 = t["data"].get("next_1_hours", {}).get("details", {}).get("precipitation_amount")
        p6 = t["data"].get("next_6_hours", {}).get("details", {}).get("precipitation_amount")
        rows.append({"ts": ts, "temp": inst.get("air_temperature"), "rh": inst.get("relative_humidity"),
                     "wind": inst.get("wind_speed"), "wdir": inst.get("wind_from_direction"), "p1": p1, "p6": p6})
    df = pd.DataFrame(rows)
    # opad godzinowy tam, gdzie jest, w dalszym horyzoncie 6-godzinny rozłożony równo
    df["p"] = df["p1"]
    df.loc[df.p.isna() & df.p6.notna(), "p"] = df["p6"] / 6
    df = df.set_index("ts").resample("1h").agg({"temp": "mean", "rh": "mean", "wind": "mean", "wdir": "mean",
                                                 "p": "first"})
    df["p"] = df["p"].ffill(limit=5).fillna(0)
    df["fwi_day"] = (df.index + pd.Timedelta(hours=11)).floor("D").date  # okno 13 UTC(D-1) .. 12 UTC(D)
    rain = df.groupby("fwi_day")["p"].sum()
    noon = df[df.index.hour == 12].copy()
    noon["date"] = noon.index.date
    noon = noon.set_index("date")
    out = pd.DataFrame({"t_noon": noon.temp, "rh_noon": noon.rh, "wind_noon": noon.wind * 3.6,
                        "wdir_noon": noon.wdir, "precip": rain.reindex(noon.index)})
    return out.reset_index().rename(columns={"index": "date"})


def update_forecast(days_history: int = 60) -> int:
    """Dzisiejsze obserwacje (API IMGW) + prognoza met.no na kilka dni; FWI kontynuowane od historii."""
    pts = db.query_df("SELECT id, lat, lon FROM weather_point ORDER BY id")
    start = date.today() - timedelta(days=days_history)
    hist = db.query_df("""SELECT point_id, date, t_noon, rh_noon, wind_noon, wdir_noon, precip, is_forecast
                          FROM weather_daily WHERE date >= %s AND NOT is_forecast ORDER BY date""", (start,))
    # bieżące obserwacje IMGW (ostatni termin) — jeżeli właśnie jest 12 UTC, zapisujemy jako obserwację dnia
    obs = fetch_imgw_now()
    frames = [hist]
    if not obs.empty and (obs.ts.dt.hour == 12).all():
        o = obs.rename(columns={"wmo": "point_id"})
        o = o.assign(date=o.ts.dt.date, t_noon=o.temp, rh_noon=o.rh, wind_noon=o.wind * 3.6, wdir_noon=o.wdir,
                     precip=np.nan, is_forecast=False)
        frames.append(o[["point_id", "date", "t_noon", "rh_noon", "wind_noon", "wdir_noon", "precip", "is_forecast"]])
    fc = []
    with httpx.Client(timeout=30, headers=HTTP_HEADERS) as client:
        for p in pts.itertuples():
            try:
                d = _metno_daily(client, p.lat, p.lon)
                d["point_id"] = p.id
                fc.append(d)
            except httpx.HTTPError as e:
                log.warning("met.no %s: %s", p.id, e)
    if fc:
        f = pd.concat(fc)
        f["is_forecast"] = True
        last_obs = pd.to_datetime(hist["date"]).max().date() if not hist.empty else date.today() - timedelta(days=1)
        f = f[pd.to_datetime(f["date"]).dt.date > last_obs]
        frames.append(f)
    df = pd.concat(frames, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"]).dt.date
    df = df.sort_values("is_forecast").drop_duplicates(["point_id", "date"], keep="first")
    # stan początkowy kodów wilgotności z dnia przed oknem
    seed = db.query_df("""SELECT point_id, ffmc, dmc, dc FROM weather_daily
                          WHERE date = %s AND NOT is_forecast""", (start - timedelta(days=1),))
    out = recompute_with_seed(df, seed)
    db.execute("DELETE FROM weather_daily WHERE is_forecast")
    n = store(out)
    db.log_job("weather_forecast", n)
    log.info("Prognoza/aktualizacja pogody: %d wierszy", n)
    return n


def recompute_with_seed(df: pd.DataFrame, seed: pd.DataFrame) -> pd.DataFrame:
    from ..analytics import fwi as F
    if seed.empty:
        return recompute_fwi(df)
    # Wstawiamy sztuczny dzień zerowy z kodami równymi stanowi startowemu — compute_series
    # startuje od wartości domyślnych, więc liczymy ręcznie z nadpisanym stanem.
    out = []
    for pid, g in df.groupby("point_id"):
        g = g.sort_values("date").reset_index(drop=True)
        s = seed[seed.point_id == pid]
        ff, dm, dc = (s.iloc[0][["ffmc", "dmc", "dc"]].astype(float).tolist() if not s.empty
                      else [F.FFMC0, F.DMC0, F.DC0])
        dry = 0
        recs = []
        for r in g.itertuples():
            t, rh, ws = r.t_noon, r.rh_noon, r.wind_noon
            rain = 0.0 if pd.isna(r.precip) else float(r.precip)
            m = pd.Timestamp(r.date).month
            if m in F.WINTER_MONTHS:
                ff, dm, dc = F.FFMC0, F.DMC0, F.DC0
            elif not any(pd.isna(x) for x in (t, rh, ws)):
                ff = float(F.ffmc_step(t, rh, ws, rain, ff))
                dm = float(F.dmc_step(t, rh, rain, dm, m))
                dc = float(F.dc_step(t, rain, dc, m))
            dry = 0 if rain >= 1.0 else dry + 1
            isi = float(F.isi_calc(ff, 0 if pd.isna(ws) else ws))
            bui = float(F.bui_calc(dm, dc))
            recs.append({**r._asdict(), "ffmc": ff, "dmc": dm, "dc": dc, "isi": isi, "bui": bui,
                         "fwi": float(F.fwi_calc(isi, bui)), "dry_days": dry, "precip": rain})
        out.append(pd.DataFrame(recs))
    res = pd.concat(out, ignore_index=True).drop(columns=["Index"], errors="ignore")
    for c in ("ffmc", "dmc", "dc", "isi", "bui", "fwi"):
        res[c] = res[c].round(2)
    return res


def fetch_imgw_now() -> pd.DataFrame:
    try:
        r = httpx.get("https://danepubliczne.imgw.pl/api/data/synop", headers=HTTP_HEADERS, timeout=30)
        r.raise_for_status()
    except httpx.HTTPError as e:
        log.warning("IMGW API: %s", e)
        return pd.DataFrame()
    items = r.json()
    try:   # wspólny magazyn obserwacji (prognoza punktowa i weryfikacja)
        from ..weather import obs as OBS
        OBS.store("imgw_synop", *OBS.from_synop(items))
    except Exception as e:  # noqa: BLE001
        log.warning("IMGW synop → obs_value: %s", e)
    df = pd.DataFrame(items)
    df = df.rename(columns={"id_stacji": "wmo", "temperatura": "temp", "predkosc_wiatru": "wind",
                            "kierunek_wiatru": "wdir", "wilgotnosc_wzgledna": "rh", "suma_opadu": "precip",
                            "cisnienie": "pressure"})
    for c in ("wmo", "temp", "wind", "wdir", "rh", "precip", "pressure"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["ts"] = pd.to_datetime(df.data_pomiaru + " " + df.godzina_pomiaru.astype(str).str.zfill(2) + ":00", utc=True)
    obs = df.assign(station_id=df.wmo.astype("Int64").astype(str))
    db.upsert_df(obs.assign(ts=obs.ts.dt.strftime("%Y-%m-%dT%H:%M:%SZ")), "imgw_obs", key=["station_id", "ts"],
                 columns=["station_id", "ts", "temp", "wind", "wdir", "rh", "precip", "pressure"])
    return df[["wmo", "ts", "temp", "wind", "wdir", "rh", "precip"]]


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "backfill"
    if cmd == "backfill":
        backfill()
    elif cmd == "forecast":
        update_forecast()
