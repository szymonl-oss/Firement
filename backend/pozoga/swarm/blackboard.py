"""Wspólna tablica roju: kontekst zdarzenia (budowany raz na takt, czytany przez wszystkich agentów) i fakty.

Fakt = to, co agent wie i czym dzieli się z innymi (`swarm_fact`): Prognosta — „wiatr za 60 min”, „ogień za 60 min”;
Woda — „woda w cysternach na N min”, „potrzebne cysterny”; Optymalizator — „plan sił”. Inni agenci je czytają —
to jest koordynacja roju (wzorzec tablicy), bez bezpośrednich wywołań między agentami.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from functools import cached_property

from .. import db


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


# ------------------------------------------------------------------ fakty
def put(agent: str, key: str, value, *, incident_id: int | None = None, area_id: str | None = None,
        ttl_min: float = 30, now: datetime | None = None) -> None:
    from ..ai import store
    store.ensure()
    now = now or datetime.now(timezone.utc)
    db.execute("""INSERT INTO swarm_fact (incident_id, area_id, agent, key, value, at, valid_to)
                  VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
                  ON CONFLICT (coalesce(incident_id, 0), coalesce(area_id, ''), key)
                  DO UPDATE SET agent = EXCLUDED.agent, value = EXCLUDED.value, at = EXCLUDED.at, valid_to = EXCLUDED.valid_to""",
               (incident_id, area_id, agent, key, json.dumps(value, ensure_ascii=False, default=str), now,
                now + timedelta(minutes=ttl_min)))


def drop(key: str, *, incident_id: int | None = None, area_id: str | None = None) -> None:
    from ..ai import store
    store.ensure()
    db.execute("DELETE FROM swarm_fact WHERE coalesce(incident_id, 0) = %s AND coalesce(area_id, '') = %s AND key = %s",
               (incident_id or 0, area_id or "", key))


def get(key: str, *, incident_id: int | None = None, area_id: str | None = None):
    r = db.query_rows("""SELECT value FROM swarm_fact WHERE coalesce(incident_id, 0) = %s AND coalesce(area_id, '') = %s
                         AND key = %s AND (valid_to IS NULL OR valid_to > now())""", (incident_id or 0, area_id or "", key))
    return r[0]["value"] if r else None


def facts(incident_id: int | None = None, area_id: str | None = None) -> list[dict]:
    from ..ai import store
    store.ensure()
    where, p = ["(valid_to IS NULL OR valid_to > now())"], []
    if incident_id is not None:
        where.append("incident_id = %s")
        p.append(incident_id)
    if area_id is not None:
        where.append("area_id = %s")
        p.append(area_id)
    rows = db.query_rows(f"SELECT * FROM swarm_fact WHERE {' AND '.join(where)} ORDER BY at DESC", tuple(p))
    return [{k: _iso(v) for k, v in r.items()} for r in rows]


# ------------------------------------------------------------------ autonomia
def scopes(incident: dict | None = None, area_id: str | None = None) -> list[str]:
    """Zakresy poziomu od najwęższego: zdarzenie → gmina → KP → województwo → kraj → globalnie."""
    out: list[str] = []
    if incident:
        out.append(f"incident:{incident['id']}")
        for a in (incident.get("area_id"), incident.get("kppsp_id"), incident.get("woj_id")):
            if a and f"area:{a}" not in out:
                out.append(f"area:{a}")
    elif area_id and area_id != "pl":
        out.append(f"area:{area_id}")
        try:
            from ..api import area as area_api
            out += [f"area:{a}" for a in area_api.ancestors(area_id) if f"area:{a}" not in out]
        except Exception:  # noqa: BLE001 — bez hierarchii (testy, brak danych) zostaje sam obszar
            pass
    return out + ["area:pl", "global"]


def default_level(incident: dict | None = None) -> str:
    """Domyślnie „auto” (wybór użytkownika: autonomia z oknem Cofnij). W stanie rzeczywistym — POZOGA_AUTONOMY_REAL,
    ogólnie — POZOGA_AUTONOMY_DEFAULT (np. „auto_low” — stary autopilot: sam tylko wpisy)."""
    import os
    ok = ("auto", "auto_low", "propose", "off")
    base = os.environ.get("POZOGA_AUTONOMY_DEFAULT", "auto")
    base = base if base in ok else "auto"
    if incident and incident.get("mode") == "real":
        v = os.environ.get("POZOGA_AUTONOMY_REAL", base)
        return v if v in ok else base
    return base


def level_info(agent: str, incident: dict | None = None, area_id: str | None = None) -> dict:
    """Poziom agenta z dziedziczeniem: pierwszy ustawiony zakres od najwęższego. Zwraca {level, scope}."""
    from ..ai import store
    store.ensure()
    sc = scopes(incident, area_id)
    rows = {(r["scope"], r["agent"]): r["level"] for r in db.query_rows(
        "SELECT scope, agent, level FROM swarm_autonomy WHERE agent = ANY(%s) AND scope = ANY(%s)", ([agent, "*"], sc))}
    for s_ in sc:            # w tym samym zakresie wpis dla agenta ma pierwszeństwo przed „*” (wszyscy agenci)
        for who in (agent, "*"):
            if (s_, who) in rows:
                return {"level": rows[(s_, who)], "scope": s_}
    return {"level": default_level(incident), "scope": None}


def level(agent: str, incident: dict | None = None, area_id: str | None = None) -> str:
    """Poziom agenta: zdarzenie → gmina → KP → KW → kraj → globalnie → domyślny (patrz `default_level`).
    Agent „*” = wszyscy agenci w danym zakresie (np. dyżurny KP obniża autonomię całej komendy)."""
    return level_info(agent, incident, area_id)["level"]


def set_level(agent: str, lvl: str, scope: str, user: dict | None = None) -> None:
    """Poziom dla agenta (albo „*” — wszyscy) w zakresie: incident:ID, area:ID albo global. `lvl` = „inherit”
    usuwa ustawienie — wraca dziedziczenie z zakresu nadrzędnego."""
    from ..ai import store
    from .agent import LEVELS
    store.ensure()
    if lvl == "inherit":
        db.execute("DELETE FROM swarm_autonomy WHERE scope = %s AND agent = %s", (scope, agent))
        return
    if lvl not in LEVELS:
        raise ValueError(f"poziom: {', '.join(LEVELS)}, inherit")
    db.execute("""INSERT INTO swarm_autonomy (scope, agent, level, by_user) VALUES (%s, %s, %s, %s)
                  ON CONFLICT (scope, agent) DO UPDATE SET level = EXCLUDED.level, by_user = EXCLUDED.by_user, at = now()""",
               (scope, agent, lvl, (user or {}).get("id")))


# ------------------------------------------------------------------ kontekst zdarzenia
class Ctx:
    """Obraz zdarzenia na jeden takt. Właściwości liczone leniwie i raz — wspólne dla wszystkich agentów."""

    def __init__(self, incident: dict, now: datetime | None = None):
        self.inc = incident
        self.iid = incident["id"]
        self.now = now or datetime.now(timezone.utc)

    @cached_property
    def dispatches(self) -> list[dict]:
        from .. import live
        return live.dispatches(self.iid)

    @cached_property
    def active(self) -> list[dict]:
        return [d for d in self.dispatches if d["status"] != "zakończony"]

    @cached_property
    def features(self) -> list[dict]:
        from .. import tactical
        return tactical.features(self.iid)

    def features_of(self, kind: str) -> list[dict]:
        return [f for f in self.features if f.get("kind") == kind]

    @cached_property
    def conditions(self) -> dict:
        from .. import tactical
        try:
            return tactical.conditions(self.inc)
        except Exception:  # noqa: BLE001
            return {}

    @cached_property
    def terrain(self) -> dict | None:
        from ..routing import plan
        try:
            return plan.latest(self.iid)
        except Exception:  # noqa: BLE001
            return None

    @cached_property
    def facts(self) -> dict:
        return {f["key"]: f["value"] for f in facts(self.iid)}

    def fact(self, key: str):
        return self.facts.get(key)

    @cached_property
    def pending(self) -> list[dict]:
        rows = db.query_rows("SELECT * FROM ai_proposal WHERE incident_id = %s AND status = 'oczekuje' ORDER BY id",
                             (self.iid,))
        return rows
