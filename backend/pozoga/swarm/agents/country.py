"""Koordynator krajowy (szczebel KCKRiOL): zadania dla SK KW z rekomendacji Delty (72 h) i dobowy raport krajowy —
samodzielnie (czynności niskiego ryzyka: zadanie i meldunek w strumieniu zespołu obszaru KW, z „Cofnij”).

Reguła zadań (jawna): rekomendacja Delty o poziomie ≥ wysoki (3) i statusie „nowa” → jedno zadanie na województwo
i rodzaj zagrożenia na dobę: „podnieś gotowość / przygotuj siły”, z listą komend, ludnością w strefie i działaniami
z rekomendacji. Moduły krajowe, pomoc międzynarodowa i dysponowanie spoza województwa — zawsze decyzja człowieka.
Agent czyta stan bieżący Delty (nie dotyczy ćwiczeń); działa co godzinę.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

from .. import blackboard as B
from ..agent import Agent, register

log = logging.getLogger(__name__)
EVERY_MIN = 60
MIN_LEVEL = 3


def tasks(recs: list[dict]) -> list[dict]:
    """Zadania dla KW: grupowanie rekomendacji (poziom ≥ 3, nowe) po województwie i zagrożeniu."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in recs:
        if int(r.get("level") or 0) < MIN_LEVEL or r.get("status", "nowa") != "nowa" or not r.get("woj_id"):
            continue
        groups.setdefault((r["woj_id"], r["hazard"]), []).append(r)
    out = []
    for (woj, hz), rs in sorted(groups.items(), key=lambda g: -max(int(x["level"]) for x in g[1])):
        rs = sorted(rs, key=lambda x: -float(x.get("priority") or 0))
        top = rs[0]
        kps = [x.get("area_name") or x["area_id"] for x in rs[:5]]
        people = sum(int(x.get("people") or 0) for x in rs)
        acts = list(dict.fromkeys(a for x in rs for a in (x.get("actions") or [])))[:3]
        out.append({"area_id": woj, "hazard": hz, "level": max(int(x["level"]) for x in rs), "rec_ids": [x["id"] for x in rs],
                    "date": top.get("date"),
                    "text": (f"KCKRiOL → SK KW ({top.get('woj') or woj}): {top.get('hazard_name', hz)} — "
                             f"{top.get('level_name', '')} {top.get('date') or ''}; komendy: {', '.join(kps)}"
                             + (f" i {len(rs) - 5} innych" if len(rs) > 5 else "")
                             + (f"; ludność w strefie ~{people:,}".replace(",", " ") if people else "")
                             + (". Zadanie: " + "; ".join(acts) if acts else ". Zadanie: podnieś gotowość sił")
                             + ". Potwierdź przyjęcie w zespole KW.")})
    return out


def observe(tick: dict) -> int:
    from ...ai import proposals
    from ...api import area as A
    if os.environ.get("POZOGA_SWARM_FETCH", "1") == "0" or os.environ.get("POZOGA_SWARM_COUNTRY", "1") == "0":
        return 0
    if B.get("kraj_takt", area_id="pl"):
        return 0
    now = tick.get("now") or datetime.now(timezone.utc)
    B.put("kraj", "kraj_takt", {"at": now.isoformat()}, area_id="pl", ttl_min=EVERY_MIN)
    try:
        d = A.area("pl")
    except Exception as e:  # noqa: BLE001
        log.info("koordynator krajowy: Delta niedostępna: %s", e)
        return 0
    made = 0
    ts = tasks(d["recommendations"]["top"])
    for t in ts:
        p = proposals.create("zadanie_kw", t, "Rekomendacje Delty ≥ wysoki dla województwa — zadanie dla SK KW "
                             "(reguła jawna w opisie agenta).", area_id=t["area_id"], source="rój",
                             evidence={"hazards": f"{t.get('hazard')} {t.get('date') or ''}".strip(), "issued": d.get("issued")},
                             dedup=f"zkw:{t['area_id']}:{t['hazard']}:{t.get('date')}", ttl_min=6 * 60)
        made += bool(p)
    day = now.strftime("%Y%m%d")
    hz = [h for h in d["hazards"] if h["level"] >= MIN_LEVEL]
    rep = (f"Raport krajowy (AI): zagrożenia ≥ wysoki — " + (", ".join(f"{h['name']} {h['level_name']}" for h in hz) or "brak")
           + f"; zadania dla KW: {len(ts)}" + (f" ({', '.join(sorted({t['area_id'] for t in ts}))})" if ts else "") + ".")
    p = proposals.create("meldunek_zbiorczy", {"area_id": "pl", "text": rep}, "Dobowy raport krajowy z Delty.",
                         area_id="pl", source="rój", evidence={"hazards": [h["name"] for h in hz] or "brak ≥ wysoki",
                                                               "issued": d.get("issued")}, dedup=f"rkr:{day}", ttl_min=24 * 60)
    return made + bool(p)


# ------------------------------------------------------------------ czynność „zadanie dla KW” (niskie ryzyko)
def _p_check(p: dict) -> str | None:
    return None


def _p_validate(p: dict) -> dict:
    if not p.get("area_id") or not p.get("text"):
        raise ValueError("zadanie wymaga województwa i treści")
    return p


def _p_title(p: dict) -> str:
    return p["text"][:160]


def _p_execute(p: dict, user, tag: str) -> None:
    from ... import team
    team.emit("zadanie", p["text"] + tag, p["area_id"], "reco", (p.get("rec_ids") or [None])[0], user)


def _register() -> None:
    from ...ai import proposals
    proposals.register("zadanie_kw", "zadanie dla SK KW (z kraju)", check=_p_check, title=_p_title,
                       validate=_p_validate, execute=_p_execute)


_register()
register(Agent("kraj", "Koordynator krajowy", "Zadania dla SK KW z rekomendacji Delty (≥ wysoki) i dobowy raport "
               "krajowy; moduły krajowe i pomoc spoza województwa — decyzja człowieka.", "globe", "area", 85, observe,
               kinds=("zadanie_kw", "meldunek_zbiorczy")))
