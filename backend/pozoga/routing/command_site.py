"""Propozycje miejsca stanowiska dowodzenia (SD) / wozu dowodzenia i punktu przyjęcia sił (PPS).

Kandydaci to węzły sieci dróg w pierścieniu wokół zdarzenia (wóz musi gdzieś stanąć). Twarde wykluczenia:
strefy zagrożenia (+ bufor), zasięg pożaru za 3 h, sektor z wiatrem (pożar / hazmat), zamknięte drogi.
Ocena wielokryterialna z JAWNYMI wagami — każda składowa trafia do uzasadnienia:

SD:  widok na miejsce zdarzenia (linia wzroku po NMT), przewaga wysokości (łączność, obserwacja), płaski teren,
     miejsce postoju (parking / plac z OSM albo szeroka droga), krótki dojazd do miejsca zdarzenia, odległość
     w preferowanym przedziale.
PPS: przy drodze klasy ≥ drugorzędnej, na kierunku dojazdu sił (leży na ich trasach), duży parking / plac,
     nie na korytarzu ewakuacji, 3–10 min od miejsca zdarzenia.

Linia wzroku liczona po modelu TERENU (bez drzew i budynków) — w lesie i w zabudowie widoczność będzie gorsza.
"""
from __future__ import annotations

import math

import numpy as np

from . import closures as C
from .route import Router

SD_RING_M = (200.0, 1500.0)
PPS_RING_M = (1000.0, 5000.0)
SD_PREF_M = (300.0, 900.0)
W_SD = {"widok": 3.0, "wysokosc": 1.5, "plasko": 1.0, "postoj": 1.5, "dojazd": 1.0, "odleglosc": 0.5}
W_PPS = {"glowna": 2.0, "kierunek": 2.5, "postoj": 2.0, "ewakuacja": 2.0, "dojazd": 1.0, "plasko": 0.5}
OBS_H, TGT_H = 3.0, 2.0          # wysokość obserwatora (dach / maszt wozu) i celu (dym, ogień) nad terenem [m]
MAIN = {"motorway", "trunk", "primary", "secondary", "motorway_link", "trunk_link", "primary_link", "secondary_link"}


def _xy_m(lon, lat, lon0, lat0):
    return (np.asarray(lon) - lon0) * 111_320.0 * math.cos(math.radians(lat0)), (np.asarray(lat) - lat0) * 110_540.0


def _candidates(router: Router, lon0, lat0, ring, step_m=60.0) -> np.ndarray:
    r1 = ring[1] / 110_540.0
    nodes = router.nodes_in_bbox(lon0 - r1 * 1.7, lat0 - r1, lon0 + r1 * 1.7, lat0 + r1)
    if not len(nodes):
        return nodes
    xy = router.node_xy(nodes)
    x, y = _xy_m(xy[:, 0], xy[:, 1], lon0, lat0)
    d = np.hypot(x, y)
    nodes, x, y = nodes[(d >= ring[0]) & (d <= ring[1])], x[(d >= ring[0]) & (d <= ring[1])], y[(d >= ring[0]) & (d <= ring[1])]
    # rozrzedzenie: jeden węzeł na kratkę ~60 m
    key = np.round(x / step_m).astype(np.int64) * 100_000 + np.round(y / step_m).astype(np.int64)
    _, first = np.unique(key, return_index=True)
    return nodes[np.sort(first)]


def _node_best_class(router: Router, nodes: np.ndarray) -> list[str]:
    g = router.g
    cls_rank = {c: i for i, c in enumerate(router.classes)}     # kolejność SPEED: od najważniejszej
    best = np.full(router.n, 99, np.int64)
    ent_cls = g["w_cls"][g["e_way"][router.edge]].astype(np.int64)
    np.minimum.at(best, router.src, ent_cls)
    np.minimum.at(best, router.dst, ent_cls)
    return [router.classes[b] if b < len(router.classes) else "service" for b in best[nodes]]


def _los(lon0, lat0, z0, lons, lats, zc, elev_fn, step_m=15.0) -> np.ndarray:
    """Widoczność celu (lon0, lat0) z kandydatów: max wysokość terenu na odcinku pod linią wzroku."""
    vis = np.zeros(len(lons), bool)
    if not len(lons):
        return vis
    x, y = _xy_m(lons, lats, lon0, lat0)
    d = np.hypot(x, y)
    nmax = int(d.max() // step_m) + 2
    t = np.linspace(0.02, 0.98, nmax)
    P_lon = lons[:, None] + (lon0 - lons[:, None]) * t[None, :]
    P_lat = lats[:, None] + (lat0 - lats[:, None]) * t[None, :]
    zt = elev_fn(P_lon.ravel(), P_lat.ravel()).reshape(P_lon.shape)
    h_obs, h_tgt = zc + OBS_H, z0 + TGT_H
    line = h_obs[:, None] + (h_tgt - h_obs[:, None]) * t[None, :]
    clear = np.nan_to_num(zt, nan=-1e9) <= line + 0.5
    return clear.all(axis=1)


def _parking(router_poi, lons, lats, r_m=80.0) -> list[tuple[float, str] | None]:
    if router_poi is None or router_poi.empty:
        return [None] * len(lons)
    p = router_poi[router_poi.kind == "parking"]
    if p.empty:
        return [None] * len(lons)
    px, py = p.lon.to_numpy(), p.lat.to_numpy()
    out = []
    for lo, la in zip(lons, lats):
        dx = (px - lo) * 111_320 * math.cos(math.radians(la))
        dy = (py - la) * 110_540
        d = np.hypot(dx, dy)
        k = int(np.argmin(d)) if len(d) else -1
        if k >= 0 and d[k] <= r_m:
            nm, a = p["name"].iloc[k], p["area_m2"].iloc[k]
            out.append((float(a) if a == a else 0.0, f"parking „{nm}”" if isinstance(nm, str) and nm.strip() else "parking"))
        else:
            out.append(None)
    return out


def _excluded(lons, lats, hazards: list, lon0, lat0, wind_from: float | None, downwind: bool) -> np.ndarray:
    import shapely
    bad = np.zeros(len(lons), bool)
    for h in hazards:
        bad |= shapely.contains_xy(h, lons, lats)
    if downwind and wind_from is not None:
        x, y = _xy_m(lons, lats, lon0, lat0)
        brg = (np.degrees(np.arctan2(x, y)) + 360) % 360
        diff = np.abs((brg - (wind_from + 180) % 360 + 180) % 360 - 180)
        bad |= diff <= 45
    return bad


def suggest(router: Router, inc: dict, cond: dict | None, hazards_geo: list[dict], closures: list[C.Closure],
            approach: dict | None = None, evac: dict | None = None, poi=None, elev_fn=None) -> dict:
    """Trzy propozycje SD i trzy PPS z uzasadnieniem."""
    from shapely.geometry import shape
    lon0, lat0 = inc["lon"], inc["lat"]
    hazards = [shape(h).buffer(100 / 111_000) for h in hazards_geo]
    wind = (cond or {}).get("wind_from")
    downwind = inc["kind"] in ("pozar_lasu", "pozar_budynku", "pozar", "chemiczne", "hazmat") or bool((cond or {}).get("hazmat"))
    w = router.weights("dowodzenie")
    w, _ = C.apply(router, w, closures, target=(lon0, lat0))
    # czasy dojazdu z kandydatów do zdarzenia (jeden przebieg odwrócony)
    sb = router.snap(lon0, lat0, w=w)
    from .profiles import get as gp
    t_to = None
    if sb:
        t_to, _, _ = router.sssp(w, router._seeds_to(sb, gp("dowodzenie")), reverse=True, limit=1800)
    z0 = float(elev_fn(np.array([lon0]), np.array([lat0]))[0]) if elev_fn else float("nan")
    appr_edges = set()
    for r in (approach or {}).get("routes", []):
        appr_edges |= set(r.get("edges") or [])
    evac_flow_nodes = set()
    if evac and evac.get("corridors"):
        for f in evac["corridors"]["features"]:
            for c in f["geometry"]["coordinates"]:
                evac_flow_nodes.add((round(c[0], 4), round(c[1], 4)))
    out = {}
    for kind, ring in (("sd", SD_RING_M), ("pps", PPS_RING_M)):
        nodes = _candidates(router, lon0, lat0, ring, 60.0 if kind == "sd" else 120.0)
        if not len(nodes):
            out[kind] = []
            continue
        xy = router.node_xy(nodes)
        lons, lats = xy[:, 0], xy[:, 1]
        keep = ~_excluded(lons, lats, hazards, lon0, lat0, wind, downwind)
        if t_to is not None:
            keep &= np.isfinite(t_to[nodes])
        nodes, lons, lats = nodes[keep], lons[keep], lats[keep]
        if not len(nodes):
            out[kind] = []
            continue
        cls = _node_best_class(router, nodes)
        if kind == "pps":
            m = np.array([c in MAIN or c == "tertiary" for c in cls])
            if m.sum() >= 3:
                nodes, lons, lats, cls = nodes[m], lons[m], lats[m], [c for c, k in zip(cls, m) if k]
        x, y = _xy_m(lons, lats, lon0, lat0)
        dist = np.hypot(x, y)
        tmin = (t_to[nodes] / 60.0) if t_to is not None else dist / 500.0
        zc = elev_fn(lons, lats) if elev_fn else np.full(len(lons), np.nan)
        if elev_fn:
            d = 15.0 / 111_000
            gx = (elev_fn(lons + d * 1.6, lats) - elev_fn(lons - d * 1.6, lats)) / 30.0
            gy = (elev_fn(lons, lats + d) - elev_fn(lons, lats - d)) / 30.0
            slope = np.hypot(gx, gy) * 100
        else:
            slope = np.full(len(lons), np.nan)
        park = _parking(poi, lons, lats, 80 if kind == "sd" else 150)
        sc = np.zeros(len(nodes))
        parts: list[dict] = [dict() for _ in nodes]
        if kind == "sd":
            vis = _los(lon0, lat0, z0, lons, lats, zc, elev_fn) if elev_fn and math.isfinite(z0) else np.zeros(len(nodes), bool)
            rel = np.clip(np.nan_to_num(zc - z0, nan=0.0), 0, 30) / 30
            flat = np.where(np.isnan(slope), 0.5, np.clip(1 - slope / 8, 0, 1))
            pk = np.array([1.0 if p and p[0] >= 300 else 0.6 if p else (0.5 if c in MAIN or c == "tertiary" else 0.0) for p, c in zip(park, cls)])
            acc = np.clip(1 - (tmin - 2) / 8, 0, 1)
            pref = np.where((dist >= SD_PREF_M[0]) & (dist <= SD_PREF_M[1]), 1.0, 0.4)
            comp = {"widok": vis.astype(float), "wysokosc": rel, "plasko": flat, "postoj": pk, "dojazd": acc, "odleglosc": pref}
            weights = W_SD
        else:
            main = np.array([1.0 if c in MAIN else 0.5 if c == "tertiary" else 0.0 for c in cls])
            on_route = np.zeros(len(nodes))
            if appr_edges:
                ent_nodes = set()
                for e in appr_edges:
                    ent_nodes.add(int(router.g["e_u"][e])); ent_nodes.add(int(router.g["e_v"][e]))
                on_route = np.array([1.0 if int(n) in ent_nodes else 0.0 for n in nodes])
            pk = np.array([1.0 if p and p[0] >= 1500 else 0.6 if p else 0.0 for p in park])
            ev = np.array([0.0 if (round(lo, 4), round(la, 4)) in evac_flow_nodes else 1.0 for lo, la in zip(lons, lats)])
            acc = np.where((tmin >= 3) & (tmin <= 10), 1.0, np.clip(1 - np.abs(tmin - 6) / 10, 0, 1))
            flat = np.where(np.isnan(slope), 0.5, np.clip(1 - slope / 10, 0, 1))
            comp = {"glowna": main, "kierunek": on_route, "postoj": pk, "ewakuacja": ev, "dojazd": acc, "plasko": flat}
            weights = W_PPS
        for k, v in comp.items():
            sc += weights[k] * v
        order = np.argsort(-sc)
        picked: list[int] = []
        for i in order:
            if all(math.hypot(x[i] - x[j], y[i] - y[j]) > (250 if kind == "sd" else 700) for j in picked):
                picked.append(int(i))
            if len(picked) >= 3:
                break
        res = []
        for rank, i in enumerate(picked, 1):
            why = _why(kind, i, comp, dist, tmin, zc, z0, slope, park, cls, wind, downwind)
            res.append({"rank": rank, "lon": round(float(lons[i]), 6), "lat": round(float(lats[i]), 6),
                        "score": round(float(sc[i]), 2), "max_score": round(sum(weights.values()), 1),
                        "dist_m": round(float(dist[i])), "drive_min": round(float(tmin[i]), 1),
                        "elev_m": None if np.isnan(zc[i]) else round(float(zc[i]), 1),
                        "rel_m": None if np.isnan(zc[i]) or not math.isfinite(z0) else round(float(zc[i] - z0), 1),
                        "components": {k: round(float(v[i]), 2) for k, v in comp.items()}, "why": why})
        out[kind] = res
    out["weights"] = {"sd": W_SD, "pps": W_PPS}
    out["note"] = ("Widoczność po modelu terenu (bez drzew i budynków). Wagi kryteriów jawne; to propozycje — "
                   "miejsce zatwierdza dowodzący po rozpoznaniu.")
    return out


def _dir_pl(lon0, lat0, lon, lat) -> str:
    x, y = _xy_m(lon, lat, lon0, lat0)
    b = (math.degrees(math.atan2(float(x), float(y))) + 360) % 360
    return ["na północ", "na północny wschód", "na wschód", "na południowy wschód", "na południe",
            "na południowy zachód", "na zachód", "na północny zachód"][int((b + 22.5) // 45) % 8]


def _why(kind, i, comp, dist, tmin, zc, z0, slope, park, cls, wind, downwind) -> list[str]:
    w = []
    if kind == "sd":
        w.append("widać miejsce zdarzenia (linia wzroku po terenie)" if comp["widok"][i] > 0.5 else "brak widoku na miejsce zdarzenia (teren zasłania)")
        if not np.isnan(zc[i]) and math.isfinite(z0):
            dz = zc[i] - z0
            w.append(f"{'+' if dz >= 0 else '−'}{abs(dz):.0f} m względem miejsca zdarzenia")
    else:
        w.append("na trasie dojazdu sił" if comp["kierunek"][i] > 0.5 else "obok tras dojazdu sił")
        w.append({True: "przy drodze głównej / drugorzędnej", False: "przy drodze lokalnej"}[comp["glowna"][i] >= 1.0])
        if comp["ewakuacja"][i] < 0.5:
            w.append("UWAGA: na korytarzu ewakuacji")
    if park[i]:
        a, nm = park[i]
        w.append(f"{nm} ({a:.0f} m²)" if a else nm)
    elif kind == "sd":
        w.append(f"postój przy drodze ({cls[i].replace('_', ' ')})")
    if not np.isnan(slope[i]):
        w.append(f"spadek terenu {slope[i]:.0f}%")
    w.append(f"{dist[i]:.0f} m od zdarzenia, dojazd ok. {tmin[i]:.0f} min")
    if downwind and wind is not None:
        w.append("poza sektorem z wiatrem")
    return w
