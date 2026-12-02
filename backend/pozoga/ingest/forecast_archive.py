"""Archiwum prognoz pogody (Open-Meteo Previous Runs API) do oceny skuteczności prognozy ryzyka na 1–7 dni.

Dla każdego punktu pogodowego i dnia docelowego D pobieramy wartości z przebiegów modelu sprzed k dni
(zmienne *_previous_dayK). Prognozę wydaną w dniu t na dzień t+L budujemy z k = 1..L: pogoda dnia t+k
pochodzi z przebiegu sprzed k dni. Opad 24 h liczony jak w danych met.no (13 UTC D-1 .. 12 UTC D).
Uproszczenie: godziny 13–23 UTC dnia poprzedzającego bierzemy z tego samego wyprzedzenia k.

Zakres: wiosna (III–V) 2024 i 2025 — szczyt sezonu w latach testowych modelu, 57 punktów IMGW.
API odpowiada wolno, dlatego zapytania idą sekwencyjnie, jedno na punkt i sezon.
"""
from __future__ import annotations

import logging
import time

import httpx
import pandas as pd

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)
URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
LEADS = range(1, 8)
VARS = ["temperature_2m", "relative_humidity_2m", "wind_speed_10m", "precipitation"]
SEASONS = [("2024-03-01", "2024-05-31"), ("2025-03-01", "2025-05-31")]  # szczyt sezonu (wiosna)

DDL = """CREATE TABLE IF NOT EXISTS forecast_archive (
  point_id int, date date, lead smallint, t_noon real, rh_noon real, wind_noon real, precip real,
  PRIMARY KEY (point_id, date, lead))"""


def _fetch(client: httpx.Client, lat: float, lon: float, start: str, end: str, var: str | None = None) -> pd.DataFrame:
    """Jedna zmienna (lub wszystkie) × 7 wyprzedzeń; duże zapytania API wykonuje bardzo wolno."""
    hourly = ",".join(f"{v}_previous_day{k}" for v in ([var] if var else VARS) for k in LEADS)
    for attempt in range(8):
        try:
            r = client.get(URL, params={"latitude": lat, "longitude": lon, "hourly": hourly, "start_date": start,
                                        "end_date": end, "timezone": "GMT", "wind_speed_unit": "kmh"})
        except httpx.TransportError as e:
            log.warning("Open-Meteo %s, ponawiam: %s", start, e)
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code == 429:
            time.sleep(30 * (attempt + 1))
            continue
        r.raise_for_status()
        h = r.json()["hourly"]
        df = pd.DataFrame(h)
        df["time"] = pd.to_datetime(df["time"])
        return df
    raise RuntimeError("limit zapytań Open-Meteo")


def to_daily(h: pd.DataFrame) -> pd.DataFrame:
    h = h.set_index("time")
    fwi_day = (h.index + pd.Timedelta(hours=11)).floor("D")
    out = []
    for k in LEADS:
        rain = h[f"precipitation_previous_day{k}"].groupby(fwi_day).sum(min_count=12)
        noon = h[h.index.hour == 12]
        d = pd.DataFrame({"t_noon": noon[f"temperature_2m_previous_day{k}"].to_numpy(),
                          "rh_noon": noon[f"relative_humidity_2m_previous_day{k}"].to_numpy(),
                          "wind_noon": noon[f"wind_speed_10m_previous_day{k}"].to_numpy()},
                         index=noon.index.floor("D"))
        d["precip"] = rain.reindex(d.index)
        d["lead"] = k
        out.append(d.reset_index(names="date"))
    return pd.concat(out, ignore_index=True)


def backfill() -> int:
    db.execute(DDL)
    # najpierw punkty obsługujące komórki z największą liczbą dni z pożarem w latach testowych
    pts = db.query_df("""SELECT w.id, w.lat, w.lon FROM weather_point w
                         LEFT JOIN grid_cell g ON g.weather_point = w.id
                         LEFT JOIN hotspot h ON h.h3_r6 = g.h3 AND h.source = 'VIIRS_SNPP' AND NOT h.is_static
                              AND h.acq_date BETWEEN '2024-03-01' AND '2025-05-31' AND extract(month FROM h.acq_date) BETWEEN 3 AND 5
                         GROUP BY w.id, w.lat, w.lon ORDER BY count(DISTINCT (h.h3_r6, h.acq_date)) DESC""")
    done = {(r["point_id"], r["y"]) for r in db.query_rows(
        "SELECT point_id, extract(year FROM date)::int y FROM forecast_archive GROUP BY 1, 2")}
    n = 0
    with httpx.Client(timeout=300, headers=HTTP_HEADERS) as client:
        for p in pts.itertuples():
            for start, end in SEASONS:
                if (p.id, int(start[:4])) in done:
                    continue
                first = (pd.Timestamp(start) - pd.Timedelta(days=1)).date().isoformat()  # okno opadu
                try:
                    h = _fetch(client, p.lat, p.lon, first, end)
                except (RuntimeError, httpx.HTTPError) as e:  # limit darmowego API: odczekaj i idź dalej
                    log.warning("punkt %s %s pominięty (%s), przerwa 10 min", p.id, start[:4], e)
                    time.sleep(600)
                    continue
                d = to_daily(h)
                d = d.dropna(subset=["t_noon", "rh_noon", "wind_noon"])
                d["point_id"] = p.id
                d["date"] = d["date"].dt.date
                n += db.upsert_df(d, "forecast_archive", key=["point_id", "date", "lead"],
                                  columns=["point_id", "date", "lead", "t_noon", "rh_noon", "wind_noon", "precip"])
                log.info("prognozy archiwalne: punkt %s %s, razem %d", p.id, start[:4], n)
    return n


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    backfill()
