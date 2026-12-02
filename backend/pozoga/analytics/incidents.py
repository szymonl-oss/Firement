"""Łączenie hotspotów w incydenty (klasteryzacja czasoprzestrzenna) i wzbogacanie ich kontekstem.

Dwa wykrycia należą do tego samego incydentu, jeśli dzieli je <= 1,5 km i <= 48 h
(spójne składowe grafu sąsiedztwa = DBSCAN z min_samples=1).
"""
from __future__ import annotations

import logging
from datetime import date

import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from sklearn.neighbors import BallTree

from .. import db
from ..ingest.landcover import landcover_class

log = logging.getLogger(__name__)

EPS_KM = 1.5
EPS_H = 48
EARTH_KM = 6371.0


def cluster(df: pd.DataFrame, eps_km: float = EPS_KM, eps_h: float = EPS_H) -> np.ndarray:
    """Zwraca etykiety klastrów dla hotspotów (kolumny lat, lon, acq_ts)."""
    n = len(df)
    if n == 0:
        return np.array([], dtype=int)
    coords = np.radians(df[["lat", "lon"]].to_numpy())
    tree = BallTree(coords, metric="haversine")
    neigh = tree.query_radius(coords, r=eps_km / EARTH_KM)
    ts = pd.to_datetime(df["acq_ts"], utc=True)
    t = ((ts - pd.Timestamp("1970-01-01", tz="UTC")) / pd.Timedelta(hours=1)).to_numpy(dtype=float)  # godziny
    rows, cols = [], []
    for i, js in enumerate(neigh):
        js = js[np.abs(t[js] - t[i]) <= eps_h]
        rows.append(np.full(len(js), i))
        cols.append(js)
    r = np.concatenate(rows)
    c = np.concatenate(cols)
    graph = coo_matrix((np.ones(len(r), dtype=np.int8), (r, c)), shape=(n, n))
    _, labels = connected_components(graph, directed=False)
    return labels


def severity(n_days: int, sum_frp: float, footprint_ha: float) -> str:
    score = 0
    score += 2 if footprint_ha >= 200 else 1 if footprint_ha >= 50 else 0
    score += 2 if sum_frp >= 500 else 1 if sum_frp >= 100 else 0
    score += 1 if n_days >= 3 else 0
    return ["niski", "niski", "średni", "wysoki", "bardzo wysoki", "bardzo wysoki"][score]


def build(years: list[int]) -> int:
    total = 0
    for year in years:
        db.execute("UPDATE hotspot SET incident_id = NULL WHERE acq_date BETWEEN %s AND %s",
                   (date(year, 1, 1), date(year, 12, 31)))
        db.execute("DELETE FROM links WHERE src_type='incident' AND src_id IN "
                   "(SELECT id::text FROM incident WHERE extract(year FROM start_ts) = %s)", (year,))
        db.execute("DELETE FROM incident WHERE extract(year FROM start_ts) = %s", (year,))
        hs = db.query_df("""
            SELECT id, source, acq_ts, lat, lon, frp, h3_r6,
                   COALESCE(lc_forest,0) lc_forest, COALESCE(lc_grass,0) lc_grass, COALESCE(lc_crop,0) lc_crop,
                   COALESCE(lc_wetland,0) lc_wetland, COALESCE(lc_urban,0) lc_urban
            FROM hotspot WHERE NOT is_static AND NOT excluded AND acq_date BETWEEN %s AND %s""",
                         (date(year, 1, 1), date(year, 12, 31)))
        if hs.empty:
            continue
        hs["label"] = cluster(hs)
        hs["acq_ts"] = pd.to_datetime(hs["acq_ts"], utc=True)
        hs["day"] = hs.acq_ts.dt.date
        hs["frp"] = hs["frp"].fillna(0).astype(float)
        agg = hs.groupby("label").agg(
            start_ts=("acq_ts", "min"), end_ts=("acq_ts", "max"), n_hotspots=("id", "size"),
            n_days=("day", "nunique"), sum_frp=("frp", "sum"), max_frp=("frp", "max"),
            lat=("lat", "mean"), lon=("lon", "mean"),
            lc_forest=("lc_forest", "mean"), lc_grass=("lc_grass", "mean"), lc_crop=("lc_crop", "mean"),
            lc_wetland=("lc_wetland", "mean"), lc_urban=("lc_urban", "mean"),
            h3_r6=("h3_r6", lambda s: s.mode().iat[0]),
        ).reset_index()
        agg["landcover"] = [landcover_class(r.lc_forest, r.lc_grass, r.lc_crop, r.lc_wetland, r.lc_urban)
                            for r in agg.itertuples()]
        with db.conn() as c:
            with c.cursor() as cur:
                ids = []
                for r in agg.itertuples():
                    cur.execute("""
                        INSERT INTO incident (start_ts, end_ts, n_hotspots, n_days, sum_frp, max_frp, landcover,
                            lc_forest, lc_grass, lc_crop, lc_wetland, centroid, h3_r6)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, ST_SetSRID(ST_MakePoint(%s,%s),4326), %s)
                        RETURNING id""",
                                (r.start_ts, r.end_ts, r.n_hotspots, r.n_days, r.sum_frp, r.max_frp, r.landcover,
                                 r.lc_forest, r.lc_grass, r.lc_crop, r.lc_wetland, r.lon, r.lat, r.h3_r6))
                    ids.append(cur.fetchone()[0])
        agg["incident_id"] = ids
        hs = hs.merge(agg[["label", "incident_id"]], on="label")
        db.update_df(hs[["id", "incident_id"]], "hotspot", key="id", columns=["incident_id"])
        # Obrys i powierzchnia śladu wykryć (piksel VIIRS ~375 m, MODIS ~1 km)
        db.execute("""
            UPDATE incident i SET hull = s.hull, area_ha = s.area_ha FROM (
                SELECT h.incident_id,
                       ST_Union(ST_Buffer(h.geom::geography, CASE WHEN h.source='MODIS' THEN 500 ELSE 190 END)::geometry) hull
                FROM hotspot h JOIN incident i2 ON i2.id = h.incident_id
                WHERE extract(year FROM i2.start_ts) = %s GROUP BY h.incident_id) s0,
            LATERAL (SELECT s0.incident_id, ST_SimplifyPreserveTopology(s0.hull, 0.0005) hull,
                            ST_Area(s0.hull::geography) / 10000 area_ha) s
            WHERE i.id = s.incident_id""", (year,))
        db.execute("""UPDATE incident SET severity = CASE
                WHEN area_ha >= 200 AND n_days >= 3 THEN 'bardzo wysoki'
                WHEN area_ha >= 200 OR (sum_frp >= 500) THEN 'wysoki'
                WHEN area_ha >= 50 OR sum_frp >= 100 OR n_days >= 2 THEN 'średni'
                ELSE 'niski' END
            WHERE extract(year FROM start_ts) = %s""", (year,))
        enrich(year)
        from ..ops.feedback import apply_incident_feedback
        apply_incident_feedback(year)
        log.info("Incydenty %d: %d (z %d hotspotów)", year, len(agg), len(hs))
        total += len(agg)
    db.execute("UPDATE incident SET is_active = (end_ts >= now() - interval '36 hours')")
    db.log_job("incidents", total)
    return total


def enrich(year: int | None = None) -> None:
    """Kontekst incydentu: jednostki, najbliższa remiza, zabudowa w 2 km, FWI i ryzyko w dniu startu."""
    where = "WHERE extract(year FROM i.start_ts) = %(y)s" if year else ""
    p = {"y": year}
    db.execute(f"""
        UPDATE incident i SET woj_id = g.woj_id, gmi_id = g.gmi_id, nadl_id = g.nadl_id, kppsp_id = g.kppsp_id
        FROM grid_cell g {where.replace('WHERE', 'WHERE g.h3 = i.h3_r6 AND') if where else 'WHERE g.h3 = i.h3_r6'}""", p)
    db.execute(f"""
        UPDATE incident i SET station_id = s.id, station_km = s.km FROM incident i0
        CROSS JOIN LATERAL (SELECT f.id, ST_Distance(f.geom::geography, i0.centroid::geography)/1000 km
                            FROM fire_station f ORDER BY f.geom <-> i0.centroid LIMIT 1) s
        WHERE i.id = i0.id {('AND extract(year FROM i0.start_ts) = %(y)s' if year else '')}""", p)
    db.execute(f"""
        UPDATE incident i SET buildings_2km = s.n FROM incident i0
        CROSS JOIN LATERAL (SELECT COALESCE(sum(b.n),0) n FROM building_cell b
                            WHERE ST_DWithin(b.geom, i0.centroid, 0.03)
                              AND ST_DWithin(b.geom::geography, i0.centroid::geography, 2000)) s
        WHERE i.id = i0.id {('AND extract(year FROM i0.start_ts) = %(y)s' if year else '')}""", p)
    db.execute(f"""
        UPDATE incident i SET fwi_at_start = w.fwi FROM grid_cell g, weather_daily w
        WHERE g.h3 = i.h3_r6 AND w.point_id = g.weather_point AND w.date = i.start_ts::date
        {('AND extract(year FROM i.start_ts) = %(y)s' if year else '')}""", p)
    db.execute(f"""
        UPDATE incident i SET risk_at_start = r.p_fire FROM risk_daily r
        WHERE r.h3 = i.h3_r6 AND r.date = i.start_ts::date
        {('AND extract(year FROM i.start_ts) = %(y)s' if year else '')}""", p)


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    yrs = [int(y) for y in sys.argv[1:]] or list(range(2001, date.today().year + 1))
    build(yrs)
