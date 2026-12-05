"""Propozycje AI do akceptacji człowieka — albo czynności wykonane przez AI samodzielnie, z „Cofnij” (etap I).

Autonomia (`ai.autonomy`, `swarm.agent.may_auto`): agent roju z poziomem „auto” wykonuje sam czynności odwracalne
(pakiet startowy: siły, strefa wstępna, SD/PPS, trasy), z rejestrem skutków, oknem potwierdzenia i „Cofnij”;
czynności nieodwracalne (ewakuacja ludności, komunikaty, zamknięcie zdarzenia) zawsze czekają na człowieka.

Zasada dla propozycji: Przyjęcie wykonuje działanie istniejącą ścieżką (live.dispatch, live.dispatch_status,
live.set_status, live.add_log, team.emit) jako zatwierdzający człowiek, z jego uprawnieniem i obszarem — a dziennik
zmian zapisuje „zaproponowało AI, zatwierdził(a) X”. Propozycja wygasa, gdy sytuacja się zmieni (jednostka zajęta,
etap już zmieniony, zdarzenie zakończone) albo minie jej czas.
"""
from __future__ import annotations

import json
import logging

from .. import auth, db, live, team
from . import store

KINDS = {"dysponowanie": "zadysponowanie zastępu", "etap": "etap zastępu", "status_zdarzenia": "status zdarzenia",
         "wpis": "wpis do osi czasu", "komunikat": "komunikat do zespołu", "przypomnienie": "przypomnienie"}
STATUS = ("oczekuje", "przyjęta", "odrzucona", "wygasła", "cofnięta")
STAGES = ["zadysponowany", "w drodze", "na miejscu", "powrót", "zakończony"]
PREV_STAGE = {"w drodze": "zadysponowany", "na miejscu": "w drodze", "powrót": "na miejscu", "zakończony": "powrót"}
MAX_PER_INCIDENT = 6
# rodzaje dopisywane przez inne moduły (kolejka zgłoszeń, siły w akcji): kind → {label, check, title, validate, execute}
# check(p) → powód wygaśnięcia | None; title(p) → str; validate(p) → p; execute(p, user, tag) → None
EXT: dict[str, dict] = {}
log = logging.getLogger(__name__)


def register(kind: str, label: str, *, check, title, validate, execute, editable: tuple = ()) -> None:
    KINDS[kind] = label
    EXT[kind] = {"check": check, "title": title, "validate": validate, "execute": execute, "editable": editable}


def _iso(r: dict) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}


def _active_dispatch(iid: int, unit_id: str) -> dict | None:
    r = db.query_rows("SELECT status FROM op_dispatch WHERE incident_id = %s AND unit_id = %s", (iid, unit_id))
    return r[0] if r else None


def check(kind: str, p: dict, incident: dict | None) -> str | None:
    """Czy propozycja nadal ma sens — zwraca powód wygaśnięcia albo None."""
    if kind in EXT:
        return EXT[kind]["check"](p)
    if incident is not None and incident["status"] == "zakończone" and kind not in ("komunikat",):
        return "zdarzenie zakończone"
    if kind == "dysponowanie":
        u = db.query_rows("SELECT name, status FROM ops_unit WHERE id = %s", (p.get("unit_id"),))
        if not u:
            return "nieznana jednostka"
        busy = db.query_rows("""SELECT d.incident_id FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id
                                WHERE d.unit_id = %s AND d.status <> 'zakończony' AND i.mode = %s""",
                             (p["unit_id"], incident["mode"]))
        if busy:
            return f"{u[0]['name']} już zadysponowana (#{busy[0]['incident_id']})"
        if incident["mode"] == "real" and u[0]["status"] != "gotowa":
            return f"{u[0]['name']}: status „{u[0]['status']}”"
    elif kind == "etap":
        d = _active_dispatch(incident["id"], p.get("unit_id"))
        if not d or STAGES.index(d["status"]) >= STAGES.index(p.get("stage")):
            return "etap zastępu już się zmienił"
    elif kind == "status_zdarzenia":
        if incident["status"] == p.get("status"):
            return "status już ustawiony"
    return None


def _title(kind: str, p: dict, inc: dict | None) -> str:
    if kind in EXT:
        return EXT[kind]["title"](p)
    tag = f"#{inc['id']} " if inc else ""
    if kind == "dysponowanie":
        u = db.query_rows("SELECT name FROM ops_unit WHERE id = %s", (p["unit_id"],))
        m = p.get("minutes")
        return f"{tag}Zadysponuj: {u[0]['name'] if u else p['unit_id']}" + (f" (dojazd ok. {m:.0f} min)" if m else "")
    if kind == "etap":
        u = db.query_rows("SELECT name FROM ops_unit WHERE id = %s", (p["unit_id"],))
        return f"{tag}{u[0]['name'] if u else p['unit_id']} → {p['stage']}"
    if kind == "status_zdarzenia":
        return f"{tag}Zmień status zdarzenia na „{p['status']}”"
    if kind == "wpis":
        return f"{tag}Dopisz do osi czasu: {p['text'][:90]}"
    if kind == "komunikat":
        return f"Komunikat do zespołu: {p['text'][:90]}"
    return f"{tag}{p.get('text', 'Przypomnienie')[:110]}"


def _validate(kind: str, p: dict, inc: dict | None) -> dict:
    if kind not in KINDS:
        raise ValueError(f"rodzaj propozycji: {', '.join(KINDS)}")
    if kind in EXT:
        return EXT[kind]["validate"](p)
    if kind in ("dysponowanie", "etap", "status_zdarzenia", "wpis", "przypomnienie") and inc is None:
        raise ValueError("propozycja wymaga zdarzenia")
    if kind in ("dysponowanie", "etap") and not p.get("unit_id"):
        raise ValueError("propozycja wymaga jednostki")
    if kind == "etap" and p.get("stage") not in PREV_STAGE:
        raise ValueError(f"etap: {', '.join(PREV_STAGE)}")
    if kind == "status_zdarzenia" and p.get("status") not in live.STATUS:
        raise ValueError(f"status: {', '.join(live.STATUS)}")
    if kind in ("wpis", "komunikat", "przypomnienie") and not (p.get("text") or "").strip():
        raise ValueError("pusty tekst propozycji")
    if kind == "dysponowanie" and inc is not None and p.get("minutes") is None:
        st = db.query_rows("SELECT station_id FROM ops_unit WHERE id = %s", (p["unit_id"],))
        p["minutes"] = live._eta(inc["h3"], st[0]["station_id"]) if st else None
    return p


def create(kind: str, params: dict, reason: str | None = None, *, incident_id: int | None = None,
           area_id: str | None = None, source: str = "chat", evidence: dict | list | None = None, dedup: str | None = None,
           ttl_min: int = 30, provider: str | None = None, emit: bool = True) -> dict | None:
    """Nowa propozycja (albo None, gdy zbędna: duplikat, świeżo odrzucona, nieaktualna, limit na zdarzenie).

    Rój (H1): zapisuje agenta (z `swarm.agent.CURRENT`, poza taktem — właściciela rodzaju), priorytet; przy limicie
    na zdarzenie ważniejsza propozycja wypycha najmniej ważną oczekującą; czynność niskiego ryzyka agenta z poziomem
    „auto” jest wykonywana od razu (z „Cofnij”)."""
    from ..swarm import agent as A
    store.ensure()
    inc = live.get(incident_id) if incident_id else None
    who = A.CURRENT.get() or ("asystent" if source == "chat" else A.KIND_OWNER.get(kind))
    lvl = _level(who, inc, area_id) if who and who != "asystent" else None
    if lvl == "off":
        return _skip(who, kind, "agent wyłączony")
    p = _validate(kind, dict(params or {}), inc)
    if (inc is not None or kind in EXT) and check(kind, p, inc):
        return None
    # kontrakt „Na podstawie” (etap K): bez rekordu danych propozycja nie powstaje
    from . import evidence as EV
    EV.ensure()
    basis = EV.build(kind, p, reason, evidence, source, inc)
    if not basis.ok:
        EV.reject(kind, p, reason, "brak podstawy w danych (evidence)", incident_id, source, who)
        return _skip(who, kind, "brak podstawy w danych")
    if dedup:
        if db.query_rows("""SELECT 1 FROM ai_proposal WHERE dedup = %s AND (status IN ('oczekuje', 'przyjęta')
                            OR decided_at > now() - interval '60 minutes')""", (dedup,)):
            return None
    sig = json.dumps(p, sort_keys=True, ensure_ascii=False, default=str)
    if db.query_rows("""SELECT 1 FROM ai_proposal WHERE status = 'oczekuje' AND kind = %s AND incident_id IS NOT DISTINCT FROM %s
                        AND params = %s::jsonb""", (kind, incident_id, sig)):
        return None
    prio = A.priority(kind)
    title = _title(kind, p, inc)
    # autonomia: tylko agent roju w takcie (nie czat), poziom „auto” (ops odwracalne) albo „auto wpisy” (tylko low),
    # nigdy czynności nieodwracalne; ops dodatkowo przez bezpieczniki (limit, rezerwa KP, pewna lokalizacja)
    auto = bool(A.CURRENT.get() and who != "asystent" and lvl and A.may_auto(kind, p, lvl)
                and (inc is not None or kind in EXT or A.risk(kind, p) == "low"))
    held = None
    if basis.stale:     # nieaktualne dane → nigdy automatycznie; człowiek decyduje, widząc etykietę
        if auto:
            reason = ((reason or "") + f" [AI nie wykonało samo: dane nieaktualne — {'; '.join(basis.stale)}.]").strip()
        auto = False
        basis.labels.append("dane nieaktualne")
    if auto and A.risk(kind, p) == "ops":
        from . import autonomy
        from .team_ai import ai_user
        held = autonomy.safeguard(kind, p, inc, ai_user()["id"])
        if held:
            auto = False
            reason = ((reason or "") + f" [AI nie wykonało samo: {held} — decyzja człowieka.]").strip()
    if incident_id and not auto:
        open_ = db.query_rows("""SELECT id, priority, title FROM ai_proposal WHERE incident_id = %s AND status = 'oczekuje'
                                 ORDER BY priority, at""", (incident_id,))
        if len(open_) >= MAX_PER_INCIDENT:
            if open_[0]["priority"] >= prio:
                return _skip(who, kind, f"limit {MAX_PER_INCIDENT} oczekujących na zdarzenie")
            _expire(open_[0]["id"], f"ustąpiła ważniejszej: {title[:120]}")
    aid = inc["area_id"] if inc else area_id
    r = db.query_rows("""INSERT INTO ai_proposal (incident_id, area_id, kind, title, params, reason, evidence, source, dedup,
                                                  provider, expires_at, agent, priority, basis, labels)
                         VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s, %s, now() + %s * interval '1 minute', %s, %s,
                                 %s::jsonb, %s::jsonb)
                         ON CONFLICT (dedup) WHERE status = 'oczekuje' DO NOTHING RETURNING *""",
                      (incident_id, aid, kind, title, sig, (reason or "")[:1500] or None,
                       json.dumps(evidence, ensure_ascii=False, default=str) if evidence else None, source, dedup,
                       provider, ttl_min, who, prio, json.dumps(basis.records, ensure_ascii=False, default=str),
                       json.dumps(list(dict.fromkeys(basis.labels)), ensure_ascii=False)))
    if not r:
        return None
    out = _out(r[0])
    if auto:
        from .team_ai import ai_user
        try:
            return decide(out["id"], ai_user(), True, auto=True)
        except (ValueError, LookupError) as e:      # nieaktualna w chwili wykonania — zostaje jako wygasła
            log.info("autonomia #%s: %s", out["id"], e)
            _expire(out["id"], f"nie wykonano: {e}"[:300])
            return get(out["id"])
    if emit:
        team.emit("proposal", f"Propozycja AI: {title}", aid, "incident" if incident_id else "proposal",
                  str(incident_id) if incident_id else str(out["id"]))
    return out


def _level(agent: str, inc: dict | None, area_id: str | None = None) -> str:
    from ..swarm import blackboard
    return blackboard.level(agent, inc, None if inc else area_id)


def _skip(agent: str | None, kind: str, why: str) -> None:
    from ..swarm import agent as A
    sk = A.SKIPS.get()
    if sk is not None:
        sk.append({"agent": agent, "kind": kind, "why": why})
    return None


def annotate(pid: int, agent: str, level: str, text: str, ref: int | None = None) -> bool:
    """Uwaga do propozycji (Krytyk). Bez powtórzeń tego samego tekstu. Zwraca True, gdy dopisano."""
    r = db.query_rows("SELECT critique FROM ai_proposal WHERE id = %s", (pid,))
    if not r:
        return False
    cur = r[0]["critique"] or []
    if any(c.get("text") == text for c in cur):
        return False
    cur.append({"agent": agent, "level": level, "text": text, "ref": ref})
    db.execute("UPDATE ai_proposal SET critique = %s::jsonb WHERE id = %s", (json.dumps(cur, ensure_ascii=False), pid))
    return True


def supersede(pid: int, by: int, why: str) -> None:
    db.execute("""UPDATE ai_proposal SET status = 'wygasła', decided_at = now(), decision_note = %s, superseded_by = %s
                  WHERE id = %s AND status = 'oczekuje'""", (why, by, pid))


def undo(pid: int, user: dict | None) -> dict:
    """Cofnięcie czynności wykonanej przez AI samodzielnie. Czynność operacyjna — według rejestru skutków
    (`ai.autonomy.undo_effects`: odwołanie zastępów, usunięcie obiektów mapy, przywrócenie statusów i zgłoszeń);
    wpisy w dzienniku zostają, ale przekreślone (dziennik akcji jest niezmienialny). Status „cofnięta”."""
    from . import autonomy
    pr = get(pid)
    if not pr.get("auto") or pr["status"] != "przyjęta":
        raise ValueError("Cofnąć można tylko czynność wykonaną automatycznie")
    left = autonomy.undo_effects(pr.get("effects") or {}, user, pid) if pr.get("effects") else []
    if pr["incident_id"]:
        db.execute("""UPDATE op_log SET retracted_at = now(), retracted_by = %s
                      WHERE incident_id = %s AND data->>'proposal' = %s AND retracted_at IS NULL""",
                   ((user or {}).get("id"), pr["incident_id"], str(pid)))
    note = f"cofnięte ({auth.signature(user) or 'system'})" + (f"; nie cofnięto: {'; '.join(left)}" if left else "")
    db.execute("UPDATE ai_proposal SET status = 'cofnięta', decision_note = %s WHERE id = %s", (note[:500], pid))
    auth.audit("ai_proposal_undo", "ai_proposal", str(pid), {"title": pr["title"], "agent": pr.get("agent"),
                                                             "effects": pr.get("effects"), "left": left},
               pr["area_id"], user=user)
    if pr.get("effects"):
        team.emit("proposal_decision", f"Cofnięto czynność AI: {pr['title']} ({auth.signature(user) or 'system'})",
                  pr["area_id"], "incident" if pr["incident_id"] else "proposal", str(pr["incident_id"] or pid), user)
    return get(pid)


def _out(r: dict) -> dict:
    from ..swarm import agent as A
    x = _iso(r)
    x["kind_label"] = KINDS.get(r["kind"], r["kind"])
    x["agent_name"] = A.name_of(r.get("agent"))
    x["risk"] = A.risk(r["kind"], r.get("params"))
    if r.get("effects"):
        from . import autonomy
        x["effects_text"] = autonomy.summary(r["effects"])
    x["awaiting_confirm"] = bool(r.get("auto") and r["status"] == "przyjęta" and r.get("confirm_by") and not r.get("confirmed_at"))
    return x


def get(pid: int) -> dict:
    store.ensure()
    r = db.query_rows("""SELECT p.*, u.display_name decided_by_name FROM ai_proposal p LEFT JOIN app_user u ON u.id = p.decided_by
                         WHERE p.id = %s""", (pid,))
    if not r:
        raise LookupError(f"Nie ma propozycji #{pid}")
    return _out(r[0])


def _expire(pid: int, why: str) -> None:
    db.execute("""UPDATE ai_proposal SET status = 'wygasła', decided_at = now(), decision_note = %s
                  WHERE id = %s AND status = 'oczekuje'""", (why, pid))


def refresh() -> int:
    """Wygasza nieaktualne propozycje (czas albo zmiana sytuacji). Zwraca liczbę wygaszonych."""
    store.ensure()
    n = 0
    for r in db.query_rows("SELECT * FROM ai_proposal WHERE status = 'oczekuje'"):
        why = "minął czas" if r["expires_at"] and r["expires_at"] < db.query_rows("SELECT now() t")[0]["t"] else None
        if not why and r["kind"] in EXT:
            why = check(r["kind"], r["params"], None)
        elif not why and r["incident_id"]:
            try:
                why = check(r["kind"], r["params"], live.get(r["incident_id"]))
            except LookupError:
                why = "zdarzenie usunięte"
        if why:
            _expire(r["id"], why)
            n += 1
    return n


def pending(user: dict | None, ancestors, incident_id: int | None = None, include_decided: bool = False,
            limit: int = 50) -> list[dict]:
    refresh()
    where, p = ["true"], []
    if not include_decided:
        where.append("p.status = 'oczekuje'")
    if incident_id:      # plan sił (wiele zdarzeń) widać przy każdym ze swoich zdarzeń
        where.append("(p.incident_id = %s OR (p.incident_id IS NULL AND p.params->'incidents' @> jsonb_build_array(%s::bigint)))")
        p += [incident_id, incident_id]
    rows = db.query_rows(f"""SELECT p.*, u.display_name decided_by_name FROM ai_proposal p
                             LEFT JOIN app_user u ON u.id = p.decided_by WHERE {' AND '.join(where)}
                             ORDER BY (p.status = 'oczekuje') DESC, p.at DESC LIMIT %s""", (*p, limit))
    return [_out(r) for r in rows if user is None or auth.in_area(user["area_id"], r["area_id"], ancestors)]


def decide(pid: int, user: dict | None, accept: bool, note: str | None = None, params: dict | None = None,
           auto: bool = False) -> dict:
    """Decyzja człowieka. Przyjęcie wykonuje działanie (z ewentualną zmianą parametrów — „Zmień”)."""
    pr = get(pid)
    if pr["status"] != "oczekuje":
        raise ValueError(f"Propozycja #{pid} jest już {pr['status']}")
    inc = live.get(pr["incident_id"]) if pr["incident_id"] else None
    who = auth.signature(user) or "system"
    if not accept:
        db.execute("""UPDATE ai_proposal SET status = 'odrzucona', decided_by = %s, decided_at = now(), decision_note = %s
                      WHERE id = %s""", ((user or {}).get("id"), (note or "")[:500] or None, pid))
        team.emit("proposal_decision", f"Odrzucono propozycję AI: {pr['title']} ({who})" + (f" — {note}" if note else ""),
                  pr["area_id"], "incident" if inc else "proposal", str(inc["id"]) if inc else str(pid), user)
        auth.audit("ai_proposal_reject", "ai_proposal", str(pid), {"title": pr["title"], "note": note, "source": pr["source"]},
                   pr["area_id"], user=user)
        return get(pid)
    p = dict(pr["params"])
    if params:
        keys = EXT[pr["kind"]]["editable"] if pr["kind"] in EXT else ("unit_id", "text", "status", "stage")
        p.update({k: v for k, v in params.items() if k in keys and (v or isinstance(v, list))})
        p = _validate(pr["kind"], p, inc)
    why = check(pr["kind"], p, inc) if (inc or pr["kind"] in EXT) else None
    if why:
        _expire(pid, why)
        raise ValueError(f"Propozycja nieaktualna: {why}")
    tag = f" (AI samodzielnie, #{pid} — do potwierdzenia)" if auto else f"z propozycji AI #{pid}"
    k = pr["kind"]
    from ..swarm import agent as A
    ops = auto and A.risk(k, p) == "ops"
    if ops:
        from . import autonomy
        before = autonomy.snapshot()
    if k in EXT:
        EXT[k]["execute"](p, user, tag)
    elif k == "dysponowanie":
        live.dispatch(inc["id"], p["unit_id"], user, note=tag)
    elif k == "etap":
        live.dispatch_status(inc["id"], p["unit_id"], p["stage"], user)
    elif k == "status_zdarzenia":
        live.set_status(inc["id"], p["status"], user, note=tag)
    elif k == "wpis":
        live.add_log(inc["id"], user, p["text"], p.get("log_kind") or "uwaga", {"proposal": pid, "auto": auto or None},
                     author_kind="ai" if auto else "human")
    elif k == "komunikat":
        team.emit("ai", f"{p['text']} ({who}, {tag})", pr["area_id"], "proposal", str(pid), user)
    effects = autonomy.diff(before, (user or {}).get("id")) if ops else None
    db.execute("""UPDATE ai_proposal SET status = 'przyjęta', decided_by = %s, decided_at = now(), decision_note = %s,
                  params = %s::jsonb, auto = %s, effects = %s::jsonb,
                  confirm_by = CASE WHEN %s THEN now() + %s * interval '1 minute' END WHERE id = %s""",
               ((user or {}).get("id"), (note or "")[:500] or None, json.dumps(p, ensure_ascii=False, default=str), auto,
                json.dumps(effects, ensure_ascii=False, default=str) if effects is not None else None, ops,
                autonomy.CONFIRM_MIN if ops else 0, pid))
    if ops:         # czynność operacyjna AI: zespół widzi ją od razu, z „Cofnij” i oknem potwierdzenia
        team.emit("proposal", f"AI wykonało (do potwierdzenia): {pr['title']}", pr["area_id"],
                  "incident" if inc else "proposal", str(inc["id"]) if inc else str(pid))
        auth.audit("ai_autonomous", "ai_proposal", str(pid), {"title": pr["title"], "kind": k, "agent": pr.get("agent"),
                                                              "effects": effects}, pr["area_id"], user=user)
        return get(pid)
    if auto:        # autopilot wpisów: bez powiadomień zespołu — czynność widać w dzienniku i w panelu roju
        return get(pid)
    team.emit("proposal_decision", f"Przyjęto propozycję AI: {pr['title']} ({who})", pr["area_id"],
              "incident" if inc else "proposal", str(inc["id"]) if inc else str(pid), user)
    auth.audit("ai_proposal_accept", "ai_proposal", str(pid),
               {"title": pr["title"], "kind": k, "params": p, "changed": bool(params), "source": pr["source"],
                "proposed_by": "Asystent AI", "approved_by": who}, pr["area_id"], user=user)
    return get(pid)


from .. import calls as _calls  # noqa: E402,F401 — rejestruje rodzaje propozycji kolejki zgłoszeń
from .. import forces_live as _forces  # noqa: E402,F401 — przesunięcia i podmiany zastępów
from .. import dispatch_rules as _wg  # noqa: E402,F401 — dysponowanie wg ramowych wytycznych
from ..swarm.agents import initial as _initial  # noqa: E402,F401 — strefa wstępna (pakiet startowy)
