"""Ewakuacja ze strefy: skąd (ludność), dokąd (miejsca zbiórki), którędy (korytarze), ile to potrwa, z czym koliduje.

1. Ludność w strefie: komórki zabudowy (H3 r9 z budynkami OSM), ludność komórki siatki (Kontur, skalowana do GUS)
   rozdzielona proporcjonalnie do liczby budynków; skupiska = komórki r8.
2. Miejsca zbiórki: szkoły, hale sportowe, domy kultury, remizy, urzędy, kościoły z OSM — poza strefą (+ bufor),
   poza zasięgiem zagrożenia; pojemność z powierzchni (szacunek, 2 m² / os.).
3. Korytarze: Dijkstra z wielu miejsc zbiórki naraz po grafie odwróconym (każde skupisko jedzie do najbliższego
   w czasie); kara za jazdę w głąb strefy i w kierunku z wiatrem; zamknięcia dróg wyłączone.
4. Czas ewakuacji — SZACUNEK z jawnymi założeniami: powiadomienie i przygotowanie + przejazd + kolejka na
   wyjazdach ze strefy (pojazdy = ludność / osoby na pojazd; przepustowość wg klasy drogi).
5. Kolizje: wspólne odcinki korytarzy i tras dojazdu sił.
6. Punkty wyzwalające (pożar): ewakuuj skupisko najpóźniej o `start + t_ognia − t_ewakuacji − margines`.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone

import numpy as np

from . import closures as C
from .graph import POI_PATH, ROADS_DIR
from .route import Router

log = logging.getLogger(__name__)

# ZAŁOŻENIA (do zmiany w planie; wypisywane w wyniku)
ASSUME = {
    "prep_min": 30,              # powiadomienie i przygotowanie mieszkańców [min] — zakres 20–45 w szacunku
    "persons_per_vehicle": 2.5,  # osoby na samochód przy ewakuacji własnym transportem
    "m2_per_person": 2.0,        # pojemność miejsca zbiórki z powierzchni obiektu
    "unknown_capacity": 100,     # pojemność obiektu bez obrysu w OSM
    "margin_min": 30,            # zapas przy punkcie wyzwalającym
    "zone_buffer_m": 500,        # miejsce zbiórki co najmniej tyle od strefy
    "max_shelter_km": 15,
    "capacity_vph": {            # przepustowość pasa [poj./h] wg klasy drogi (rząd wielkości, nie norma)
        "motorway": 1800, "trunk": 1600, "primary": 1400, "secondary": 1200, "tertiary": 900,
        "unclassified": 700, "residential": 600, "living_street": 300, "service": 300, "track": 200},
}
TOWARD_MULT = 4.0                # kara za krawędź prowadzącą w głąb strefy (bliżej źródła zagrożenia)
DOWNWIND_MULT = 2.0


def _poi(router: Router):
    import pandas as pd
    paths = [ROADS_DIR / "regions" / f"{router.name}.poi.parquet", POI_PATH]
    for p in paths:
        if p.exists():
            return pd.read_parquet(p)
    return pd.DataFrame(columns=["id", "kind", "label", "name", "lon", "lat", "area_m2"])


def sources(zone: dict) -> list[dict]:
    """Skupiska ludności w strefie: komórki r8 z sumą ludności (z komórek zabudowy r9)."""
    import json

    import h3

    from .. import db
    rows = db.query_rows("""
        WITH z AS (SELECT ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)) g),
        b AS (SELECT bc.h3, bc.h3_r6, bc.n, ST_X(bc.geom) lon, ST_Y(bc.geom) lat FROM building_cell bc, z
              WHERE ST_Intersects(bc.geom, z.g) AND bc.n > 0),
        tot AS (SELECT h3_r6, sum(n) n FROM building_cell WHERE h3_r6 IN (SELECT DISTINCT h3_r6 FROM b) GROUP BY 1)
        SELECT b.h3, b.lon, b.lat, b.n, coalesce(g.population, 0) * b.n / nullif(tot.n, 0) pop
        FROM b JOIN tot ON tot.h3_r6 = b.h3_r6 LEFT JOIN grid_cell g ON g.h3 = b.h3_r6""", (json.dumps(zone),))
    groups: dict[str, dict] = {}
    for r in rows:
        k = h3.cell_to_parent(r["h3"], 8)
        g = groups.setdefault(k, {"id": k, "pop": 0.0, "buildings": 0, "sx": 0.0, "sy": 0.0, "sw": 0.0})
        p = float(r["pop"] or 0)
        wt = max(p, 0.01)               # środek skupiska ważony ludnością (komórki bez ludności — po równo)
        g["pop"] += p
        g["buildings"] += int(r["n"])
        g["sx"] += r["lon"] * wt
        g["sy"] += r["lat"] * wt
        g["sw"] += wt
    return [{"id": g["id"], "pop": round(g["pop"]), "buildings": g["buildings"],
             "lon": g["sx"] / g["sw"], "lat": g["sy"] / g["sw"]} for g in groups.values() if g["pop"] >= 1]


def shelters(router: Router, zone_shape, hazards: list, center: tuple[float, float]) -> list[dict]:
    """Miejsca zbiórki poza strefą i zagrożeniami, najbliższe środkowi strefy."""
    from shapely.geometry import Point
    df = _poi(router)
    if df.empty:
        return []
    df = df[df.kind == "zbiorka"].copy()
    km = ASSUME["max_shelter_km"]
    dlat, dlon = km / 110.5, km / (111.3 * math.cos(math.radians(center[1])))
    df = df[(df.lon - center[0]).abs() < dlon]
    df = df[(df.lat - center[1]).abs() < dlat]
    buf = zone_shape.buffer(ASSUME["zone_buffer_m"] / 111_000)
    keep = []
    for r in df.itertuples():
        p = Point(r.lon, r.lat)
        if buf.contains(p) or any(h.contains(p) for h in hazards):
            continue
        cap = round(r.area_m2 / ASSUME["m2_per_person"]) if r.area_m2 and r.area_m2 > 50 else ASSUME["unknown_capacity"]
        keep.append({"id": int(r.id), "label": r.label, "name": r.name if isinstance(r.name, str) and r.name.strip() else None, "lon": float(r.lon), "lat": float(r.lat),
                     "capacity": int(min(cap, 3000)), "capacity_known": bool(r.area_m2 and r.area_m2 > 50),
                     "dist_km": round(math.hypot((r.lon - center[0]) * 111.3 * math.cos(math.radians(center[1])),
                                                 (r.lat - center[1]) * 110.5), 2)})
    keep.sort(key=lambda x: (x["dist_km"] - min(x["capacity"], 600) / 600))
    # rozproszenie: nie dwa obiekty w promieniu 300 m (np. szkoła i jej hala)
    out: list[dict] = []
    for s in keep:
        if all(math.hypot((s["lon"] - o["lon"]) * 68_000, (s["lat"] - o["lat"]) * 110_500) > 300 for o in out):
            out.append(s)
        if len(out) >= 10:
            break
    return out


def _weights(router: Router, zone_shape, hazard_center: tuple[float, float], wind_from: float | None,
             closures: list[C.Closure]) -> tuple[np.ndarray, list[C.Closure]]:
    """Wagi dla samochodów osobowych: zamknięcia (poza strefą ewakuacji), kara w głąb strefy i z wiatrem."""
    import shapely
    w = router.weights("lekki")
    keep = [c for c in closures if c.kind not in ("strefa", "hazmat", "pozar")]
    w, used = C.apply(router, w, keep)
    x0, y0, x1, y1 = zone_shape.bounds
    nodes = router.nodes_in_bbox(x0 - 0.02, y0 - 0.02, x1 + 0.02, y1 + 0.02)
    if len(nodes):
        xy = router.node_xy(nodes)
        inside = shapely.contains_xy(zone_shape, xy[:, 0], xy[:, 1])
        d = np.hypot((xy[:, 0] - hazard_center[0]) * 68_000, (xy[:, 1] - hazard_center[1]) * 110_500)
        dist = np.full(router.n, np.inf)
        dist[nodes] = d
        ins = np.zeros(router.n, bool)
        ins[nodes[inside]] = True
        toward = ins[router.dst] & (dist[router.dst] < dist[router.src] - 1)
        w = w.copy()
        w[toward] *= TOWARD_MULT
        if wind_from is not None:
            brg = (np.degrees(np.arctan2((xy[:, 0] - hazard_center[0]) * 68_000, (xy[:, 1] - hazard_center[1]) * 110_500)) + 360) % 360
            diff = np.abs((brg - (wind_from + 180) % 360 + 180) % 360 - 180)
            dw = np.zeros(router.n, bool)
            dw[nodes[(diff <= 45) & inside]] = True
            w[dw[router.dst]] *= DOWNWIND_MULT
    return w, used


def plan(router: Router, zone: dict, zone_label: str, hazard_center: tuple[float, float], wind_from: float | None,
         closures: list[C.Closure], hazards: list[dict] | None = None, approach_routes: list[dict] | None = None) -> dict:
    from shapely.geometry import shape
    zs = shape(zone).buffer(0)
    hz_shapes = [shape(h).buffer(0) for h in (hazards or [])]
    src = sources(zone)
    pop_total = sum(s["pop"] for s in src)
    out = {"zone": zone, "zone_label": zone_label, "population": round(pop_total), "clusters": len(src),
           "assumptions": {k: v for k, v in ASSUME.items() if k != "capacity_vph"},
           "capacity_vph": ASSUME["capacity_vph"], "groups": [], "corridors": None, "conflicts": [], "unreached": 0}
    if not src:
        out["note"] = "w strefie brak zabudowy mieszkalnej wg danych (OSM / Kontur)"
        return out
    sh = shelters(router, zs, hz_shapes, ((zs.bounds[0] + zs.bounds[2]) / 2, (zs.bounds[1] + zs.bounds[3]) / 2))
    if not sh:
        out["note"] = "brak miejsc zbiórki w promieniu 15 km poza strefą (OSM)"
        return out
    w, used = _weights(router, zs, hazard_center, wind_from, closures)
    from .profiles import get as gp
    prof = gp("lekki")
    sink_nodes: dict[int, int] = {}
    snaps = {}
    for i, s in enumerate(sh):
        sn = router.snap(s["lon"], s["lat"], w=w)
        if not sn or sn.dist_m > 400:
            continue
        snaps[i] = sn
        for n, _ in router._seeds_to(sn, prof):
            sink_nodes.setdefault(n, i)
    if not sink_nodes:
        out["note"] = "miejsca zbiórki poza siecią dróg"
        return out
    base = router.weights("lekki")
    flows: dict[int, float] = {}
    groups: dict[int, dict] = {}
    src_snap = {}
    for k, s in enumerate(src):
        sa = router.snap(s["lon"], s["lat"], w=w)
        if not sa or sa.dist_m > 600:
            out["unreached"] += s["pop"]
        else:
            src_snap[k] = sa
    # przydział z pojemnością: skupiska od najbliższych do najbliższego miejsca z wolnymi miejscami; gdy miejsce się
    # zapełni — nowy przebieg dla pozostałych. Ostatni przebieg (albo brak wolnych miejsc) — do najbliższego mimo braku miejsc.
    remaining = {i: float(sh[i]["capacity"]) for i in snaps}
    todo = list(src_snap)
    closed: set[int] = set()
    for rnd in range(8):
        last = rnd == 7 or all(i in closed or remaining[i] <= 0 for i in snaps)
        open_ = [i for i in snaps if last or (i not in closed and remaining[i] > 0)]
        sinks: dict[int, int] = {}
        for i in open_:
            for n, _ in router._seeds_to(snaps[i], prof):
                sinks.setdefault(n, i)
        dist, pred, srcn = router.sssp_min(w, list(sinks), reverse=True, limit=4 * 3600)
        cand = []
        for k in todo:
            starts = [(n, c + dist[n]) for n, c in router._seeds_from(src_snap[k], prof)]
            n0, tot = min(starts, key=lambda x: x[1]) if starts else (None, math.inf)
            if not math.isfinite(tot):
                out["unreached"] += src[k]["pop"]
                continue
            path = router.path_from(n0, pred)
            si = sinks.get(path[-1], sinks.get(int(srcn[n0])))
            if si is None:
                out["unreached"] += src[k]["pop"]
                continue
            cand.append((float(tot), k, path, si))
        cand.sort(key=lambda x: x[0])
        nxt = []
        for tot, k, path, si in cand:
            s = src[k]
            if not last and remaining[si] < s["pop"] and any(remaining[j] >= s["pop"] for j in snaps if j != si and j not in closed):
                closed.add(si)      # to miejsce już nie przyjmie tego skupiska — następny przebieg bez niego
                nxt.append(k)
                continue
            remaining[si] -= s["pop"]
            if remaining[si] <= 0 and not last:
                remaining[si] = 0.0
            r = router._build(src_snap[k], snaps[si], path, tot, prof, w)
            t_real = router.time_of(r, base, prof)
            for e in r["edges"][1:-1]:
                flows[e] = flows.get(e, 0.0) + s["pop"]
            g = groups.setdefault(si, {"shelter": sh[si], "pop": 0.0, "routes": [], "exits": set(), "times": []})
            g["pop"] += s["pop"]
            g["times"].append((t_real, s["pop"]))
            g["routes"].append((s["pop"], r))
            g["exits"] |= _exit_edges(router, r, zs)
        todo = nxt
        if not todo:
            break
    cap_cls = ASSUME["capacity_vph"]
    for si, g in sorted(groups.items(), key=lambda kv: -kv[1]["pop"]):
        cap = sum(cap_cls.get(router.classes[router.g["w_cls"][router.g["e_way"][e]]].replace("_link", ""), 600)
                  for e in g["exits"]) or cap_cls["residential"]
        veh = g["pop"] / ASSUME["persons_per_vehicle"]
        queue = veh / cap * 60
        ts = sorted(g["times"])
        cum, p50 = 0.0, ts[-1][0]
        for t, p in ts:
            cum += p
            if cum >= g["pop"] / 2:
                p50 = t
                break
        tmax = ts[-1][0]
        lo = ASSUME["prep_min"] * 0.67 + p50 / 60 + queue * 0.7
        hi = ASSUME["prep_min"] * 1.5 + tmax / 60 + queue * 1.3
        main = max(g["routes"], key=lambda x: x[0])[1]
        st = list(dict.fromkeys(s_["name"] for s_ in main["properties"]["streets"] if s_["m"] > 150 and s_.get("named", True)))[:4] or ["drogami lokalnymi"]
        over = g["pop"] > g["shelter"]["capacity"]
        out["groups"].append({
            "shelter": g["shelter"], "pop": round(g["pop"]), "vehicles": round(veh), "exits": len(g["exits"]),
            "exit_capacity_vph": cap, "queue_min": round(queue), "travel_p50_min": round(p50 / 60, 1),
            "travel_max_min": round(tmax / 60, 1), "clearance_min": [round(lo), round(hi)],
            "main_route": {"geometry": main["geometry"], "streets": st, "length_km": round(main["properties"]["length_m"] / 1000, 1)},
            "over_capacity": over})
    # korytarze: odcinki z przepływem (do mapy: grubość ~ liczba osób)
    feats = []
    g_ = router.g
    for e, f in sorted(flows.items(), key=lambda kv: -kv[1])[:1500]:
        a, b = int(g_["e_ga"][e]), int(g_["e_gb"][e])
        feats.append({"type": "Feature", "properties": {"pop": round(f)},
                      "geometry": {"type": "LineString", "coordinates": np.round(np.c_[g_["g_lon"][a:b + 1], g_["g_lat"][a:b + 1]].astype(float), 6).tolist()}})
    out["corridors"] = {"type": "FeatureCollection", "features": feats}
    out["clearance_min"] = [max(g["clearance_min"][0] for g in out["groups"]), max(g["clearance_min"][1] for g in out["groups"])] if out["groups"] else None
    out["unreached"] = round(out["unreached"])
    out["closures_used"] = [c.label for c in used]
    if approach_routes:
        out["conflicts"] = conflicts(router, flows, approach_routes)
    return out


def _exit_edges(router: Router, r: dict, zs) -> set[int]:
    """Krawędzie trasy, na których przejazd opuszcza strefę (wąskie gardło ewakuacji)."""
    import shapely
    g = router.g
    out = set()
    for e in r["edges"]:
        u, v = int(g["e_u"][e]), int(g["e_v"][e])
        xy = router.node_xy([u, v])
        ins = shapely.contains_xy(zs, xy[:, 0], xy[:, 1])
        if ins[0] != ins[1]:
            out.add(e)
    return out


def conflicts(router: Router, flows: dict[int, float], approach_routes: list[dict]) -> list[dict]:
    out = []
    for r in approach_routes:
        shared = [e for e in r.get("edges") or [] if flows.get(e, 0) >= 20]
        if not shared:
            continue
        m = sum(float(router.g["e_len"][e]) for e in shared)
        if m < 150:
            continue
        names = []
        for e in shared:
            wy = router.g["e_way"][e]
            nm = router.names[router.g["w_name"][wy]] if router.g["w_name"][wy] >= 0 else None
            if nm and nm not in names:
                names.append(nm)
        out.append({"unit_id": r["unit_id"], "unit_name": r.get("unit_name"), "shared_km": round(m / 1000, 1),
                    "people": round(max(flows[e] for e in shared)), "streets": names[:4],
                    "text": f"{r.get('unit_name')}: dojazd pod prąd ewakuacji na {m / 1000:.1f} km"
                            + (f" ({', '.join(names[:3])})" if names else "") + " — rozważ objazd albo ruch wahadłowy"})
    return out


def triggers(model, ev: dict, started: datetime, places: list[dict] | None = None, now: datetime | None = None) -> list[dict]:
    """Punkty wyzwalające: dla skupisk ludności w zasięgu pożaru — najpóźniejsza godzina decyzji o ewakuacji."""
    if not model or not ev.get("groups"):
        return []
    now = now or datetime.now(timezone.utc)
    src_by_group = []
    for g in ev["groups"]:
        src_by_group.append(g)
    out = []
    for g in ev["groups"]:
        geom = g["main_route"]["geometry"]["coordinates"]
        lon, lat = geom[0]
        t_fire = model.at(lon, lat, radius_m=150)
        if not math.isfinite(t_fire):
            continue
        clear_hi = g["clearance_min"][1]
        latest = started + timedelta(minutes=t_fire - clear_hi - ASSUME["margin_min"])
        name = _place_name(lon, lat, places)
        out.append({"place": name, "lon": lon, "lat": lat, "pop": g["pop"], "fire_min": round(t_fire),
                    "fire_at": (started + timedelta(minutes=t_fire)).isoformat(timespec="minutes"),
                    "clearance_min": g["clearance_min"], "latest": latest.isoformat(timespec="minutes"),
                    "left_min": round((latest - now).total_seconds() / 60), "shelter": g["shelter"]["name"] or g["shelter"]["label"]})
    out.sort(key=lambda x: x["left_min"])
    return out


def _place_name(lon: float, lat: float, places: list[dict] | None) -> str:
    if not places:
        return f"skupisko {lat:.4f}, {lon:.4f}"
    best = min(places, key=lambda p: (p["lon"] - lon) ** 2 * 0.37 + (p["lat"] - lat) ** 2)
    d = math.hypot((best["lon"] - lon) * 68_000, (best["lat"] - lat) * 110_500)
    return best["name"] if d < 2500 else f"okolice: {best['name']}"


def places_near(lon: float, lat: float, km: float = 20) -> list[dict]:
    import pandas as pd

    from ..config import DATA_DIR
    p = DATA_DIR / "derived" / "osm_places.parquet"
    if not p.exists():
        p = ROADS_DIR / "places.parquet"
    if not p.exists():
        return []
    df = pd.read_parquet(p)
    d = km / 110.0
    df = df[(df.lat - lat).abs() < d]
    df = df[(df.lon - lon).abs() < d * 1.7]
    return df[["name", "lon", "lat", "place"]].to_dict("records")
