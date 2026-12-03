"""Prognoza zespołowa ECMWF IFS ENS (51 członków, 0,25°) w węzłach prognozy Delty — przez Open-Meteo Ensemble API.

Zamiast jednej wartości (porywy, opad, śnieg, Tmax, Tmin) silnik dostaje 51 równie prawdopodobnych scenariuszy na
4 dni i liczy prawdopodobieństwo przekroczenia progów (`delta/engine.py`) oraz rozkład spodziewanych interwencji
(`delta/impact.py`). ENS liczony jest dwa razy na dobę (00 i 12 UTC); pobieramy raz na dobę (przebieg 00 UTC), bo
darmowy limit Open-Meteo liczy zapytanie zespołowe wielokrotnie. Po wyczerpaniu limitu silnik działa deterministycznie.

Budżet zapytań: 168 węzłów w paczkach po 12 lokalizacji (~14 zapytań na odświeżenie); Open-Meteo liczy zapytania
zespołowe wielokrotnie (liczba zmiennych × członków), dlatego pauza między paczkami i ponawianie przy 429.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import httpx
import pandas as pd

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)
URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
MODEL = "ecmwf_ifs025"
VARS = {"wind_gusts_10m_max": "gust_max", "precipitation_sum": "precip", "snowfall_sum": "snow",
        "temperature_2m_max": "tmax", "temperature_2m_min": "tmin"}
CHUNK, PAUSE = 12, 3.0
DDL = """
CREATE TABLE IF NOT EXISTS hazard_ensemble (node_id text, date date, member smallint, gust_max real, precip real, snow real,
  tmax real, tmin real, PRIMARY KEY (node_id, date, member));
CREATE TABLE IF NOT EXISTS hazard_ensemble_meta (id int PRIMARY KEY DEFAULT 1, model text, members int, nodes int,
  fetched_at timestamptz, requests int);
"""


def parse(nid: str, d: dict) -> list[dict]:
    """Odpowiedź Open-Meteo dla jednego punktu → wiersze (węzeł, dzień, członek). Członek 0 = przebieg kontrolny."""
    dd = d["daily"]
    rows = []
    members = sorted({int(k.rsplit("_member", 1)[1]) for k in dd if "_member" in k})
    for k, day in enumerate(dd["time"]):
        for m in [0] + members:
            sfx = "" if m == 0 else f"_member{m:02d}"
            row = {"node_id": nid, "date": day, "member": m}
            for src, dst in VARS.items():
                v = dd.get(src + sfx)
                row[dst] = v[k] if v else None
            rows.append(row)
    return rows


def update() -> dict:
    db.execute(DDL)
    nodes = db.query_df("SELECT id, lat, lon FROM power_node ORDER BY id")
    rows, req = [], 0
    with httpx.Client(headers=HTTP_HEADERS, timeout=120) as client:
        for i in range(0, len(nodes), CHUNK):
            chunk = nodes.iloc[i:i + CHUNK]
            params = {"latitude": ",".join(f"{x:.4f}" for x in chunk.lat), "longitude": ",".join(f"{x:.4f}" for x in chunk.lon),
                      "daily": ",".join(VARS), "models": MODEL, "forecast_days": 4, "timezone": "Europe/Warsaw"}
            for attempt in range(5):
                try:
                    r = client.get(URL, params=params)
                    req += 1
                    if r.status_code == 429 and "Daily" in r.text:
                        raise RuntimeError("Open-Meteo: dzienny limit zapytań wyczerpany")
                    if r.status_code == 429:
                        time.sleep(30 * (attempt + 1))
                        continue
                    r.raise_for_status()
                    break
                except httpx.TransportError as e:
                    log.warning("ENS paczka %d: %s", i // CHUNK, e)
                    time.sleep(5 * (attempt + 1))
            else:
                raise RuntimeError(f"ENS: paczka {i // CHUNK} nie pobrana")
            js = r.json()
            js = js if isinstance(js, list) else [js]
            for nid, d in zip(chunk.id, js):
                rows.extend(parse(str(nid), d))
            time.sleep(PAUSE)
    df = pd.DataFrame(rows)
    db.execute("TRUNCATE hazard_ensemble")
    db.copy_df(df[["node_id", "date", "member", "gust_max", "precip", "snow", "tmax", "tmin"]], "hazard_ensemble")
    meta = {"id": 1, "model": MODEL, "members": int(df.member.nunique()), "nodes": int(df.node_id.nunique()),
            "fetched_at": datetime.now(timezone.utc), "requests": req}
    db.upsert_df(pd.DataFrame([meta]), "hazard_ensemble_meta", key=["id"])
    log.info("ENS %s: %d członków × %d węzłów × %d dni (%d zapytań)", MODEL, meta["members"], meta["nodes"],
             df.date.nunique(), req)
    return {k: v for k, v in meta.items() if k != "fetched_at"}


def _fresh() -> bool:
    m = db.query_rows("SELECT fetched_at FROM hazard_ensemble_meta WHERE id = 1")
    return bool(m) and (datetime.now(timezone.utc) - m[0]["fetched_at"]).total_seconds() <= 36 * 3600


def load(d0, d3) -> pd.DataFrame:
    """Członkowie zespołu w węzłach Delty na dni d0..d3 (pusty, gdy brak świeżego pobrania — wtedy silnik działa
    deterministycznie). Punkty gęstej siatki (`ens:…`) — osobno, `load_grid`."""
    try:
        if not _fresh():
            return pd.DataFrame()
        return db.query_df("SELECT * FROM hazard_ensemble WHERE date BETWEEN %s AND %s AND node_id NOT LIKE 'ens:%%'",
                           (d0, d3))
    except Exception:  # noqa: BLE001 — brak tabeli
        return pd.DataFrame()


def load_grid(d0, d3) -> pd.DataFrame:
    """Członkowie zespołu w punktach siatki 0,25° nad Polską (ECMWF Open Data); pusty dla Open-Meteo."""
    try:
        if not _fresh():
            return pd.DataFrame()
        return db.query_df("SELECT * FROM hazard_ensemble WHERE date BETWEEN %s AND %s AND node_id LIKE 'ens:%%'",
                           (d0, d3))
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


_PTS: dict = {}


def cell_points(cells: pd.Series) -> dict:
    """Komórka H3 r6 → najbliższy punkt siatki ENS (≤ 25 km); pusty, gdy siatki brak."""
    import h3
    import numpy as np
    from scipy.spatial import cKDTree
    try:
        pts = db.query_df("SELECT point_id, lat, lon FROM ens_grid")
    except Exception:  # noqa: BLE001
        return {}
    if pts.empty:
        return {}
    key = (len(pts), pts.point_id.iloc[0], len(cells))
    if key not in _PTS:
        k = np.cos(np.radians(52.0))
        ll = np.array([h3.cell_to_latlng(h) for h in cells])
        dist, idx = cKDTree(np.c_[pts.lat, pts.lon * k]).query(np.c_[ll[:, 0], ll[:, 1] * k])
        ids = pts.point_id.to_numpy()
        _PTS.clear()
        _PTS[key] = {h: ids[i] for h, i, d in zip(cells, idx, dist) if d * 111.2 <= 25}
    return _PTS[key]


def info() -> dict | None:
    for sql in ("SELECT model, source, run, members, nodes, points, gust_ratio, fetched_at FROM hazard_ensemble_meta WHERE id = 1",
                "SELECT model, members, nodes, fetched_at FROM hazard_ensemble_meta WHERE id = 1"):
        try:
            m = db.query_rows(sql)
            return m[0] if m else None
        except Exception:  # noqa: BLE001 — starsza tabela / brak tabeli
            continue
    return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(update())
