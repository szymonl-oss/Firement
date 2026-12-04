"""Praca zespołowa: komentarze i przydziały zadań, skrzynka (dzwonek), strumień zdarzeń SSE, obecność, Sztab,
przekazanie dyżuru. Zapisy tylko przy kontach (POZOGA_AUTH=1); odczyt działa też bez kont (eksport demo)."""
from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import auth, db, team
from . import area as area_api
from .ops import _guard_write

router = APIRouter(prefix="/api/team")
POLL_S, PING_S = 2.0, 25.0
_presence: dict[int, dict] = {}                       # user_id → {user, n (otwarte strumienie), since}
_lock = asyncio.Lock()


def ancestors(aid: str) -> list[str]:
    return area_api.ancestors(aid)


def _write(perm: str) -> dict:
    u = _guard_write(perm)
    if u is None:
        raise HTTPException(403, "Praca zespołowa wymaga kont (POZOGA_AUTH=1)")
    return u


def _reco_area(reco_id: str, u: dict | None) -> dict:
    try:
        rc = team.reco(reco_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    if u is not None and not auth.in_area(u["area_id"], rc["area_id"], ancestors):
        raise HTTPException(403, "Zadanie spoza obszaru Twojego konta — tylko odczyt")
    return rc


# ------------------------------------------------------------------ zadanie: komentarze i przydział
@router.get("/reco/{reco_id:path}/thread")
def thread(reco_id: str):
    rc = _reco_area(reco_id, None)
    return {"reco_id": reco_id, "comments": team.comments(reco_id), "assignee": team.assignees([reco_id]).get(reco_id),
            "assignable": [{"login": x["login"], "display_name": x["display_name"], "unit": x["unit"], "role": x["role"]}
                           for x in team.assignable(rc["area_id"], ancestors)]}


@router.get("/threads")
def threads(limit: int = 200):
    """Wątki (komentarze + wykonawca) zadań bieżącego wydania z jakąkolwiek aktywnością — do wersji demonstracyjnej."""
    team.ensure()
    ids = [r["id"] for r in db.query_rows(
        """SELECT r.id FROM delta_reco r WHERE r.scenario = '' AND r.issued = (SELECT max(issued) FROM delta_reco WHERE scenario = '')
           AND (EXISTS (SELECT 1 FROM reco_comment c WHERE c.reco_id = r.id) OR EXISTS (SELECT 1 FROM reco_assign a WHERE a.reco_id = r.id))
           ORDER BY r.rank LIMIT %s""", (limit,))]
    asg = team.assignees(ids)
    return {i: {"reco_id": i, "comments": team.comments(i), "assignee": asg.get(i), "assignable": []} for i in ids}


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


@router.post("/reco/{reco_id:path}/comment")
def add_comment(reco_id: str, body: CommentIn, bg: BackgroundTasks):
    u = _write("feedback")
    _reco_area(reco_id, u)
    try:
        out = team.comment(reco_id, u, body.body)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    from ..ai import team_ai
    if team_ai.wants_ai(body.body):          # @AI — odpowiedź asystenta w wątku (w tle)
        bg.add_task(team_ai.reply_in_thread, reco_id, body.body, u)
        out["ai_pending"] = True
    return {**out, "comments": team.comments(reco_id)}


class AssignIn(BaseModel):
    login: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=300)


@router.post("/reco/{reco_id:path}/assign")
def assign(reco_id: str, body: AssignIn):
    u = _write("reco")
    _reco_area(reco_id, u)
    try:
        return {"assignee": team.assign(reco_id, body.login, u, ancestors, body.note) or None}
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


# ------------------------------------------------------------------ skrzynka i zdarzenia
@router.get("/inbox")
def inbox():
    return team.inbox(auth.current(), ancestors)


class SeenIn(BaseModel):
    upto: int = Field(ge=0)


@router.post("/seen")
def seen(body: SeenIn):
    u = auth.current()
    if u is None:
        raise HTTPException(403, "Wymagane konto")
    team.mark_seen(u, body.upto)
    return {"ok": True}


@router.get("/events")
def events(after: int = 0, limit: int = 100, area: str | None = None):
    ev = team.events(auth.current(), ancestors, after=after, limit=min(limit, 500))
    if area and area != "pl":
        ev = [e for e in ev if e["target_user_id"] is not None or e["area_id"] is None
              or auth.in_area(area, e["area_id"], ancestors)]
    return {"events": ev, "last_id": team.last_event_id()}


def _sse(ev: dict) -> str:
    return f"id: {ev['id']}\nevent: team\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"


@router.get("/stream")
async def stream(request: Request, after: int | None = None, once: bool = False):
    """Server-Sent Events: zdarzenia widoczne dla konta (co 2 s z bazy — piszą też worker i harmonogram, czyli inne
    procesy), heartbeat co 25 s, dogonienie po zerwaniu z nagłówka Last-Event-ID. `once` — oddaj zaległe i zakończ."""
    user = auth.current()                                   # kontekst żądania znika przed strumieniowaniem
    last = request.headers.get("last-event-id")
    start = int(last) if last and last.isdigit() else after
    if start is None:
        start = await asyncio.to_thread(team.last_event_id)

    async def gen():
        cur, ping = start, time.monotonic()
        uid = (user or {}).get("id")
        if uid:
            async with _lock:
                p = _presence.setdefault(uid, {"n": 0, "since": time.time()})
                p.update(n=p["n"] + 1, user=auth.public(user), at=time.time())
        try:
            yield f"retry: 3000\nevent: hello\ndata: {json.dumps({'last_id': cur})}\n\n"
            while True:
                evs = await asyncio.to_thread(team.events, user, ancestors, cur, 200)
                for e in evs:
                    yield _sse(e)
                if evs:
                    cur = evs[-1]["id"]
                else:                                       # przesuń kursor za niewidoczne zdarzenia
                    cur = max(cur, await asyncio.to_thread(team.last_event_id)) if not once else cur
                if once:
                    return
                if time.monotonic() - ping > PING_S:
                    ping = time.monotonic()
                    yield ": ping\n\n"
                if await request.is_disconnected():
                    return
                await asyncio.sleep(POLL_S)
        finally:
            if uid:
                async with _lock:
                    p = _presence.get(uid)
                    if p:
                        p["n"] -= 1
                        p["at"] = time.time()
                        if p["n"] <= 0:
                            _presence.pop(uid, None)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/presence")
def presence(area: str = "pl"):
    """Kto ma otwartą aplikację (strumień) — konta, których obszar obejmuje `area` albo leży w nim.
    Liczone w pamięci jednego procesu API (przy kilku procesach — tylko ten, który obsłużył żądanie)."""
    out = []
    for uid, p in list(_presence.items()):
        u = p.get("user") or {}
        ua = u.get("area_id") or "pl"
        if auth.in_area(ua, area, ancestors) or auth.in_area(area, ua, ancestors):
            out.append({**u, "since": p["since"], "streams": p["n"]})
    return {"online": sorted(out, key=lambda x: x.get("display_name") or ""), "single_process": True}


# ------------------------------------------------------------------ Sztab: tablica zadań obszaru
@router.get("/board/{area_id}")
def board(area_id: str):
    issued = db.query_rows("SELECT max(issued) d FROM delta_reco WHERE scenario = ''")[0]["d"]
    rows = area_api.with_status(area_api.scoped_recommendations(area_id, "", issued, limit=300)) if issued else []
    ids = [r["id"] for r in rows]
    asg, cc = team.assignees(ids), team.comment_counts(ids)
    cols: dict[str, list] = defaultdict(list)
    for r in rows:
        a = asg.get(r["id"])
        cols[r["status"]].append({"id": r["id"], "title": r.get("title"), "area_name": r.get("area_name"),
                                  "area_id": r.get("area_id"), "level": r.get("level"), "hazard": r.get("hazard"),
                                  "kind": r.get("kind"), "rank": r.get("rank"), "when": r.get("when"),
                                  "scope_from": r.get("scope_from"), "status": r["status"], "status_info": r.get("status_info"),
                                  "assignee": a and {"login": a["login"], "display_name": a["display_name"], "unit": a["unit"]},
                                  "comments": cc.get(r["id"], 0)})
    return {"area_id": area_id, "issued": issued.isoformat() if issued else None, "columns": cols,
            "counts": {k: len(v) for k, v in cols.items()}}


# ------------------------------------------------------------------ przekazanie dyżuru
@router.get("/handover/{area_id}")
def handover_get(area_id: str, draft: bool = True):
    return {"draft": team.handover_report(area_id, ancestors) if draft else None,
            "handovers": team.handovers(area_id)}


class HandoverIn(BaseModel):
    area_id: str = Field(max_length=40)
    note: str | None = Field(default=None, max_length=2000)


@router.post("/handover")
def handover_post(body: HandoverIn):
    u = _write("reco")
    if not auth.in_area(u["area_id"], body.area_id, ancestors):
        raise HTTPException(403, "Dyżur przekazuje się w obszarze własnego konta")
    return team.handover(body.area_id, u, body.note, ancestors)


class AckIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


@router.post("/handover/{hid}/ack")
def handover_ack(hid: int, body: AckIn):
    u = _write("reco")
    h = db.query_rows("SELECT area_id FROM shift_handover WHERE id = %s", (hid,))
    if not h:
        raise HTTPException(404, "nieznane przekazanie")
    if not auth.in_area(u["area_id"], h[0]["area_id"], ancestors):
        raise HTTPException(403, "Przekazanie spoza obszaru Twojego konta")
    try:
        return team.ack(hid, u, body.note)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
