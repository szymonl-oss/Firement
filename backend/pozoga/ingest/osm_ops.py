"""OpenStreetMap dla operacji: graf drogowy, hydranty, punkty czerpania wody, lądowiska LPR.

Jeden przebieg po pliku PBF (pyosmium z indeksem lokalizacji węzłów):
* graf drogowy zagregowany do komórek H3 r8 (~0,7 km²): krawędź = przejście drogi z komórki do komórki,
  waga = czas przejazdu wozu bojowego (prędkości wg klasy drogi). ~400 tys. węzłów zamiast ~20 mln
  węzłów OSM — wystarcza do czasów dojazdu z dokładnością ~1 km i liczy się w sekundy;
* hydranty (emergency=fire_hydrant) — liczba w komórkach H3 r6;
* punkty czerpania wody (emergency=water_tank / suction_point / fire_water_pond) i lądowiska
  (aeroway=helipad / heliport) — tabela ops_point.
"""
from __future__ import annotations

import logging
import math
from collections import Counter, defaultdict

import h3
import osmium
import pandas as pd

from .. import db
from ..config import DATA_DIR, H3_GRID

log = logging.getLogger(__name__)

R_GRAPH = 8
# prędkości przejazdu wozu bojowego [km/h] (uprzywilejowany, ale ciężki; drogi leśne wolno)
SPEED = {"motorway": 85, "motorway_link": 50, "trunk": 75, "trunk_link": 45, "primary": 65, "primary_link": 40,
         "secondary": 55, "secondary_link": 35, "tertiary": 45, "tertiary_link": 30, "unclassified": 40,
         "residential": 30, "living_street": 12, "service": 18, "track": 15}
WATER = {"water_tank": "zbiornik ppoż.", "suction_point": "punkt czerpania", "fire_water_pond": "staw ppoż."}
EDGES_PATH = DATA_DIR / "derived" / "road_r8_edges.parquet"

DDL = """
CREATE TABLE IF NOT EXISTS ops_point (
  id bigint PRIMARY KEY, kind text NOT NULL, subkind text, name text, geom geometry(Point, 4326));
CREATE INDEX IF NOT EXISTS ops_point_geom ON ops_point USING gist (geom);
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS hydrants int;
CREATE TABLE IF NOT EXISTS ops_hydrant (
  id bigint PRIMARY KEY, type text, diameter int, flow_lpm int, pressure_bar real, name text, geom geometry(Point, 4326));
CREATE INDEX IF NOT EXISTS ops_hydrant_geom ON ops_hydrant USING gist (geom);
"""


def _hav_km(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


class Handler(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.edges: dict[tuple[str, str], float] = {}
        self.cells: set[str] = set()
        self.hydrants: Counter = Counter()
        self.points: list[dict] = []
        self.n_ways = 0

    def node(self, n):
        t = n.tags
        if not t:
            return
        em, aw = t.get("emergency"), t.get("aeroway")
        if em == "fire_hydrant":
            self.hydrants[h3.latlng_to_cell(n.location.lat, n.location.lon, H3_GRID)] += 1
        elif em in WATER:
            self.points.append({"id": n.id, "kind": "woda", "subkind": WATER[em], "name": t.get("name"),
                                "lat": n.location.lat, "lon": n.location.lon})
        elif aw in ("helipad", "heliport"):
            self.points.append({"id": n.id, "kind": "lądowisko", "subkind": aw, "name": t.get("name"),
                                "lat": n.location.lat, "lon": n.location.lon})

    def way(self, w):
        t = w.tags
        aw = t.get("aeroway")
        if aw in ("helipad", "heliport") and len(w.nodes) > 2:
            try:
                lat = sum(nd.location.lat for nd in w.nodes) / len(w.nodes)
                lon = sum(nd.location.lon for nd in w.nodes) / len(w.nodes)
                self.points.append({"id": 10**12 + w.id, "kind": "lądowisko", "subkind": aw, "name": t.get("name"),
                                    "lat": lat, "lon": lon})
            except osmium.InvalidLocationError:
                pass
            return
        hw = t.get("highway")
        sp = SPEED.get(hw)
        if sp is None or t.get("access") in ("no", "private") and hw not in ("track", "service"):
            return
        if hw == "service" and t.get("service") in ("parking_aisle", "drive-through"):
            return
        oneway = t.get("oneway") in ("yes", "1") or hw in ("motorway", "motorway_link") or t.get("junction") == "roundabout"
        try:
            nodes = [(nd.location.lat, nd.location.lon) for nd in w.nodes]
        except osmium.InvalidLocationError:
            return
        self.n_ways += 1
        prev = nodes[0]
        cur = h3.latlng_to_cell(prev[0], prev[1], R_GRAPH)
        self.cells.add(cur)
        acc = 0.0
        for lat, lon in nodes[1:]:
            acc += _hav_km(prev[0], prev[1], lat, lon) / sp * 60  # minuty
            c = h3.latlng_to_cell(lat, lon, R_GRAPH)
            if c != cur:
                for a, b in ((cur, c),) if oneway else ((cur, c), (c, cur)):
                    k = (a, b)
                    # czas przejścia między sąsiednimi komórkami: najszybsza droga, min. pół minuty
                    self.edges[k] = min(self.edges.get(k, 1e9), max(acc, 0.3))
                self.cells.add(c)
                cur, acc = c, 0.0
            prev = (lat, lon)


def _num(v) -> float | None:
    import re
    m = re.search(r"\d+(?:[.,]\d+)?", v or "")
    return float(m.group().replace(",", ".")) if m else None


class HydrantHandler(osmium.SimpleHandler):
    """Hydranty jako punkty (agent Woda): rodzaj (podziemny / nadziemny), średnica [mm], wydajność [l/min] i ciśnienie
    [bar] — tylko gdy są w OSM (zwykle brak; wtedy „wydajność nieznana”)."""

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []

    def node(self, n):
        t = n.tags
        if t.get("emergency") != "fire_hydrant":
            return
        flow = _num(t.get("flow_rate") or t.get("fire_hydrant:flow_rate"))
        unit = (t.get("flow_rate") or "").lower()
        if flow is not None and ("m3/h" in unit or "m³/h" in unit):
            flow = flow * 1000 / 60
        self.rows.append({"id": n.id, "type": t.get("fire_hydrant:type"), "name": t.get("name") or t.get("ref"),
                          "diameter": _num(t.get("fire_hydrant:diameter") or t.get("diameter")),
                          "flow_lpm": flow, "pressure_bar": _num(t.get("fire_hydrant:pressure") or t.get("pressure")),
                          "lat": n.location.lat, "lon": n.location.lon})


def hydrants() -> dict:
    """Osobny, szybki przebieg (tylko węzły) — hydranty do `ops_hydrant`."""
    pbf = DATA_DIR / "raw" / "osm" / "poland-latest.osm.pbf"
    h = HydrantHandler()
    h.apply_file(str(pbf), locations=False)
    df = pd.DataFrame(h.rows).drop_duplicates("id")
    db.execute(DDL)
    db.execute("TRUNCATE ops_hydrant")
    for c in ("diameter", "flow_lpm"):
        df[c] = df[c].round().astype("Int64")
    db.upsert_df(df, "ops_hydrant", key=["id"], columns=["id", "type", "diameter", "flow_lpm", "pressure_bar", "name", "lat", "lon"],
                 geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})
    out = {"hydrants": len(df), "with_diameter": int(df.diameter.notna().sum()), "with_flow": int(df.flow_lpm.notna().sum())}
    log.info("hydranty: %s", out)
    return out


def load() -> dict:
    pbf = DATA_DIR / "raw" / "osm" / "poland-latest.osm.pbf"
    h = Handler()
    log.info("OSM ops: przebieg po %s", pbf)
    h.apply_file(str(pbf), locations=True, idx="flex_mem")
    log.info("drogi: %d odcinków, %d komórek r8, %d krawędzi; hydranty %d; punkty %d",
             h.n_ways, len(h.cells), len(h.edges), sum(h.hydrants.values()), len(h.points))
    e = pd.DataFrame([(a, b, w) for (a, b), w in h.edges.items()], columns=["a", "b", "minutes"])
    EDGES_PATH.parent.mkdir(parents=True, exist_ok=True)
    e.to_parquet(EDGES_PATH)
    db.execute(DDL)
    db.execute("TRUNCATE ops_point")
    pts = pd.DataFrame(h.points).drop_duplicates("id")
    if not pts.empty:
        db.upsert_df(pts, "ops_point", key=["id"], columns=["id", "kind", "subkind", "name", "lat", "lon"],
                     geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})
    hyd = pd.DataFrame(list(h.hydrants.items()), columns=["h3", "hydrants"])
    db.execute("UPDATE grid_cell SET hydrants = 0")
    # tylko UPDATE (komórki spoza siatki Polski są pomijane)
    db.execute("""UPDATE grid_cell g SET hydrants = v.n FROM unnest(%s::text[], %s::int[]) v(h3, n) WHERE g.h3 = v.h3""",
               (hyd.h3.tolist(), hyd.hydrants.astype(int).tolist()))
    return {"edges": len(e), "cells": len(h.cells), "points": len(pts), "hydrants": int(hyd.hydrants.sum())}


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(hydrants() if sys.argv[1:] == ["hydrants"] else load())
