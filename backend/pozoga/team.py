"""Praca zespołowa: przydział zadań (rekomendacji) do kont, komentarze z wzmiankami @login, strumień zdarzeń
dla obszaru konta (podstawa powiadomień na żywo — SSE w api/team.py), przekazanie dyżuru z potwierdzeniem.

Zasady:
* przydziela dyżurny / administrator z obszaru rekomendacji; wykonawca musi mieć prawo decyzji i obszar obejmujący
  rekomendację (inaczej nie mógłby jej podpisać);
* komentuje dyżurny, administrator i analityk z obszaru; wzmianka trafia do skrzynki adresata;
* zdarzenie widzi adresat (`target_user_id`) albo — bez adresata — każde konto, którego obszar obejmuje obszar zdarzenia;
* każdy zapis trafia też do dziennika zmian (auth.audit, łańcuch sha256).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from . import auth, db

DDL = """
CREATE TABLE IF NOT EXISTS reco_assign (id bigserial PRIMARY KEY, reco_id text NOT NULL, user_id int NOT NULL,
  by_user int, note text, at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS reco_assign_reco ON reco_assign (reco_id, at);
CREATE TABLE IF NOT EXISTS reco_comment (id bigserial PRIMARY KEY, reco_id text NOT NULL, user_id int, body text NOT NULL,
  mentions int[] NOT NULL DEFAULT '{}', at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS reco_comment_reco ON reco_comment (reco_id, at);
CREATE TABLE IF NOT EXISTS team_event (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), kind text NOT NULL,
  area_id text, actor_id int, target_user_id int, ref_type text, ref_id text, text text NOT NULL);
CREATE INDEX IF NOT EXISTS team_event_target ON team_event (target_user_id, id);
CREATE TABLE IF NOT EXISTS shift_handover (id bigserial PRIMARY KEY, area_id text NOT NULL, from_user int, at timestamptz
  NOT NULL DEFAULT now(), note text, payload jsonb, ack_user int, ack_at timestamptz, ack_note text);
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS events_seen_id bigint NOT NULL DEFAULT 0;
"""
KINDS = {"issue": "nowe wydanie", "reco_status": "decyzja", "assign": "przydział", "comment": "komentarz",
         "mention": "wzmianka", "unit_status": "siły i środki", "handover": "przekazanie dyżuru", "handover_ack": "przejęcie dyżuru",
         "incident": "zdarzenie", "incident_log": "meldunek", "dispatch": "dysponowanie", "proposal": "propozycja AI",
         "proposal_decision": "decyzja o propozycji", "ai": "asystent AI"}
MENTION = re.compile(r"@([a-z0-9._-]{2,40})", re.I)
OPEN = ("nowa", "przyjęta")
_DONE = False


def ensure() -> None:
    global _DONE
    if not _DONE:
        auth.ensure()
        from .delta import actions
        db.execute(actions.DDL)
        db.execute(DDL)
        _DONE = True


def _uid(u: dict | None) -> int | None:
    return (u or {}).get("id")


def _name(u: dict | None) -> str:
    return (u or {}).get("display_name") or (u or {}).get("login") or "system"


def emit(kind: str, text: str, area_id: str | None = None, ref_type: str | None = None, ref_id: str | None = None,
         actor: dict | None = None, target_id: int | None = None) -> int:
    """Zdarzenie do strumienia. Bez `target_id` — dla obszaru `area_id` (None = cały kraj)."""
    ensure()
    r = db.query_rows("""INSERT INTO team_event (kind, area_id, actor_id, target_user_id, ref_type, ref_id, text)
                         VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                      (kind, area_id, _uid(actor), target_id, ref_type, ref_id, text[:500]))
    return r[0]["id"]


def reco(reco_id: str) -> dict:
    ensure()
    r = db.query_rows("SELECT id, area_id, payload->>'title' title, payload->>'area_name' area_name FROM delta_reco WHERE id = %s",
                      (reco_id,))
    if not r:
        raise LookupError("nieznana rekomendacja")
    return r[0]


def _user(login: str) -> dict | None:
    r = db.query_rows("SELECT * FROM app_user WHERE login = %s", (login.lower(),))
    return r[0] if r else None


def assignable(area_id: str, ancestors) -> list[dict]:
    """Konta, które mogą wykonać (podpisać) zadanie z obszaru: aktywne, z prawem decyzji, obszar obejmuje rekomendację."""
    ensure()
    rows = db.query_rows("SELECT id, login, display_name, unit, role, area_id FROM app_user WHERE active ORDER BY display_name")
    return [r for r in rows if auth.can(r, "reco") and auth.in_area(r["area_id"], area_id, ancestors)]


def assign(reco_id: str, login: str | None, by: dict | None, ancestors, note: str | None = None) -> dict:
    """Przydział (login=None — zwolnienie zadania). Zwraca bieżącego wykonawcę."""
    rc = reco(reco_id)
    if login:
        tgt = _user(login)
        if not tgt or not tgt["active"]:
            raise LookupError("nieznane konto")
        if not auth.can(tgt, "reco") or not auth.in_area(tgt["area_id"], rc["area_id"], ancestors):
            raise PermissionError(f"Konto {tgt['login']} nie może wykonać zadania z tego obszaru (rola lub obszar)")
        uid = tgt["id"]
    else:
        tgt, uid = None, 0                                    # 0 = zwolnione
    db.execute("INSERT INTO reco_assign (reco_id, user_id, by_user, note) VALUES (%s, %s, %s, %s)",
               (reco_id, uid, _uid(by), (note or "").strip()[:300] or None))
    title = rc["title"] or reco_id
    if tgt:
        emit("assign", f"{_name(by)} przydziela zadanie: {title} — {_name(tgt)}", rc["area_id"], "reco", reco_id, by)
        if tgt["id"] != _uid(by):
            emit("assign", f"{_name(by)} przydziela Ci zadanie: {title}", rc["area_id"], "reco", reco_id, by, tgt["id"])
    else:
        emit("assign", f"{_name(by)} zwalnia zadanie: {title}", rc["area_id"], "reco", reco_id, by)
    auth.audit("reco_assign", "reco", reco_id, {"assignee": tgt["login"] if tgt else None, "note": note}, rc["area_id"], user=by)
    return assignees([reco_id]).get(reco_id) or {}


def assignees(ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    ensure()
    rows = db.query_rows("""SELECT DISTINCT ON (a.reco_id) a.reco_id, a.user_id, a.at, a.note, u.login, u.display_name, u.unit,
                                   b.display_name by_name
                            FROM reco_assign a LEFT JOIN app_user u ON u.id = a.user_id LEFT JOIN app_user b ON b.id = a.by_user
                            WHERE a.reco_id = ANY(%s) ORDER BY a.reco_id, a.at DESC, a.id DESC""", (ids,))
    return {r["reco_id"]: {**r, "at": r["at"].isoformat()} for r in rows if r["user_id"]}


def comment(reco_id: str, user: dict | None, body: str) -> dict:
    body = (body or "").strip()
    if not body:
        raise ValueError("pusty komentarz")
    rc = reco(reco_id)
    logins = {m.lower() for m in MENTION.findall(body)}
    ment = db.query_rows("SELECT id, login FROM app_user WHERE login = ANY(%s) AND active", (list(logins),)) if logins else []
    r = db.query_rows("""INSERT INTO reco_comment (reco_id, user_id, body, mentions) VALUES (%s, %s, %s, %s)
                         RETURNING id, at""", (reco_id, _uid(user), body[:2000], [m["id"] for m in ment]))[0]
    title = rc["title"] or reco_id
    short = body if len(body) <= 140 else body[:137] + "…"
    emit("comment", f"{_name(user)} przy „{title}”: {short}", rc["area_id"], "reco", reco_id, user)
    for m in ment:
        if m["id"] != _uid(user):
            emit("mention", f"{_name(user)} wspomina Cię przy „{title}”: {short}", rc["area_id"], "reco", reco_id, user, m["id"])
    auth.audit("reco_comment", "reco", reco_id, {"comment": body[:500], "mentions": [m["login"] for m in ment]},
               rc["area_id"], user=user)
    return {"id": r["id"], "at": r["at"].isoformat(), "mentions": [m["login"] for m in ment]}


def comments(reco_id: str) -> list[dict]:
    ensure()
    rows = db.query_rows("""SELECT c.id, c.body, c.at, u.login, u.display_name, u.unit, u.role FROM reco_comment c
                            LEFT JOIN app_user u ON u.id = c.user_id WHERE c.reco_id = %s ORDER BY c.at, c.id""", (reco_id,))
    return [{**r, "at": r["at"].isoformat()} for r in rows]


def comment_counts(ids: list[str]) -> dict[str, int]:
    if not ids:
        return {}
    ensure()
    return {r["reco_id"]: r["n"] for r in db.query_rows(
        "SELECT reco_id, count(*) n FROM reco_comment WHERE reco_id = ANY(%s) GROUP BY 1", (ids,))}


# ------------------------------------------------------------------ strumień zdarzeń
def visible(ev: dict, user: dict | None, ancestors) -> bool:
    if user is None:                                       # instancja bez kont — wszystko poza adresowanymi
        return ev["target_user_id"] is None
    if ev["target_user_id"] is not None:
        return ev["target_user_id"] == user["id"]
    return ev["area_id"] is None or auth.in_area(user["area_id"], ev["area_id"], ancestors)


def events(user: dict | None, ancestors, after: int = 0, limit: int = 100, before: int | None = None) -> list[dict]:
    """Zdarzenia widoczne dla konta, rosnąco po id (after) albo ostatnie `limit` (after=0)."""
    ensure()
    if after:
        rows = db.query_rows("""SELECT e.*, u.display_name actor_name FROM team_event e LEFT JOIN app_user u ON u.id = e.actor_id
                                WHERE e.id > %s ORDER BY e.id LIMIT %s""", (after, limit * 5))
    else:
        rows = db.query_rows("""SELECT * FROM (SELECT e.*, u.display_name actor_name FROM team_event e
                                LEFT JOIN app_user u ON u.id = e.actor_id ORDER BY e.id DESC LIMIT %s) x ORDER BY id""",
                             (limit * 5,))
    out = [{**r, "at": r["at"].isoformat(), "kind_label": KINDS.get(r["kind"], r["kind"])}
           for r in rows if visible(r, user, ancestors)]
    return out[:limit] if after else out[-limit:]


def last_event_id() -> int:
    ensure()
    return db.query_rows("SELECT coalesce(max(id), 0) m FROM team_event")[0]["m"]


def inbox(user: dict | None, ancestors) -> dict:
    """Moje zadania (przydzielone, otwarte), nieprzeczytane zdarzenia (bez własnych) i ostatnie zdarzenia."""
    ensure()
    from .delta import actions
    seen = 0
    mine: list[dict] = []
    if user:
        seen = db.query_rows("SELECT events_seen_id FROM app_user WHERE id = %s", (user["id"],))[0]["events_seen_id"]
        rows = db.query_rows("""SELECT DISTINCT ON (a.reco_id) a.reco_id, a.user_id, a.at, r.payload->>'title' title,
                                       r.payload->>'area_name' area_name, r.area_id, r.level, r.issued
                                FROM reco_assign a JOIN delta_reco r ON r.id = a.reco_id AND r.scenario = ''
                                ORDER BY a.reco_id, a.at DESC, a.id DESC""")
        rows = [r for r in rows if r["user_id"] == user["id"]]
        st = actions.current([r["reco_id"] for r in rows])
        mine = [{**r, "at": r["at"].isoformat(), "issued": r["issued"].isoformat(),
                 "status": (st.get(r["reco_id"]) or {}).get("status", "nowa")} for r in rows]
        mine = [m for m in mine if m["status"] in OPEN]
    ev = events(user, ancestors, limit=50)
    unread = [e for e in ev if e["id"] > seen and e["actor_id"] != _uid(user)]
    return {"mine": mine, "events": ev[::-1], "unread": len(unread), "seen": seen}


def mark_seen(user: dict, upto: int) -> None:
    ensure()
    db.execute("UPDATE app_user SET events_seen_id = greatest(events_seen_id, %s) WHERE id = %s", (upto, user["id"]))


# ------------------------------------------------------------------ przekazanie dyżuru
def handover_report(area_id: str, ancestors, since: datetime | None = None) -> dict:
    """Raport zmiany dla obszaru: od poprzedniego przekazania (najwyżej 24 h wstecz) — decyzje, przydziały, komentarze,
    zmiany sił i środków (z dziennika zmian), otwarte zadania obszaru z wykonawcami."""
    ensure()
    from .api import area as area_api
    from .delta import actions
    if since is None:
        prev = db.query_rows("SELECT max(at) t FROM shift_handover WHERE area_id = %s", (area_id,))[0]["t"]
        since = max(prev or datetime.min.replace(tzinfo=timezone.utc), datetime.now(timezone.utc) - timedelta(hours=24))
    log = db.query_rows("""SELECT a.ts, a.action, a.object_type, a.object_id, a.area_id, a.payload, u.display_name
                           FROM audit_log a LEFT JOIN app_user u ON u.id = a.user_id
                           WHERE a.ts >= %s AND a.action = ANY(%s) ORDER BY a.ts""",
                        (since, ["reco_status", "reco_assign", "reco_comment", "unit_status", "unit"]))
    log = [r for r in log if auth.in_area(area_id, r["area_id"], ancestors)]
    issued = db.query_rows("SELECT max(issued) d FROM delta_reco WHERE scenario = ''")[0]["d"]
    recs = area_api.scoped_recommendations(area_id, "", issued, limit=300) if issued else []
    cur, asg = actions.current([r["id"] for r in recs]), assignees([r["id"] for r in recs])
    open_ = [{"id": r["id"], "title": r.get("title"), "area_name": r.get("area_name"), "level": r.get("level"),
              "status": (cur.get(r["id"]) or {}).get("status", "nowa"),
              "assignee": (asg.get(r["id"]) or {}).get("display_name")} for r in recs]
    open_ = [o for o in open_ if o["status"] in OPEN]
    return {"area_id": area_id, "since": since.isoformat(), "until": datetime.now(timezone.utc).isoformat(),
            "issued": issued.isoformat() if issued else None,
            "events": [{**r, "ts": r["ts"].isoformat(), "label": auth.ACTIONS.get(r["action"], r["action"])} for r in log],
            "open": open_, "open_unassigned": sum(1 for o in open_ if not o["assignee"])}


def handover(area_id: str, user: dict | None, note: str | None, ancestors) -> dict:
    rep = handover_report(area_id, ancestors)
    r = db.query_rows("""INSERT INTO shift_handover (area_id, from_user, note, payload) VALUES (%s, %s, %s, %s::jsonb)
                         RETURNING id, at""", (area_id, _uid(user), (note or "").strip()[:2000] or None,
                                                json.dumps(rep, ensure_ascii=False, default=str)))[0]
    emit("handover", f"{_name(user)} przekazuje dyżur ({len(rep['open'])} otwartych zadań, "
                     f"{rep['open_unassigned']} bez wykonawcy)", area_id, "handover", str(r["id"]), user)
    auth.audit("handover", "handover", str(r["id"]), {"note": note, "open": len(rep["open"])}, area_id, user=user)
    return {"id": r["id"], "at": r["at"].isoformat(), **rep}


def ack(hid: int, user: dict | None, note: str | None) -> dict:
    ensure()
    h = db.query_rows("SELECT * FROM shift_handover WHERE id = %s", (hid,))
    if not h:
        raise LookupError("nieznane przekazanie")
    if h[0]["ack_at"]:
        raise ValueError("przekazanie już potwierdzone")
    if user and h[0]["from_user"] == user["id"]:
        raise ValueError("dyżur potwierdza osoba przejmująca, nie przekazująca")
    db.execute("UPDATE shift_handover SET ack_user = %s, ack_at = now(), ack_note = %s WHERE id = %s",
               (_uid(user), (note or "").strip()[:1000] or None, hid))
    emit("handover_ack", f"{_name(user)} przejmuje dyżur", h[0]["area_id"], "handover", str(hid), user)
    auth.audit("handover_ack", "handover", str(hid), {"note": note}, h[0]["area_id"], user=user)
    return handovers(h[0]["area_id"], limit=1, only=hid)[0]


def handovers(area_id: str, limit: int = 10, only: int | None = None) -> list[dict]:
    ensure()
    rows = db.query_rows("""SELECT h.id, h.area_id, h.at, h.note, h.payload, h.ack_at, h.ack_note, h.from_user,
                                   f.display_name from_name, f.unit from_unit, a.display_name ack_name, a.unit ack_unit
                            FROM shift_handover h LEFT JOIN app_user f ON f.id = h.from_user LEFT JOIN app_user a ON a.id = h.ack_user
                            WHERE h.area_id = %s AND (%s::bigint IS NULL OR h.id = %s) ORDER BY h.at DESC LIMIT %s""",
                         (area_id, only, only, limit))
    return [{**r, "at": r["at"].isoformat(), "ack_at": r["ack_at"].isoformat() if r["ack_at"] else None} for r in rows]
