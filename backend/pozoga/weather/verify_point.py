"""Bieżąca weryfikacja prognozy ICON na stacjach i prosta korekta błędu systematycznego (MOS „średnia różnica”).

1. Po każdym pobraniu biegu (00/06/12/18 UTC) zapisujemy prognozę w komórkach najbliższych stacjom pomiarowym
   (`wx_fc`: model, bieg, stacja, wyprzedzenie, wartości) — ICON-D2 dla stacji w jego obszarze, ICON-EU dla reszty.
2. Raz na dobę (i na żądanie) porównujemy ją z obserwacjami (`obs_value`):
   - poryw: maksimum porywu 10-min z godziny przed terminem (≥ 5 z 6 pomiarów) ↔ VMAX_10M (maksimum z tej samej godziny);
   - wiatr, kierunek, temperatura, wilgotność: pomiar najbliższy terminowi (najdalej ±10 min);
   - kierunek tylko przy wietrze ≥ 2 m/s (założenie: przy ciszy kierunek nie ma znaczenia);
   - opad: suma 10-min z godziny przed terminem (≥ 5 z 6 pomiarów) ↔ przyrost TOT_PREC.
   Wynik: `wx_skill` (doba × model × pole × przedział wyprzedzenia × stacja: n, MAE, obciążenie = prognoza − obs).
3. `bias()` — średnie obciążenie z 7 dni na stacjach w promieniu 50 km, ważone liczbą par; korekta tylko przy
   ≥ MIN_PAIRS parach (założenie). `skill()` — MAE z 30 dni, jak wyżej (z tego „błąd ostatnich 30 dni” w UI).
Bez uczenia maszynowego: każdą liczbę da się odtworzyć z tabel.
"""
from __future__ import annotations

import logging
import math
import os
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from .. import db
from . import obs as OBS

log = logging.getLogger(__name__)
BUCKETS = ((0, 6), (7, 12), (13, 24), (25, 48))
CORR_FIELDS = ("gust", "wind", "temp", "rh")            # korygowane (kierunek i opad — bez korekty)
FIELDS = ("gust", "wind", "wdir", "temp", "rh", "precip")
MIN_PAIRS = int(os.environ.get("POZOGA_MOS_MIN_PAIRS", "24"))     # założenie
RADIUS_KM = float(os.environ.get("POZOGA_MOS_RADIUS_KM", "50"))   # założenie
FC_KEEP_DAYS = 10
CALM_MS = 2.0
INST_TOL_MIN = 10   # założenie: tolerancja czasu dla wartości chwilowej

DDL = """
CREATE TABLE IF NOT EXISTS wx_fc (model text, run timestamptz, source text, station text, lead_h smallint, valid timestamptz,
  gust real, wind real, wdir real, temp real, rh real, precip real, PRIMARY KEY (model, run, source, station, lead_h));
CREATE INDEX IF NOT EXISTS wx_fc_valid ON wx_fc (valid);
CREATE TABLE IF NOT EXISTS wx_skill (day date, model text, field text, b0 smallint, b1 smallint, source text, station text,
  n int, mae real, bias real, PRIMARY KEY (day, model, field, b0, source, station));
"""


def bucket(lead: int) -> tuple[int, int]:
    for b in BUCKETS:
        if b[0] <= lead <= b[1]:
            return b
    return BUCKETS[-1]


def store_station_forecasts(hours=(0, 6, 12, 18)) -> int:
    """Prognoza najnowszego biegu w komórkach najbliższych stacjom (tylko biegi z `hours`) → `wx_fc`."""
    from ..ingest import dwd_icon as I
    db.execute(DDL)
    OBS.ensure()
    st = db.query_rows("SELECT source, id, lat, lon FROM obs_station")
    if not st:
        return 0
    n = 0
    files = {m: I.latest_file(m) for m in I.MODELS}
    gd = I._load(str(files["icon-d2"])) if files.get("icon-d2") else None
    ge = I._load(str(files["icon-eu"])) if files.get("icon-eu") else None
    rows = []
    for s in st:
        g = gd if gd and I.inside_d2(gd, s["lat"], s["lon"]) else ge
        if not g or g["run"].hour not in hours:
            continue
        ser = I.series(s["lat"], s["lon"], g)
        for r in ser["rows"]:
            rows.append((ser["model"], g["run"], s["source"], s["id"], r["lead_h"], r["valid"],
                         _ms(r["gust_kmh"]), _ms(r["wind_kmh"]), r["wdir"], r["temp"], r["rh"],
                         r["precip"] if r.get("precip_h") == 1 else None))
    with db.conn() as c, c.cursor() as cur:
        for i in range(0, len(rows), 5000):
            cur.executemany("""INSERT INTO wx_fc VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", rows[i:i + 5000])
        cur.execute("DELETE FROM wx_fc WHERE run < now() - %s::interval", (f"{FC_KEEP_DAYS} days",))
    n = len(rows)
    log.info("wx_fc: %d wierszy", n)
    return n


def _ms(kmh):
    return None if kmh is None else kmh / 3.6


def _obs_frame(since: datetime, until: datetime) -> pd.DataFrame:
    return db.query_df("""SELECT source, station, field, ts, value FROM obs_value WHERE ts > %s AND ts <= %s
                          AND field IN ('wind','gust','wdir','temp','rh','precip10')""", (since, until))


def pairs(day: date) -> pd.DataFrame:
    """Pary prognoza ↔ obserwacja dla terminów z doby `day` (UTC): model, field, lead_h, source, station, fc, ob."""
    db.execute(DDL)
    t0 = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    t1 = t0 + timedelta(days=1)
    fc = db.query_df("SELECT * FROM wx_fc WHERE valid > %s AND valid <= %s", (t0, t1))
    if fc.empty:
        return pd.DataFrame(columns=["model", "field", "lead_h", "source", "station", "fc", "ob"])
    ob = _obs_frame(t0 - timedelta(hours=1), t1)
    if ob.empty:
        return pd.DataFrame(columns=["model", "field", "lead_h", "source", "station", "fc", "ob"])
    ob["ts"] = pd.to_datetime(ob.ts, utc=True)
    ob["hour"] = ob.ts.dt.ceil("h")          # pomiar 12:10…13:00 → termin 13:00 (godzina przed terminem)
    # wartość chwilowa: pomiar najbliższy pełnej godzinie, najdalej ±INST_TOL_MIN (odpytywanie co godzinę nie trafia w :00)
    ob["near"] = ob.ts.dt.round("h")
    ob["dt"] = (ob.ts - ob.near).abs()
    ii = ob[ob.dt <= pd.Timedelta(minutes=INST_TOL_MIN)].sort_values("dt").groupby(["source", "station", "field", "near"]).head(1)
    inst = ii.pivot_table(index=["source", "station", "near"], columns="field", values="value", aggfunc="first")
    inst.index = inst.index.set_names("hour", level="near")
    # poryw: maksimum z godziny przed terminem, tylko gdy jest ≥ 5 z 6 pomiarów 10-min (inaczej maksimum byłoby zaniżone)
    g = ob[ob.field == "gust"].groupby(["source", "station", "hour"]).value.agg(["max", "count"])
    g = g[g["count"] >= 5]["max"].rename("gust_h")
    p = ob[ob.field == "precip10"].groupby(["source", "station", "hour"]).value.agg(["sum", "count"])
    p = p[p["count"] >= 5]["sum"].rename("precip_h")
    O = inst.join(g, how="outer").join(p, how="outer").reset_index().rename(columns={"hour": "valid"})
    fc["valid"] = pd.to_datetime(fc.valid, utc=True)
    m = fc.merge(O, on=["source", "station", "valid"], how="inner", suffixes=("_fc", ""))
    out = []
    spec = {"gust": ("gust_fc", "gust_h"), "wind": ("wind_fc", "wind"), "wdir": ("wdir_fc", "wdir"),
            "temp": ("temp_fc", "temp"), "rh": ("rh_fc", "rh"), "precip": ("precip", "precip_h")}
    for f, (cf, co) in spec.items():
        if cf not in m or co not in m:
            continue
        x = m[["model", "lead_h", "source", "station", cf, co] + (["wind"] if f == "wdir" and "wind" in m else [])].dropna(subset=[cf, co])
        if f == "wdir":
            if "wind" not in x:
                continue
            x = x[x.wind >= CALM_MS]
        out.append(pd.DataFrame({"model": x.model, "field": f, "lead_h": x.lead_h, "source": x.source, "station": x.station,
                                 "fc": x[cf].astype(float), "ob": x[co].astype(float)}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["model", "field", "lead_h", "source", "station", "fc", "ob"])


def verify_day(day: date | None = None) -> int:
    """Liczy `wx_skill` dla doby (domyślnie wczoraj UTC). Zwraca liczbę zapisanych wierszy."""
    day = day or (datetime.now(timezone.utc).date() - timedelta(days=1))
    P = pairs(day)
    if P.empty:
        return 0
    P["b0"] = [bucket(int(x))[0] for x in P.lead_h]
    P["b1"] = [bucket(int(x))[1] for x in P.lead_h]
    d = P.fc.astype(float) - P.ob.astype(float)
    P["e"] = np.where(P.field == "wdir", (d + 180) % 360 - 180, d)
    agg = P.groupby(["model", "field", "b0", "b1", "source", "station"]).e.agg(n="count", mae=lambda s: float(np.mean(np.abs(s))),
                                                                              bias=lambda s: float(np.mean(s))).reset_index()
    with db.conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM wx_skill WHERE day = %s", (day,))
        cur.executemany("INSERT INTO wx_skill VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        [(day, r.model, r.field, int(r.b0), int(r.b1), r.source, r.station, int(r.n), r.mae, r.bias)
                         for r in agg.itertuples()])
    log.info("wx_skill %s: %d wierszy z %d par", day, len(agg), len(P))
    return len(agg)


def verify_recent(days: int = 3) -> int:
    today = datetime.now(timezone.utc).date()
    return sum(verify_day(today - timedelta(days=k)) for k in range(days, -1, -1))


def _near(model: str, field: str, b0: int, lat: float, lon: float, days: int, radius_km: float):
    try:
        rows = db.query_rows("""SELECT k.source, k.station, s.name, s.lat, s.lon, sum(k.n) n,
                                       sum(k.n * k.mae) / nullif(sum(k.n), 0) mae, sum(k.n * k.bias) / nullif(sum(k.n), 0) bias
                                FROM wx_skill k JOIN obs_station s ON s.source = k.source AND s.id = k.station
                                WHERE k.model = %s AND k.field = %s AND k.b0 = %s AND k.day >= current_date - %s
                                  AND s.lat BETWEEN %s AND %s AND s.lon BETWEEN %s AND %s
                                GROUP BY k.source, k.station, s.name, s.lat, s.lon""",
                             (model, field, b0, days, lat - radius_km / 111, lat + radius_km / 111,
                              lon - radius_km / 70, lon + radius_km / 70))
    except Exception:  # noqa: BLE001 — brak tabel
        return []
    return [r for r in rows if OBS.km(lat, lon, r["lat"], r["lon"]) <= radius_km and r["n"]]


def bias(model: str, field: str, lead_h: int, lat: float, lon: float, days: int = 7) -> dict | None:
    """Obciążenie (prognoza − obserwacja) w okolicy z `days` dni; None przy < MIN_PAIRS parach (brak korekty)."""
    b0 = bucket(lead_h)[0]
    rows = _near(model, field, b0, lat, lon, days, RADIUS_KM)
    n = sum(int(r["n"]) for r in rows)
    if n < MIN_PAIRS:
        return None
    return {"bias": sum(r["n"] * r["bias"] for r in rows) / n, "n": n, "stations": len(rows), "days": days}


def skill(model: str, field: str, lead_h: int, lat: float, lon: float, days: int = 30) -> dict | None:
    """MAE w okolicy (promień RADIUS_KM) z `days` dni; gdy brak — MAE z całego kraju (oznaczone)."""
    b0 = bucket(lead_h)[0]
    rows = _near(model, field, b0, lat, lon, days, RADIUS_KM)
    n = sum(int(r["n"]) for r in rows)
    scope = "okolica"
    if n < MIN_PAIRS:
        rows = _near(model, field, b0, 52.0, 19.0, days, 600)
        n = sum(int(r["n"]) for r in rows)
        scope = "kraj"
    if n < MIN_PAIRS:
        return None
    return {"mae": sum(r["n"] * r["mae"] for r in rows) / n, "n": n, "stations": len(rows), "days": days, "scope": scope}


def summary(days: int = 30) -> list[dict]:
    """Tabela jakości dla UI/raportu: model × pole × przedział wyprzedzenia (MAE, obciążenie, liczba par)."""
    try:
        return db.query_rows("""SELECT model, field, b0, b1, sum(n) n, sum(n * mae) / nullif(sum(n), 0) mae,
                                       sum(n * bias) / nullif(sum(n), 0) bias, count(DISTINCT station) stations, min(day) d0, max(day) d1
                                FROM wx_skill WHERE day >= current_date - %s GROUP BY model, field, b0, b1 ORDER BY model, field, b0""",
                             (days,))
    except Exception:  # noqa: BLE001
        return []


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(verify_recent())
    for r in summary():
        print(r)
