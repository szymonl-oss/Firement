"""Koordynator roju: jeden takt (co minutę — `scheduler.py` / pętla w API przez `ai.observer.run`).

Kolejność: percepcja (Prognosta, Zgłoszenia) → planiści (Dysponent, Optymalizator, Teren, Woda, Hazmat, Medyk,
Taktyka, Siły, Sytuacja) → Krytyk. Każdy agent pracuje we własnym `try` (jeden nie zatrzymuje roju), z podpisem
(`swarm.agent.CURRENT`) i zapisem śladu (`swarm_trace`): czas, ile propozycji, pominięte z powodem, błąd.
Arbitraż (priorytet, wypychanie przy limicie) i autopilot niskiego ryzyka — w `ai.proposals.create`.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone

from .. import db, live
from . import blackboard
from .agent import SKIPS, acting, ordered

log = logging.getLogger(__name__)


def _count(r) -> int:
    if isinstance(r, int):
        return r
    if isinstance(r, list):
        return len([x for x in r if x])
    if isinstance(r, dict):
        return int(r.get("created") or 0)
    return 0


def _trace(tick_at, agent: str, iid: int | None, ms: int, created: int, skipped: list, error: str | None) -> None:
    db.execute("""INSERT INTO swarm_trace (tick_at, agent, incident_id, ms, created, skipped, error)
                  VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)""",
               (tick_at, agent, iid, ms, created, json.dumps(skipped, ensure_ascii=False) if skipped else None,
                (error or "")[:500] or None))


def run_agent(a, ctx_or_none, tick_at, iid: int | None = None) -> int:
    """Uruchom jednego agenta z podpisem i śladem. Zwraca liczbę nowych propozycji."""
    skips: list = []
    tok = SKIPS.set(skips)
    t0 = time.perf_counter()
    err = None
    n = 0
    try:
        with acting(a.id):
            n = _count(a.run(ctx_or_none))
    except Exception as e:  # noqa: BLE001 — jeden agent nie może zatrzymać roju
        err = f"{type(e).__name__}: {e}"
        log.exception("rój — agent %s (#%s): %s", a.id, iid, e)
    finally:
        SKIPS.reset(tok)
    _trace(tick_at, a.id, iid, round((time.perf_counter() - t0) * 1000), n, skips, err)
    return n


def tick(incident_ids: list[int] | None = None, only: set[str] | None = None, now: datetime | None = None) -> dict:
    """Jeden takt roju po otwartych zdarzeniach (albo wskazanych). `only` — tylko wybrani agenci (nagranie ćwiczeń)."""
    from ..ai import proposals, store
    store.ensure()
    now = now or datetime.now(timezone.utc)
    tick_at = datetime.now(timezone.utc)
    expired = proposals.refresh()
    if incident_ids is None:
        rows = db.query_rows("SELECT * FROM op_incident WHERE status <> 'zakończone' ORDER BY id")
    else:
        rows = db.query_rows("SELECT * FROM op_incident WHERE id = ANY(%s) ORDER BY id", (list(incident_ids),))
    incs = [live._row(r) for r in rows]
    ctxs = {i["id"]: blackboard.Ctx(i, now) for i in incs}
    made = 0
    per: dict[str, int] = {}
    for a in ordered():
        if only is not None and a.id not in only:
            continue
        if a.scope == "area":
            if incident_ids is not None and a.id in ("zgloszenia", "sily") and only is None:
                continue        # przeliczenie pojedynczego zdarzenia — bez kolejki i sił całego obszaru
            n = run_agent(a, {"incidents": incs, "ctxs": ctxs, "now": now}, tick_at)
        else:
            n = 0
            for inc in incs:
                if blackboard.level(a.id, inc) == "off":
                    continue
                c = ctxs[inc["id"]]
                c.__dict__.pop("facts", None)       # fakty od agentów wcześniej w tym takcie
                c.__dict__.pop("pending", None)
                n += run_agent(a, c, tick_at, inc["id"])
        per[a.id] = n
        made += n
    if made:
        log.info("rój: %d nowych propozycji %s", made, {k: v for k, v in per.items() if v})
    return {"created": made, "expired": expired, "agents": per, "tick_at": tick_at.isoformat()}


def on_new_incident(iid: int) -> dict | None:
    """Hak `live.CREATE_HOOKS`: natychmiastowy takt roju dla nowego zdarzenia (bez czekania na minutowy takt) —
    agent „Dowodzący wstępny” składa pakiet startowy, pozostali agenci zdarzenia od razu dokładają swoje.
    Wyłączenie: POZOGA_AUTONOMY_ON_CREATE=0 (wtedy pakiet powstaje w najbliższym takcie)."""
    import os
    if os.environ.get("POZOGA_AUTONOMY_ON_CREATE", "1") == "0":
        return None
    # bez agentów wolnych i niepotrzebnych w pierwszych sekundach (ostrzeżenia obszaru, bilans wody po dojeździe) —
    # dołożą swoje w najbliższym takcie minutowym
    ids = {a.id for a in ordered() if a.scope == "incident"} - {"sytuacja", "woda"}
    return tick([iid], only=ids)


# ------------------------------------------------------------------ odczyt (API, panel „Rój”)
def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def status(incident: dict | None = None, area_id: str | None = None, limit: int = 60) -> dict:
    """Agenci (karta, poziom, ostatni takt, „co widzi”), strumień aktywności i fakty — dla zdarzenia albo obszaru."""
    from ..ai import proposals, store
    from .agent import LEVEL_LABEL, name_of
    store.ensure()
    iid = incident["id"] if incident else None
    last = {r["agent"]: r for r in db.query_rows(
        """SELECT DISTINCT ON (agent) agent, tick_at, ms, created, skipped, error FROM swarm_trace
           WHERE (%s::bigint IS NULL OR incident_id = %s OR incident_id IS NULL) ORDER BY agent, id DESC""", (iid, iid))}
    fl = blackboard.facts(iid) if iid else []
    cnt = {r["agent"]: r for r in db.query_rows(
        """SELECT agent, count(*) FILTER (WHERE status = 'oczekuje') pending, count(*) total,
                  count(*) FILTER (WHERE auto) auto FROM ai_proposal
           WHERE (%s::bigint IS NULL OR incident_id = %s) AND at > now() - interval '24 hours' GROUP BY agent""", (iid, iid))}
    agents = []
    for a in ordered():
        lv = blackboard.level(a.id, incident, None if incident else area_id)
        t = last.get(a.id)
        c = cnt.get(a.id) or {}
        sees = [f for f in fl if f["agent"] == a.id]
        agents.append({**a.card(), "level": lv, "level_label": LEVEL_LABEL[lv],
                       "last_tick": _iso(t["tick_at"]) if t else None, "last_ms": t["ms"] if t else None,
                       "last_error": t["error"] if t else None, "pending": c.get("pending", 0), "total": c.get("total", 0),
                       "auto": c.get("auto", 0), "sees": [f.get("value", {}).get("text") for f in sees
                                                          if isinstance(f.get("value"), dict) and f["value"].get("text")]})
    where, p = ["at > now() - interval '24 hours'"], []
    if iid:
        where.append("incident_id = %s")
        p.append(iid)
    elif area_id:
        where.append("area_id = %s")
        p.append(area_id)
    acts = db.query_rows(f"""SELECT * FROM ai_proposal WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT %s""",
                         (*p, limit))
    feed = [{"id": r["id"], "at": _iso(r["at"]), "agent": r["agent"], "agent_name": name_of(r["agent"]), "kind": r["kind"],
             "title": r["title"], "status": r["status"], "auto": r["auto"], "critique": r["critique"],
             "incident_id": r["incident_id"], "kind_label": proposals.KINDS.get(r["kind"], r["kind"])} for r in acts]
    return {"incident_id": iid, "agents": agents, "feed": feed, "facts": fl,
            "levels": LEVEL_LABEL, "note": "Na poziomie „auto” AI wykonuje samo czynności odwracalne (siły, strefy "
                                           "wstępne, SD/PPS, trasy, wpisy) — każda „AI — do potwierdzenia”, z „Cofnij”. "
                                           "Czynności nieodwracalne (ewakuacja ludności, komunikaty, zakończenie) "
                                           "zawsze czekają na człowieka."}
