"""API asystenta AI: czat (strumień SSE), propozycje do akceptacji, szkic meldunku, streszczenie zmiany."""
from __future__ import annotations

import json
import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import auth, live
from ..ai import observer, proposals, providers, reports, store, team_ai, tools
from . import area as area_api
from .auth import require, require_area
from .live import HOOKS, _inc, _write

router = APIRouter(prefix="/api/ai")
if reports.on_log not in HOOKS:
    HOOKS.append(reports.on_log)


def _reader() -> dict | None:
    """Czat i odczyt: zalogowany z uprawnieniem `ai` (przy POZOGA_AUTH=0 — każdy)."""
    if not auth.enabled():
        return None
    return require("ai")


@router.get("/meta")
def meta():
    u = _reader()
    out = providers.status()
    out["kinds"] = proposals.KINDS
    if u is None or u["role"] == "admin":
        out["usage_today"] = store.stats(1)
    return out


class ChatIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    incident_id: int | None = None
    area_id: str | None = Field(None, max_length=40)
    conversation_id: int | None = None


def _sse(ev: dict) -> str:
    return f"event: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"


@router.post("/chat")
def chat(body: ChatIn):
    u = _reader()
    aid = body.area_id or (u or {}).get("area_id") or "pl"
    require_area(u, aid)
    try:
        area_api.unit(aid)
    except HTTPException:
        aid = (u or {}).get("area_id") or "pl"
    if body.incident_id:
        _inc(body.incident_id, u)
    conv = store.conversation(u, body.conversation_id, body.incident_id, aid)
    hist = store.history(conv)
    store.add_message(conv, "user", body.text, {"incident_id": body.incident_id})
    ctx = tools.Ctx(user=u, area_id=aid, incident_id=body.incident_id)

    def gen():
        yield _sse({"type": "start", "conversation_id": conv})
        parts, links, props, tools_used, prov = [], [], [], [], "offline"
        t0 = time.time()
        try:
            for ev in providers.chat(ctx, body.text, hist):
                if ev["type"] == "text":
                    parts.append(ev["text"])
                elif ev["type"] == "link":
                    links.append(ev)
                elif ev["type"] == "proposal":
                    props.append(ev)
                elif ev["type"] == "tool":
                    tools_used.append(ev["name"])
                elif ev["type"] == "done":
                    prov = ev["provider"]
                    ev = {**ev, "ms": int((time.time() - t0) * 1000)}
                yield _sse(ev)
        except Exception as e:  # noqa: BLE001
            yield _sse({"type": "error", "text": f"Błąd asystenta: {str(e)[:200]}"})
        finally:
            if parts:
                store.add_message(conv, "assistant", "".join(parts),
                                  {"links": links, "proposals": props, "tools": tools_used, "provider": prov})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/conversations/{cid}")
def conversation(cid: int):
    u = _reader()
    store.ensure()
    from .. import db
    r = db.query_rows("SELECT * FROM ai_conversation WHERE id = %s", (cid,))
    if not r or (u is not None and r[0]["user_id"] != u["id"]):
        raise HTTPException(404, "Nie ma takiej rozmowy")
    return {"id": cid, "incident_id": r[0]["incident_id"], "area_id": r[0]["area_id"], "messages": store.history(cid, 60)}


# ------------------------------------------------------------------ propozycje
@router.get("/proposals")
def list_proposals(incident_id: int | None = None, decided: bool = False, limit: int = 50):
    u = _reader()
    if incident_id:
        _inc(incident_id, u)
    return proposals.pending(u, area_api.ancestors, incident_id, decided, min(limit, 200))


class DecideIn(BaseModel):
    accept: bool
    note: str | None = Field(None, max_length=500)
    unit_id: str | None = Field(None, max_length=60)
    text: str | None = Field(None, max_length=2000)
    option: int | None = Field(None, ge=1, le=5)        # wariant (miejsce SD / PPS)
    selected: list[int] | None = Field(None, max_length=60)   # wiersze planu sił do wykonania


@router.post("/proposals/{pid}/decide")
def decide(pid: int, body: DecideIn):
    u = _write("live")
    try:
        p = proposals.get(pid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    require_area(u, p["area_id"])
    if p["incident_id"]:
        _inc(p["incident_id"], u, write=True)
    try:
        return proposals.decide(pid, u, body.accept, body.note,
                                {k: v for k, v in (("unit_id", body.unit_id), ("text", body.text), ("option", body.option),
                                                     ("selected", body.selected)) if v or isinstance(v, list)})
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


class BatchIn(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=100)
    accept: bool = True
    note: str | None = Field(None, max_length=500)


@router.post("/proposals/decide-batch")
def decide_batch(body: BatchIn):
    """Decyzja pakietem („Przyjmij 12 przydziałów”): każda propozycja osobno, z osobnym wpisem w dzienniku zmian;
    nieaktualne lub spoza obszaru są pomijane z powodem."""
    u = _write("live")
    done, skipped = [], []
    for pid in body.ids:
        try:
            p = proposals.get(pid)
            require_area(u, p["area_id"])
            if p["incident_id"]:
                _inc(p["incident_id"], u, write=True)
            done.append(proposals.decide(pid, u, body.accept, body.note))
        except HTTPException as e:
            skipped.append({"id": pid, "why": e.detail})
        except (LookupError, ValueError) as e:
            skipped.append({"id": pid, "why": str(e)})
    return {"done": done, "skipped": skipped}


class ProposeIn(BaseModel):
    rodzaj: str
    zdarzenie_id: int | None = None
    jednostka_id: str | None = Field(None, max_length=60)
    wartosc: str | None = Field(None, max_length=2000)
    uzasadnienie: str = Field(..., min_length=3, max_length=1500)
    podstawa: list[dict] | None = Field(None, max_length=30,
                                        description="rekordy danych: {zrodlo, rekord, czas, wartosc, metoda} — bez nich propozycja agenta jest odrzucana")


@router.post("/proposals")
def propose(body: ProposeIn):
    """Propozycja z zewnętrznego agenta (konto z rolą `asystent` — tylko propozycje) albo od człowieka z uprawnieniem."""
    u = require("propose") if auth.enabled() and auth.current() and auth.current()["role"] == "asystent" else _write("live")
    ctx = tools.Ctx(user=u, area_id=(u or {}).get("area_id") or "pl", source="agent" if (u or {}).get("role") == "asystent" else "człowiek")
    ctx.basis = body.podstawa or []
    out, err = tools.run(ctx, "zaproponuj", body.model_dump(exclude={"podstawa"}))
    d = json.loads(out)
    if err:
        raise HTTPException(400, d.get("blad") or "błąd propozycji")
    if not d.get("utworzono"):
        raise HTTPException(409, d.get("powod"))
    return proposals.get(d["id"])


# ------------------------------------------------------------------ meldunki i dyżur
@router.post("/incidents/{iid}/draft")
def draft(iid: int):
    u = _reader()
    _inc(iid, u)
    return reports.draft_report(iid, u)


class ParseIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


@router.post("/incidents/{iid}/parse")
def parse(iid: int, body: ParseIn):
    """Podgląd odczytu meldunku (bez zapisu)."""
    u = _reader()
    _inc(iid, u)
    return reports.parse(body.text, live.dispatches(iid), u)


@router.get("/handover/{area_id}")
def handover(area_id: str):
    u = _reader()
    require_area(u, area_id)
    return team_ai.handover_summary(area_id, u, area_api.ancestors)


@router.post("/observer/run")
def observer_run():
    """Jeden przebieg obserwatora na żądanie (administrator / dyżurny)."""
    _write("live")
    return observer.run()
