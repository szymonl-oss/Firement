"""Prognoza ICON-D2 / ICON-EU wprost z DWD Open Data (opendata.dwd.de, licencja otwarta, bez klucza).

- **ICON-D2**: siatka ~2,2 km, przebiegi co 3 h, do +48 h. Obszar modelu kończy się ok. 20°E — obejmuje zachodnią
  i środkową Polskę (w tym całe pomorskie), ale NIE wschodnią.
- **ICON-EU**: siatka ~6,5 km, przebiegi co 3 h, cała Polska — używany tam, gdzie nie ma ICON-D2 (i jako zapas).

Pliki GRIB2 są na siatce nieregularnej (ikosaedrycznej): współrzędne komórek bierzemy z pól stałych CLAT/CLON
tego samego modelu (sprawdzamy zgodność `uuidOfHGrid`). Z każdego pliku zostawiamy tylko komórki nad Polską
z marginesem i zapisujemy mały plik `DATA_DIR/icon/<model>_<bieg>.npz` (trzy ostatnie biegi).

Pola: VMAX_10M (poryw — maksimum z poprzedniej godziny), U_10M/V_10M (wiatr 10 m), T_2M, RELHUM_2M, TOT_PREC (opad
narastająco). Wyprzedzenia: co 1 h do +24 h, potem co 3 h do +48 h (ograniczenie wolumenu pobrania).
"""
from __future__ import annotations

import logging
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import httpx
import numpy as np

from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)
ROOT = "https://opendata.dwd.de/weather/nwp/v1/m/{model}/p"
MODELS = {"icon-d2": "ICON-D2 (DWD, 2,2 km)", "icon-eu": "ICON-EU (DWD, 6,5 km)"}
VARS = {"VMAX_10M": "gust", "U_10M": "u", "V_10M": "v", "T_2M": "t2m", "RELHUM_2M": "rh", "TOT_PREC": "tp"}
LEADS = list(range(0, 25)) + list(range(27, 49, 3))
BBOX = (48.6, 55.4, 13.4, 24.6)        # lat0, lat1, lon0, lon1 — Polska z marginesem
DIR = DATA_DIR / "icon"
KEEP = 3
D2_EDGE_KM = float(os.environ.get("POZOGA_ICON_D2_EDGE_KM", "25"))   # założenie: strefa brzegowa modelu, nie używamy
STALE_H = {"icon-d2": 9, "icon-eu": 12}                               # bieg starszy → prognoza „nieaktualna”


def _client() -> httpx.Client:
    return httpx.Client(headers=HTTP_HEADERS, timeout=60, follow_redirects=True)


def _href(c: httpx.Client, url: str) -> list[str]:
    r = c.get(url)
    r.raise_for_status()
    return [h for h in re.findall(r'href="([^"]+)"', r.text) if not h.startswith("..")]


def runs(c: httpx.Client, model: str) -> list[datetime]:
    out = []
    for h in _href(c, f"{ROOT.format(model=model)}/VMAX_10M/r/"):
        try:
            out.append(datetime.strptime(h.strip("/").replace("%3A", ":"), "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc))
        except ValueError:
            pass
    return sorted(out)


def _url(model: str, var: str, run: datetime, lead: int) -> str:
    return f"{ROOT.format(model=model)}/{var}/r/{run.strftime('%Y-%m-%dT%H%%3A%M')}/s/PT{lead:03d}H00M.grib2"


def complete(c: httpx.Client, model: str, run: datetime) -> bool:
    """Bieg jest kompletny, gdy jest ostatni krok każdego pola."""
    for var in VARS:
        try:
            if c.head(_url(model, var, run, LEADS[-1])).status_code != 200:
                return False
        except httpx.HTTPError:
            return False
    return True


def _decode(content: bytes) -> tuple[np.ndarray, str]:
    import eccodes
    h = eccodes.codes_new_from_message(content)
    try:
        vals = np.asarray(eccodes.codes_get_array(h, "values"), dtype=np.float64)
        miss = eccodes.codes_get(h, "missingValue")
        uuid = eccodes.codes_get(h, "uuidOfHGrid")
        if eccodes.codes_get(h, "bitmapPresent"):
            vals[vals == miss] = np.nan
        return vals, uuid
    finally:
        eccodes.codes_release(h)


def grid(c: httpx.Client, model: str, run: datetime) -> tuple[np.ndarray, np.ndarray, np.ndarray, str]:
    """(indeksy komórek w bbox, lat, lon, uuid) — z pamięci podręcznej albo z pól CLAT/CLON."""
    DIR.mkdir(parents=True, exist_ok=True)
    fp = DIR / f"{model}_grid.npz"
    if fp.exists():
        z = np.load(fp)
        return z["idx"], z["lat"], z["lon"], str(z["uuid"])
    cr = _href(c, f"{ROOT.format(model=model)}/CLAT/r/")[-1].strip("/")       # pola stałe — najnowszy bieg, w którym są
    base = f"{ROOT.format(model=model)}/{{v}}/r/{cr}/s/PT000H00M.grib2"
    lat, uuid = _decode(c.get(base.format(v="CLAT")).raise_for_status().content)
    lon, uuid2 = _decode(c.get(base.format(v="CLON")).raise_for_status().content)
    if uuid != uuid2:
        raise RuntimeError("CLAT/CLON z różnych siatek")
    m = (lat >= BBOX[0]) & (lat <= BBOX[1]) & (lon >= BBOX[2]) & (lon <= BBOX[3])
    idx = np.nonzero(m)[0].astype(np.int32)
    np.savez_compressed(fp, idx=idx, lat=lat[idx].astype(np.float32), lon=lon[idx].astype(np.float32), uuid=uuid)
    return idx, lat[idx].astype(np.float32), lon[idx].astype(np.float32), uuid


def fetch_run(model: str, run: datetime | None = None, workers: int = 8) -> Path | None:
    """Pobiera bieg (domyślnie najnowszy kompletny) i zapisuje wycinek nad Polską. Zwraca ścieżkę pliku."""
    with _client() as c:
        if run is None:
            for r in reversed(runs(c, model)):
                if complete(c, model, r):
                    run = r
                    break
        if run is None:
            log.warning("%s: brak kompletnego biegu", model)
            return None
        out = DIR / f"{model}_{run:%Y%m%d%H}.npz"
        if out.exists():
            _mark(model, run)
            return out
        idx, lat, lon, uuid = grid(c, model, run)
        _, u0 = _decode(c.get(_url(model, "T_2M", run, 0)).raise_for_status().content)
        if u0 != uuid:   # DWD zmienił siatkę — odśwież współrzędne
            (DIR / f"{model}_grid.npz").unlink(missing_ok=True)
            idx, lat, lon, uuid = grid(c, model, run)

        def one(job):
            var, k, lead = job
            try:
                r = c.get(_url(model, var, run, lead))
                if r.status_code != 200:
                    return var, k, None
                v, u = _decode(r.content)
                if u != uuid:
                    raise RuntimeError(f"siatka {var} ≠ siatka CLAT/CLON")
                return var, k, v[idx]
            except httpx.HTTPError as e:
                log.info("%s %s +%s h: %s", model, var, lead, e)
                return var, k, None

        arr = {VARS[v]: np.full((len(LEADS), len(idx)), np.nan, dtype=np.float32) for v in VARS}
        jobs = [(v, k, lead) for v in VARS for k, lead in enumerate(LEADS)]
        with ThreadPoolExecutor(workers) as ex:
            for var, k, v in ex.map(one, jobs):
                if v is not None:
                    arr[VARS[var]][k] = v
    arr["t2m"] = arr["t2m"] - 273.15
    DIR.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, lat=lat, lon=lon, leads=np.array(LEADS, dtype=np.int16), run=run.isoformat(), model=model,
                        **{k: (v if k == "tp" else v.astype(np.float16)) for k, v in arr.items()})
    for old in sorted(DIR.glob(f"{model}_20*.npz"))[:-KEEP]:
        old.unlink(missing_ok=True)
    _mark(model, run)
    log.info("%s bieg %s: %d komórek × %d kroków → %s", model, run, len(idx), len(LEADS), out.name)
    return out


def _mark(model: str, run: datetime) -> None:
    """Stan źródła dla `sources.py` (plik npz nie jest w bazie)."""
    try:
        from .. import db
        db.execute("CREATE TABLE IF NOT EXISTS icon_run (model text PRIMARY KEY, run timestamptz, fetched_at timestamptz)")
        db.execute("""INSERT INTO icon_run VALUES (%s, %s, now()) ON CONFLICT (model) DO UPDATE SET run = EXCLUDED.run,
                      fetched_at = now()""", (model, run))
    except Exception as e:  # noqa: BLE001
        log.info("icon_run: %s", e)


def update(models: tuple[str, ...] = ("icon-d2", "icon-eu")) -> dict:
    out = {}
    for m in models:
        try:
            p = fetch_run(m)
            out[m] = p.name if p else None
        except Exception as e:  # noqa: BLE001 — brak jednego modelu nie zatrzymuje drugiego
            log.warning("%s: %s", m, e)
            out[m] = f"błąd: {e}"
    _load.cache_clear()
    try:
        from ..weather import verify_point
        out["stations"] = verify_point.store_station_forecasts()
    except Exception as e:  # noqa: BLE001
        log.warning("prognoza na stacjach: %s", e)
    return out


# ---------------------------------------------------------------- odczyt
def latest_file(model: str) -> Path | None:
    f = sorted(DIR.glob(f"{model}_20*.npz"))
    return f[-1] if f else None


@lru_cache(maxsize=4)
def _load(path: str):
    from scipy.spatial import cKDTree
    z = np.load(path, allow_pickle=False)
    lat, lon = z["lat"].astype(np.float64), z["lon"].astype(np.float64)
    kx = math.cos(math.radians(52.0))
    tree = cKDTree(np.c_[lat * 111.2, lon * 111.2 * kx])
    data = {k: z[k] for k in ("gust", "u", "v", "t2m", "rh", "tp")}
    return {"tree": tree, "kx": kx, "data": data, "leads": z["leads"].astype(int), "run": datetime.fromisoformat(str(z["run"])),
            "model": str(z["model"])}


def _nearest(g, lat: float, lon: float) -> tuple[int, float]:
    d, i = g["tree"].query([lat * 111.2, lon * 111.2 * g["kx"]])
    return int(i), float(d)


def inside_d2(g, lat: float, lon: float) -> bool:
    """Punkt co najmniej D2_EDGE_KM od brzegu obszaru ICON-D2 (z każdej strony są komórki modelu z danymi)."""
    dl = D2_EDGE_KM / 111.2
    dk = D2_EDGE_KM / (111.2 * math.cos(math.radians(lat)))
    for a, b in ((lat, lon), (lat + dl, lon), (lat - dl, lon), (lat, lon + dk), (lat, lon - dk)):
        i, d = _nearest(g, a, b)
        if d > 3.0 or not np.isfinite(g["data"]["gust"][min(3, len(g["leads"]) - 1), i]):
            return False
    return True


def pick(lat: float, lon: float) -> dict | None:
    """Najlepszy dostępny model dla punktu: ICON-D2 wewnątrz jego obszaru, w innym razie ICON-EU."""
    p = latest_file("icon-d2")
    if p:
        g = _load(str(p))
        if inside_d2(g, lat, lon):
            return g
    p = latest_file("icon-eu")
    return _load(str(p)) if p else None


def series(lat: float, lon: float, g: dict | None = None) -> dict | None:
    """Szereg godzinowy w najbliższej komórce: {model, label, run, cell_km, rows:[{lead_h, valid, gust_kmh, wind_kmh,
    wdir, temp, rh, precip, precip_h}]}. Kierunek = skąd wieje (°)."""
    g = g or pick(lat, lon)
    if not g:
        return None
    i, d = _nearest(g, lat, lon)
    D = g["data"]
    rows, prev_tp, prev_lead = [], None, None
    for k, lead in enumerate(g["leads"]):
        u, v = float(D["u"][k, i]), float(D["v"][k, i])
        tp = float(D["tp"][k, i])
        pr = None
        if prev_tp is not None and np.isfinite(tp) and np.isfinite(prev_tp):
            pr = max(0.0, tp - prev_tp)
        row = {"lead_h": int(lead), "valid": (g["run"] + timedelta(hours=int(lead))).isoformat(),
               # poryw = maksimum z godziny PRZED krokiem — dla kroku 0 nie ma takiej godziny (w GRIB zero)
               "gust_kmh": _r(float(D["gust"][k, i]) * 3.6) if lead > 0 else None, "wind_kmh": _r(math.hypot(u, v) * 3.6) if np.isfinite(u + v) else None,
               "wdir": round((math.degrees(math.atan2(-u, -v))) % 360) if np.isfinite(u + v) else None,
               "temp": _r(float(D["t2m"][k, i]), 1), "rh": _r(float(D["rh"][k, i])),
               "precip": _r(pr, 1) if pr is not None else None, "precip_h": int(lead - prev_lead) if prev_lead is not None else None}
        rows.append(row)
        prev_tp, prev_lead = tp, lead
    return {"model": g["model"], "label": MODELS.get(g["model"], g["model"]), "run": g["run"].isoformat(),
            "cell_km": round(d, 1), "rows": rows}


def _r(x, nd: int = 0):
    if x is None or not np.isfinite(x):
        return None
    return round(x, nd) if nd else round(x)


def run_age_h(model: str, now: datetime | None = None) -> float | None:
    p = latest_file(model)
    if not p:
        return None
    m = re.search(r"_(\d{10})\.npz$", p.name)
    run = datetime.strptime(m.group(1), "%Y%m%d%H").replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - run).total_seconds() / 3600


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(update(tuple(sys.argv[1:]) or ("icon-d2", "icon-eu")))
