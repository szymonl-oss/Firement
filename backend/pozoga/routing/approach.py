"""Trasy dojazdu sił do zdarzenia (albo do PPS) po grafie drogowym, z zamknięciami i dojazdem od nawietrznej.

* każdy zastęp „zadysponowany” / „w drodze” dostaje trasę z remizy (profil pojazdu z rodzaju wozu);
* gdy zdarzenie ma PPS (punkt przyjęcia sił) — cel trasy to PPS, a dalej dowodzący prowadzi siły;
* pożar / hazmat: kara na drogi w sektorze z wiatrem (±45°, do 1,5 km od zdarzenia) — wjazd od strony nawietrznej;
* porównanie z trasą bez zamknięć → „objazd +N min”; zamknięcia z karą (niepotwierdzone) wypisane przy trasie.
"""
from __future__ import annotations

import math

import numpy as np

from . import closures as C
from .profiles import for_vehicle, get as get_profile
from .route import Router

UPWIND_KINDS = {"pozar_lasu", "pozar_budynku", "pozar", "chemiczne", "hazmat"}
UPWIND_SECTOR_DEG = 45.0          # pół-szerokość sektora z wiatrem (założenie)
UPWIND_RADIUS_M = 1500.0
UPWIND_FINAL_M = 150.0            # ostatni odcinek dojazdu bez kary
UPWIND_MULT = 3.0
TURNOUT_MIN = {"PSP": 2.0, "OSP": 7.0}    # jak delta.coverage.TURNOUT
ACTIVE = ("zadysponowany", "w drodze")


def _bearing(lat0, lon0, lat, lon):
    y = (lat - lat0) * 110_540.0
    x = (lon - lon0) * 111_320.0 * np.cos(np.radians(lat0))
    return (np.degrees(np.arctan2(x, y)) + 360) % 360, np.hypot(x, y)


def upwind_penalty(router: Router, w: np.ndarray, lat: float, lon: float, wind_from: float) -> tuple[np.ndarray, int]:
    """Kara ×3 na krawędzie kończące się w sektorze z wiatrem od zdarzenia (poza ostatnimi 150 m)."""
    d = UPWIND_RADIUS_M / 111_000 * 1.6
    nodes = router.nodes_in_bbox(lon - d * 1.7, lat - d, lon + d * 1.7, lat + d)
    if not len(nodes):
        return w, 0
    xy = router.node_xy(nodes)
    brg, dist = _bearing(lat, lon, xy[:, 1], xy[:, 0])
    down = (wind_from + 180) % 360
    diff = np.abs((brg - down + 180) % 360 - 180)
    bad = nodes[(diff <= UPWIND_SECTOR_DEG) & (dist <= UPWIND_RADIUS_M) & (dist > UPWIND_FINAL_M)]
    if not len(bad):
        return w, 0
    m = np.zeros(router.n, bool)
    m[bad] = True
    ent = np.flatnonzero(m[router.dst])
    w2 = w.copy()
    w2[ent] *= UPWIND_MULT
    return w2, len(bad)


def _unit_type(kind: str | None, name: str | None) -> str:
    return "OSP" if (name or "").upper().startswith("OSP") else "PSP"


def compute(router: Router, inc: dict, units: list[dict], closures: list[C.Closure], cond: dict | None,
            target: tuple[float, float] | None = None, target_label: str | None = None) -> dict:
    """Trasy dla listy jednostek [{id, name, kind, lat, lon, status}] do zdarzenia lub PPS."""
    tgt = target or (inc["lon"], inc["lat"])
    upwind = inc["kind"] in UPWIND_KINDS and cond is not None and cond.get("wind_from") is not None
    by_prof: dict[str, list[dict]] = {}
    for u in units:
        by_prof.setdefault(for_vehicle(u.get("kind")), []).append(u)
    routes, used_all = [], {}
    for pid, us in by_prof.items():
        base = router.weights(pid)
        w_plain = base
        if upwind:
            w_plain, _ = upwind_penalty(router, base, inc["lat"], inc["lon"], float(cond["wind_from"]))
        w, used = C.apply(router, w_plain, closures, target=tgt)
        for c in used:
            used_all[id(c)] = c
        origins = [(u["lon"], u["lat"]) for u in us]
        with_cl = router.to_target(origins, tgt, pid, w)
        without = router.to_target(origins, tgt, pid, w_plain) if used else with_cl
        for u, r, r0 in zip(us, with_cl, without):
            item = {"unit_id": u["id"], "unit_name": u.get("name"), "unit_kind": u.get("kind"), "stage": u.get("status"),
                    "profile": pid, "profile_label": get_profile(pid).label}
            if not r:
                item["error"] = "brak przejazdu (zamknięcia / ograniczenia profilu)" if r0 else "poza grafem dróg"
                routes.append(item)
                continue
            p = r["properties"]
            # czas realny trasy (bez kar za strefy z wiatrem i niepotwierdzone zamknięcia — te tylko kierują wyborem)
            real = router.time_of(r, base)
            turnout = TURNOUT_MIN[_unit_type(u.get("kind"), u.get("name"))] if u.get("status") == "zadysponowany" else 0.0
            cr = [c for c in C.crossed(r, closures) if c.mode == "penalty"]
            item.update({"geometry": r["geometry"], "time_min": round(real / 60, 1), "turnout_min": turnout,
                         "eta_min": round(real / 60 + turnout, 1), "length_km": round(p["length_m"] / 1000, 2),
                         "streets": p["streets"][:20], "warnings": p["warnings"] + [
                             {"kind": "zamkniecie", "text": f"trasa przez: {c.label}"} for c in cr],
                         "edges": r["edges"]})
            if r0 and used:
                t0 = router.time_of(r0, base)
                if math.isfinite(t0) and real - t0 > 30:
                    item["detour_min"] = round((real - t0) / 60, 1)
            routes.append(item)
    routes.sort(key=lambda x: x.get("eta_min", 1e9))
    return {"target": {"lon": tgt[0], "lat": tgt[1], "label": target_label or "miejsce zdarzenia"},
            "upwind": {"on": upwind, "wind_from": (cond or {}).get("wind_from"), "sector_deg": UPWIND_SECTOR_DEG,
                       "radius_m": UPWIND_RADIUS_M} if upwind else {"on": False},
            "routes": routes, "closures": [c.public() for c in used_all.values()], "graph": router.name}
