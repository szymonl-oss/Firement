"""Automatyczne posterunki telemetryczne IMGW-PIB (API `danepubliczne.imgw.pl/api/data/meteo/`).

~790 posterunków ze współrzędnymi; ~700 raportuje opad 10-minutowy, część — poryw 10-minutowy (m/s) i temperaturę.
API zwraca tylko bieżący pomiar (bez historii, archiwum telemetrii nie jest publiczne), więc instancja z workerem
odpytuje je co 10 min i sama buduje szereg: `tele_obs` (pomiary 10-min, 30 dni) i `tele_daily` (doby, na stałe).
Znaczniki czasu w API są w UTC (pomiar 18:50 dostępny ok. 19:10 UTC).

Zastosowania: kalibracja radaru na bieżąco (radar.calibration — pary godzinowe posterunek × komórka r6),
korekta pola opadu przy posterunkach i obserwowany poryw w dobie 0 silnika (delta/observed.py).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import h3
import httpx
import pandas as pd

from .. import db
from ..config import H3_GRID, HTTP_HEADERS

log = logging.getLogger(__name__)

URL = "https://danepubliczne.imgw.pl/api/data/meteo/"
KEEP_DAYS = 30
FRESH_MIN = 60              # pomiar starszy niż godzina (względem chwili pobrania) — stacja nie raportuje na bieżąco
HOUR_MIN_FRAMES = 5         # suma godzinowa tylko z ≥ 5 z 6 pomiarów 10-min

DDL = """
CREATE TABLE IF NOT EXISTS tele_station (id text PRIMARY KEY, name text, lat real, lon real, h3 text, seen_at timestamptz);
CREATE TABLE IF NOT EXISTS tele_obs (station text, ts timestamptz, precip10 real, gust10 real, temp real,
  PRIMARY KEY (station, ts));
CREATE INDEX IF NOT EXISTS tele_obs_ts ON tele_obs (ts);
CREATE TABLE IF NOT EXISTS tele_daily (station text, date date, precip real, gust_max real, n10 int,
  PRIMARY KEY (station, date));
"""


def _num(v) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _ts(v) -> datetime | None:
    try:
        return datetime.strptime(v, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) if v else None
    except (TypeError, ValueError):
        return None


def parse(items: list[dict], now: datetime | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Odpowiedź API → (stacje, pomiary). Pomiar opadu i porywu ma własny znacznik czasu; nieświeże (> 60 min) pomijamy."""
    now = now or datetime.now(timezone.utc)
    st, obs = [], []
    for x in items:
        lat, lon = _num(x.get("lat")), _num(x.get("lon"))
        sid = str(x.get("kod_stacji") or "").strip()
        if not sid or lat is None or lon is None:
            continue
        st.append({"id": sid, "name": (x.get("nazwa_stacji") or "").strip(), "lat": lat, "lon": lon})
        vals = {}
        for key, col in (("opad_10min", "precip10"), ("wiatr_poryw_10min", "gust10"), ("temperatura_powietrza", "temp")):
            v, t = _num(x.get(key)), _ts(x.get(f"{key}_data"))
            if v is None or t is None or (now - t).total_seconds() > FRESH_MIN * 60 or t > now:
                continue
            vals.setdefault(t, {})[col] = v
        for t, v in vals.items():
            obs.append({"station": sid, "ts": t, "precip10": v.get("precip10"), "gust10": v.get("gust10"), "temp": v.get("temp")})
    s = pd.DataFrame(st, columns=["id", "name", "lat", "lon"]).drop_duplicates("id")
    o = pd.DataFrame(obs, columns=["station", "ts", "precip10", "gust10", "temp"])
    if not o.empty:   # opad i poryw z różnymi znacznikami → osobne wiersze; scal po (stacja, czas)
        o = o.groupby(["station", "ts"], as_index=False).first()
    return s, o


def fetch(client: httpx.Client | None = None) -> list[dict]:
    c = client or httpx.Client(headers=HTTP_HEADERS, timeout=60, follow_redirects=True)
    try:
        r = c.get(URL)
        r.raise_for_status()
        return r.json()
    finally:
        if client is None:
            c.close()


def update(items: list[dict] | None = None) -> dict:
    """Jedno odpytanie: stacje (upsert), nowe pomiary 10-min, przeliczenie dób, których dotyczą, retencja 30 dni."""
    db.execute(DDL)
    items = items if items is not None else fetch()
    try:   # wspólny magazyn obserwacji (wszystkie pola, każde z własnym czasem) — prognoza punktowa i weryfikacja
        from ..weather import obs as OBS
        OBS.store("imgw_tele", *OBS.from_tele(items))
    except Exception as e:  # noqa: BLE001
        log.warning("Telemetria IMGW → obs_value: %s", e)
    s, o = parse(items)
    if not s.empty:
        s["h3"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(s.lat, s.lon)]
        with db.conn() as c, c.cursor() as cur:
            cur.executemany("""INSERT INTO tele_station (id, name, lat, lon, h3, seen_at) VALUES (%s, %s, %s, %s, %s, now())
                               ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, lat = EXCLUDED.lat, lon = EXCLUDED.lon,
                               h3 = EXCLUDED.h3, seen_at = now()""", list(s[["id", "name", "lat", "lon", "h3"]].itertuples(index=False)))
    new = 0
    if not o.empty:
        rows = [(r.station, r.ts.to_pydatetime() if hasattr(r.ts, "to_pydatetime") else r.ts,
                 None if pd.isna(r.precip10) else float(r.precip10), None if pd.isna(r.gust10) else float(r.gust10),
                 None if pd.isna(r.temp) else float(r.temp)) for r in o.itertuples()]
        with db.conn() as c, c.cursor() as cur:
            for row in rows:
                cur.execute("""INSERT INTO tele_obs (station, ts, precip10, gust10, temp) VALUES (%s, %s, %s, %s, %s)
                               ON CONFLICT (station, ts) DO UPDATE SET precip10 = coalesce(EXCLUDED.precip10, tele_obs.precip10),
                               gust10 = coalesce(EXCLUDED.gust10, tele_obs.gust10), temp = coalesce(EXCLUDED.temp, tele_obs.temp)
                               RETURNING (xmax = 0)""", row)
                new += int(bool(cur.fetchone()[0]))
        days = sorted({pd.Timestamp(t).tz_convert("Europe/Warsaw").date() for t in o.ts})
        for d in days:
            db.execute("""INSERT INTO tele_daily (station, date, precip, gust_max, n10)
                          SELECT station, %s, sum(precip10), max(gust10), count(precip10) FROM tele_obs
                          WHERE (ts AT TIME ZONE 'Europe/Warsaw')::date = %s GROUP BY station
                          ON CONFLICT (station, date) DO UPDATE SET precip = EXCLUDED.precip, gust_max = EXCLUDED.gust_max,
                          n10 = EXCLUDED.n10""", (d, d))
    db.execute("DELETE FROM tele_obs WHERE ts < now() - %s::interval", (f"{KEEP_DAYS} days",))
    out = {"stations": len(s), "obs": len(o), "new": new}
    log.info("Telemetria IMGW: %s", out)
    return out


def hourly(hours: int = 72) -> pd.DataFrame:
    """Sumy godzinowe opadu (godzina UTC = obcięty znacznik pomiaru, jak w radar_accum) tylko z ≥ 5 pomiarów 10-min.
    Kolumny: station, hour, mm, n, h3, lat, lon."""
    try:
        return db.query_df("""SELECT o.station, date_trunc('hour', o.ts) AS hour, sum(o.precip10) mm, count(o.precip10) n,
                                     s.h3, s.lat, s.lon
                              FROM tele_obs o JOIN tele_station s ON s.id = o.station
                              WHERE o.ts >= date_trunc('hour', now()) - %s::interval AND o.precip10 IS NOT NULL
                              GROUP BY o.station, date_trunc('hour', o.ts), s.h3, s.lat, s.lon
                              HAVING count(o.precip10) >= %s""", (f"{hours} hours", HOUR_MIN_FRAMES))
    except Exception:  # noqa: BLE001 — brak tabel (instancja bez telemetrii)
        return pd.DataFrame(columns=["station", "hour", "mm", "n", "h3", "lat", "lon"])


def gauge_sums(hours: int) -> pd.DataFrame:
    """Suma z ostatnich `hours` pełnych godzin na posterunkach z kompletem ≥ 80% godzin (bez dosztukowania luk)."""
    hr = hourly(hours)
    if hr.empty:
        return pd.DataFrame(columns=["station", "mm", "hours", "lat", "lon", "h3", "name"])
    g = hr.groupby(["station", "h3", "lat", "lon"], as_index=False).agg(mm=("mm", "sum"), hours=("hour", "nunique"))
    g = g[g.hours >= max(1, int(round(0.8 * hours)))]
    names = db.query_df("SELECT id station, name FROM tele_station")
    return g.merge(names, on="station", how="left")


def recent_gusts(hours: int = 3) -> pd.DataFrame:
    """Maksymalny poryw 10-min [km/h] na stacji w ostatnich `hours` godzinach: station, name, h3, gust_kmh, ts."""
    try:
        return db.query_df("""SELECT DISTINCT ON (o.station) o.station, s.name, s.h3, s.lat, s.lon, o.gust10 * 3.6 AS gust_kmh, o.ts
                              FROM tele_obs o JOIN tele_station s ON s.id = o.station
                              WHERE o.ts >= now() - %s::interval AND o.gust10 IS NOT NULL
                              ORDER BY o.station, o.gust10 DESC""", (f"{hours} hours",))
    except Exception:  # noqa: BLE001
        return pd.DataFrame(columns=["station", "name", "h3", "lat", "lon", "gust_kmh", "ts"])


def latest() -> datetime | None:
    try:
        r = db.query_rows("SELECT max(ts) t FROM tele_obs")
        return r[0]["t"] if r else None
    except Exception:  # noqa: BLE001
        return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(update())
