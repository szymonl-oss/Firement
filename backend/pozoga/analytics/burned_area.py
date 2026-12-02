"""Spalona powierzchnia z Sentinel-2 L2A (dNBR) dla dużych incydentów.

NBR = (NIR − SWIR2) / (NIR + SWIR2), dNBR = NBR_przed − NBR_po (B08 i B12, 20 m). Scena „przed”
to najmniej zachmurzona z 60 dni przed startem, „po” — z 45 dni po końcu, z tego samego kafla MGRS.
Chmury, cienie, śnieg i woda maskowane klasyfikacją SCL. Analizujemy tylko otoczenie śladu wykryć
(bufor 1 km), bo w krajobrazie rolniczym żniwa i orka też obniżają NBR — dlatego dla incydentów
na uprawach wynik jest oznaczany jako niepewny.

Klasy ciężkości (USGS, Key & Benson 2006): < 0,10 niespalone; 0,10–0,27 niska; 0,27–0,44 umiarkowanie
niska; 0,44–0,66 umiarkowanie wysoka; ≥ 0,66 wysoka.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

import httpx
import numpy as np
import rasterio
from rasterio.features import geometry_mask, shapes
from rasterio.warp import transform_bounds, transform_geom
from rasterio.windows import from_bounds
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)
STAC = "https://earth-search.aws.element84.com/v1/search"
DNBR_BURNED, DNBR_MODERATE = 0.10, 0.27
CLASSES = [(-9, 0.10, "niespalone"), (0.10, 0.27, "niska"), (0.27, 0.44, "umiarkowanie niska"),
           (0.44, 0.66, "umiarkowanie wysoka"), (0.66, 9, "wysoka")]
BAD_SCL = [0, 1, 3, 6, 8, 9, 10, 11]  # brak danych, saturacja, cień, woda, chmury, cirrus, śnieg
MIN_START = "2017-04-01"


def _search(bbox, start, end, client) -> list[dict]:
    r = client.post(STAC, json={"collections": ["sentinel-2-l2a"], "bbox": bbox, "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
                                "limit": 100, "query": {"eo:cloud_cover": {"lt": 60}}})
    r.raise_for_status()
    return r.json()["features"]


def _candidates(items: list[dict], lon: float, lat: float) -> dict[str, list[dict]]:
    """Sceny pokrywające środek incydentu, bez duplikatów przetworzeń, pogrupowane po kaflu MGRS."""
    pt = shape({"type": "Point", "coordinates": [lon, lat]})
    best: dict[tuple, dict] = {}
    for it in items:
        if not shape(it["geometry"]).contains(pt):
            continue
        k = (it["properties"].get("grid:code"), it["properties"]["datetime"][:10])
        if k not in best or it["properties"]["eo:cloud_cover"] < best[k]["properties"]["eo:cloud_cover"]:
            best[k] = it
    out: dict[str, list[dict]] = {}
    for (tile, _), it in best.items():
        out.setdefault(tile, []).append(it)
    return out


def _read(item: dict, bounds_ll, out_shape=None):
    a = item["assets"]
    href = {k: a[k]["href"] for k in ("nir", "swir22", "scl")}
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", AWS_NO_SIGN_REQUEST="YES"):
        with rasterio.open(href["swir22"]) as s:
            crs = s.crs
            b = transform_bounds("EPSG:4326", crs, *bounds_ll)
            win = from_bounds(*b, transform=s.transform).round_offsets().round_lengths()
            swir = s.read(1, window=win, boundless=True, fill_value=0).astype("float32")
            tr = s.window_transform(win)
        shp = swir.shape
        with rasterio.open(href["nir"]) as s:
            win10 = from_bounds(*b, transform=s.transform).round_offsets().round_lengths()
            nir = s.read(1, window=win10, out_shape=shp, boundless=True, fill_value=0).astype("float32")
        with rasterio.open(href["scl"]) as s:
            scl = s.read(1, window=win, out_shape=shp, boundless=True, fill_value=0)
    # od baseline 04.00 (25.01.2022) L2A ma przesunięcie BOA_ADD_OFFSET = −1000; earth-search v1 zwykle je
    # już koryguje (earthsearch:boa_offset_applied = true). Odejmujemy tylko, gdy nie zostało zastosowane.
    pb = str(item["properties"].get("s2:processing_baseline", "0"))
    try:
        new_baseline = float(pb) >= 4.0
    except ValueError:
        new_baseline = False
    off = 1000.0 if new_baseline and not item["properties"].get("earthsearch:boa_offset_applied", False) else 0.0
    nir, swir = nir - off, swir - off
    nbr = (nir - swir) / np.maximum(nir + swir, 1)
    valid = ~np.isin(scl, BAD_SCL) & (nir > 0) & (swir > 0)
    return nbr, valid, tr, crs


def compute(incident_id: int, client: httpx.Client | None = None) -> dict:
    inc = db.query_rows("""SELECT id, start_ts, end_ts, landcover, area_ha, ST_AsGeoJSON(hull) hull,
                                  ST_X(centroid) lon, ST_Y(centroid) lat
                           FROM incident WHERE id = %s""", (incident_id,))[0]
    hull = shape(json.loads(inc["hull"]))
    zone = shape(json.loads(db.query_rows(
        "SELECT ST_AsGeoJSON(ST_Buffer(hull::geography, 1000)::geometry) g FROM incident WHERE id = %s", (incident_id,))[0]["g"]))
    bbox = list(zone.bounds)
    own = client is None
    client = client or httpx.Client(headers=HTTP_HEADERS, timeout=120)
    try:
        s0, e0 = inc["start_ts"].date(), inc["end_ts"].date()
        pre = _search(bbox, s0 - timedelta(days=60), s0 - timedelta(days=1), client)
        post = _search(bbox, e0 + timedelta(days=1), e0 + timedelta(days=40), client)
    finally:
        if own:
            client.close()
    pre_t = _candidates(pre, inc["lon"], inc["lat"])
    post_t = _candidates(post, inc["lon"], inc["lat"])
    tiles = [t for t in pre_t if t in post_t]
    if not tiles:
        return {"incident_id": incident_id, "status": "no_scenes"}
    tile = max(tiles, key=lambda t: len(pre_t[t]) + len(post_t[t]))
    pre_items = sorted(pre_t[tile], key=lambda it: it["properties"]["datetime"], reverse=True)[:6]   # najpóźniejsze
    post_items = sorted(post_t[tile], key=lambda it: it["properties"]["datetime"])[:6]               # najwcześniejsze

    def mosaic(items):
        """Pierwsza bezchmurna obserwacja piksela w podanej kolejności scen."""
        acc = valid = tr = crs = used = None
        for it in items:
            nbr, v, tr_i, crs_i = _read(it, bbox)
            if acc is None:
                acc, valid, tr, crs, used = np.full(nbr.shape, np.nan, "float32"), np.zeros(nbr.shape, bool), tr_i, crs_i, []
            h, w = min(acc.shape[0], nbr.shape[0]), min(acc.shape[1], nbr.shape[1])
            fill = v[:h, :w] & ~valid[:h, :w]
            if fill.any():
                acc[:h, :w][fill] = nbr[:h, :w][fill]
                valid[:h, :w] |= fill
                used.append(it)
            if valid.mean() > 0.98:
                break
        return acc, valid, tr, crs, used

    nbr0, v0, tr, crs, used0 = mosaic(pre_items)
    nbr1, v1, _, _, used1 = mosaic(post_items)
    if not used0 or not used1:
        return {"incident_id": incident_id, "status": "no_scenes"}
    h, w = min(nbr0.shape[0], nbr1.shape[0]), min(nbr0.shape[1], nbr1.shape[1])
    dnbr = nbr0[:h, :w] - nbr1[:h, :w]
    zone_utm = transform_geom("EPSG:4326", crs, mapping(zone))
    inzone = ~geometry_mask([zone_utm], out_shape=(h, w), transform=tr)
    valid = v0[:h, :w] & v1[:h, :w] & inzone
    share = valid.sum() / max(inzone.sum(), 1)
    a, b = used0[0], used1[-1]
    px_ha = abs(tr.a * tr.e) / 10000
    burned = valid & (dnbr >= DNBR_BURNED)
    sev = {name: float(((dnbr >= lo) & (dnbr < hi) & valid).sum() * px_ha) for lo, hi, name in CLASSES}
    geoms = []
    for g, v in shapes(burned.astype("uint8"), mask=burned, transform=tr):
        if v == 1:
            poly = shape(g)
            if poly.area >= 10000:  # ≥ 1 ha
                geoms.append(poly)
    geom_ll = None
    if geoms:
        u = unary_union(geoms).simplify(20)
        geom_ll = shape(transform_geom(crs, "EPSG:4326", mapping(u)))
        if geom_ll.geom_type == "Polygon":
            from shapely.geometry import MultiPolygon
            geom_ll = MultiPolygon([geom_ll])
    res = {
        "incident_id": incident_id, "pre_scene": ",".join(i["id"] for i in used0), "pre_date": used0[-1]["properties"]["datetime"][:10],
        "post_scene": ",".join(i["id"] for i in used1), "post_date": b["properties"]["datetime"][:10],
        "burned_ha_low": float(burned.sum() * px_ha),
        "burned_ha": float((valid & (dnbr >= DNBR_MODERATE)).sum() * px_ha),
        "dnbr_mean": float(np.nanmean(dnbr[burned])) if burned.any() else None,
        "severity_share": json.dumps(sev, ensure_ascii=False), "valid_share": float(share),
        "status": status(share, inc["landcover"]),
        "wkt": geom_ll.wkt if geom_ll is not None else None,
    }
    return res


def status(valid_share: float, landcover: str | None) -> str:
    """Najpierw zachmurzenie (za mało danych), potem niepewność terenu rolniczego."""
    if valid_share < 0.6:
        return "cloudy"
    return "uncertain_cropland" if landcover in ("uprawy", "mozaika rolna") else "ok"


def severity(dnbr: np.ndarray) -> np.ndarray:
    """Indeks klasy USGS (0 = niespalone … 4 = wysoka) dla każdej wartości dNBR."""
    return np.digitize(dnbr, [c[1] for c in CLASSES[:-1]])


def store(res: dict) -> None:
    db.execute("""INSERT INTO burned_area (incident_id, pre_scene, pre_date, post_scene, post_date, burned_ha, burned_ha_low,
                                           dnbr_mean, severity_share, valid_share, geom, status, computed_at)
                  VALUES (%(incident_id)s, %(pre_scene)s, %(pre_date)s, %(post_scene)s, %(post_date)s, %(burned_ha)s,
                          %(burned_ha_low)s, %(dnbr_mean)s, %(severity_share)s::jsonb, %(valid_share)s,
                          CASE WHEN %(wkt)s::text IS NULL THEN NULL ELSE ST_Multi(ST_MakeValid(ST_GeomFromText(%(wkt)s, 4326))) END,
                          %(status)s, now())
                  ON CONFLICT (incident_id) DO UPDATE SET pre_scene = EXCLUDED.pre_scene, pre_date = EXCLUDED.pre_date,
                     post_scene = EXCLUDED.post_scene, post_date = EXCLUDED.post_date, burned_ha = EXCLUDED.burned_ha,
                     burned_ha_low = EXCLUDED.burned_ha_low, dnbr_mean = EXCLUDED.dnbr_mean,
                     severity_share = EXCLUDED.severity_share, valid_share = EXCLUDED.valid_share, geom = EXCLUDED.geom,
                     status = EXCLUDED.status, computed_at = now()""",
               {k: res.get(k) for k in ("incident_id", "pre_scene", "pre_date", "post_scene", "post_date", "burned_ha",
                                         "burned_ha_low", "dnbr_mean", "severity_share", "valid_share", "wkt", "status")})


def run(min_ha: float = 100, limit: int | None = None, only_missing: bool = True) -> int:
    rows = db.query_rows(f"""SELECT i.id FROM incident i LEFT JOIN burned_area b ON b.incident_id = i.id
                             WHERE i.area_ha >= %s AND i.start_ts >= %s AND i.end_ts < now() - interval '3 days'
                               AND i.landcover <> 'zabudowa' {'AND b.incident_id IS NULL' if only_missing else ''}
                             ORDER BY i.area_ha DESC {f'LIMIT {int(limit)}' if limit else ''}""", (min_ha, MIN_START))
    n = 0
    with httpx.Client(headers=HTTP_HEADERS, timeout=120) as client:
        for r in rows:
            try:
                res = compute(r["id"], client)
                if res.get("status") == "no_scenes":
                    db.execute("""INSERT INTO burned_area (incident_id, status) VALUES (%s, 'no_scenes')
                                  ON CONFLICT (incident_id) DO UPDATE SET status = 'no_scenes', computed_at = now()""", (r["id"],))
                else:
                    store(res)
                    n += 1
                log.info("dNBR %s: %s", r["id"], {k: res.get(k) for k in ("status", "burned_ha_low", "burned_ha", "valid_share")})
            except Exception as e:  # noqa: BLE001
                log.warning("dNBR %s: %s", r["id"], e)
                db.execute("""INSERT INTO burned_area (incident_id, status) VALUES (%s, 'error')
                              ON CONFLICT (incident_id) DO UPDATE SET status = 'error', computed_at = now()""", (r["id"],))
    db.log_job("burned_area", n)
    return n


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if len(sys.argv) > 1 and sys.argv[1] == "one":
        r = compute(int(sys.argv[2]))
        print({k: v for k, v in r.items() if k != "wkt"})
        store(r)
    else:
        print(run(float(sys.argv[1]) if len(sys.argv) > 1 else 100))
