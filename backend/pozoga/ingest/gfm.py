"""Zalew obserwowany z satelity: Copernicus Global Flood Monitoring (GFM, radar Sentinel-1).

GFM publikuje dzienny zasięg wody powodziowej (`observed_flood_extent`: woda ponad wodę stałą i sezonową, z maską
wykluczeń — tereny, gdzie radar nie widzi wody, np. gęsta zabudowa, cień radarowy). Usługa WMS jest otwarta i ma wymiar
czasu od 2015 r., więc tak jak strefy ISOK rasteryzujemy ją kaflami `GetMap` (EPSG:4326, piksel 0,001° ≈ 70 × 110 m,
kafle 2048 px) i liczymy:

* węzły grafu drogowego H3 r8 z udziałem zalanych pikseli ≥ 10% → wyłączone z dojazdu (`delta/flood.py`);
* budynki w zalewie: komórki zabudowy r9 (`building_cell`) × udział zalanych pikseli;
* na siatce r6: powierzchnia zalewu i budynki w zalewie → `gfm_cell` (silnik: poziom powodzi dziś i jutro).

Okno obserwacji to 4 dni do dnia `day` włącznie (Sentinel-1 przelatuje nad danym miejscem co 1–3 dni, a GFM z danego
przelotu bywa dostępny z opóźnieniem; mozaika pokazuje każdy piksel zalany w oknie). Wynik dla dnia jest zapamiętywany (`gfm_cell`, `flood_observed`), więc da się
go pokazać na osi czasu i porównać z odtworzeniem powodzi IX 2024.
"""
from __future__ import annotations

import io
import logging
from datetime import date, timedelta
from pathlib import Path

import h3
import httpx
import numpy as np
import pandas as pd

from .. import db
from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)
WMS = "https://geoserver.gfm.eodc.eu/geoserver/gfm/wms"
LAYER = "observed_flood_extent"
BBOX = (14.0, 49.0, 24.2, 55.0)     # lon/lat Polski z zapasem
RES = 0.001                          # stopnie na piksel
SIZE = 2048
WINDOW = 4                           # dni okna obserwacji (przeloty Sentinel-1 nad danym miejscem co 1–3 dni)
CACHE = DATA_DIR / "raw" / "gfm"
NODE_FRAC = 0.10                     # udział zalanych pikseli w komórce r8 → węzeł drogowy wyłączony
DDL = """
CREATE TABLE IF NOT EXISTS gfm_cell (day date, h3 text, obs_km2 real, bld_obs real, PRIMARY KEY (day, h3));
CREATE TABLE IF NOT EXISTS flood_observed (day date, h3_r8 text, frac real, PRIMARY KEY (day, h3_r8));
CREATE TABLE IF NOT EXISTS gfm_meta (day date PRIMARY KEY, fetched_at timestamptz DEFAULT now(), tiles int, flooded_px int,
  obs_km2 real, bld_obs real, cells int);
ALTER TABLE gfm_meta ADD COLUMN IF NOT EXISTS window_days int;
"""


def tiles() -> list[tuple[float, float]]:
    span = SIZE * RES
    xs = np.arange(BBOX[0], BBOX[2], span)
    ys = np.arange(BBOX[1], BBOX[3], span)
    return [(round(float(x), 6), round(float(y), 6)) for y in ys for x in xs]


def _tile(client: httpx.Client, x0: float, y0: float, day: date, window: int = WINDOW) -> np.ndarray | None:
    """Maska zalanych pikseli kafla (wiersz 0 = północ). None przy błędzie usługi."""
    from PIL import Image
    t0 = day - timedelta(days=window - 1)
    path = CACHE / f"{day}_w{window}" / f"{x0:.3f}_{y0:.3f}.png"
    if path.exists():
        content = path.read_bytes()
    else:
        span = SIZE * RES
        params = {"service": "WMS", "version": "1.3.0", "request": "GetMap", "layers": LAYER, "styles": "", "crs": "CRS:84",
                  "bbox": f"{x0},{y0},{x0 + span},{y0 + span}", "width": SIZE, "height": SIZE, "format": "image/png",
                  "transparent": "true", "time": f"{t0}/{day}"}
        for attempt in range(4):
            try:
                r = client.get(WMS, params=params, timeout=120)
                if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/png"):
                    content = r.content
                    break
                log.warning("GFM %s %s: HTTP %s %s", x0, y0, r.status_code, r.text[:120])
            except httpx.TransportError as e:
                log.warning("GFM %s %s: %s", x0, y0, e)
            import time
            time.sleep(2 * (attempt + 1))
        else:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    a = np.asarray(Image.open(io.BytesIO(content)).convert("RGBA"))
    return a[..., 3] > 0


def pixels(mask: np.ndarray, x0: float, y0: float) -> tuple[np.ndarray, np.ndarray]:
    """Środki zalanych pikseli kafla → (lat, lon)."""
    r, c = np.nonzero(mask)
    span = SIZE * RES
    return y0 + span - (r + 0.5) * RES, x0 + (c + 0.5) * RES


def px_km2(lat: np.ndarray) -> np.ndarray:
    return (RES * 111.32) * (RES * 111.32 * np.cos(np.radians(lat)))


def aggregate(lat: np.ndarray, lon: np.ndarray, bld: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Zalane piksele → (komórki r6: obs_km2, bld_obs; węzły r8: frac)."""
    if not len(lat):
        return pd.DataFrame(columns=["h3", "obs_km2", "bld_obs"]), pd.DataFrame(columns=["h3_r8", "frac"])
    area = px_km2(lat)
    r9 = np.array([h3.latlng_to_cell(a, b, 9) for a, b in zip(lat, lon)])
    p = pd.DataFrame({"r9": r9, "km2": area})
    c9 = p.groupby("r9").km2.sum()
    a9 = h3.average_hexagon_area(9, "km^2")
    frac9 = (c9 / a9).clip(upper=1)
    c9df = pd.DataFrame({"r9": c9.index, "km2": c9.values, "frac": frac9.values})
    c9df["r8"] = [h3.cell_to_parent(x, 8) for x in c9df.r9]
    c9df["h3"] = [h3.cell_to_parent(x, 6) for x in c9df.r9]
    b = c9df.merge(bld.rename(columns={"h3": "r9"}), on="r9", how="left").fillna({"n": 0})
    b["bld_obs"] = b.n * b.frac
    cells = b.groupby("h3").agg(obs_km2=("km2", "sum"), bld_obs=("bld_obs", "sum")).reset_index()
    a8 = h3.average_hexagon_area(8, "km^2")
    nodes = c9df.groupby("r8").km2.sum().div(a8).clip(upper=1).rename("frac").reset_index().rename(columns={"r8": "h3_r8"})
    return cells, nodes


def fetch(day: date, client: httpx.Client | None = None, window: int = WINDOW) -> dict:
    """Pobiera okno obserwacji kończące się w dniu `day` i zapisuje `gfm_cell` / `flood_observed`."""
    db.execute(DDL)
    own = client is None
    client = client or httpx.Client(headers=HTTP_HEADERS)
    lat, lon, ok = [], [], 0
    try:
        for x0, y0 in tiles():
            m = _tile(client, x0, y0, day, window)
            if m is None:
                continue
            ok += 1
            if m.any():
                a, b = pixels(m, x0, y0)
                lat.append(a)
                lon.append(b)
    finally:
        if own:
            client.close()
    lat = np.concatenate(lat) if lat else np.array([])
    lon = np.concatenate(lon) if lon else np.array([])
    bld = db.query_df("SELECT h3, n FROM building_cell")
    cells, nodes = aggregate(lat, lon, bld)
    valid = set(db.query_df("SELECT h3 FROM grid_cell").h3)
    cells = cells[cells.h3.isin(valid)]
    keep_r6 = set(cells.h3)
    nodes = nodes[[h3.cell_to_parent(x, 6) in keep_r6 for x in nodes.h3_r8]]
    db.execute("DELETE FROM gfm_cell WHERE day = %s", (day,))
    db.execute("DELETE FROM flood_observed WHERE day = %s", (day,))
    if len(cells):
        db.copy_df(cells.assign(day=day)[["day", "h3", "obs_km2", "bld_obs"]], "gfm_cell")
    if len(nodes):
        db.copy_df(nodes.assign(day=day)[["day", "h3_r8", "frac"]], "flood_observed")
    meta = {"day": day, "window_days": window, "tiles": ok, "flooded_px": int(len(lat)), "obs_km2": float(cells.obs_km2.sum()) if len(cells) else 0.0,
            "bld_obs": float(cells.bld_obs.sum()) if len(cells) else 0.0, "cells": int(len(cells))}
    db.execute("DELETE FROM gfm_meta WHERE day = %s", (day,))
    db.upsert_df(pd.DataFrame([meta]), "gfm_meta", key=["day"])
    log.info("GFM %s (okno %d dni): %d/%d kafli, %.1f km² zalewu, ~%.0f bud., %d komórek r6", day, window, ok, len(tiles()),
             meta["obs_km2"], meta["bld_obs"], meta["cells"])
    return meta


def observed(d0: date, max_age: int = 2) -> tuple[pd.DataFrame, date | None]:
    """Najświeższa obserwacja nie starsza niż `max_age` dni: komórki r6 (h3, obs_km2, bld_obs) i dzień okna."""
    try:
        r = db.query_rows("SELECT max(day) d FROM gfm_meta WHERE day BETWEEN %s AND %s AND tiles > 0",
                          (d0 - timedelta(days=max_age), d0))
    except Exception:  # noqa: BLE001 — brak tabeli (GFM nigdy nie pobrany)
        return pd.DataFrame(columns=["h3", "obs_km2", "bld_obs"]), None
    day = r[0]["d"] if r else None
    if day is None:
        return pd.DataFrame(columns=["h3", "obs_km2", "bld_obs"]), None
    return db.query_df("SELECT h3, obs_km2, bld_obs FROM gfm_cell WHERE day = %s", (day,)), day


def observed_nodes(day: date | None) -> set[str]:
    if day is None:
        return set()
    return set(db.query_df("SELECT h3_r8 FROM flood_observed WHERE day = %s AND frac >= %s", (day, NODE_FRAC)).h3_r8)


VALIDATION = Path(__file__).resolve().parents[1] / "delta" / "gfm_validation.json"


def validate(day: date = date(2024, 9, 22), window: int = 9, first_seen: date = date(2024, 9, 10)) -> dict:
    """Walidacja na powodzi IX 2024: zalew z okna `window` dni do `day` a (1) strefy ISOK Q 1% (próbka pikseli),
    (2) odtworzenie Delty `powodz2024@…`: odsetek komórek z zalewem oznaczonych ≥ wysokie przed pierwszą obserwacją
    i mediana wyprzedzenia. Pierwsza obserwacja komórki = najwcześniejsze pobrane okno (od `first_seen`), w którym ją widać."""
    import json

    from PIL import Image

    from .infra import _isok_classes
    lat, lon = [], []
    for f in sorted((CACHE / f"{day}_w{window}").glob("*.png")):
        x0, y0 = map(float, f.stem.split("_"))
        m = np.asarray(Image.open(f).convert("RGBA"))[..., 3] > 0
        if m.any():
            a, b = pixels(m, x0, y0)
            lat.append(a)
            lon.append(b)
    if not lat:
        raise RuntimeError(f"Brak kafli GFM {day} (okno {window}) — najpierw fetch({day}, window={window})")
    lat, lon = np.concatenate(lat), np.concatenate(lon)
    i = np.random.default_rng(0).choice(len(lat), min(len(lat), 20000), replace=False)
    cls = _isok_classes(lat[i], lon[i])
    w = px_km2(lat[i])
    isok = {"q1_share": float(w[cls >= 2].sum() / w.sum()), "q02_share": float(w[cls >= 1].sum() / w.sum()), "sample": int(len(i))}
    obs = db.query_df("SELECT h3, obs_km2, bld_obs FROM gfm_cell WHERE day = %s", (day,))
    obs = obs[(obs.bld_obs >= 1) | (obs.obs_km2 >= 0.5)]
    hz = db.query_df("""SELECT scenario, h3, level FROM hazard_cell WHERE scenario LIKE 'powodz2024@%%' AND hazard = 'flood'
                        AND h3 = ANY(%s)""", (list(obs.h3),))
    hz["issue"] = pd.to_datetime(hz.scenario.str.split("@").str[1]).dt.date
    cells = set(obs.h3)
    by_issue = [{"issue": str(d), "pod2": len(set(g[g.level >= 2].h3) & cells) / len(obs),
                 "pod3": len(set(g[g.level >= 3].h3) & cells) / len(obs)} for d, g in hz.groupby("issue")]
    first3 = hz[hz.level >= 3].groupby("h3").issue.min()
    fo = db.query_df("""SELECT h3, min(day) d FROM gfm_cell WHERE day BETWEEN %s AND %s AND (bld_obs >= 1 OR obs_km2 >= 0.5)
                        GROUP BY h3""", (first_seen, day)).set_index("h3").d.reindex(obs.h3).fillna(day)
    lead = [(fo[h] - d).days for h, d in first3.items() if d < fo[h]]
    out = {"window": f"{day - timedelta(days=window - 1)}..{day}", "cells": int(len(obs)), "obs_km2": float(obs.obs_km2.sum()),
           "bld_obs": float(obs.bld_obs.sum()), "isok": isok, "by_issue": by_issue,
           "flagged3_any": float(len(first3) / len(obs)), "flagged3_before_obs": float(len(lead) / len(obs)),
           "lead_days_median": float(np.median(lead)) if lead else None,
           "bld_flagged3": float(obs[obs.h3.isin(first3.index)].bld_obs.sum() / max(obs.bld_obs.sum(), 1))}
    VALIDATION.write_text(json.dumps(out, indent=1))
    log.info("GFM walidacja IX 2024: %.0f%% zalewu w ISOK Q 1%%; ≥ wysokie przed obserwacją w %.0f%% komórek (mediana %s d)",
             100 * isok["q1_share"], 100 * out["flagged3_before_obs"], out["lead_days_median"])
    return out


def update() -> dict:
    """Okno kończące się dziś (scheduler, raz dziennie)."""
    return fetch(date.today())


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if sys.argv[1:2] == ["validate"]:       # walidacja IX 2024 (okno 9 dni do 22.09)
        fetch(date(2024, 9, 22), window=9)
        print(validate())
    else:
        for d in [date.fromisoformat(a) for a in sys.argv[1:]] or [date.today()]:
            print(fetch(d))
