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


def check_incident(inc: dict, area_rules: bool = True, rules: tuple = (1, 2, 3, 4)) -> list[dict]:
    out: list[dict] = []
    iid = inc["id"]
    disp = live.dispatches(iid)
    active = [d for d in disp if d["status"] != "zakończony"]
    age = _mins("created_at", iid) or 0

    def add(p):
        if p:
            out.append(p)

    # 1. brak dysponowania
    if 1 in rules and not disp and age >= NO_DISPATCH_MIN:
        near = live.nearest_units(inc["lat"], inc["lon"], limit=1, mode=inc["mode"])
        if near:
            u = near[0]
            add(proposals.create(
                "dysponowanie", {"unit_id": u["id"], "minutes": u["minutes"]},
                f"Zgłoszenie od {age:.0f} min bez zadysponowanego zastępu. Najbliższa wolna jednostka: {u['name']}"
                + (f", dojazd ok. {u['minutes']:.0f} min (graf drogowy)." if u["minutes"] else "."),
                incident_id=iid, source="obserwator", evidence={"age_min": round(age, 1)}, dedup=f"nodisp:{iid}"))

    # 2. luka pokrycia po zadysponowaniu PSP
    for d in (active if 2 in rules else []):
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
    if 3 in rules and area_rules and inc.get("area_id"):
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
    if 4 in rules and on and inc["status"] in ("w toku", "opanowane"):
        last = db.query_rows("""SELECT max(id) id, extract(epoch FROM now() - max(at)) / 60 m FROM op_log
                                WHERE incident_id = %s AND author_kind = 'human' AND kind IN ('meldunek', 'zgloszenie')""", (iid,))[0]
        first_on = db.query_rows("""SELECT extract(epoch FROM now() - min(onscene_at)) / 60 m FROM op_dispatch
                                    WHERE incident_id = %s AND onscene_at IS NOT NULL""", (iid,))[0]["m"]
        quiet = min(x for x in (last["m"], first_on) if x is not None) if (last["m"] or first_on) else None
        if quiet is not None and quiet >= QUIET_MIN:
            add(proposals.create(
                "przypomnienie", {"text": f"Brak meldunku z #{iid} od {quiet:.0f} min — poproś KDR o meldunek sytuacyjny."},
                f"Zastępy na miejscu ({len(on)}), ostatni meldunek {quiet:.0f} min temu.", incident_id=iid,
                source="obserwator", evidence={"quiet_min": round(quiet), "last_log": last["id"], "on_scene": len(on)}, dedup=f"quiet:{iid}:{last['id'] or 0}", ttl_min=30))
    return out


def run() -> dict:
    """Jeden takt roju agentów (H1) po wszystkich otwartych zdarzeniach — dawny obserwator to dziś agenci
    Dysponent i Sytuacja, a pozostałe moduły (teren, hazmat, medyk, taktyka, zgłoszenia, siły) też są agentami."""
    from ..swarm import coordinator
    return coordinator.tick()
