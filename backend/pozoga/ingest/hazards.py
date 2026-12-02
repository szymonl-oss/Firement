"""Dane wielozagrożeniowe: wodowskazy i ostrzeżenia IMGW, prognoza pogody na 72 h na siatce.

* Wodowskazy IMGW (danepubliczne.imgw.pl/api/data/hydro): ~900 stacji, stan wody, stany ostrzegawczy
  i alarmowy, przepływ, zjawiska lodowe. Każdy odczyt trafia do historii (trend).
* Ostrzeżenia meteorologiczne IMGW (kody TERYT powiatów) i hydrologiczne (województwa, zlewnie).
* Prognoza Open-Meteo (dzienna, 4 dni) dla 168 węzłów siatki 0,5° × 0,625° (te same co NASA POWER,
  więc każda komórka H3 ma już przypisany węzeł): porywy wiatru, opad, śnieg, Tmax/Tmin, kod pogody (burze).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx
import pandas as pd

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)
IMGW = "https://danepubliczne.imgw.pl/api/data"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
DAILY = ["wind_gusts_10m_max", "precipitation_sum", "snowfall_sum", "temperature_2m_max", "temperature_2m_min",
         "weather_code", "precipitation_probability_max"]

DDL = """
CREATE TABLE IF NOT EXISTS hydro_station (
  id text PRIMARY KEY, name text, river text, woj text, warn_cm real, alarm_cm real, geom geometry(Point, 4326));
CREATE INDEX IF NOT EXISTS hydro_station_geom ON hydro_station USING gist (geom);
CREATE TABLE IF NOT EXISTS hydro_obs (
  station_id text, ts timestamptz, level_cm real, flow real, ice int, PRIMARY KEY (station_id, ts));
CREATE TABLE IF NOT EXISTS hazard_warning (
  id text PRIMARY KEY, source text, event text, level int, probability int, valid_from timestamptz,
  valid_to timestamptz, text text, areas text[], fetched_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS hazard_forecast (
  node_id text, date date, gust_max real, precip real, snow real, tmax real, tmin real, wcode int, precip_prob int,
  issued_at timestamptz, PRIMARY KEY (node_id, date));
"""


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def hydro(client: httpx.Client) -> int:
    rows = client.get(f"{IMGW}/hydro", timeout=60).json()
    st, obs = [], []
    for r in rows:
        lat, lon = _num(r.get("lat")), _num(r.get("lon"))
        if lat is None or lon is None:
            continue
        st.append({"id": r["id_stacji"], "name": r["stacja"], "river": r.get("rzeka"), "woj": r.get("wojewodztwo"),
                   "warn_cm": _num(r.get("stan_ostrzegawczy")), "alarm_cm": _num(r.get("stan_alarmowy")), "lat": lat, "lon": lon})
        if r.get("stan_wody") and r.get("stan_wody_data_pomiaru"):
            obs.append({"station_id": r["id_stacji"], "ts": r["stan_wody_data_pomiaru"] + "+01:00",
                        "level_cm": _num(r["stan_wody"]), "flow": _num(r.get("przeplyw")),
                        "ice": int(_num(r.get("zjawisko_lodowe")) or 0)})
    db.upsert_df(pd.DataFrame(st), "hydro_station", key=["id"],
                 columns=["id", "name", "river", "woj", "warn_cm", "alarm_cm", "lat", "lon"],
                 geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})
    n = db.upsert_df(pd.DataFrame(obs), "hydro_obs", key=["station_id", "ts"], do_update=False)
    db.execute("DELETE FROM hydro_obs WHERE ts < now() - interval '30 days'")
    return n


def _woj_ids() -> dict[str, str]:
    return {r["name"]: r["id"] for r in db.query_rows("SELECT id, name FROM admin_unit WHERE level = 'woj'")}


def warnings(client: httpx.Client) -> int:
    out = []
    for w in client.get(f"{IMGW}/warningsmeteo", timeout=60).json():
        out.append({"id": "m:" + w["id"], "source": "meteo", "event": w["nazwa_zdarzenia"], "level": int(_num(w["stopien"]) or 0),
                    "probability": int(_num(w.get("prawdopodobienstwo")) or 0), "valid_from": w["obowiazuje_od"] + "+01:00",
                    "valid_to": w["obowiazuje_do"] + "+01:00", "text": w.get("tresc"),
                    "areas": ["pow:" + t for t in w.get("teryt", [])]})
    woj = _woj_ids()
    for w in client.get(f"{IMGW}/warningshydro", timeout=60).json():
        areas = sorted({woj[o["wojewodztwo"]] for o in w.get("obszary", []) if o.get("wojewodztwo") in woj})
        to = w["data_do"] if not w["data_do"].startswith("9999") else "2100-01-01 00:00:00"
        out.append({"id": f"h:{w['numer']}:{w['opublikowano']}", "source": "hydro", "event": w["zdarzenie"],
                    "level": int(_num(w.get("stopień")) or 0), "probability": int(_num(w.get("prawdopodobienstwo")) or 0),
                    "valid_from": w["data_od"] + "+01:00", "valid_to": to + "+01:00",
                    "text": w.get("przebieg"), "areas": areas})
    db.execute("DELETE FROM hazard_warning WHERE valid_to < now() - interval '2 days'")
    for w in out:  # tablica areas: zwykły INSERT z parametrami
        db.execute("""INSERT INTO hazard_warning (id, source, event, level, probability, valid_from, valid_to, text, areas)
                      VALUES (%(id)s, %(source)s, %(event)s, %(level)s, %(probability)s, %(valid_from)s, %(valid_to)s, %(text)s, %(areas)s)
                      ON CONFLICT (id) DO UPDATE SET level = EXCLUDED.level, valid_to = EXCLUDED.valid_to, text = EXCLUDED.text,
                        areas = EXCLUDED.areas, fetched_at = now()""", w)
    return len(out)


def forecast(client: httpx.Client) -> int:
    nodes = db.query_df("SELECT id, lat, lon FROM power_node ORDER BY id")
    rows = []
    for i in range(0, len(nodes), 50):
        chunk = nodes.iloc[i:i + 50]
        r = client.get(OPEN_METEO, params={"latitude": ",".join(map(str, chunk.lat)), "longitude": ",".join(map(str, chunk.lon)),
                                           "daily": ",".join(DAILY), "forecast_days": 4, "timezone": "Europe/Warsaw"}, timeout=60)
        r.raise_for_status()
        js = r.json()
        js = js if isinstance(js, list) else [js]
        for nid, d in zip(chunk.id, js):
            dd = d["daily"]
            for k, day in enumerate(dd["time"]):
                rows.append({"node_id": nid, "date": day, "gust_max": dd["wind_gusts_10m_max"][k], "precip": dd["precipitation_sum"][k],
                             "snow": dd["snowfall_sum"][k], "tmax": dd["temperature_2m_max"][k], "tmin": dd["temperature_2m_min"][k],
                             "wcode": dd["weather_code"][k], "precip_prob": dd["precipitation_probability_max"][k],
                             "issued_at": datetime.now(timezone.utc).isoformat()})
    db.execute("DELETE FROM hazard_forecast WHERE date < current_date - 3")
    return db.upsert_df(pd.DataFrame(rows), "hazard_forecast", key=["node_id", "date"])


def update() -> dict:
    db.execute(DDL)
    out = {}
    with httpx.Client(headers=HTTP_HEADERS) as client:
        for name, fn in (("hydro", hydro), ("warnings", warnings), ("forecast", forecast)):
            try:
                out[name] = fn(client)
            except Exception as e:  # noqa: BLE001 — jedno źródło nie blokuje pozostałych
                log.exception("%s: %s", name, e)
                out[name] = f"błąd: {e}"
    db.log_job("hazards", sum(v for v in out.values() if isinstance(v, int)))
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(update())
