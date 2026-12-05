"""Plan terenowy zdarzenia („AI: plan terenowy”): dojazd sił, zamknięcia, ewakuacja, terminy ewakuacji, SD i PPS.

Liczony na żądanie (przycisk na mapie taktycznej, API) i przez obserwatora AI, gdy zmieni się sytuacja (rysunek,
warunki, zastępy, zgłoszenia). Wynik zapisany w `op_terrain_plan` (ostatni na zdarzenie). Z wyniku obserwator robi
propozycje dla dowodzącego — człowiek przyjmuje / zmienia / odrzuca:

* `trasa`            — zmiana trasy zastępu w drodze, gdy na jego trasie pojawiło się zamknięcie;
* `plan_ewakuacji`   — korytarze i miejsca zbiórki (przyjęcie → linie `ewakuacja` i punkty `zbiorka` na mapie);
* `ewakuacja_termin` — punkt wyzwalający: zostało < 60 min do najpóźniejszej decyzji o ewakuacji skupiska;
* `miejsce_sd` / `miejsce_pps` — trzy warianty miejsca (przyjęcie → punkt `sd` / `pps` na mapie).
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import time
from datetime import datetime, timezone

from .. import db, live

log = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS op_terrain_plan (incident_id bigint PRIMARY KEY REFERENCES op_incident(id),
  sig text NOT NULL, at timestamptz NOT NULL DEFAULT now(), data jsonb NOT NULL);
"""
_DONE = False
TRIGGER_WARN_MIN = 60
MIN_INTERVAL_S = 90


def ensure() -> None:
    global _DONE
    if not _DONE:
        live.ensure()
        db.execute(DDL)
        _register()
        _DONE = True


def _units(iid: int, mode: str) -> list[dict]:
    return db.query_rows("""
        SELECT d.unit_id id, u.name, u.kind, d.status, ST_X(u.geom) lon, ST_Y(u.geom) lat
        FROM op_dispatch d JOIN ops_unit u ON u.id = d.unit_id
        WHERE d.incident_id = %s AND d.status IN ('zadysponowany', 'w drodze') AND u.geom IS NOT NULL
        ORDER BY d.dispatched_at""", (iid,))


def _zone(inc: dict, tac: dict, model) -> tuple[dict | None, str | None, list[dict]]:
    """Strefa ewakuacji: hazmat (klin / okrąg) → zasięg pożaru 6 h (+300 m) → narysowana strefa."""
    import shapely
    from shapely.geometry import mapping, shape
    hazards = []
    hz = [z for z in ((tac.get("hazmat") or {}).get("zones") or [])]
    for z in hz:
        hazards.append(z["geom"])
    if hz:
        u = shapely.union_all([shape(z["geom"]) for z in hz])
        return mapping(u), " + ".join(z["label"] for z in hz), hazards
    sp = tac.get("spread") or []
    if sp:
        f6 = next((f for f in sp if f["properties"].get("hours") == 6), sp[-1])
        hazards += [f["geometry"] for f in sp if f["properties"].get("hours") in (1, 3)]
        g = shape(f6["geometry"]).buffer(300 / 111_000)
        return mapping(g), f"zasięg pożaru za {f6['properties'].get('hours')} h + 300 m (poglądowo)", hazards
    st = [f for f in tac.get("features") or [] if f["kind"] == "strefa"]
    if st:
        u = shapely.union_all([shape(f["geom"]) for f in st])
        hazards += [f["geom"] for f in st]
        return mapping(u), " + ".join(f.get("label") or "strefa zagrożenia" for f in st), hazards
    return None, None, hazards


def signature(inc: dict, tac: dict, units: list[dict], closures: list) -> str:
    feats = sorted((f["id"], f["kind"]) for f in tac.get("features") or [])
    c = tac.get("conditions") or {}
    hz = (tac.get("hazmat") or {})
    s = json.dumps([feats, [round(float(c.get("wind_kmh") or 0)), round(float(c.get("wind_from") or 0) / 10), c.get("isi")],
                    [(u["id"], u["status"]) for u in units], sorted(x.ref or x.label for x in closures),
                    [z.get("label") for z in hz.get("zones") or []], inc["status"]], default=str)
    return hashlib.sha1(s.encode()).hexdigest()[:12]


def build(iid: int, force: bool = False, now: datetime | None = None) -> dict:
    """Policz (albo zwróć aktualny) plan terenowy zdarzenia."""
    ensure()
    from .. import tactical
    from ..analytics import spread_grid
    from . import approach, closures as C, command_site, evacuation, route
    t0 = time.time()
    inc = live.get(iid)
    if not route.available():
        return {"available": False, "reason": "brak grafu drogowego (python -m pozoga.routing.graph build)"}
    router = route.router_for((inc["lon"], inc["lat"]))
    if router is None:
        return {"available": False, "reason": "zdarzenie poza grafem drogowym"}
    tac = tactical.tactical(iid)
    cond = tac.get("conditions") or {}
    units = [u for u in _units(iid, inc["mode"]) if router.contains(u["lon"], u["lat"], 0.0)]
    clos = C.gather(inc, tac)
    sig = signature(inc, tac, units, clos)
    prev = db.query_rows("SELECT sig, at, data FROM op_terrain_plan WHERE incident_id = %s", (iid,))
    if prev and not force and prev[0]["sig"] == sig:
        return prev[0]["data"]
    model = tactical.spread_model(inc, cond) if inc["kind"] in tactical.SPREAD_KINDS else None
    pps = next((f for f in tac.get("features") or [] if f["kind"] == "pps"), None)
    target = tuple(pps["geom"]["coordinates"]) if pps else None
    appr = approach.compute(router, inc, units, clos, cond, target, (pps or {}).get("label") or ("PPS" if pps else None))
    zone, zlabel, hazards = _zone(inc, tac, model)
    evac = None
    if zone:
        evac = evacuation.plan(router, zone, zlabel, (inc["lon"], inc["lat"]),
                               cond.get("wind_from") if inc["kind"] in approach.UPWIND_KINDS or tac.get("hazmat") else None,
                               clos, hazards, appr["routes"])
    trig = []
    if model and evac and evac.get("groups"):
        started = inc["created_at"] if isinstance(inc["created_at"], datetime) else datetime.fromisoformat(str(inc["created_at"]))
        trig = evacuation.triggers(model, evac, started, evacuation.places_near(inc["lon"], inc["lat"]), now)
    elev = lambda lo, la: spread_grid.elevation_points(lo, la, 13)  # noqa: E731
    poi = evacuation._poi(router)
    sites = command_site.suggest(router, inc, {**cond, "hazmat": bool(tac.get("hazmat"))}, hazards, clos, appr, evac, poi, elev)
    data = {"available": True, "incident_id": iid, "sig": sig, "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "graph": router.name, "approach": appr,
            "closures": [{**c.public(), "edge_ids": c.edges.tolist()[:5000]} for c in clos],
            "evacuation": evac, "triggers": trig, "sites": sites,
            "spread_model": (model.meta if model else None), "took_s": round(time.time() - t0, 1),
            "assumptions": evacuation.ASSUME if evac else None}
    db.execute("""INSERT INTO op_terrain_plan (incident_id, sig, data) VALUES (%s, %s, %s::jsonb)
                  ON CONFLICT (incident_id) DO UPDATE SET sig = EXCLUDED.sig, at = now(), data = EXCLUDED.data""",
               (iid, sig, json.dumps(data, ensure_ascii=False, default=_js)))
    return json.loads(json.dumps(data, default=_js))


def _js(o):
    if hasattr(o, "item"):
        return o.item()
    if hasattr(o, "isoformat"):
        return o.isoformat()
    if isinstance(o, set):
        return sorted(o)
    return str(o)


def latest(iid: int) -> dict | None:
    ensure()
    r = db.query_rows("SELECT data FROM op_terrain_plan WHERE incident_id = %s", (iid,))
    return r[0]["data"] if r else None


def public(data: dict | None) -> dict | None:
    """Plan bez list krawędzi (do API / eksportu)."""
    if not data:
        return data
    d = json.loads(json.dumps(data))
    for r in (d.get("approach") or {}).get("routes", []):
        r.pop("edges", None)
    for c in d.get("closures") or []:
        c.pop("edge_ids", None)
    return d


def _round(c, nd=5):
    if isinstance(c, (list, tuple)):
        return [_round(x, nd) for x in c]
    return round(c, nd) if isinstance(c, float) else c


def _simplify(geom: dict, tol: float = 0.00003) -> dict:
    """Uproszczenie linii (Douglas-Peucker, ~3 m) i zaokrąglenie współrzędnych."""
    from shapely.geometry import mapping, shape
    try:
        g = shape(geom).simplify(tol, preserve_topology=False)
        if g.is_empty:
            return {**geom, "coordinates": _round(geom["coordinates"])}
        return {**mapping(g), "coordinates": _round(mapping(g)["coordinates"])}
    except Exception:  # noqa: BLE001
        return {**geom, "coordinates": _round(geom["coordinates"])}


def _fit(geom: dict, n: int = 480) -> dict:
    """Linia do obiektu mapy taktycznej (≤ 500 punktów): upraszczanie z rosnącą tolerancją."""
    tol = 0.00003
    g = _simplify(geom, tol)
    while len(g.get("coordinates") or []) > n and tol < 0.01:
        tol *= 2
        g = _simplify(geom, tol)
    return g


def compact(data: dict | None, max_corridors: int = 400) -> dict | None:
    """Plan do mapy i do nagrania ćwiczenia: bez list krawędzi, korytarze — najbardziej obciążone odcinki, współrzędne 5 miejsc."""
    d = public(data)
    if not d or not d.get("available"):
        return d
    for r in (d.get("approach") or {}).get("routes", []):
        if r.get("geometry"):
            r["geometry"] = _simplify(r["geometry"])
    for c in d.get("closures") or []:
        c["geometry"] = {**c["geometry"], "coordinates": _round(c["geometry"]["coordinates"])}
    ev = d.get("evacuation")
    if ev:
        if ev.get("corridors"):
            fs = sorted(ev["corridors"]["features"], key=lambda f: -f["properties"]["pop"])[:max_corridors]
            for f in fs:
                f["geometry"] = _simplify(f["geometry"])
            ev["corridors"] = {"type": "FeatureCollection", "features": fs}
        if ev.get("zone"):
            ev["zone"] = {**ev["zone"], "coordinates": _round(ev["zone"]["coordinates"])}
        for g in ev.get("groups") or []:
            g["main_route"]["geometry"] = _simplify(g["main_route"]["geometry"])
    return d


# ---------------------------------------------------------------------- obserwator i propozycje
_last_run: dict[int, float] = {}


def observe(inc: dict, now: datetime | None = None, force: bool = False) -> list[dict]:
    """Przelicz plan, gdy zmieniła się sytuacja (nie częściej niż co 90 s) i zrób z niego propozycje.
    `force` — przycisk „AI: plan terenowy”: bez warunków wstępnych i limitu częstości."""
    from ..ai import proposals
    from . import route
    ensure()
    if not route.available():
        return []
    if not force:
        relevant = inc["kind"] in tactical_spread_kinds() or db.query_rows(
            """SELECT 1 FROM op_dispatch WHERE incident_id = %s AND status IN ('zadysponowany', 'w drodze')
               UNION ALL SELECT 1 FROM op_feature WHERE incident_id = %s AND removed_at IS NULL AND kind IN ('strefa', 'pps', 'zamkniecie')
               UNION ALL SELECT 1 FROM op_incident WHERE id = %s AND tactical ? 'hazmat'""", (inc["id"], inc["id"], inc["id"]))
        if not relevant:
            return []
        if now is None and time.time() - _last_run.get(inc["id"], 0) < MIN_INTERVAL_S:
            return []
    _last_run[inc["id"]] = time.time()
    prev = latest(inc["id"])
    data = build(inc["id"], force=force, now=now)
    if not data.get("available"):
        return []
    out = []
    iid = inc["id"]
    # 1. zmiana trasy: nowe zamknięcie (zakaz) przecina dotychczasową trasę zastępu w drodze
    if prev and prev.get("approach"):
        old = {r["unit_id"]: r for r in prev["approach"]["routes"] if r.get("edges")}
        prev_refs = {c.get("ref") or c["label"] for c in prev.get("closures") or []}
        new_block = [c for c in data["closures"] if c["mode"] == "block" and (c.get("ref") or c["label"]) not in prev_refs]
        for r in data["approach"]["routes"]:
            o = old.get(r["unit_id"])
            if not o or r.get("error") or r.get("stage") != "w drodze" or not new_block:
                continue
            oe = set(o["edges"])
            hit = [c for c in new_block if oe & set(c.get("edge_ids") or [])]
            if not hit or oe == set(r.get("edges") or []):
                continue
            p = proposals.create("trasa", {"incident_id": iid, "unit_id": r["unit_id"], "unit_name": r["unit_name"],
                                           "eta_min": r["eta_min"], "via": via(r["streets"]),
                                           "reason": hit[0]["label"], "geometry": _fit(r["geometry"])},
                                 f"Na dotychczasowej trasie {r['unit_name']} pojawiło się zamknięcie: {hit[0]['label']}. "
                                 f"Nowa trasa: {', '.join(via(r['streets']))} — ok. {r['eta_min']:.0f} min"
                                 + (f" (objazd +{r['detour_min']:.0f} min)." if r.get("detour_min") else "."),
                                 incident_id=iid, source="trasy", evidence={"closure": hit[0]["label"], "ref": hit[0].get("ref")},
                                 dedup=f"trasa:{iid}:{r['unit_id']}:{data['sig']}", ttl_min=20)
            if p:
                out.append(p)
    # 2. plan ewakuacji
    ev = data.get("evacuation")
    if ev and ev.get("groups") and not _has_feature(iid, "zbiorka") and not _pending(iid, "plan_ewakuacji"):
        gs = ev["groups"][:3]
        p = proposals.create("plan_ewakuacji", {
            "incident_id": iid, "zone_label": ev["zone_label"], "population": ev["population"], "sig": data["sig"],
            "clearance_min": ev["clearance_min"],
            "groups": [{"shelter": {k: g["shelter"][k] for k in ("label", "name", "lon", "lat", "capacity")}, "pop": g["pop"],
                        "clearance_min": g["clearance_min"], "streets": g["main_route"]["streets"],
                        "route": _fit(g["main_route"]["geometry"])} for g in gs],
            "conflicts": [c["text"] for c in ev.get("conflicts") or []]},
            f"Strefa „{ev['zone_label']}”: ok. {ev['population']} os. w {ev['clusters']} skupiskach. "
            f"Szacowany czas ewakuacji {ev['clearance_min'][0]}–{ev['clearance_min'][1]} min (założenia w planie). "
            + (f"Kolizje z dojazdem sił: {len(ev['conflicts'])}." if ev.get("conflicts") else ""),
            incident_id=iid, source="ewakuacja", evidence={"population": ev["population"]},
            dedup=f"ewak:{iid}:{data['sig']}", ttl_min=45)
        if p:
            out.append(p)
    # 3. terminy ewakuacji (punkt wyzwalający)
    for t in data.get("triggers") or []:
        if t["left_min"] <= TRIGGER_WARN_MIN:
            when = "termin wg modelu już minął — decyzja natychmiast" if t["left_min"] <= 0 else \
                f"decyzja najpóźniej za {t['left_min']} min"
            p = proposals.create("ewakuacja_termin", {"incident_id": iid, **{k: t[k] for k in ("place", "pop", "latest", "fire_at", "left_min", "clearance_min", "shelter", "lon", "lat")}},
                                 (f"{t['place']} leży przy miejscu pożaru (model poglądowy, bez działań gaśniczych); " if t["fire_min"] < 10 else
                                  f"Ogień (model poglądowy, bez działań gaśniczych) może dojść do: {t['place']} ok. {round(t['fire_min'])} min od zgłoszenia; ")
                                 + f"ewakuacja ok. {t['clearance_min'][0]}–{t['clearance_min'][1]} min + zapas "
                                 f"{evacuation_margin()} min (założenie) → {when}.",
                                 incident_id=iid, source="ewakuacja", evidence={"fire_min": t["fire_min"]},
                                 dedup=f"termin:{iid}:{t['place']}", ttl_min=30)   # jedna decyzja na miejscowość
            if p:
                out.append(p)
    # 4. miejsca SD i PPS
    for kind, fk, label in (("sd", "sd", "miejsce_sd"), ("pps", "pps", "miejsce_pps")):
        opts = (data.get("sites") or {}).get(kind) or []
        if not opts or _has_feature(iid, fk) or _pending(iid, label):
            continue
        if kind == "pps" and not data["approach"]["routes"]:
            continue
        p = proposals.create(label, {"incident_id": iid, "option": 1, "options": opts, "sig": data["sig"]},
                             "Warianty z oceną: " + " | ".join(f"{o['rank']}. " + "; ".join(o["why"][:3]) for o in opts),
                             incident_id=iid, source="dowodzenie",
                             evidence={"weights": data["sites"]["weights"][kind],
                                       "sources": [{"zrodlo": "plan terenowy (graf drogowy OSM, rzeźba DEM, wiatr, strefy)",
                                                    "rekord": f"wariant {o['rank']}", "wartosc": "; ".join(o["why"][:3]),
                                                    "metoda": "ocena miejsca wg wag"} for o in opts[:3]]},
                             dedup=f"{label}:{iid}:{data['sig']}", ttl_min=45)
        if p:
            out.append(p)
    return out


def via(streets: list[dict], n: int = 3) -> list[str]:
    """Najważniejsze nazwane ulice / drogi trasy: `n` najdłuższych (≥ 200 m, suma odcinków o tej nazwie), w kolejności przejazdu."""
    tot: dict[str, float] = {}
    for s in streets:
        if s.get("named", True) and s["m"] >= 200:
            tot[s["name"]] = tot.get(s["name"], 0.0) + s["m"]
    top = set(sorted(tot, key=lambda k: -tot[k])[:n])
    return [k for k in tot if k in top] or ["drogami lokalnymi"]


def _pending(iid: int, kind: str) -> bool:
    return bool(db.query_rows("SELECT 1 FROM ai_proposal WHERE incident_id = %s AND kind = %s AND status = 'oczekuje'",
                              (iid, kind)))


def evacuation_margin() -> int:
    from .evacuation import ASSUME
    return int(ASSUME["margin_min"])


def _hhmm(iso: str) -> str:
    """Godzina czasu lokalnego (Europe/Warsaw) z ISO."""
    from zoneinfo import ZoneInfo
    try:
        return datetime.fromisoformat(iso).astimezone(ZoneInfo("Europe/Warsaw")).strftime("%H:%M")
    except (TypeError, ValueError):
        return str(iso)[11:16]


def tactical_spread_kinds() -> set[str]:
    from ..tactical import SPREAD_KINDS
    return SPREAD_KINDS


def _has_feature(iid: int, kind: str) -> bool:
    return bool(db.query_rows("SELECT 1 FROM op_feature WHERE incident_id = %s AND kind = %s AND removed_at IS NULL",
                              (iid, kind)))


def _open(iid: int) -> str | None:
    r = db.query_rows("SELECT status FROM op_incident WHERE id = %s", (iid,))
    return None if r and r[0]["status"] != "zakończone" else "zdarzenie zakończone"


def _p_trasa_check(p):
    if why := _open(p["incident_id"]):
        return why
    d = db.query_rows("SELECT status FROM op_dispatch WHERE incident_id = %s AND unit_id = %s", (p["incident_id"], p["unit_id"]))
    return None if d and d[0]["status"] in ("zadysponowany", "w drodze") else "zastęp już nie jest w drodze"


def _p_trasa_exec(p, user, tag):
    from .. import tactical
    tactical.add_feature(p["incident_id"], user, "trasa", p["geometry"], f"trasa: {p['unit_name']}",
                         {"unit_id": p["unit_id"], "eta_min": p["eta_min"]})
    live.add_log(p["incident_id"], user, f"Zmiana trasy {p['unit_name']}: {', '.join(p['via'])} (ok. {p['eta_min']:.0f} min) — "
                 f"powód: {p['reason']}{tag}", "dysponowanie", {"unit_id": p["unit_id"], "route": True})


def _p_ewak_check(p):
    if why := _open(p["incident_id"]):
        return why
    return "plan ewakuacji już przyjęty" if _has_feature(p["incident_id"], "zbiorka") else None


def _p_ewak_exec(p, user, tag):
    from .. import tactical
    iid = p["incident_id"]
    for g in p["groups"]:
        s = g["shelter"]
        nm = s.get("name") or s["label"]
        tactical.add_feature(iid, user, "zbiorka", {"type": "Point", "coordinates": [s["lon"], s["lat"]]},
                             f"zbiórka: {nm}", {"capacity": s["capacity"], "pop": g["pop"]})
        tactical.add_feature(iid, user, "ewakuacja", g["route"], f"ewakuacja → {nm}",
                             {"pop": g["pop"], "clearance_min": g["clearance_min"]})
    live.add_log(iid, user, f"Plan ewakuacji ({p['zone_label']}): ok. {p['population']} os., miejsca zbiórki: "
                 + "; ".join((g["shelter"].get("name") or g["shelter"]["label"]) for g in p["groups"])
                 + f"; szacunek {p['clearance_min'][0]}–{p['clearance_min'][1]} min{tag}", "uwaga", {"evacuation_plan": True})


def _p_termin_check(p):
    return _open(p["incident_id"])


def _p_termin_exec(p, user, tag):
    live.add_log(p["incident_id"], user, f"Decyzja: ewakuacja {p['place']} (ok. {p['pop']} os.) do: {p['shelter']}; "
                 f"termin wg modelu {_hhmm(p['latest'])}{tag}", "uwaga", {"evac_place": p["place"]})


def _p_site_check(kind):
    def f(p):
        if why := _open(p["incident_id"]):
            return why
        return f"{kind.upper()} już wyznaczone" if _has_feature(p["incident_id"], kind) else None
    return f


def _p_site_exec(kind, label):
    def f(p, user, tag):
        from .. import tactical
        try:
            k = max(1, min(len(p["options"]), int(p.get("option") or 1)))
        except (TypeError, ValueError):
            k = 1
        o = p["options"][k - 1]
        tactical.add_feature(p["incident_id"], user, kind, {"type": "Point", "coordinates": [o["lon"], o["lat"]]},
                             f"{label} (wariant {k})", {"why": o["why"], "score": o["score"]})
        live.add_log(p["incident_id"], user, f"{label}: wariant {k} — " + "; ".join(o["why"][:4]) + tag, "uwaga",
                     {kind: [o["lon"], o["lat"]]})
    return f


def _validate(p):
    return p


_REG = False


def _register() -> None:
    global _REG
    if _REG:
        return
    from ..ai import proposals
    proposals.register("trasa", "zmiana trasy zastępu", check=_p_trasa_check,
                       title=lambda p: f"Zmień trasę: {p['unit_name']} — przez {', '.join(p['via'][:2])} (ok. {p['eta_min']:.0f} min)",
                       validate=_validate, execute=_p_trasa_exec)
    proposals.register("plan_ewakuacji", "plan ewakuacji", check=_p_ewak_check,
                       title=lambda p: f"Plan ewakuacji: ok. {p['population']} os. → " + ", ".join(
                           (g["shelter"].get("name") or g["shelter"]["label"]) for g in p["groups"]),
                       validate=_validate, execute=_p_ewak_exec)
    proposals.register("ewakuacja_termin", "termin ewakuacji (punkt wyzwalający)", check=_p_termin_check,
                       title=lambda p: (f"Ewakuuj {p['place']} teraz — termin wg modelu minął (ok. {p['pop']} os.)" if p["left_min"] <= 0
                                        else f"Ewakuuj {p['place']} — decyzja najpóźniej za {p['left_min']} min (ok. {p['pop']} os.)"),
                       validate=_validate, execute=_p_termin_exec)
    proposals.register("miejsce_sd", "miejsce stanowiska dowodzenia", check=_p_site_check("sd"),
                       title=lambda p: f"Stanowisko dowodzenia: wariant {p.get('option', 1)} z {len(p['options'])} — "
                                       + "; ".join(p["options"][0]["why"][:2]),
                       validate=_validate, execute=_p_site_exec("sd", "Stanowisko dowodzenia"), editable=("option",))
    proposals.register("miejsce_pps", "miejsce punktu przyjęcia sił", check=_p_site_check("pps"),
                       title=lambda p: f"PPS: wariant {p.get('option', 1)} z {len(p['options'])} — "
                                       + "; ".join(p["options"][0]["why"][:2]),
                       validate=_validate, execute=_p_site_exec("pps", "PPS"), editable=("option",))
    _REG = True
