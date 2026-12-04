"""Asystent AI w pracy zespołu: odpowiedzi na @AI w wątkach zadań i streszczenie zmiany przy przekazaniu dyżuru.
Asystent pisze z konta systemowego „Asystent AI” (rola `asystent`: tylko komentarze i propozycje, bez logowania)."""
from __future__ import annotations

import logging
import re
import secrets

from .. import auth, db, live, team
from . import proposals, providers, tools

log = logging.getLogger(__name__)
AI_LOGIN = "asystent.ai"
AT_AI = re.compile(r"(?<![\w.])@ai\b", re.I)


def ai_user() -> dict:
    auth.ensure()
    r = db.query_rows("SELECT * FROM app_user WHERE login = %s", (AI_LOGIN,))
    if r:
        return r[0]
    try:
        return auth.create_user(AI_LOGIN, secrets.token_urlsafe(32), "asystent", "Asystent AI", "Pożoga")
    except Exception:  # noqa: BLE001 — równoległe utworzenie
        return db.query_rows("SELECT * FROM app_user WHERE login = %s", (AI_LOGIN,))[0]


def wants_ai(body: str) -> bool:
    return bool(AT_AI.search(body or ""))


def reply_in_thread(reco_id: str, body: str, asker: dict | None) -> dict | None:
    """Odpowiedź asystenta w wątku zadania (wywoływane w tle po komentarzu z @AI)."""
    try:
        rc = team.reco(reco_id)
        q = AT_AI.sub("", body).strip() or "Podsumuj to zadanie i co z niego wynika."
        ctx = tools.Ctx(user=asker, area_id=rc["area_id"] or (asker or {}).get("area_id") or "pl", source="watek")
        text, _ = providers.answer(ctx, f"Wątek zadania „{rc['title']}” ({rc['area_id']}). Pytanie: {q}", "watek")
        if not text:
            return None
        return team.comment(reco_id, ai_user(), text[:1990])
    except Exception as e:  # noqa: BLE001
        log.warning("@AI w wątku %s: %s", reco_id, e)
        return None


def handover_summary(area_id: str, user: dict | None, ancestors) -> dict:
    """Streszczenie zmiany: otwarte akcje, nierozstrzygnięte propozycje, ryzyka na najbliższe 12 h."""
    from ..api import area as area_api
    incs = [i for i in live.list_open(user, ancestors) if auth.in_area(area_id, i["area_id"], ancestors)]
    pend = [p for p in proposals.pending(user, ancestors) if auth.in_area(area_id, p["area_id"], ancestors)]
    lines = ["STRESZCZENIE ZMIANY (przygotowane automatycznie — sprawdź przed przekazaniem)"]
    if incs:
        lines.append(f"Otwarte akcje: {len(incs)}")
        lines += [f"• #{i['id']} {i['title']} — {i['status']}, {i['units_active']} zast." +
                  (" (ćwiczenie)" if i["mode"] == "exercise" else "") for i in incs[:8]]
    else:
        lines.append("Otwarte akcje: brak.")
    if pend:
        lines.append(f"Propozycje AI bez decyzji: {len(pend)}")
        lines += [f"• {p['title']}" for p in pend[:5]]
    try:
        a = area_api.area(area_id)
        risks = [f"{n['name']} — {n['level_name']}" for n in a.get("nowcast") or [] if n["level"] >= 2]
        risks += [f"{h['name']} — {h['level_name']} {h['when']}".strip() for h in a["hazards"]
                  if h["level"] >= 2 and h["when"] in ("dziś", "dzisiaj", "teraz", "jutro", "")]
        lines.append("Ryzyka na najbliższe 12 h: " + ("; ".join(dict.fromkeys(risks)) if risks else "bez istotnych."))
        if a["warnings"]["total"]:
            lines.append("Ostrzeżenia IMGW: " + "; ".join(f"{w['event']} st. {w['level']}" for w in a["warnings"]["items"][:4]) + ".")
        hy = [g for g in a["hydro"]["items"] if g["level"] >= 3]
        if hy:
            lines.append("Wodowskazy ≥ ostrzegawczego: " + ", ".join(f"{g['name']} ({g['river']})" for g in hy[:4]) + ".")
    except Exception as e:  # noqa: BLE001
        log.debug("streszczenie zmiany: %s", e)
    return {"text": "\n".join(lines), "provider": "offline", "incidents": len(incs), "proposals": len(pend)}
