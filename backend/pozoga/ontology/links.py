"""Materializacja powiązań ontologii (graf obiektów) w tabeli `links`.

Relacje:
  incident  --located_in-->      admin_unit (woj, gmi, nadl, kppsp)
  incident  --nearest_station--> fire_station   {km}
  incident  --weather_from-->    weather_point  {fwi, isi, t, rh, wind}
  incident  --similar_to-->      incident       {km, years_apart}  (to samo miejsce, ten sam sezon, inne lata)
  grid_cell --served_by-->       fire_station   {km}
"""
from __future__ import annotations

import logging

from .. import db

log = logging.getLogger(__name__)


def build(year: int | None = None) -> int:
    yfilter = "AND extract(year FROM i.start_ts) = %(y)s" if year else ""
    p = {"y": year}
    db.execute(f"""DELETE FROM links WHERE src_type = 'incident'
                   AND src_id IN (SELECT id::text FROM incident i WHERE true {yfilter})""", p)
    # położenie administracyjne
    for col in ("woj_id", "gmi_id", "nadl_id", "kppsp_id"):
        db.execute(f"""
            INSERT INTO links (src_type, src_id, rel, dst_type, dst_id)
            SELECT 'incident', i.id::text, 'located_in', 'admin_unit', i.{col}
            FROM incident i WHERE i.{col} IS NOT NULL {yfilter}
            ON CONFLICT DO NOTHING""", p)
    # najbliższa remiza
    db.execute(f"""
        INSERT INTO links (src_type, src_id, rel, dst_type, dst_id, props)
        SELECT 'incident', i.id::text, 'nearest_station', 'fire_station', i.station_id::text,
               jsonb_build_object('km', round(i.station_km::numeric, 1))
        FROM incident i WHERE i.station_id IS NOT NULL {yfilter}
        ON CONFLICT DO NOTHING""", p)
    # pogoda w dniu wykrycia
    db.execute(f"""
        INSERT INTO links (src_type, src_id, rel, dst_type, dst_id, props)
        SELECT 'incident', i.id::text, 'weather_from', 'weather_point', w.point_id::text,
               jsonb_build_object('date', w.date, 'fwi', w.fwi, 'isi', w.isi, 'ffmc', w.ffmc,
                                  't', w.t_noon, 'rh', w.rh_noon, 'wind', w.wind_noon, 'dry_days', w.dry_days)
        FROM incident i JOIN grid_cell g ON g.h3 = i.h3_r6
        JOIN weather_daily w ON w.point_id = g.weather_point AND w.date = i.start_ts::date
        WHERE true {yfilter}
        ON CONFLICT DO NOTHING""", p)
    # podobne incydenty: <= 3 km, +-30 dni w roku, inny rok
    db.execute(f"""
        INSERT INTO links (src_type, src_id, rel, dst_type, dst_id, props)
        SELECT 'incident', i.id::text, 'similar_to', 'incident', s.id::text,
               jsonb_build_object('km', round(s.km::numeric, 2), 'years_apart', s.dy)
        FROM incident i
        CROSS JOIN LATERAL (
            SELECT j.id, ST_Distance(i.centroid::geography, j.centroid::geography) / 1000 km,
                   abs(extract(year FROM j.start_ts) - extract(year FROM i.start_ts))::int dy
            FROM incident j
            WHERE j.id <> i.id AND ST_DWithin(i.centroid, j.centroid, 0.045)
              AND ST_DWithin(i.centroid::geography, j.centroid::geography, 3000)
              AND extract(year FROM j.start_ts) <> extract(year FROM i.start_ts)
              AND abs(extract(doy FROM j.start_ts) - extract(doy FROM i.start_ts)) <= 30
            ORDER BY j.centroid <-> i.centroid LIMIT 5) s
        WHERE true {yfilter}
        ON CONFLICT DO NOTHING""", p)
    n = int(db.query_df("SELECT count(*) n FROM links")["n"].iloc[0])
    log.info("links: %d", n)
    db.log_job("ontology_links", n)
    return n


OBJECT_TYPES = {
    "incident": "Incydent pożarowy (klaster wykryć satelitarnych)",
    "hotspot": "Wykrycie satelitarne (piksel VIIRS/MODIS)",
    "grid_cell": "Komórka analityczna H3 (~36 km²)",
    "admin_unit": "Jednostka administracyjna / obszar służby",
    "fire_station": "Remiza PSP/OSP",
    "weather_point": "Stacja synoptyczna IMGW",
    "static_source": "Źródło statyczne (przemysł/energetyka)",
}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    build()
