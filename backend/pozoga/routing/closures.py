"""Zamknięcia dynamiczne dróg — nakładane na kopię wag grafu przy każdym zapytaniu (bez przebudowy grafu).

Źródła (każde z powodem widocznym na trasie):
* `strefa` z mapy taktycznej zdarzenia — przejazd zakazany (wjazd do własnego zdarzenia dozwolony);
* `zamkniecie` narysowane ręcznie (punkt / linia) — zakaz, dla wszystkich zdarzeń w okolicy;
* zgłoszenia z kolejki z flagą „blokuje drogę” — NIEPOTWIERDZONE: kara czasu zamiast zakazu, dopóki dyżurny nie
  narysuje zamknięcia;
* strefy hazmat (okrąg zagrożenia — zakaz, klin ewakuacji z wiatrem — kara);
* zasięg pożaru: izochrona 1 h — zakaz, 3 h — kara (model poglądowy);
* zalew obserwowany z satelity (GFM, komórki H3 r8) — zakaz.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger(__name__)

PENALTY_UNCONFIRMED_S = 900.0      # zgłoszenie „blokuje drogę” bez potwierdzenia: +15 min (założenie)
PENALTY_PLUME_S = 1200.0           # przejazd przez klin z wiatrem (hazmat)
PENALTY_FIRE3H_S = 300.0           # przejazd przez zasięg pożaru za 3 h
NEAR_KM = 30.0                     # zamknięcia brane pod uwagę w promieniu od zdarzenia


@dataclass
class Closure:
    kind: str                       # strefa | zamkniecie | zgloszenie | hazmat | pozar | zalew
    label: str
    geom: dict                      # GeoJSON (Polygon / MultiPolygon / Point / LineString)
    mode: str = "block"             # block | penalty
    penalty_s: float = 0.0
    ref: str | None = None          # np. "op_feature:12", "op_call:7"
    edges: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64), repr=False)

    def public(self) -> dict:
        return {"kind": self.kind, "label": self.label, "mode": self.mode, "penalty_s": self.penalty_s,
                "ref": self.ref, "geometry": self.geom, "edges": int(len(self.edges))}


def _contains(geom: dict, pt: tuple[float, float] | None) -> bool:
    if pt is None or geom["type"] not in ("Polygon", "MultiPolygon"):
        return False
    from shapely.geometry import Point, shape
    return shape(geom).buffer(1e-5).contains(Point(pt))


def _edges_for(router, c: Closure) -> np.ndarray:
    t = c.geom["type"]
    if t in ("Polygon", "MultiPolygon"):
        nodes = router.nodes_in_polygon(c.geom)
        if not len(nodes):
            # mała strefa na środku jednej krawędzi — zamykamy krawędzie, których geometria przecina strefę
            from shapely.geometry import shape
            s = shape(c.geom)
            x0, y0, x1, y1 = s.bounds
            sn = router.snap((x0 + x1) / 2, (y0 + y1) / 2)
            return np.array([sn.edge], np.int64) if sn and sn.dist_m < 50 else np.zeros(0, np.int64)
        ent = router.entries_touching(nodes)
        return np.unique(router.edge[ent])
    pts = [c.geom["coordinates"]] if t == "Point" else list(c.geom["coordinates"])
    out = set()
    for x, y in pts:
        s = router.snap(x, y)
        if s and s.dist_m <= 60:
            out.add(s.edge)
    return np.array(sorted(out), np.int64)


def apply(router, w: np.ndarray, closures: list[Closure], target: tuple[float, float] | None = None,
          origin: tuple[float, float] | None = None) -> tuple[np.ndarray, list[Closure]]:
    """Kopia wag z zamknięciami. Strefy zawierające cel (albo start) pomijane — dojazd do zdarzenia / wyjazd ze strefy."""
    w2 = w.copy()
    used = []
    for c in closures:
        if _contains(c.geom, target) or _contains(c.geom, origin):
            continue            # cel / start w strefie: wjazd do zdarzenia i wyjazd ze strefy bez zakazu i bez kary
        if not len(c.edges):
            c.edges = _edges_for(router, c)
        if not len(c.edges):
            continue
        ent = router.entries_of_edges(c.edges)
        if c.mode == "block":
            w2[ent] = np.inf
        else:
            w2[ent] = w2[ent] + c.penalty_s
        used.append(c)
    return w2, used


def crossed(route: dict, closures: list[Closure]) -> list[Closure]:
    """Zamknięcia, przez które przechodzi gotowa trasa (np. nowe zamknięcie na trasie jadącego zastępu)."""
    es = set(route.get("edges") or [])
    return [c for c in closures if es & set(c.edges.tolist())]


# ---------------------------------------------------------------------- zbieranie z bazy
def _near_sql(lat: float, lon: float) -> tuple[str, tuple]:
    return ("ST_DWithin(geom::geography, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)", (lon, lat, NEAR_KM * 1000))


def gather(inc: dict, tac: dict | None = None, mode: str | None = None) -> list[Closure]:
    """Zamknięcia dla zdarzenia: rysunek (swój + ręczne zamknięcia w okolicy), zgłoszenia, hazmat, pożar, zalew."""
    from .. import db
    out: list[Closure] = []
    iid, lat, lon = inc["id"], inc["lat"], inc["lon"]
    md = mode or inc.get("mode") or "real"
    # rysunek: strefy tego zdarzenia; zamknięcia ręczne wszystkich aktywnych zdarzeń w okolicy
    try:
        rows = db.query_rows(
            """SELECT f.id, f.kind, f.label, f.geom, f.incident_id
               FROM op_feature f JOIN op_incident i ON i.id = f.incident_id
               WHERE f.removed_at IS NULL AND i.mode = %s AND i.status <> 'zakończone'
                 AND ((f.incident_id = %s AND f.kind = 'strefa') OR f.kind = 'zamkniecie')
                 AND ST_DWithin(ST_SetSRID(ST_GeomFromGeoJSON(f.geom::text), 4326)::geography, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)""",
            (md, iid, lon, lat, NEAR_KM * 1000))
    except Exception as e:      # noqa: BLE001 — brak tabel (świeża baza) nie może zatrzymać trasowania
        log.debug("zamknięcia z rysunku: %s", e)
        rows = []
    for r in rows:
        if r["kind"] == "strefa":
            out.append(Closure("strefa", r["label"] or f"strefa zagrożenia (#{r['incident_id']})", r["geom"], ref=f"op_feature:{r['id']}"))
        else:
            out.append(Closure("zamkniecie", r["label"] or "droga zamknięta (zgłoszone na mapie)", r["geom"], ref=f"op_feature:{r['id']}"))
    # zgłoszenia „blokuje drogę” (niepotwierdzone → kara)
    try:
        calls = db.query_rows(
            """SELECT id, lat, lon, coalesce(reason, text) txt, address FROM op_call
               WHERE mode = %s AND 'droga' = ANY(flags) AND status IN ('nowe', 'przydzielone', 'w realizacji')
                 AND ST_DWithin(ST_SetSRID(ST_MakePoint(lon, lat), 4326)::geography,
                                ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)""",
            (md, lon, lat, NEAR_KM * 1000))
    except Exception as e:      # noqa: BLE001
        log.debug("zamknięcia ze zgłoszeń: %s", e)
        calls = []
    for c in calls:
        out.append(Closure("zgloszenie", f"zgłoszenie #{c['id']}: droga zablokowana{(' — ' + c['address']) if c.get('address') else ''} (niepotwierdzone)",
                           {"type": "Point", "coordinates": [c["lon"], c["lat"]]}, "penalty", PENALTY_UNCONFIRMED_S, f"op_call:{c['id']}"))
    tac = tac or {}
    for z in ((tac.get("hazmat") or {}).get("zones") or []):
        if z["kind"] == "hz_zone":
            out.append(Closure("hazmat", z["label"], z["geom"]))
        else:
            out.append(Closure("hazmat", z["label"] + " — przejazd odradzany", z["geom"], "penalty", PENALTY_PLUME_S))
    for f in tac.get("spread") or []:
        h = f["properties"].get("hours")
        if h == 1:
            out.append(Closure("pozar", "zasięg pożaru za 1 h (poglądowo)", f["geometry"]))
        elif h == 3:
            out.append(Closure("pozar", "zasięg pożaru za 3 h (poglądowo) — przejazd odradzany", f["geometry"], "penalty", PENALTY_FIRE3H_S))
    out += _flood(lat, lon)
    return out


def _flood(lat: float, lon: float) -> list[Closure]:
    """Zalew obserwowany z satelity (GFM) z ostatnich 3 dni w okolicy — komórki r8 jako wielokąt."""
    from .. import db
    try:
        import h3
        cells = db.query_df("""SELECT DISTINCT h3_r8 FROM flood_observed
                               WHERE day >= current_date - 3 AND frac >= 0.3""").h3_r8.tolist()
    except Exception:           # noqa: BLE001
        return []
    near = [c for c in cells if _hav_km(lat, lon, *h3.cell_to_latlng(c)) <= NEAR_KM]
    if not near:
        return []
    shp = h3.cells_to_geo(near)
    return [Closure("zalew", f"zalew obserwowany z satelity (GFM) — {len(near)} komórek", shp)]


def _hav_km(lat1, lon1, lat2, lon2) -> float:
    import math
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, a)))
