"""Obserwator akcji: reguły sprawdzane co minutę (worker: scheduler.py; bez workera — pętla w API przy
POZOGA_AI_OBSERVER=api). Każda reguła tworzy PROPOZYCJĘ do decyzji dyżurnego, z deduplikacją:

1. zgłoszenie bez zadysponowanego zastępu po 3 min → najbliższy wolny zastęp z czasem dojazdu;
2. zadysponowanie PSP zostawia rejon stacji bez gotowego zastępu w 15 min → komunikat o luce pokrycia;
3. ostrzeżenie IMGW st. ≥ 2 albo wodowskaz ≥ ostrzegawczego w gminie zdarzenia → wpis do osi czasu;
4. zastępy na miejscu, a brak meldunku od 20 min → przypomnienie.
Propozycje z meldunków („potrzebna drabina”, „opanowany”) tworzy odczyt meldunku (reports.on_log).
"""
from __future__ import annotations

import logging
import os

from .. import db, live, tactical
from . import proposals, store

log = logging.getLogger(__name__)
NO_DISPATCH_MIN = float(os.environ.get("POZOGA_AI_NO_DISPATCH_MIN", "3"))
QUIET_MIN = float(os.environ.get("POZOGA_AI_QUIET_MIN", "20"))
GAP_MIN = float(os.environ.get("POZOGA_AI_GAP_MIN", "15"))


def _mins(sql_ts_expr: str, iid: int) -> float | None:
    r = db.query_rows(f"SELECT extract(epoch FROM now() - ({sql_ts_expr})) / 60 m FROM op_incident WHERE id = %s", (iid,))
    return float(r[0]["m"]) if r and r[0]["m"] is not None else None


def check_incident(inc: dict, area_rules: bool = True) -> list[dict]:
    out: list[dict] = []
    iid = inc["id"]
    disp = live.dispatches(iid)
    active = [d for d in disp if d["status"] != "zakończony"]
    age = _mins("created_at", iid) or 0

    def add(p):
        if p:
            out.append(p)

    # 1. brak dysponowania
    if not disp and age >= NO_DISPATCH_MIN:
        near = live.nearest_units(inc["lat"], inc["lon"], limit=1, mode=inc["mode"])
        if near:
            u = near[0]
            add(proposals.create(
                "dysponowanie", {"unit_id": u["id"], "minutes": u["minutes"]},
                f"Zgłoszenie od {age:.0f} min bez zadysponowanego zastępu. Najbliższa wolna jednostka: {u['name']}"
                + (f", dojazd ok. {u['minutes']:.0f} min (graf drogowy)." if u["minutes"] else "."),
                incident_id=iid, source="obserwator", evidence={"age_min": round(age, 1)}, dedup=f"nodisp:{iid}"))

    # 2. luka pokrycia po zadysponowaniu PSP
    for d in active:
        if d.get("unit_kind") != "PSP" or d["status"] not in ("zadysponowany", "w drodze", "na miejscu"):
            continue
        st = db.query_rows("SELECT ST_Y(geom) lat, ST_X(geom) lon FROM ops_unit WHERE id = %s AND geom IS NOT NULL",
                           (d["unit_id"],))
        if not st:
            continue
        busy = {x["unit_id"] for x in active}
        near = live.nearest_units(st[0]["lat"], st[0]["lon"], limit=1, kind="PSP", exclude=busy, mode=inc["mode"])
        m = near[0]["minutes"] if near else None
        if m is None or m > GAP_MIN:
            txt = (f"Luka pokrycia: rejon {d['unit_name']} bez gotowego zastępu PSP w {GAP_MIN:.0f} min"
                   + (f" (najbliższy: {near[0]['name']}, ok. {m:.0f} min)" if m else "")
                   + ". Rozważ przesunięcie zastępu lub podwyższenie gotowości OSP.")
            add(proposals.create("komunikat", {"text": txt},
                                 f"Zadysponowanie do #{iid} zabrało zastęp PSP z rejonu stacji.", incident_id=None,
                                 area_id=inc["kppsp_id"] or inc["area_id"], source="obserwator",
                                 evidence={"incident": iid, "unit_id": d["unit_id"], "next_min": m},
                                 dedup=f"gap:{iid}:{d['unit_id']}", ttl_min=60))

    # 3. ostrzeżenia i wodowskazy w gminie zdarzenia
    if area_rules and inc.get("area_id"):
        try:
            from ..api import area as area_api
            a = area_api.area(inc["area_id"])
            for w in a["warnings"]["items"]:
                if w["level"] >= 2:
                    add(proposals.create(
                        "wpis", {"text": f"Uwaga: w rejonie zdarzenia obowiązuje ostrzeżenie IMGW „{w['event']}” st. {w['level']}"
                                         + (f" do {w['valid_to']}" if w["valid_to"] else "") + ".", "log_kind": "uwaga"},
                        "Ostrzeżenie dotyczy gminy zdarzenia — warto, by zespół i KDR je znali.", incident_id=iid,
                        source="obserwator", evidence=w, dedup=f"warn:{iid}:{w['event']}:{w['level']}", ttl_min=120))
                    break
            for g in a["hydro"]["items"]:
                if g["level"] >= 3:
                    add(proposals.create(
                        "wpis", {"text": f"Uwaga: wodowskaz {g['name']} ({g['river']}) — "
                                         f"{'stan alarmowy' if g['level'] >= 4 else 'stan ostrzegawczy'}: {g['why']}.",
                                 "log_kind": "uwaga"},
                        "Wodowskaz w rejonie zdarzenia ponad stanem ostrzegawczym.", incident_id=iid, source="obserwator",
                        evidence={k: g[k] for k in ("id", "name", "river", "level", "why")},
                        dedup=f"hydro:{iid}:{g['id']}:{g['level']}", ttl_min=120))
                    break
        except Exception as e:  # noqa: BLE001 — dane obszaru niedostępne
            log.debug("obserwator: obszar %s: %s", inc.get("area_id"), e)

    # 4. cisza meldunkowa
    on = [d for d in active if d["status"] == "na miejscu"]
    if on and inc["status"] in ("w toku", "opanowane"):
        last = db.query_rows("""SELECT max(id) id, extract(epoch FROM now() - max(at)) / 60 m FROM op_log
                                WHERE incident_id = %s AND author_kind = 'human' AND kind IN ('meldunek', 'zgloszenie')""", (iid,))[0]
        first_on = db.query_rows("""SELECT extract(epoch FROM now() - min(onscene_at)) / 60 m FROM op_dispatch
                                    WHERE incident_id = %s AND onscene_at IS NOT NULL""", (iid,))[0]["m"]
        quiet = min(x for x in (last["m"], first_on) if x is not None) if (last["m"] or first_on) else None
        if quiet is not None and quiet >= QUIET_MIN:
            add(proposals.create(
                "przypomnienie", {"text": f"Brak meldunku z #{iid} od {quiet:.0f} min — poproś KDR o meldunek sytuacyjny."},
                f"Zastępy na miejscu ({len(on)}), ostatni meldunek {quiet:.0f} min temu.", incident_id=iid,
                source="obserwator", dedup=f"quiet:{iid}:{last['id'] or 0}", ttl_min=30))
    return out


def run() -> dict:
    """Jeden przebieg obserwatora po wszystkich otwartych zdarzeniach."""
    store.ensure()
    expired = proposals.refresh()
    made = []
    for inc in db.query_rows("SELECT * FROM op_incident WHERE status <> 'zakończone' ORDER BY id"):
        try:
            made += check_incident(live._row(inc))
            made += tactical.check(live._row(inc))
            from .. import dispatch_rules
            made += dispatch_rules.observe(live._row(inc))
            from .. import casualties
            made += casualties.observe(live._row(inc))
            from .. import hazmat
            made += hazmat.observe(live._row(inc))
        except Exception as e:  # noqa: BLE001 — jedno zdarzenie nie może zatrzymać obserwatora
            log.exception("obserwator #%s: %s", inc["id"], e)
        try:    # plan terenowy (trasy, ewakuacja, SD/PPS) — osobno: cięższy, zależy od grafu drogowego
            from ..routing import plan as terrain
            made += terrain.observe(live._row(inc))
        except Exception as e:  # noqa: BLE001
            log.exception("obserwator — plan terenowy #%s: %s", inc["id"], e)
    queue = 0
    try:
        from .. import calls
        queue = calls.observe()["created"]
    except Exception as e:  # noqa: BLE001
        log.exception("obserwator — kolejka zgłoszeń: %s", e)
    try:
        from .. import forces_live
        queue += forces_live.observe()["created"]
    except Exception as e:  # noqa: BLE001
        log.exception("obserwator — siły w akcji: %s", e)
    if made or queue:
        log.info("obserwator: %d nowych propozycji (kolejka: %d)", len(made), queue)
    return {"created": len(made) + queue, "expired": expired}
