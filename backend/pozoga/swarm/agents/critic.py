"""Krytyk: ostatni w takcie — sprawdza spójność tego, co zaproponowali inni agenci i co już jest na mapie.

Reguły:
1. SD / PPS / miejsce zbiórki znajdzie się w sektorze z wiatrem po zmianie prognozowanej przez Prognostę (±45°,
   do 1,5 km od zdarzenia — pożar, chemia, CBRNE, gaz) albo w zasięgu ognia za 60 min → uwaga w dzienniku (autopilot)
   i — dla SD / PPS — propozycja `korekta_miejsca` (przeniesienie na wariant z planu terenowego poza zagrożeniem);
2. droga ewakuacji wspólna z trasą dojazdu sił (`evacuation.conflicts`) → uwaga na propozycji planu ewakuacji;
3. ta sama jednostka w dwóch oczekujących propozycjach → uwaga „konflikt” na obu;
4. pojedyncze dysponowanie PSP zostawia komendę bez gotowego zastępu PSP → uwaga (z odesłaniem do planu sił, jeśli jest);
5. propozycja terenowa policzona przy innej sytuacji (inny podpis planu: wiatr, strefy, siły) → wygaszenie
   „nieaktualna”; Teren policzy nową;
6. trasa zastępu w drodze przez obszar, do którego ogień może dojść w ciągu 60 min → uwaga w dzienniku (autopilot);
7. SD / PPS / miejsce zbiórki wewnątrz strefy zagrożenia (także wstępnej z pakietu startowego AI) → jak w regule 1.
Czynności wykonane samodzielnie przez AI podlegają tym samym regułom — Krytyk patrzy na obiekty mapy, nie na autora.
Krytyk nie dysponuje i nie rysuje sam — tylko uwagi, wygaszenie nieaktualnych i propozycje korekty.
"""
from __future__ import annotations

import logging
import math

from ... import db, live, tactical
from ...ai import proposals
from .. import blackboard as B
from ..agent import Agent, register
from .forecast import angle_diff, bearing, compass

log = logging.getLogger(__name__)
WIND_KINDS = {"pozar_budynku", "pozar_lasu", "chemiczne", "cbrne", "co_gaz"}
SECTOR_DEG = 45.0
SECTOR_M = 1500.0
SITE_LABEL = {"sd": "stanowisko dowodzenia", "pps": "punkt przyjęcia sił", "zbiorka": "miejsce zbiórki"}


def _dist_m(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 12_742_000 * math.asin(math.sqrt(a))


def downwind(inc: dict, lon: float, lat: float, wind_from: float) -> bool:
    if _dist_m(inc["lat"], inc["lon"], lat, lon) > SECTOR_M:
        return False
    return angle_diff(bearing(inc["lat"], inc["lon"], lat, lon), (wind_from + 180) % 360) <= SECTOR_DEG


def _in_fire(fire: dict | None, lon: float, lat: float) -> bool:
    if not fire or not fire.get("geometry"):
        return False
    from shapely.geometry import Point, shape
    return shape(fire["geometry"]).buffer(100 / 111_000).contains(Point(lon, lat))


def _hazmat(iid: int) -> bool:
    """Substancja niebezpieczna wpisana przez KDR — wtedy wiatr decyduje o miejscach także przy zdarzeniu drogowym."""
    try:
        from ... import hazmat
        return bool(hazmat.get(iid))
    except Exception:  # noqa: BLE001
        return False


def _in_zone(ctx, lon: float, lat: float) -> str | None:
    """Miejsce wewnątrz strefy zagrożenia na mapie (także wstępnej z pakietu startowego AI)."""
    from shapely.geometry import Point, shape
    pt = Point(lon, lat)
    for z in ctx.features_of("strefa"):
        g = z.get("geom") or {}
        if g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        try:
            if shape(g).contains(pt):
                return "wewnątrz strefy zagrożenia" + (" wstępnej (AI)" if (z.get("props") or {}).get("wstepna") else "") \
                    + (f" „{z['label']}”" if z.get("label") else "")
        except Exception:  # noqa: BLE001
            continue
    return None


def _site_risk(ctx, lon: float, lat: float) -> str | None:
    wind = ctx.fact("wiatr_za_60")
    fire = ctx.fact("ogien_za_60")
    zone = _in_zone(ctx, lon, lat)
    if zone:
        return zone
    if _in_fire(fire, lon, lat):
        return "w zasięgu ognia za 60 min (model poglądowy)"
    if wind and wind.get("significant") and (ctx.inc["kind"] in WIND_KINDS or _hazmat(ctx.iid)):
        now_from, new_from = wind["now"]["from"], wind["t60"]["from"]
        if downwind(ctx.inc, lon, lat, new_from) and not downwind(ctx.inc, lon, lat, now_from):
            return (f"w sektorze z wiatrem po zmianie (za ok. {wind['eta_min']} min wiatr z {compass(new_from)}, "
                    f"{wind['t60']['kmh']} km/h)")
    return None


def _rule_sites(ctx) -> int:
    n = 0
    plan = ctx.terrain or {}
    for f in [*ctx.features_of("sd"), *ctx.features_of("pps"), *ctx.features_of("zbiorka")]:
        lon, lat = f["geom"]["coordinates"][:2]
        why = _site_risk(ctx, lon, lat)
        if not why:
            continue
        label = SITE_LABEL[f["kind"]]
        p = proposals.create(
            "wpis", {"text": f"Krytyk: {label}" + (f" „{f['label']}”" if f.get("label") else "") + f" — {why}. "
                             "Rozważ przeniesienie.", "log_kind": "uwaga"},
            "Sprawdzenie obiektów mapy wobec prognozy (Prognosta).", incident_id=ctx.iid, source="rój",
            evidence={"feature": f["id"], "why": why}, dedup=f"kryt:site:{ctx.iid}:{f['id']}:{why[:20]}", ttl_min=60)
        n += bool(p)
        if f["kind"] not in ("sd", "pps"):
            continue
        alt = next((o for o in (plan.get("sites") or {}).get(f["kind"]) or []
                    if not _site_risk(ctx, o["lon"], o["lat"]) and _dist_m(o["lat"], o["lon"], lat, lon) > 100), None)
        if alt is None:
            continue
        p = proposals.create(
            "korekta_miejsca", {"incident_id": ctx.iid, "feature_id": f["id"], "kind": f["kind"], "from_label": f.get("label"),
                                "risk": why, "to": {k: alt[k] for k in ("lon", "lat", "why", "score")}},
            f"{label.capitalize()} {why}. Wariant z planu terenowego poza zagrożeniem: " + "; ".join(alt["why"][:3]) + ".",
            incident_id=ctx.iid, source="rój", evidence={"risk": why, "wind": ctx.fact("wiatr_za_60")},
            dedup=f"kryt:korekta:{ctx.iid}:{f['id']}", ttl_min=30)
        n += bool(p)
    return n


def _units_of(p: dict) -> list[str]:
    q = p["params"] or {}
    if p["kind"] == "dysponowanie_plan":
        rows = q.get("rows") or []
        return [rows[k]["unit_id"] for k in q.get("selected", range(len(rows))) if 0 <= k < len(rows)]
    if q.get("unit_ids"):
        return list(q["unit_ids"])
    return [q["unit_id"]] if q.get("unit_id") else []


def _rule_conflicts(pending: list[dict]) -> int:
    n = 0
    seen: dict[str, list[dict]] = {}
    for p in pending:
        if p["kind"] in ("dysponowanie", "dysponowanie_wg", "dysponowanie_plan", "przesuniecie", "podmiana"):
            for u in _units_of(p):
                seen.setdefault(u, []).append(p)
    names = {r["id"]: r["name"] for r in db.query_rows("SELECT id, name FROM ops_unit WHERE id = ANY(%s)", (list(seen),))} \
        if seen else {}
    for u, ps in seen.items():
        if len({p["id"] for p in ps}) < 2:
            continue
        for p in ps:
            others = [q for q in ps if q["id"] != p["id"]]
            n += proposals.annotate(p["id"], "krytyk", "konflikt",
                                    f"{names.get(u, u)} także w propozycji #{others[0]['id']} ({others[0]['title'][:60]})"
                                    + (" — rozstrzyga plan sił" if any(q["kind"] == "dysponowanie_plan" for q in ps) else ""),
                                    others[0]["id"])
    return n


def _rule_coverage(pending: list[dict]) -> int:
    from .optimizer import _home_kp, _kp_name, _ready_psp
    single = [p for p in pending if p["kind"] in ("dysponowanie", "dysponowanie_wg")]
    if not single:
        return 0
    n = 0
    for p in single:
        units = _units_of(p)
        psp = {r["id"] for r in db.query_rows("SELECT id FROM ops_unit WHERE id = ANY(%s) AND kind = 'PSP'", (units,))}
        if not psp:
            continue
        mode = (db.query_rows("SELECT mode FROM op_incident WHERE id = %s", (p["incident_id"],)) or [{"mode": "real"}])[0]["mode"]
        home = _home_kp(sorted(psp))
        ready = _ready_psp(sorted(set(home.values())), mode, engines=True)
        used: dict[str, int] = {}
        for u in psp:
            if home.get(u):
                used[home[u]] = used.get(home[u], 0) + 1
        empty = [kp for kp, k in used.items() if ready.get(kp, 0) - k <= 0]
        if empty:
            plan = B.get("plan_sil", incident_id=p["incident_id"])
            n += proposals.annotate(p["id"], "krytyk", "ryzyko",
                                    "Po przyjęciu bez gotowego zastępu PSP: " + ", ".join(_kp_name(k) for k in empty)
                                    + (f" — plan sił #{plan['proposal']} uwzględnia rezerwę" if plan else ""),
                                    plan["proposal"] if plan else None)
    return n


def _rule_evac(ctx, pending: list[dict]) -> int:
    ev = (ctx.terrain or {}).get("evacuation") or {}
    n = 0
    for p in pending:
        if p["kind"] != "plan_ewakuacji":
            continue
        for c in ev.get("conflicts") or []:
            n += proposals.annotate(p["id"], "krytyk", "ryzyko", f"Kolizja z dojazdem sił: {c['text']}")
    return n


def _rule_stale(ctx, pending: list[dict]) -> int:
    plan = ctx.terrain or {}
    sig = plan.get("sig")
    if not sig:
        return 0
    n = 0
    for p in pending:
        if p["kind"] in ("plan_ewakuacji", "miejsce_sd", "miejsce_pps") and (p["params"] or {}).get("sig") \
                and p["params"]["sig"] != sig:
            proposals.supersede(p["id"], None, "nieaktualna: zmieniła się sytuacja (wiatr, strefy albo siły) — "
                                               "plan terenowy przeliczony")
            n += 1
    return n


def _rule_routes(ctx) -> int:
    fire = ctx.fact("ogien_za_60")
    if not fire or not fire.get("geometry"):
        return 0
    from shapely.geometry import shape
    zone = shape(fire["geometry"])
    n = 0
    for r in ((ctx.terrain or {}).get("approach") or {}).get("routes") or []:
        if r.get("stage") != "w drodze" or not r.get("geometry") or len(r["geometry"].get("coordinates") or []) < 2:
            continue
        if shape(r["geometry"]).intersects(zone):
            p = proposals.create(
                "wpis", {"text": f"Krytyk: trasa {r.get('unit_name') or r['unit_id']} przechodzi przez obszar, do którego "
                                 "ogień może dojść w ciągu 60 min (model poglądowy) — sprawdź objazd.", "log_kind": "uwaga"},
                "Trasa dojazdu wobec zasięgu ognia za 60 min (Prognosta).", incident_id=ctx.iid, source="rój",
                dedup=f"kryt:trasa:{ctx.iid}:{r['unit_id']}", ttl_min=60)
            n += bool(p)
    return n


def observe(ctx) -> int:
    pending = db.query_rows("""SELECT * FROM ai_proposal WHERE status = 'oczekuje' AND
                               (incident_id = %s OR (incident_id IS NULL AND params->'incidents' @> jsonb_build_array(%s::bigint)))""",
                            (ctx.iid, ctx.iid))
    n = 0
    for rule in (lambda: _rule_stale(ctx, pending), lambda: _rule_sites(ctx), lambda: _rule_conflicts(pending),
                 lambda: _rule_coverage(pending), lambda: _rule_evac(ctx, pending), lambda: _rule_routes(ctx)):
        try:
            n += rule() or 0
        except Exception as e:  # noqa: BLE001 — jedna reguła nie zatrzymuje pozostałych
            log.exception("krytyk #%s: %s", ctx.iid, e)
    return n


# ------------------------------------------------------------------ propozycja „korekta miejsca”
def _k_check(p):
    try:
        inc = live.get(p["incident_id"])
    except LookupError:
        return "zdarzenie usunięte"
    if inc["status"] == "zakończone":
        return "zdarzenie zakończone"
    if not any(f["id"] == p["feature_id"] for f in tactical.features(p["incident_id"])):
        return "obiekt już zmieniony lub usunięty"
    return None


def _k_exec(p, user, tag):
    label = SITE_LABEL.get(p["kind"], p["kind"])
    tactical.remove_feature(p["incident_id"], p["feature_id"], user)
    tactical.add_feature(p["incident_id"], user, p["kind"], {"type": "Point", "coordinates": [p["to"]["lon"], p["to"]["lat"]]},
                         f"{label} (przeniesione)", {"why": p["to"]["why"], "moved_from": p["feature_id"]})
    live.add_log(p["incident_id"], user, f"Przeniesiono {label}: {p['risk']}; nowe miejsce — "
                 + "; ".join(p["to"]["why"][:3]) + (f" ({tag})" if tag else ""), "uwaga", {p["kind"]: [p["to"]["lon"], p["to"]["lat"]]})


proposals.register("korekta_miejsca", "korekta miejsca SD / PPS", check=_k_check,
                   title=lambda p: f"Przenieś {SITE_LABEL.get(p['kind'], p['kind'])}: {p['risk']}",
                   validate=lambda p: p, execute=_k_exec)
register(Agent("krytyk", "Krytyk", "Sprawdza spójność: miejsca SD/PPS wobec prognozy, kolizje ewakuacji z dojazdem, ta sama "
               "jednostka w dwóch propozycjach, puste rejony, nieaktualne propozycje.", "eye", "incident", 90, observe,
               reads=("wiatr_za_60", "ogien_za_60", "plan_sil"), kinds=("korekta_miejsca", "wpis")))
