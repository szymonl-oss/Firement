"""Burze z radaru IMGW: kompozyt maksymalnej odbiciowości (POLRAD COMPO_CMAX, 1 km, co 5 min, HDF5/ODIM).

1. Dwa ostatnie skany odległe o ~10 min (lista plików z `danepubliczne.imgw.pl/api/data/product`).
2. Komórki burzowe: piksele ≥ 45 dBZ połączone w obszary (≥ 4 km²); rdzeń ≥ 55 dBZ = silna burza, możliwy grad.
3. Ruch: dopasowanie komórek z poprzedniego skanu (najbliższy środek w promieniu 15 km / 10 min); bez dopasowania —
   przesunięcie całego pola ≥ 25 dBZ z korelacji fazowej (FFT); prędkość ograniczona do 100 km/h.
4. Ekstrapolacja liniowa 0–120 min co 15 min (bez wzrostu i zaniku komórek — to typowy nowcasting „advection-only”,
   wiarygodny do ~1 h). Ślad komórki (piksele przesunięte o wektor ruchu) → komórki H3 r6.
5. Poziomy dla nowcastu (godzina bieżąca i następna, zagrożenie „wichury i burze”): ≥ 45 dBZ → umiarkowane,
   ≥ 55 dBZ → wysokie („silna burza, możliwy grad”); nawalny opad z Z–R (Marshall–Palmer) ≥ 20 mm/h → podtopienia
   (umiarkowane), tylko w komórkach ze strefą ISOK / zabudową / wodą — jak w nowcaście modelowym.
Skan starszy niż 30 min jest oznaczany jako nieaktualny i nie zasila nowcastu (API IMGW bywa opóźnione).
Wynik: `radar_cell` (komórki z trajektorią) i `radar_meta`; `nowcast_cell` przebudowywane z modelu + radaru (`apply_nowcast`).
"""
from __future__ import annotations

import io
import json
import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import h3
import httpx
import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy import ndimage

from .. import db
from ..config import H3_GRID, HTTP_HEADERS

log = logging.getLogger(__name__)

LIST = "https://danepubliczne.imgw.pl/api/data/product/id/COMPO_CMAX_250.comp.cmax"
STORM_DBZ, CORE_DBZ, FIELD_DBZ = 45.0, 55.0, 25.0
MIN_PX = 4
LEADS = list(range(0, 121, 15))     # min
MAX_AGE_MIN = 30
MAX_SPEED = 100.0                   # km/h

DDL = """
CREATE TABLE IF NOT EXISTS radar_cell (
  id text PRIMARY KEY, ts timestamptz, lat real, lon real, area_km2 real, dbz_max real, rain_mmh real,
  speed_kmh real, dir_deg real, matched boolean, track jsonb, cells jsonb);
CREATE TABLE IF NOT EXISTS radar_meta (id int PRIMARY KEY, ts timestamptz, prev_ts timestamptz, fetched_at timestamptz,
  stale boolean, n_cells int, motion jsonb, source text);
ALTER TABLE radar_meta ADD COLUMN IF NOT EXISTS acc_ts timestamptz;
CREATE TABLE IF NOT EXISTS radar_accum (h3 text, hour timestamptz, mm real, frames int, PRIMARY KEY (h3, hour));
CREATE TABLE IF NOT EXISTS radar_daily (h3 text, date date, mm real, frames int, PRIMARY KEY (h3, date));
"""
# akumulacja opadu z klatek CMAX (doba 0 modelu podtopień): Z–R na każdym pikselu, średnia w komórce r6 × czas klatki
ACC_MAX_GAP_MIN = 15          # przerwa w skanach dłuższa niż 15 min nie jest „dosumowywana”
ACC_KEEP_DAYS = 30
ACC_MIN_DBZ = 7.0             # poniżej ~0,1 mm/h — szum / mżawka poza zasięgiem kalibracji
CAL_MIN_PAIRS = 30


def _ts(name: str) -> datetime:
    return datetime.strptime(name[:12], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)


def frames(client: httpx.Client) -> list[tuple[datetime, str]]:
    js = client.get(LIST, timeout=60).json()
    out = sorted((_ts(x["file"]), x["url"]) for x in js if x["file"].endswith(".h5"))
    return out


def read(raw: bytes) -> tuple[np.ndarray, dict]:
    """HDF5 ODIM → dBZ (NaN = brak danych / brak echa) i georeferencja."""
    import h5py
    with h5py.File(io.BytesIO(raw)) as f:
        what = dict(f["dataset1/what"].attrs)
        where = {k: (v.decode() if isinstance(v, bytes) else float(v)) for k, v in f["where"].attrs.items()}
        d = f["dataset1/data1/data"][()].astype(float)
    nod, und = float(what["nodata"]), float(what["undetect"])
    dbz = float(what["offset"]) + float(what["gain"]) * d
    dbz[(d == nod) | (d == und)] = np.nan
    return dbz, where


@lru_cache(maxsize=4)
def _grid(projdef: str, ul_lon: float, ul_lat: float, xs: float, ys: float, nx: int, ny: int):
    """Środki pikseli (lat, lon) — siatka liczona raz na georeferencję."""
    fwd = Transformer.from_crs("EPSG:4326", projdef, always_xy=True)
    inv = Transformer.from_crs(projdef, "EPSG:4326", always_xy=True)
    x0, y0 = fwd.transform(ul_lon, ul_lat)
    xx = x0 + (np.arange(nx) + 0.5) * xs
    yy = y0 - (np.arange(ny) + 0.5) * ys
    X, Y = np.meshgrid(xx, yy)
    lon, lat = inv.transform(X, Y)
    return lat, lon


def georef(where: dict, shape: tuple[int, int]):
    return _grid(where["projdef"], where["UL_lon"], where["UL_lat"], where["xscale"], where["yscale"], shape[1], shape[0])


@lru_cache(maxsize=2)
def _pixel_cells(projdef: str, ul_lon: float, ul_lat: float, xs: float, ys: float, nx: int, ny: int):
    """Piksel radaru → indeks komórki H3 r6 (co drugi piksel w każdym kierunku — 2 km, wystarcza dla średniej w 36 km²)."""
    lat, lon = _grid(projdef, ul_lon, ul_lat, xs, ys, nx, ny)
    sl = (slice(0, None, 2), slice(0, None, 2))
    la, lo = lat[sl].ravel(), lon[sl].ravel()
    ok = (la > 48.8) & (la < 55.1) & (lo > 13.8) & (lo < 24.4)
    ids = np.full(la.shape, -1, np.int64)
    codes = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(la[ok], lo[ok])]
    uniq, inv = np.unique(np.asarray(codes), return_inverse=True)
    ids[ok] = inv
    return sl, ids, uniq


def rain_cells(dbz: np.ndarray, where: dict) -> pd.DataFrame:
    """Średnie natężenie opadu [mm/h] w komórkach r6 (Marshall–Palmer; brak echa = 0)."""
    sl, ids, uniq = _pixel_cells(where["projdef"], where["UL_lon"], where["UL_lat"], where["xscale"], where["yscale"],
                                 dbz.shape[1], dbz.shape[0])
    d = dbz[sl].ravel()
    r = np.where(np.isfinite(d) & (d >= ACC_MIN_DBZ), (10 ** (np.nan_to_num(d) / 10) / 200) ** (1 / 1.6), 0.0)
    ok = ids >= 0
    s = np.bincount(ids[ok], weights=r[ok], minlength=len(uniq))
    n = np.bincount(ids[ok], minlength=len(uniq))
    out = pd.DataFrame({"h3": uniq, "mmh": s / np.maximum(n, 1)})
    return out[out.mmh > 0.05]


def accumulate(client: httpx.Client, fr: list[tuple[datetime, str]], first: tuple | None = None, max_frames: int = 12) -> int:
    """Dosumowanie klatek nowszych niż ostatnio zsumowana (radar_meta.acc_ts) do radar_accum (godziny UTC)
    i radar_daily (doby czasu polskiego). Klatka wnosi natężenie × czas do poprzedniej klatki (≤ 15 min)."""
    from zoneinfo import ZoneInfo
    db.execute("INSERT INTO radar_meta (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
    m = db.query_rows("SELECT acc_ts FROM radar_meta WHERE id = 1")
    last = m[0]["acc_ts"] if m and m[0]["acc_ts"] else None
    todo = [f for f in fr if last is None or f[0] > last][-max_frames:]   # domyślnie najwyżej godzina zaległości
    n = 0
    prev_ts = last
    for ts, url in todo:
        gap = (ts - prev_ts).total_seconds() / 60 if prev_ts else 5.0
        prev_ts = ts
        if gap <= 0 or gap > ACC_MAX_GAP_MIN:
            gap = 5.0
        if first is not None and first[2] == ts:
            dbz, where = first[0], first[1]
        else:
            dbz, where = read(client.get(url, timeout=120).content)
        rc = rain_cells(dbz, where)
        if not rc.empty:
            rc["mm"] = rc.mmh * gap / 60
            hour = ts.replace(minute=0, second=0, microsecond=0)
            day = ts.astimezone(ZoneInfo("Europe/Warsaw")).date()
            rows = [(h, hour, float(v)) for h, v in zip(rc.h3, rc.mm)]
            with db.conn() as c:
                with c.cursor() as cur:
                    cur.executemany("""INSERT INTO radar_accum (h3, hour, mm, frames) VALUES (%s, %s, %s, 1)
                                       ON CONFLICT (h3, hour) DO UPDATE SET mm = radar_accum.mm + EXCLUDED.mm,
                                       frames = radar_accum.frames + 1""", rows)
                    cur.executemany("""INSERT INTO radar_daily (h3, date, mm, frames) VALUES (%s, %s, %s, 1)
                                       ON CONFLICT (h3, date) DO UPDATE SET mm = radar_daily.mm + EXCLUDED.mm,
                                       frames = radar_daily.frames + 1""", [(h, day, v) for h, _, v in rows])
        db.execute("UPDATE radar_meta SET acc_ts = %s WHERE id = 1", (ts,))
        n += 1
    db.execute("DELETE FROM radar_accum WHERE hour < now() - %s::interval", (f"{ACC_KEEP_DAYS} days",))
    return n


def backfill(hours: int = 72) -> int:
    """Uzupełnienie akumulacji z klatek dostępnych w API IMGW (ok. 3 doby wstecz) — po pierwszym uruchomieniu."""
    db.execute(DDL)
    with httpx.Client(headers=HTTP_HEADERS, follow_redirects=True) as client:
        fr = frames(client)
        t0 = fr[-1][0] - timedelta(hours=hours)
        db.execute("INSERT INTO radar_meta (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
        db.execute("UPDATE radar_meta SET acc_ts = %s WHERE id = 1", (t0,))
        db.execute("DELETE FROM radar_accum WHERE hour >= %s", (t0.replace(minute=0),))
        db.execute("DELETE FROM radar_daily WHERE date >= %s", ((t0 + timedelta(days=1)).date(),))
        return accumulate(client, [f for f in fr if f[0] > t0], max_frames=10_000)


CAL_HOURS = 72               # okno kalibracji godzinowej (posterunki telemetryczne × radar)
CAL_MIN_STATIONS = 10
CAL_WET_MM = 0.5             # para godzinowa liczy się, gdy posterunek lub radar ma ≥ 0,5 mm
MERGE_W = {0: 1.0, 1: 0.5}   # korekta resztowa przy posterunku: jego komórka i pierścień sąsiadów


def mfb(pairs: pd.DataFrame) -> dict:
    """Mean-field bias: Σ posterunek / Σ radar (obcięty do 0,2–3) i ocena leave-one-station-out:
    MAE godzinowe radaru surowego i po korekcie współczynnikiem z pozostałych posterunków. pairs: station, g, r."""
    n, ns = len(pairs), int(pairs.station.nunique()) if len(pairs) else 0
    if n < CAL_MIN_PAIRS or ns < CAL_MIN_STATIONS or pairs.r.sum() <= 0:
        return {"factor": 1.0, "pairs": n, "stations": ns, "calibrated": False}
    f = float(np.clip(pairs.g.sum() / pairs.r.sum(), 0.2, 3.0))
    tot_g, tot_r = pairs.g.sum(), pairs.r.sum()
    sg, sr = pairs.groupby("station").g.sum(), pairs.groupby("station").r.sum()
    loo = ((tot_g - sg) / (tot_r - sr).where(lambda x: x > 0)).clip(0.2, 3.0).fillna(1.0)
    after = (pairs.r * pairs.station.map(loo) - pairs.g).abs().mean()
    return {"factor": round(f, 3), "pairs": n, "stations": ns, "calibrated": True, "method": "godzinowe (telemetria IMGW)",
            "mae_before": round(float((pairs.r - pairs.g).abs().mean()), 2), "mae_after": round(float(after), 2)}


def hourly_pairs(hours: int = CAL_HOURS) -> pd.DataFrame:
    """Pary godzinowe posterunek telemetryczny × komórka r6 z radaru. Brak komórki w radar_accum przy działającym
    radarze (godzina z jakimkolwiek echem) = 0 mm. Zostają pary „mokre” (≥ 0,5 mm po którejkolwiek stronie)."""
    from . import telemetry
    g = telemetry.hourly(hours)
    if g.empty:
        return pd.DataFrame(columns=["station", "hour", "g", "r"])
    ra = db.query_df("SELECT h3, hour, mm FROM radar_accum WHERE hour >= date_trunc('hour', now()) - %s::interval",
                     (f"{hours} hours",))
    if ra.empty:
        return pd.DataFrame(columns=["station", "hour", "g", "r"])
    on = set(ra.hour)
    g = g[g.hour.isin(on)]
    pr = g.merge(ra, on=["h3", "hour"], how="left", suffixes=("", "_r"))
    pr = pr.rename(columns={"mm": "g", "mm_r": "r"}).fillna({"r": 0.0})
    return pr[(pr.g >= CAL_WET_MM) | (pr.r >= CAL_WET_MM)][["station", "hour", "g", "r"]]


def _daily_calibration() -> dict:
    """Zapas: pary posterunek-doba (sieć opadowa IMGW, paczki z opóźnieniem ~2–3 mies.) × radar_daily."""
    try:
        rd = db.query_df("SELECT h3, date, mm FROM radar_daily WHERE mm >= 1")
        if rd.empty:
            return {"factor": 1.0, "pairs": 0, "calibrated": False}
        st = db.query_df("SELECT station, lat, lon FROM opad_station WHERE lat IS NOT NULL")
        st["h3"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(st.lat, st.lon)]
        od = db.query_df("SELECT station, date, precip FROM opad_daily WHERE precip >= 1 AND date >= %s", (rd.date.min(),))
        pr = od.merge(st[["station", "h3"]], on="station").merge(rd, on=["h3", "date"])
    except Exception:  # noqa: BLE001 — brak tabel
        return {"factor": 1.0, "pairs": 0, "calibrated": False}
    out = mfb(pr.rename(columns={"precip": "g", "mm": "r"})[["station", "g", "r"]])
    if out["calibrated"]:
        out["method"] = "dobowe (sieć opadowa IMGW)"
    return out


_CAL: dict = {}


def calibration() -> dict:
    """Współczynnik radar → posterunki: godzinowo z telemetrii IMGW (72 h), a gdy za mało par — dobowo z sieci opadowej.
    Do CAL_MIN_PAIRS par / CAL_MIN_STATIONS posterunków — współczynnik 1 i flaga „niekalibrowany”. Pamięć 10 min."""
    now = datetime.now(timezone.utc)
    if _CAL and (now - _CAL["at"]).total_seconds() < 600:
        return _CAL["v"]
    try:
        out = mfb(hourly_pairs())
    except Exception:  # noqa: BLE001
        out = {"factor": 1.0, "pairs": 0, "stations": 0, "calibrated": False}
    if not out["calibrated"]:
        d = _daily_calibration()
        if d["calibrated"]:
            out = d
    _CAL.update(at=now, v=out)
    return out


def merge_gauges(df: pd.DataFrame, gauges: pd.DataFrame) -> pd.DataFrame:
    """Prosta korekta resztowa („conditional merging”): w komórce posterunku i jej sąsiadach pole radaru przesuwa się
    o średnią ważoną różnicę posterunek − radar (wagi 1 / 0,5); wynik ≥ 0. df: h3, mm (po kalibracji); gauges: h3, mm."""
    if gauges is None or gauges.empty:
        return df
    base = dict(zip(df.h3, df.mm))
    num: dict = {}
    den: dict = {}
    for g in gauges.itertuples():
        res = float(g.mm) - base.get(g.h3, 0.0)
        for k, w in MERGE_W.items():
            for c in (h3.grid_ring(g.h3, k) if k else [g.h3]):
                num[c] = num.get(c, 0.0) + w * res
                den[c] = den.get(c, 0.0) + w
    cells = set(base) | set(num)
    out = pd.DataFrame({"h3": list(cells)})
    out["mm"] = [max(0.0, base.get(c, 0.0) + (num[c] / den[c] if c in num else 0.0)) for c in out.h3]
    out["merged"] = out.h3.isin(num)
    return out


def sums(hours: int = 24, merge: bool = True) -> pd.DataFrame:
    """Opad obserwowany z ostatnich `hours` godzin w komórkach r6: radar × współczynnik kalibracji, przy posterunkach
    telemetrycznych skorygowany ich pomiarem. attrs: calibration, gauges (posterunki z kompletem ≥ 80% godzin)."""
    from . import telemetry
    cal = calibration()
    df = db.query_df("""SELECT h3, sum(mm) mm, sum(frames) frames FROM radar_accum
                        WHERE hour >= date_trunc('hour', now()) - %s::interval GROUP BY 1""", (f"{hours - 1} hours",))
    if not df.empty:
        df["mm"] = df.mm * cal["factor"]
    gauges = telemetry.gauge_sums(hours) if merge else pd.DataFrame()
    if merge and not gauges.empty and not df.empty:
        df = merge_gauges(df[["h3", "mm"]], gauges)
    df.attrs["calibration"] = cal
    df.attrs["gauges"] = gauges
    return df


def zr(dbz: float) -> float:
    """Natężenie opadu [mm/h] z odbiciowości (Marshall–Palmer, Z = 200 R^1.6)."""
    return float((10 ** (dbz / 10) / 200) ** (1 / 1.6))


def cells(dbz: np.ndarray) -> list[dict]:
    """Obszary ≥ STORM_DBZ (8-sąsiedztwo, ≥ MIN_PX pikseli): środek (wiersz, kolumna), piksele, maks. dBZ."""
    m = np.nan_to_num(dbz, nan=-99) >= STORM_DBZ
    lab, n = ndimage.label(m, structure=np.ones((3, 3)))
    out = []
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        if sl is None:
            continue
        rr, cc = np.nonzero(lab[sl] == i)
        if len(rr) < MIN_PX:
            continue
        rr, cc = rr + sl[0].start, cc + sl[1].start
        out.append({"r": float(rr.mean()), "c": float(cc.mean()), "px": (rr, cc), "n": len(rr),
                    "dbz_max": float(np.nanmax(dbz[rr, cc]))})
    return out


def field_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """Przesunięcie (wiersze, kolumny) pola b względem a — korelacja fazowa na echach ≥ FIELD_DBZ."""
    fa = (np.nan_to_num(a, nan=-99) >= FIELD_DBZ).astype(float)
    fb = (np.nan_to_num(b, nan=-99) >= FIELD_DBZ).astype(float)
    if fa.sum() < 50 or fb.sum() < 50:
        return 0.0, 0.0
    A, B = np.fft.fft2(fa), np.fft.fft2(fb)
    R = B * np.conj(A)
    R /= np.abs(R) + 1e-9
    corr = np.fft.ifft2(R).real
    dy, dx = np.unravel_index(np.argmax(corr), corr.shape)
    ny, nx = corr.shape
    return float(dy - ny if dy > ny // 2 else dy), float(dx - nx if dx > nx // 2 else dx)


def track(cur: list[dict], prev: list[dict], dt_min: float, glob: tuple[float, float], px_km: float) -> None:
    """Wektor ruchu [px/min] dla każdej komórki: dopasowanie do poprzedniego skanu albo ruch całego pola."""
    gv = (glob[0] / dt_min, glob[1] / dt_min)
    for c in cur:
        best, bd = None, 15.0 / px_km
        for p in prev:
            # spodziewane miejsce poprzedniej komórki po przesunięciu pola — dopasowanie odporniejsze na skoki
            d = np.hypot(c["r"] - (p["r"] + glob[0]), c["c"] - (p["c"] + glob[1]))
            if d < bd:
                best, bd = p, d
        if best is not None:
            v = ((c["r"] - best["r"]) / dt_min, (c["c"] - best["c"]) / dt_min)
            c["matched"] = True
        else:
            v, c["matched"] = gv, False
        sp = np.hypot(*v) * px_km * 60
        if sp > MAX_SPEED:
            v = (v[0] * MAX_SPEED / sp, v[1] * MAX_SPEED / sp)
        c["v"] = v


def footprint(c: dict, lead: int, lat: np.ndarray, lon: np.ndarray) -> set[str]:
    rr = np.clip(np.round(c["px"][0] + c["v"][0] * lead).astype(int), 0, lat.shape[0] - 1)
    cc = np.clip(np.round(c["px"][1] + c["v"][1] * lead).astype(int), 0, lat.shape[1] - 1)
    return {h3.latlng_to_cell(float(a), float(b), H3_GRID) for a, b in zip(lat[rr, cc][::3], lon[rr, cc][::3])} | \
        {h3.latlng_to_cell(float(lat[int(np.median(rr)), int(np.median(cc))]), float(lon[int(np.median(rr)), int(np.median(cc))]), H3_GRID)}


def analyse(dbz: np.ndarray, prev: np.ndarray | None, dt_min: float, where: dict, ts: datetime) -> list[dict]:
    lat, lon = georef(where, dbz.shape)
    px_km = (where["xscale"] + where["yscale"]) / 2000
    cur = cells(dbz)
    pc = cells(prev) if prev is not None else []
    glob = field_shift(prev, dbz) if prev is not None else (0.0, 0.0)
    track(cur, pc, dt_min or 10.0, glob, px_km)
    out = []
    for i, c in enumerate(sorted(cur, key=lambda x: -x["dbz_max"])):
        vr, vc = c["v"]
        speed = float(np.hypot(vr, vc) * px_km * 60)
        direction = float((np.degrees(np.arctan2(vc, -vr)) + 360) % 360)   # kierunek ruchu (dokąd), 0 = północ
        tr = []
        for L in LEADS:
            r = min(max(c["r"] + vr * L, 0), lat.shape[0] - 1)
            k = min(max(c["c"] + vc * L, 0), lat.shape[1] - 1)
            tr.append([L, round(float(lat[int(r), int(k)]), 4), round(float(lon[int(r), int(k)]), 4)])
        hexes = {L: sorted(footprint(c, L, lat, lon)) for L in LEADS}
        out.append({"id": f"{ts:%Y%m%d%H%M}:{i}", "ts": ts, "lat": tr[0][1], "lon": tr[0][2], "area_km2": round(c["n"] * px_km ** 2, 1),
                    "dbz_max": round(c["dbz_max"], 1), "rain_mmh": round(zr(c["dbz_max"]), 0), "speed_kmh": round(speed, 0),
                    "dir_deg": round(direction, 0), "matched": bool(c.get("matched")), "track": tr, "cells": hexes})
    return out


def levels(rc: list[dict], now: datetime) -> pd.DataFrame:
    """Komórki radarowe → poziomy nowcastu w godzinie bieżącej i następnej (h3, ts, hazard, level, reasons)."""
    rows = []
    h0 = now.replace(minute=0, second=0, microsecond=0)
    for c in rc:
        core = c["dbz_max"] >= CORE_DBZ
        lv = 3 if core else 2
        why = (f"radar IMGW {c['ts']:%H:%M} UTC: {'silna burza, możliwy grad' if core else 'komórka burzowa'} "
               f"({c['dbz_max']:.0f} dBZ{f', ruch {c['speed_kmh']:.0f} km/h' if c['speed_kmh'] >= 5 else ''})")
        for L, hexes in c["cells"].items():
            ts = h0 + timedelta(hours=int((c["ts"] - h0).total_seconds() // 3600 + (int(L) + c["ts"].minute) // 60))
            for hx in hexes:
                rows.append((hx, ts, "wind", lv, why))
                if c["rain_mmh"] >= 20:
                    rows.append((hx, ts, "flood", 2, f"radar: opad do ~{c['rain_mmh']:.0f} mm/h (nawalny)"))
    if not rows:
        return pd.DataFrame(columns=["h3", "ts", "hazard", "level", "reasons"])
    df = pd.DataFrame(rows, columns=["h3", "ts", "hazard", "level", "why"])
    return df.groupby(["h3", "ts", "hazard"], as_index=False).agg(level=("level", "max"), reasons=("why", lambda s: list(dict.fromkeys(s))[:2]))


def load_cells() -> tuple[list[dict], bool]:
    """Komórki z ostatniej analizy (radar_cell) i czy skan jest aktualny (≤ MAX_AGE_MIN)."""
    try:
        meta = db.query_rows("SELECT ts FROM radar_meta WHERE id = 1")
        rows = db.query_rows("SELECT * FROM radar_cell")
    except Exception:  # noqa: BLE001 — przed pierwszym uruchomieniem
        return [], False
    if not meta or meta[0]["ts"] is None:
        return [], False
    fresh = (datetime.now(timezone.utc) - meta[0]["ts"]).total_seconds() / 60 <= MAX_AGE_MIN
    for r in rows:
        r["cells"] = {int(k): v for k, v in (r["cells"] or {}).items()}
    return rows, fresh


def apply_nowcast(now: datetime | None = None) -> int:
    """Przebudowuje nowcast_cell: poziomy modelu (nowcast_raw) + aktualne komórki radarowe (maksimum, powody łączone).
    Wołane po każdym przebiegu modelu i po każdej analizie radaru — stare echa nie zostają w danych."""
    from ..delta import engine
    from ..delta import nowcast as nc
    from . import nowcast as ing
    db.execute(ing.DDL)
    now = now or datetime.now(timezone.utc)
    raw = db.query_df("SELECT * FROM nowcast_raw")
    model = nc.compute(raw, ing.cell_nodes()) if len(raw) else pd.DataFrame(columns=["h3", "ts", "hazard", "level", "reasons", "run_at"])
    rc, fresh = load_cells()
    lv = levels(rc, now) if fresh else pd.DataFrame(columns=["h3", "ts", "hazard", "level", "reasons"])
    if len(lv):
        gate = db.query_df("""SELECT h3, coalesce(flood_q1_km2, 0) >= %s OR coalesce(lc_urban, 0) > 0.1
                                     OR coalesce(lc_water, 0) + coalesce(lc_wetland, 0) > 0.02 ok FROM grid_cell""",
                           (engine.ZONE_MIN_KM2,)).set_index("h3").ok
        lv = lv[(lv.hazard != "flood") | lv.h3.map(gate).fillna(False).astype(bool)]
        lv = lv.assign(run_at=now, ts=pd.to_datetime(lv.ts, utc=True))
    if len(model):
        model = model.assign(ts=pd.to_datetime(model.ts, utc=True))
    allr = pd.concat([x for x in (model, lv) if len(x)], ignore_index=True) if len(model) or len(lv) else model
    if len(allr):
        allr = allr.groupby(["h3", "ts", "hazard"], as_index=False).agg(
            level=("level", "max"), reasons=("reasons", lambda s: list(dict.fromkeys(x for rs in s for x in rs))[:4]),
            run_at=("run_at", "max"))
    db.execute("DELETE FROM nowcast_cell")
    if len(allr):
        arr = ["{" + ",".join(json.dumps(x, ensure_ascii=False) for x in rs) + "}" for rs in allr.reasons]
        db.copy_df(allr.assign(reasons=arr), "nowcast_cell", ["h3", "ts", "hazard", "level", "reasons", "run_at"])
    return len(lv)


def update(now: datetime | None = None) -> dict:
    db.execute(DDL)
    now = now or datetime.now(timezone.utc)
    with httpx.Client(headers=HTTP_HEADERS, follow_redirects=True) as client:
        fr = frames(client)
        if not fr:
            return {"error": "brak skanów"}
        ts, url = fr[-1]
        prev = [f for f in fr if 8 <= (ts - f[0]).total_seconds() / 60 <= 16]
        dbz, where = read(client.get(url, timeout=120).content)
        p_dbz, p_ts = (None, None)
        if prev:
            p_ts = prev[-1][0]
            p_dbz, _ = read(client.get(prev[-1][1], timeout=120).content)
        try:
            n_acc = accumulate(client, fr, (dbz, where, ts))
        except Exception as e:  # noqa: BLE001 — akumulacja nie może zatrzymać burz
            log.warning("Radar: akumulacja opadu: %s", e)
            n_acc = 0
    age = (now - ts).total_seconds() / 60
    stale = age > MAX_AGE_MIN
    rc = analyse(dbz, p_dbz, (ts - p_ts).total_seconds() / 60 if p_ts else 10.0, where, ts)
    db.execute("TRUNCATE radar_cell")
    if rc:
        db.upsert_df(pd.DataFrame([{**c, "track": json.dumps(c["track"]), "cells": json.dumps({str(k): v for k, v in c["cells"].items()})}
                                   for c in rc]), "radar_cell", key=["id"])
    motion = {"matched": sum(c["matched"] for c in rc), "cells": len(rc)}
    db.execute("""INSERT INTO radar_meta (id, ts, prev_ts, fetched_at, stale, n_cells, motion, source) VALUES (1, %s, %s, %s, %s, %s, %s, %s)
                  ON CONFLICT (id) DO UPDATE SET ts = EXCLUDED.ts, prev_ts = EXCLUDED.prev_ts, fetched_at = EXCLUDED.fetched_at,
                    stale = EXCLUDED.stale, n_cells = EXCLUDED.n_cells, motion = EXCLUDED.motion, source = EXCLUDED.source""",
               (ts, p_ts, now, stale, len(rc), json.dumps(motion), "IMGW POLRAD COMPO_CMAX (1 km, 5 min)"))
    n = apply_nowcast(now)
    res = {"scan": ts.isoformat(), "age_min": round(age), "stale": stale, "storm_cells": len(rc), "nowcast_rows": n,
           "acc_frames": n_acc,
           "max_dbz": float(np.nanmax(dbz)) if np.isfinite(dbz).any() else None}
    log.info("Radar: %s", res)
    db.log_job("radar", len(rc))
    return res


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    import sys
    print(backfill(int(sys.argv[2]) if len(sys.argv) > 2 else 72) if sys.argv[1:2] == ["backfill"] else update())
