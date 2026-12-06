"""API infrastruktury technicznej (OSM): warstwy punktowe i liniowe, szczegóły obiektu, ekspozycja na zagrożenia."""
from __future__ import annotations

import json
import math

from fastapi import APIRouter, HTTPException

from .. import db
from ..delta import engine
from ..ingest.infra import KINDS, SECTORS
from .ops import _cached

router = APIRouter(prefix="/api/infra")
SIMPLIFY = 0.0003          # ~25 m — linie do podglądu mapy
# wyszukiwarka: nazwane obiekty o krytyczności 3 tych rodzajów (mają też szczegóły w demo statycznym)
SEARCH_KINDS = ("szpital", "elektrownia", "stacja_wn", "zapora", "zbiornik", "suw", "baza_paliw", "lotnisko", "dps",
                "seveso_zdr", "zaklad_karny", "kopalnia", "placowka_opiekuncza", "drewniany_obiekt_sakralny")
ISOK = ["poza strefą", "Q 0,2% (raz na 500 lat)", "Q 1% (raz na 100 lat)", "Q 10% (raz na 10 lat)"]


def _kind(k: str) -> str:
    if k not in KINDS:
        raise HTTPException(404, "Nieznany rodzaj infrastruktury")
    return k


@router.get("/meta")
def meta():
    """Rodzaje, sektory, liczności, ekspozycja na strefy zalewowe i zagrożenia Delta (stan rzeczywisty, 72 h)."""
    def build():
        rows = {r["kind"]: r for r in db.query_rows("""
            SELECT kind, count(*) n, round(sum(length_km)::numeric) km, count(*) FILTER (WHERE crit >= 3) n3,
                   count(*) FILTER (WHERE isok >= 2 AND length_km IS NULL) n_q1,
                   round(sum(km_q1)::numeric) km_q1, count(*) FILTER (WHERE isok = 3 AND length_km IS NULL) n_q10,
                   {shp} shapes
            FROM infra GROUP BY kind""".replace("{shp}", f"count(*) FILTER (WHERE shape IS NOT NULL AND area_km2 >= {AREA_MIN_KM2})"
                                                 if _has_shape() else "0"))}
        hz = {r["kind"]: r for r in db.query_rows("""
            WITH hot AS (SELECT h3, max(level) lv FROM hazard_cell WHERE scenario = '' AND level >= 3
                         AND date >= (SELECT min(date) FROM hazard_cell WHERE scenario = '' AND date >= current_date - 1)
                         GROUP BY h3)
            SELECT i.kind, count(*) FILTER (WHERE i.length_km IS NULL) n_hot, 0 km_hot FROM infra i JOIN hot USING (h3)
            GROUP BY 1
            UNION ALL
            SELECT i.kind, 0, round(sum(c.km)::numeric) FROM infra_line_cell c JOIN infra i USING (id) JOIN hot ON hot.h3 = c.h3
            GROUP BY 1""")}
        kinds = []
        for k, (label, sector, geom, crit) in KINDS.items():
            r, h = rows.get(k, {}), hz.get(k, {})
            kinds.append({"id": k, "label": label, "sector": sector, "geom": geom, "crit": crit, "count": r.get("n", 0),
                          "km": r.get("km"), "crit3": r.get("n3", 0), "shapes": r.get("shapes", 0),
                          "in_q1": (r.get("km_q1") if geom == "line" else r.get("n_q1", 0)) or 0,
                          "in_q10": r.get("n_q10", 0) if geom == "point" else None,
                          "in_hazard": (h.get("km_hot") if geom == "line" else h.get("n_hot", 0)) or 0})
        return {"sectors": SECTORS, "kinds": kinds, "isok": ISOK,
                "source": "OpenStreetMap (© współtwórcy OSM, ODbL); strefy: ISOK (Wody Polskie)"}
    try:
        return _cached("infra:meta", 600, build)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, "Brak danych infrastruktury — uruchom `make infra`") from e


# obrys rysowany, gdy ma ≥ SHAPE_PX px średnicy (kafle 512 px jak w MapLibre: m/px = 78271,5·cos φ / 2^z)
SHAPE_PX = 6
AREA_MIN_KM2 = 0.05         # obrysy mniejsze niż 5 ha — tylko punkt (czytelność i rozmiar demo)
AREA_SIMPLIFY = 0.0002      # ~15 m


def shape_zoom(area_km2: float | None, lat: float) -> float | None:
    """Przybliżenie, od którego obrys o tej powierzchni ma ≥ SHAPE_PX px średnicy."""
    if not area_km2 or area_km2 <= 0:
        return None
    return round(math.log2(78271.5 * math.cos(math.radians(lat)) * SHAPE_PX / math.sqrt(area_km2 * 1e6)), 1)


def _has_shape() -> bool:
    try:
        return _cached("infra:has_shape", 600, lambda: bool(db.query_rows(
            "SELECT 1 FROM information_schema.columns WHERE table_name = 'infra' AND column_name = 'shape'")))
    except Exception:  # noqa: BLE001
        return False


@router.get("/points")
def points(kind: str):
    """Obiekty punktowe rodzaju: [id, lon, lat, nazwa, krytyczność, klasa ISOK, z] — z: przybliżenie, od którego
    obiekt rysuje się obrysem (/areas), albo null (zawsze punkt)."""
    _kind(kind)
    sh = f"shape IS NOT NULL AND area_km2 >= {AREA_MIN_KM2}" if _has_shape() else "false"
    rows = db.query_rows(f"""SELECT id, round(lon::numeric, 5) lon, round(lat::numeric, 5) lat, name, crit, isok,
                                   CASE WHEN {sh} THEN area_km2 END a
                            FROM infra WHERE kind = %s ORDER BY crit DESC, id""", (kind,))
    return {"kind": kind, "rows": [[r["id"], float(r["lon"]), float(r["lat"]), r["name"], r["crit"], r["isok"],
                                    shape_zoom(r["a"], float(r["lat"]))] for r in rows]}


@router.get("/areas")
def areas(kind: str, min_km2: float = AREA_MIN_KM2):
    """Obrysy obiektów rodzaju (GeoJSON, uproszczenie ~15 m): id, n (nazwa), c (krytyczność), a (km²), i (ISOK),
    q (udział obrysu w strefie Q 1%), z (przybliżenie, od którego rysować obrys), s (źródło energii / surowiec)."""
    _kind(kind)
    if not _has_shape():
        return {"type": "FeatureCollection", "features": []}
    rows = db.query_rows(f"""
        SELECT id, name, crit, area_km2, isok, q1_frac, lat, attrs->>'plant:source' src, attrs->>'resource' res,
               attrs->>'shape_source' ss, ST_AsGeoJSON(ST_SimplifyPreserveTopology(shape, {AREA_SIMPLIFY}), 4) g
        FROM infra WHERE kind = %s AND shape IS NOT NULL AND area_km2 >= %s ORDER BY area_km2 DESC""", (kind, min_km2))
    feats = []
    for r in rows:
        p = {"id": r["id"], "c": r["crit"], "a": round(float(r["area_km2"]), 2), "z": shape_zoom(r["area_km2"], float(r["lat"]))}
        for k, v in (("n", r["name"]), ("i", r["isok"]), ("q", r["q1_frac"]), ("s", r["src"] or r["res"]), ("o", r["ss"] and 1)):
            if v:
                p[k] = v
        feats.append({"type": "Feature", "geometry": json.loads(r["g"]), "properties": p})
    return {"type": "FeatureCollection", "features": feats}


@router.get("/within")
def within(lat: float, lon: float):
    """Duże obiekty, w których obrębie leży punkt (zdarzenie na lotnisku, w kopalni, na jeziorze, w zakładzie)."""
    return in_shapes(lat, lon)


def in_shapes(lat: float, lon: float, buffer_m: float = 30) -> list[dict]:
    if not _has_shape():
        return []
    rows = db.query_rows("""
        SELECT id, kind, name, crit, round(area_km2::numeric, 2) area_km2, attrs->>'shape_source' ss FROM infra
        WHERE shape IS NOT NULL AND ST_DWithin(shape, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s)
        ORDER BY area_km2 LIMIT 5""", (lon, lat, buffer_m / 111_000))
    for r in rows:
        r["label"] = KINDS[r["kind"]][0]
        r["area_km2"] = float(r["area_km2"]) if r["area_km2"] is not None else None
    return rows


@router.get("/lines")
def lines(kind: str):
    """Linie rodzaju jako GeoJSON do podglądu mapy: ciągłe odcinki OSM o tej samej nazwie/numerze, krytyczności,
    napięciu i przecięciu strefy Q 1% są scalane (ST_LineMerge) — kilka-kilkanaście razy mniej obiektów;
    uproszczenie ~25 m, współrzędne 4 miejsca. Szczegóły pojedynczego odcinka: /nearest."""
    _kind(kind)
    rows = db.query_rows(f"""
        WITH s AS (SELECT coalesce(name, ref) n, crit c, coalesce(km_q1, 0) > 0 q, attrs->>'voltage' v,
                          (ST_Dump(geom)).geom g FROM infra WHERE kind = %s),
             m AS (SELECT n, c, q, v, ST_LineMerge(ST_Collect(g)) g FROM s GROUP BY 1, 2, 3, 4)
        SELECT n, c, q, v, round((ST_Length(d.geom::geography) / 1000)::numeric, 1) km,
               ST_AsGeoJSON(ST_SimplifyPreserveTopology(d.geom, {SIMPLIFY}), 4) g
        FROM m, LATERAL ST_Dump(m.g) d""", (kind,))
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": json.loads(r["g"]),
         "properties": {"id": f"{kind}#{i}", "c": r["c"], "km": float(r["km"]),
                        **({"n": r["n"]} if r["n"] else {}), **({"q": 1} if r["q"] else {}), **({"v": r["v"]} if r["v"] else {})}}
        for i, r in enumerate(rows)]}


@router.get("/nearest")
def nearest(kind: str, lat: float, lon: float):
    """Najbliższy (≤ 500 m) odcinek OSM danego rodzaju — szczegóły po kliknięciu scalonej linii."""
    _kind(kind)
    r = db.query_rows("""SELECT id FROM infra WHERE kind = %s
                           AND ST_DWithin(geom, ST_SetSRID(ST_MakePoint(%s, %s), 4326), 0.006)
                         ORDER BY geom <-> ST_SetSRID(ST_MakePoint(%s, %s), 4326) LIMIT 1""", (kind, lon, lat, lon, lat))
    if not r:
        raise HTTPException(404, "Brak odcinka w pobliżu")
    return _object(r[0]["id"])


def _object(oid: str) -> dict | None:
    r = db.query_rows("""SELECT i.id, i.osm, i.kind, i.sector, i.name, i.ref, i.attrs, i.crit, i.lat, i.lon, i.h3,
                                i.length_km, i.area_km2, i.isok, i.km_q1, i.km_q10, i.t_psp,
                                g.gmi_id, g.pow_id, g.woj_id, g.kppsp_id
                         FROM infra i LEFT JOIN grid_cell g USING (h3) WHERE i.id = %s""", (oid,))
    if not r:
        return None
    o = r[0]
    names = {x["id"]: x["name"] for x in db.query_rows(
        "SELECT id, name FROM admin_unit WHERE id = ANY(%s)", ([o["gmi_id"], o["pow_id"], o["woj_id"], o["kppsp_id"]],))}
    o["admin"] = {k: names.get(o.pop(k + "_id")) for k in ("gmi", "pow", "woj", "kppsp")}
    o["label"] = KINDS[o["kind"]][0]
    o["isok_label"] = ISOK[o["isok"] or 0]
    # zagrożenia Delta (stan rzeczywisty, 72 h): w komórce obiektu albo — dla linii — w komórkach, przez które biegnie
    cells = [o["h3"]] if o["length_km"] is None else [x["h3"] for x in db.query_rows(
        "SELECT h3 FROM infra_line_cell WHERE id = %s", (oid,))]
    if o["length_km"] is None and _has_shape():         # obrys: wszystkie pokryte komórki
        ac = [x["h3"] for x in db.query_rows("SELECT h3 FROM infra_area_cell WHERE id = %s", (oid,))]
        cells = ac or cells
        x = db.query_rows("SELECT q1_frac, shape IS NOT NULL s, attrs->>'shape_source' ss FROM infra WHERE id = %s", (oid,))
        if x and x[0]["s"]:
            o["shape"] = {"q1_frac": x[0]["q1_frac"], "source": x[0]["ss"] or "obrys z OSM"}
    o["hazards"] = db.query_rows("""
        SELECT hazard, max(level) level, min(date) FILTER (WHERE level >= 2) first,
               (array_agg(reasons[1] ORDER BY level DESC))[1] reason, count(DISTINCT h3) cells
        FROM hazard_cell WHERE scenario = '' AND h3 = ANY(%s)
          AND date >= (SELECT min(date) FROM hazard_cell WHERE scenario = '' AND date >= current_date - 1)
        GROUP BY hazard ORDER BY 2 DESC""", (cells,))
    for h in o["hazards"]:
        h["name"] = engine.HAZARDS.get(h["hazard"], h["hazard"])
        h["level_name"] = engine.LEVELS[h["level"]]
        h["first"] = h["first"].isoformat() if h["first"] else None
    # najbliższa jednostka PSP (czas dojazdu po grafie drogowym)
    st = db.query_rows("""SELECT f.name, f.kind, round(sr.minutes::numeric, 1) minutes FROM station_reach sr
                          JOIN fire_station f ON f.id = sr.station_id
                          WHERE sr.h3 = %s ORDER BY (f.kind = 'PSP') DESC, sr.minutes LIMIT 3""", (o["h3"],))
    o["stations"] = st
    o["cells"] = len(cells)
    return o


@router.get("/object/{oid}")
def obj(oid: str):
    o = _object(oid)
    if o is None:
        raise HTTPException(404, "Nieznany obiekt")
    return o


@router.get("/exposure")
def exposure(min_level: int = 3, limit: int = 300, scope: str | None = None, scenario: str | None = None):
    """Obiekty (krytyczność ≥ 2) w komórkach z zagrożeniem ≥ wysokie, na które to zagrożenie działa (reguły
    rekomendacji „ochrona infrastruktury”); opcjonalnie w obszarze pulpitu (`scope`) i scenariuszu."""
    from . import area as area_api
    from .delta import _issued, _scn
    s = _scn(scenario)
    cells = None if scope in (None, "", "pl") else area_api.unit(scope)["cells"]
    rows = area_api._infra_hot(s, _issued(s), cells)
    return [{k: r[k] for k in ("id", "kind", "name", "crit", "lat", "lon", "isok", "hazard", "level", "date", "label",
                               "hazard_name")} for r in rows if r["level"] >= min_level][:limit]
