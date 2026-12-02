"""Nowcasting 0–12 h dla Delty: godzinowa prognoza ICON (Open-Meteo, `models=icon_seamless`).

* ICON-D2 (~2 km, przebiegi co 3 h) tam, gdzie sięga jego domena (Polska mniej więcej na zachód od 20° E),
  dalej ICON-EU (~7 km). Potencjał wyładowań (`lightning_potential`, LPI) liczy tylko ICON-D2 — na wschodzie brak.
* Węzły co NOWCAST_STEP° (domyślnie 0,33°, ok. 37 × 23 km), tylko te, które są najbliższym węzłem jakiejś komórki
  siatki H3 r6 (~330 węzłów); komórka bierze wartości z najbliższego węzła. To próbkowanie modelu 2 km co ~30 km:
  pojedyncze komórki burzowe między węzłami mogą umknąć — to wskazanie „gdzie warunki sprzyjają”, nie radar.
* Zapytania wielopunktowe po 50 węzłów, sekwencyjnie, z przerwą; co 3 h ≈ 2,6 tys. wywołań na dobę.

Licencja: darmowe API Open-Meteo jest niekomercyjne (CC BY 4.0 dla danych). Użycie operacyjne wymaga planu
komercyjnego (`POZOGA_OPENMETEO_KEY` → customer-api.open-meteo.com) albo własnego strumienia IMGW/DWD.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone

import h3
import httpx
import pandas as pd

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)

STEP = float(os.environ.get("POZOGA_NOWCAST_STEP", "0.33"))
LAT0, LON0 = 49.0, 14.0
HOURS = 13                          # bieżąca godzina + 12 h
CHUNK = 50
PAUSE = 2.0
VARS = ["precipitation", "wind_gusts_10m", "cape", "lightning_potential", "weather_code"]

DDL = """
CREATE TABLE IF NOT EXISTS nowcast_raw (
  node_id text, ts timestamptz, lat real, lon real, precip real, gust real, cape real, lpi real, wcode smallint,
  run_at timestamptz, PRIMARY KEY (node_id, ts));
CREATE TABLE IF NOT EXISTS nowcast_cell (
  h3 text, ts timestamptz, hazard text, level smallint, reasons text[], run_at timestamptz,
  PRIMARY KEY (h3, ts, hazard));
CREATE INDEX IF NOT EXISTS nowcast_cell_ts ON nowcast_cell (ts);
"""


def _url() -> tuple[str, dict]:
    key = os.environ.get("POZOGA_OPENMETEO_KEY")
    if key:
        return "https://customer-api.open-meteo.com/v1/forecast", {"apikey": key}
    return "https://api.open-meteo.com/v1/forecast", {}


def node_of(lat: float, lon: float, step: float = STEP) -> tuple[str, float, float]:
    """Najbliższy węzeł siatki nowcastu: (id, lat, lon)."""
    la = LAT0 + round((lat - LAT0) / step) * step
    lo = LON0 + round((lon - LON0) / step) * step
    return f"{la:.3f}_{lo:.3f}", round(la, 4), round(lo, 4)


def cell_nodes() -> pd.DataFrame:
    """Komórka r6 → węzeł nowcastu."""
    cells = db.query_df("SELECT h3 FROM grid_cell")
    rows = []
    for c in cells.h3:
        nid, la, lo = node_of(*h3.cell_to_latlng(c))
        rows.append((c, nid, la, lo))
    return pd.DataFrame(rows, columns=["h3", "node_id", "lat", "lon"])


def _fetch(client: httpx.Client, nodes: pd.DataFrame) -> pd.DataFrame:
    url, extra = _url()
    run_at = datetime.now(timezone.utc)
    rows = []
    for i in range(0, len(nodes), CHUNK):
        ch = nodes.iloc[i:i + CHUNK]
        params = {"latitude": ",".join(f"{x:.4f}" for x in ch.lat), "longitude": ",".join(f"{x:.4f}" for x in ch.lon),
                  "hourly": ",".join(VARS), "models": "icon_seamless", "forecast_hours": HOURS, "timezone": "UTC", **extra}
        for attempt in range(6):
            r = client.get(url, params=params, timeout=90)
            if r.status_code == 429:
                log.warning("Open-Meteo 429 — czekam")
                time.sleep(30 * (attempt + 1))
                continue
            r.raise_for_status()
            break
        else:
            raise RuntimeError("limit zapytań Open-Meteo")
        js = r.json()
        for nid, la, lo, d in zip(ch.node_id, ch.lat, ch.lon, js if isinstance(js, list) else [js]):
            h = d["hourly"]
            for k, t in enumerate(h["time"]):
                rows.append({"node_id": nid, "ts": t + "Z", "lat": la, "lon": lo, "precip": h["precipitation"][k],
                             "gust": h["wind_gusts_10m"][k], "cape": h["cape"][k], "lpi": h["lightning_potential"][k],
                             "wcode": h["weather_code"][k], "run_at": run_at.isoformat()})
        time.sleep(PAUSE)
    df = pd.DataFrame(rows)
    for c in ("precip", "gust", "cape", "lpi", "wcode"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def update() -> dict:
    from ..delta import nowcast as nc
    db.execute(DDL)
    cn = cell_nodes()
    nodes = cn.drop_duplicates("node_id")[["node_id", "lat", "lon"]].sort_values("node_id")
    with httpx.Client(headers=HTTP_HEADERS) as client:
        raw = _fetch(client, nodes)
    db.execute("DELETE FROM nowcast_raw")
    db.upsert_df(raw, "nowcast_raw", key=["node_id", "ts"])
    out = nc.compute(raw, cn)
    db.execute("DELETE FROM nowcast_cell")
    if len(out):
        arr = ["{" + ",".join(json.dumps(x, ensure_ascii=False) for x in rs) + "}" for rs in out.reasons]
        db.copy_df(out.assign(reasons=arr), "nowcast_cell", ["h3", "ts", "hazard", "level", "reasons", "run_at"])
    lv = out.level.value_counts().sort_index().to_dict() if len(out) else {}
    res = {"nodes": len(nodes), "hours": int(raw.ts.nunique()), "cell_hours": len(out), "levels": lv,
           "lpi_nodes": int(raw.groupby("node_id").lpi.apply(lambda s: s.notna().any()).sum())}
    log.info("Nowcast: %s", res)
    return res


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(update())
