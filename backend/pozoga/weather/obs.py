"""Wspólny magazyn obserwacji ze stacji: IMGW synop, IMGW telemetria, DWD i ČHMÚ (stacje niemieckie i czeskie przy granicy).

Zasada: każda wartość ma WŁASNY czas pomiaru ze źródła. Telemetria IMGW podaje czas osobno dla każdego pola i część
pól bywa nieaktualna od dni (np. poryw sprzed tygodnia przy bieżącym opadzie) — zapisujemy prawdziwy czas pola, a
odczyt (`nearest`) zwraca wiek każdej wartości. Nic nie jest „dosztukowywane”: brak pola = brak wartości.

Pola (jednostki SI jak w źródłach): wind [m/s, średnia 10 min], wind_max [m/s], gust [m/s, poryw 10 min],
wdir [° skąd wieje], temp [°C], rh [%], precip10 [mm/10 min], precip_synop [mm, suma z ostatniego terminu synop].
"""
from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import db

log = logging.getLogger(__name__)
KEEP_DAYS = 35
SYNOP_STATIONS = Path(__file__).resolve().parent.parent / "data" / "synop_stacje.json"

SOURCE_LABEL = {"imgw_synop": "IMGW-PIB synop", "imgw_tele": "IMGW-PIB telemetria", "dwd": "DWD (Niemcy)", "chmi": "ČHMÚ (Czechy)"}
FIELDS = ("wind", "wind_max", "gust", "wdir", "temp", "rh", "precip10", "precip_synop")

DDL = """
CREATE TABLE IF NOT EXISTS obs_station (source text, id text, name text, lat real, lon real, alt real, seen_at timestamptz,
  PRIMARY KEY (source, id));
CREATE TABLE IF NOT EXISTS obs_value (source text, station text, field text, ts timestamptz, value real,
  PRIMARY KEY (source, station, field, ts));
CREATE INDEX IF NOT EXISTS obs_value_ts ON obs_value (ts);
CREATE INDEX IF NOT EXISTS obs_value_sf ON obs_value (source, station, field, ts DESC);
"""


def ensure() -> None:
    db.execute(DDL)


def store(source: str, stations: list[dict], values: list[tuple]) -> int:
    """stations: [{id, name, lat, lon, alt}]; values: [(station, field, ts, value)]. Zwraca liczbę nowych wartości."""
    ensure()
    with db.conn() as c, c.cursor() as cur:
        if stations:
            cur.executemany("""INSERT INTO obs_station (source, id, name, lat, lon, alt, seen_at) VALUES (%s,%s,%s,%s,%s,%s, now())
                               ON CONFLICT (source, id) DO UPDATE SET name = EXCLUDED.name, lat = EXCLUDED.lat, lon = EXCLUDED.lon,
                               alt = coalesce(EXCLUDED.alt, obs_station.alt), seen_at = now()""",
                            [(source, s["id"], s.get("name"), s["lat"], s["lon"], s.get("alt")) for s in stations])
        n = 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
        rows = [(source, st, f, ts, float(v)) for st, f, ts, v in values if v is not None and ts and ts >= cutoff]
        for i in range(0, len(rows), 2000):
            cur.executemany("""INSERT INTO obs_value (source, station, field, ts, value) VALUES (%s,%s,%s,%s,%s)
                               ON CONFLICT DO NOTHING""", rows[i:i + 2000])
            n += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        cur.execute("DELETE FROM obs_value WHERE ts < now() - %s::interval", (f"{KEEP_DAYS} days",))
    return n


def km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, a)))


def nearest(lat: float, lon: float, now: datetime | None = None, radius_km: float = 60, max_age_min: int = 180,
            limit: int = 6) -> list[dict]:
    """Najbliższe stacje z ich NAJŚWIEŻSZYMI wartościami (≤ max_age_min) — każda wartość z czasem i wiekiem.
    [{source, source_label, station, name, lat, lon, alt, dist_km, values: {field: {value, ts, age_min}}}] od najbliższej."""
    now = now or datetime.now(timezone.utc)
    dlat = radius_km / 111.0
    dlon = radius_km / (111.0 * max(0.2, math.cos(lat * math.pi / 180)))
    try:
        rows = db.query_rows("""SELECT DISTINCT ON (v.source, v.station, v.field) v.source, v.station, v.field, v.ts, v.value,
                                       s.name, s.lat, s.lon, s.alt
                                FROM obs_value v JOIN obs_station s ON s.source = v.source AND s.id = v.station
                                WHERE s.lat BETWEEN %s AND %s AND s.lon BETWEEN %s AND %s
                                  AND v.ts > %s AND v.ts <= %s
                                ORDER BY v.source, v.station, v.field, v.ts DESC""",
                             (lat - dlat, lat + dlat, lon - dlon, lon + dlon, now - timedelta(minutes=max_age_min),
                              now + timedelta(minutes=5)))
    except Exception as e:  # noqa: BLE001 — instancja bez tabel obserwacji
        log.info("obs.nearest: %s", e)
        return []
    by: dict[tuple, dict] = {}
    for r in rows:
        k = (r["source"], r["station"])
        d = by.get(k)
        if d is None:
            d = by[k] = {"source": r["source"], "source_label": SOURCE_LABEL.get(r["source"], r["source"]),
                         "station": r["station"], "name": r["name"], "lat": r["lat"], "lon": r["lon"], "alt": r["alt"],
                         "dist_km": round(km(lat, lon, r["lat"], r["lon"]), 1), "values": {}}
        d["values"][r["field"]] = {"value": r["value"], "ts": r["ts"].isoformat(),
                                   "age_min": round((now - r["ts"]).total_seconds() / 60)}
    out = sorted((d for d in by.values() if d["dist_km"] <= radius_km), key=lambda d: d["dist_km"])
    return out[:limit]


def series(source: str, station: str, field: str, since: datetime, until: datetime) -> list[tuple[datetime, float]]:
    try:
        rows = db.query_rows("""SELECT ts, value FROM obs_value WHERE source = %s AND station = %s AND field = %s
                                AND ts >= %s AND ts <= %s ORDER BY ts""", (source, station, field, since, until))
    except Exception:  # noqa: BLE001
        return []
    return [(r["ts"], r["value"]) for r in rows]


# ---------------------------------------------------------------- adaptery źródeł
def from_tele(items: list[dict]) -> tuple[list[dict], list[tuple]]:
    """Odpowiedź `api/data/meteo` → stacje i wartości z czasem KAŻDEGO pola (pole bez czasu jest pomijane)."""
    from ..ingest.telemetry import _num, _ts
    keys = {"wiatr_srednia_predkosc": "wind", "wiatr_predkosc_maksymalna": "wind_max", "wiatr_poryw_10min": "gust",
            "wiatr_kierunek": "wdir", "temperatura_powietrza": "temp", "wilgotnosc_wzgledna": "rh", "opad_10min": "precip10"}
    st, vals = [], []
    now = datetime.now(timezone.utc)
    for x in items:
        sid = str(x.get("kod_stacji") or "").strip()
        la, lo = _num(x.get("lat")), _num(x.get("lon"))
        if not sid or la is None or lo is None:
            continue
        st.append({"id": sid, "name": (x.get("nazwa_stacji") or "").strip(), "lat": la, "lon": lo, "alt": _num(x.get("wysokosc_npm"))})
        for k, f in keys.items():
            v, t = _num(x.get(k)), _ts(x.get(f"{k}_data"))
            if v is not None and t is not None and t <= now + timedelta(minutes=5):
                vals.append((sid, f, t, v))
    return st, vals


def from_synop(items: list[dict]) -> tuple[list[dict], list[tuple]]:
    """Odpowiedź `api/data/synop` (czas w UTC: data + godzina terminu). Współrzędne z `weather_point` (id = WMO)."""
    try:
        pts = {str(r["id"]): r for r in db.query_rows("SELECT id, lat, lon FROM weather_point")}
    except Exception:  # noqa: BLE001
        pts = {}
    if not pts:   # baza bez tabeli stacji (np. potok wx-hourly) — ta sama lista z pliku w repozytorium
        pts = {s["id"]: s for s in json.loads(SYNOP_STATIONS.read_text())["stacje"]}
    keys = {"predkosc_wiatru": "wind", "kierunek_wiatru": "wdir", "temperatura": "temp", "wilgotnosc_wzgledna": "rh",
            "suma_opadu": "precip_synop"}
    st, vals = [], []
    for x in items:
        sid = str(x.get("id_stacji") or "").strip()
        p = pts.get(sid)
        if not p:
            continue
        try:
            ts = datetime.strptime(f"{x['data_pomiaru']} {int(x['godzina_pomiaru']):02d}", "%Y-%m-%d %H").replace(tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError):
            continue
        st.append({"id": sid, "name": x.get("stacja"), "lat": p["lat"], "lon": p["lon"], "alt": None})
        for k, f in keys.items():
            try:
                v = None if x.get(k) in (None, "") else float(x[k])
            except (TypeError, ValueError):
                v = None
            if v is not None:
                vals.append((sid, f, ts, v))
    return st, vals


def latest_ts(source: str) -> datetime | None:
    try:
        r = db.query_rows("SELECT max(ts) t FROM obs_value WHERE source = %s", (source,))
        return r[0]["t"] if r else None
    except Exception:  # noqa: BLE001
        return None
