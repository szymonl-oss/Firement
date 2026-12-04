"""Dziennik akcji na żywo: zgłoszenia (zdarzenia), oś czasu meldunków i dysponowanie zastępów.

Zasady:
* zdarzenie ma punkt; gmina, komenda PSP i województwo wynikają z komórki siatki (H3 r6) — po nich liczony jest
  zakres widoczności (konto widzi zdarzenia ze swojego obszaru, jak zadania i zdarzenia zespołu);
* każda zmiana trafia do strumienia zespołu (`team.emit`, SSE) i do dziennika zmian (`auth.audit`);
* status jednostki w rejestrze sił zmienia wyłącznie `resources.set_status` — i tylko w stanie rzeczywistym;
  w ćwiczeniu dysponowanie żyje tylko w `op_dispatch` (rejestr sił nietknięty);
* wpisy osi czasu mają autora: człowiek, Asystent AI albo system; AI niczego tu nie zapisuje samo — jego
  propozycje wykonuje dopiero człowiek (ai/proposals.py).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import h3

from . import auth, db, team
from .config import H3_GRID

KINDS = {"pozar_budynku": "pożar budynku", "pozar_lasu": "pożar lasu / traw", "mz_drogowe": "zdarzenie drogowe",
         "podtopienie": "podtopienie / powódź", "wichura": "wichura / drzewa", "chemiczne": "zagrożenie chemiczne",
         "inne": "inne"}
STATUS = ("zgłoszone", "w toku", "opanowane", "zakończone")
OPEN = ("zgłoszone", "w toku", "opanowane")
PRIORITY = {1: "pilne", 2: "zwykłe", 3: "niskie"}
# kolejne etapy zastępu w akcji → kolumna czasu
DISPATCH = {"zadysponowany": "dispatched_at", "w drodze": "enroute_at", "na miejscu": "onscene_at",
            "powrót": "returning_at", "zakończony": "done_at"}
LOG_KINDS = {"zgloszenie": "zgłoszenie", "meldunek": "meldunek", "dysponowanie": "dysponowanie", "status": "status",
             "uwaga": "uwaga", "ai": "asystent AI"}
MODES = ("real", "exercise")
CLOSE_HOOKS: list = []          # wywoływane po zamknięciu zdarzenia: fn(incident_id, user) — np. kolejka zgłoszeń

DDL = """
CREATE TABLE IF NOT EXISTS op_incident (id bigserial PRIMARY KEY, kind text NOT NULL, title text NOT NULL,
  lat double precision NOT NULL, lon double precision NOT NULL, h3 text, address text,
  area_id text, kppsp_id text, woj_id text, priority int NOT NULL DEFAULT 2, status text NOT NULL DEFAULT 'zgłoszone',
  mode text NOT NULL DEFAULT 'real', created_by int, created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(), closed_at timestamptz);
CREATE INDEX IF NOT EXISTS op_incident_open ON op_incident (status, mode);
CREATE TABLE IF NOT EXISTS op_log (id bigserial PRIMARY KEY, incident_id bigint NOT NULL REFERENCES op_incident(id),
  at timestamptz NOT NULL DEFAULT now(), author_id int, author_kind text NOT NULL DEFAULT 'human', kind text NOT NULL,
  text text NOT NULL, data jsonb);
CREATE INDEX IF NOT EXISTS op_log_inc ON op_log (incident_id, id);
CREATE TABLE IF NOT EXISTS op_dispatch (id bigserial PRIMARY KEY, incident_id bigint NOT NULL REFERENCES op_incident(id),
  unit_id text NOT NULL, status text NOT NULL DEFAULT 'zadysponowany', minutes real, by_user int, note text,
  dispatched_at timestamptz NOT NULL DEFAULT now(), enroute_at timestamptz, onscene_at timestamptz,
  returning_at timestamptz, done_at timestamptz, UNIQUE (incident_id, unit_id));
"""
_DONE = False


def ensure() -> None:
    global _DONE
    if not _DONE:
        team.ensure()
        db.execute(DDL)
        _DONE = True


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(x):
    return x.isoformat() if isinstance(x, datetime) else x


# ------------------------------------------------------------------ położenie
def locate(lat: float, lon: float) -> dict:
    """Komórka siatki i jednostki administracyjne punktu (gmina → komenda PSP → województwo)."""
    from .api import area as area_api
    if not (49.0 <= lat <= 55.1 and 14.0 <= lon <= 24.2):
        raise ValueError("Punkt poza Polską")
    c = h3.latlng_to_cell(lat, lon, H3_GRID)
    ids = [i for i in (area_api.hierarchy()["by_cell"].get(c) or ()) if i]
    by = {i.split(":")[0]: i for i in ids}
    units = area_api.hierarchy()["units"]
    gmi = by.get("gmi")
    return {"h3": c, "area_id": gmi or by.get("kppsp") or by.get("woj"), "kppsp_id": by.get("kppsp"),
            "woj_id": by.get("woj"), "gmina": units[gmi]["name"] if gmi and gmi in units else None}


# ------------------------------------------------------------------ odczyt
def _row(r: dict) -> dict:
    return {**{k: _iso(v) for k, v in r.items()}, "kind_label": KINDS.get(r["kind"], r["kind"]),
            "priority_label": PRIORITY.get(r["priority"], str(r["priority"]))}


def get(iid: int) -> dict:
    ensure()
    rows = db.query_rows("""SELECT i.*, u.display_name created_by_name FROM op_incident i
                            LEFT JOIN app_user u ON u.id = i.created_by WHERE i.id = %s""", (iid,))
    if not rows:
        raise LookupError(f"Nie ma zdarzenia #{iid}")
    return _row(rows[0])


def log(iid: int) -> list[dict]:
    rows = db.query_rows("""SELECT l.*, u.display_name author_name FROM op_log l LEFT JOIN app_user u ON u.id = l.author_id
                            WHERE l.incident_id = %s ORDER BY l.id""", (iid,))
    return [{**{k: _iso(v) for k, v in r.items()}, "kind_label": LOG_KINDS.get(r["kind"], r["kind"]),
             "author_name": r["author_name"] or ("Asystent AI" if r["author_kind"] == "ai" else "system")} for r in rows]


def dispatches(iid: int) -> list[dict]:
    rows = db.query_rows("""SELECT d.*, u.name unit_name, u.kind unit_kind, u.status unit_status,
                                   coalesce((SELECT jsonb_object_agg(e.type, e.count) FROM ops_equipment e
                                             WHERE e.unit_id = d.unit_id), '{}') equipment
                            FROM op_dispatch d LEFT JOIN ops_unit u ON u.id = d.unit_id
                            WHERE d.incident_id = %s ORDER BY d.dispatched_at, d.id""", (iid,))
    return [{k: _iso(v) for k, v in r.items()} for r in rows]


def detail(iid: int) -> dict:
    inc = get(iid)
    return {**inc, "log": log(iid), "dispatches": dispatches(iid)}


def visible(inc: dict, user: dict | None, ancestors) -> bool:
    return user is None or auth.in_area(user["area_id"], inc.get("area_id"), ancestors)


def list_open(user: dict | None, ancestors, mode: str | None = None, include_closed: bool = False,
              limit: int = 200) -> list[dict]:
    """Zdarzenia widoczne dla konta: otwarte (i świeżo zamknięte, jeśli `include_closed`), od najpilniejszych."""
    ensure()
    where, p = [], []
    if not include_closed:
        where.append("i.status <> 'zakończone'")
    else:
        where.append("(i.status <> 'zakończone' OR i.closed_at > now() - interval '24 hours')")
    if mode:
        where.append("i.mode = %s")
        p.append(mode)
    rows = db.query_rows(f"""
        SELECT i.*, (SELECT count(*) FROM op_dispatch d WHERE d.incident_id = i.id AND d.status <> 'zakończony') units_active,
               (SELECT max(at) FROM op_log l WHERE l.incident_id = i.id) last_log_at
        FROM op_incident i WHERE {' AND '.join(where)}
        ORDER BY (i.status = 'zakończone'), i.priority, i.created_at DESC LIMIT %s""", (*p, limit))
    return [_row(r) for r in rows if visible(r, user, ancestors)]


# ------------------------------------------------------------------ zapis
def _who(user: dict | None) -> str:
    return auth.signature(user) or "system"


def add_log(iid: int, user: dict | None, text: str, kind: str = "meldunek", data: dict | None = None,
            author_kind: str = "human", emit: bool = True) -> dict:
    ensure()
    text = (text or "").strip()
    if not text:
        raise ValueError("Pusty wpis")
    if kind not in LOG_KINDS:
        raise ValueError(f"rodzaj wpisu: {', '.join(LOG_KINDS)}")
    inc = get(iid)
    r = db.query_rows("""INSERT INTO op_log (incident_id, author_id, author_kind, kind, text, data)
                         VALUES (%s, %s, %s, %s, %s, %s::jsonb) RETURNING id, at""",
                      (iid, (user or {}).get("id"), author_kind, kind, text[:4000],
                       json.dumps(data, ensure_ascii=False, default=str) if data else None))[0]
    db.execute("UPDATE op_incident SET updated_at = now() WHERE id = %s", (iid,))
    if emit:
        head = "Asystent AI" if author_kind == "ai" else f"{LOG_KINDS[kind]} ({_who(user)})"
        team.emit("incident_log", f"#{iid} {inc['title']} — {head}: {text[:160]}", inc["area_id"],
                  "incident", str(iid), user)
    return {"id": r["id"], "at": r["at"].isoformat()}


def create(user: dict | None, kind: str, lat: float, lon: float, title: str | None = None, address: str | None = None,
           note: str | None = None, priority: int = 2, mode: str = "real") -> dict:
    ensure()
    if kind not in KINDS:
        raise ValueError(f"rodzaj zdarzenia: {', '.join(KINDS)}")
    if mode not in MODES:
        raise ValueError("tryb: real | exercise")
    loc = locate(lat, lon)
    title = (title or "").strip() or f"{KINDS[kind].capitalize()} — {loc['gmina'] or 'brak gminy'}"
    r = db.query_rows("""INSERT INTO op_incident (kind, title, lat, lon, h3, address, area_id, kppsp_id, woj_id, priority,
                                                  mode, created_by)
                         VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                      (kind, title[:200], lat, lon, loc["h3"], address, loc["area_id"], loc["kppsp_id"], loc["woj_id"],
                       int(priority), mode, (user or {}).get("id")))[0]
    iid = r["id"]
    db.execute("""INSERT INTO op_log (incident_id, author_id, kind, text, data) VALUES (%s, %s, 'zgloszenie', %s, %s::jsonb)""",
               (iid, (user or {}).get("id"), (note or title).strip()[:4000],
                json.dumps({"address": address, "priority": priority}, ensure_ascii=False)))
    tag = " [ĆWICZENIE]" if mode == "exercise" else ""
    team.emit("incident", f"Nowe zdarzenie #{iid}{tag}: {title} ({PRIORITY.get(int(priority), '')})", loc["area_id"],
              "incident", str(iid), user)
    auth.audit("incident_create", "incident", str(iid), {"kind": kind, "title": title, "lat": lat, "lon": lon,
                                                         "mode": mode, "priority": priority}, loc["area_id"], user=user)
    return detail(iid)


def set_status(iid: int, status: str, user: dict | None, note: str | None = None) -> dict:
    ensure()
    if status not in STATUS:
        raise ValueError(f"status: {', '.join(STATUS)}")
    inc = get(iid)
    if inc["status"] == status:
        return detail(iid)
    db.execute("""UPDATE op_incident SET status = %s, updated_at = now(),
                  closed_at = CASE WHEN %s = 'zakończone' THEN now() ELSE NULL END WHERE id = %s""", (status, status, iid))
    if status == "zakończone":                         # zamknięcie zwalnia zastępy, które jeszcze są w akcji
        for d in dispatches(iid):
            if d["status"] != "zakończony":
                dispatch_status(iid, d["unit_id"], "zakończony", user, emit=False)
    add_log(iid, user, f"Status: {inc['status']} → {status}" + (f". {note}" if note else ""), "status",
            {"from": inc["status"], "to": status}, emit=False)
    team.emit("incident", f"#{iid} {inc['title']}: {status}", inc["area_id"], "incident", str(iid), user)
    auth.audit("incident_status", "incident", str(iid), {"from": inc["status"], "to": status, "note": note},
               inc["area_id"], user=user)
    if status == "zakończone":
        for hook in list(CLOSE_HOOKS):
            hook(iid, user)
    return detail(iid)


def _unit(uid: str) -> dict:
    rows = db.query_rows("SELECT id, name, kind, status, station_id FROM ops_unit WHERE id = %s", (uid,))
    if not rows:
        raise LookupError(f"Nie ma jednostki {uid}")
    return rows[0]


def dispatch(iid: int, unit_id: str, user: dict | None, note: str | None = None) -> dict:
    """Zadysponowanie jednostki do zdarzenia. W stanie rzeczywistym jednostka dostaje status „w akcji”."""
    from .delta import resources
    ensure()
    inc = get(iid)
    if inc["status"] == "zakończone":
        raise ValueError("Zdarzenie jest zakończone")
    u = _unit(unit_id)
    active = db.query_rows("""SELECT d.incident_id FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id
                              WHERE d.unit_id = %s AND d.status <> 'zakończony' AND i.mode = %s""", (unit_id, inc["mode"]))
    if any(a["incident_id"] == iid for a in active):
        raise ValueError(f"{u['name']} jest już w tym zdarzeniu")
    if active:
        raise ValueError(f"{u['name']} jest w akcji przy zdarzeniu #{active[0]['incident_id']}")
    if inc["mode"] == "real" and u["status"] != "gotowa":
        raise ValueError(f"{u['name']} ma status „{u['status']}” — nie jest gotowa")
    eta = _eta(inc["h3"], u.get("station_id"))
    db.execute("""INSERT INTO op_dispatch (incident_id, unit_id, minutes, by_user, note) VALUES (%s, %s, %s, %s, %s)
                  ON CONFLICT (incident_id, unit_id) DO UPDATE SET status = 'zadysponowany', dispatched_at = now(),
                    enroute_at = NULL, onscene_at = NULL, returning_at = NULL, done_at = NULL, by_user = EXCLUDED.by_user,
                    note = EXCLUDED.note, minutes = EXCLUDED.minutes""",
               (iid, unit_id, eta, (user or {}).get("id"), note))
    if inc["mode"] == "real":
        resources.set_status(unit_id, "w akcji", f"zdarzenie #{iid}")
    if inc["status"] == "zgłoszone":
        db.execute("UPDATE op_incident SET status = 'w toku', updated_at = now() WHERE id = %s", (iid,))
    txt = f"Zadysponowano: {u['name']}" + (f" (dojazd ok. {eta:.0f} min)" if eta else "") + (f". {note}" if note else "")
    add_log(iid, user, txt, "dysponowanie", {"unit_id": unit_id, "minutes": eta}, emit=False)
    team.emit("dispatch", f"#{iid} {inc['title']} — {txt}", inc["area_id"], "incident", str(iid), user)
    auth.audit("incident_dispatch", "incident", str(iid), {"unit_id": unit_id, "unit": u["name"], "minutes": eta,
                                                           "note": note}, inc["area_id"], user=user)
    return detail(iid)


def dispatch_status(iid: int, unit_id: str, status: str, user: dict | None, emit: bool = True) -> dict:
    """Kolejny etap zastępu: w drodze → na miejscu → powrót → zakończony (zakończony = jednostka znów gotowa)."""
    from .delta import resources
    ensure()
    if status not in DISPATCH or status == "zadysponowany":
        raise ValueError(f"etap: {', '.join(list(DISPATCH)[1:])}")
    inc = get(iid)
    rows = db.query_rows("SELECT * FROM op_dispatch WHERE incident_id = %s AND unit_id = %s", (iid, unit_id))
    if not rows:
        raise LookupError("Jednostka nie jest zadysponowana do tego zdarzenia")
    col = DISPATCH[status]
    db.execute(f"UPDATE op_dispatch SET status = %s, {col} = coalesce({col}, now()) WHERE id = %s", (status, rows[0]["id"]))
    u = _unit(unit_id)
    if status == "zakończony" and inc["mode"] == "real":
        resources.set_status(unit_id, "gotowa", None)
    if status == "na miejscu" and inc["status"] == "zgłoszone":
        db.execute("UPDATE op_incident SET status = 'w toku', updated_at = now() WHERE id = %s", (iid,))
    add_log(iid, user, f"{u['name']}: {status}", "status", {"unit_id": unit_id, "stage": status}, emit=False)
    if emit:
        team.emit("dispatch", f"#{iid} {inc['title']} — {u['name']}: {status}", inc["area_id"], "incident", str(iid), user)
    auth.audit("incident_unit_stage", "incident", str(iid), {"unit_id": unit_id, "stage": status}, inc["area_id"],
               user=user)
    return detail(iid)


# ------------------------------------------------------------------ najbliższe jednostki
def _eta(cell: str | None, station_id) -> float | None:
    if not cell or station_id is None:
        return None
    try:
        r = db.query_rows("SELECT minutes FROM station_reach WHERE station_id = %s AND h3 = %s", (station_id, cell))
    except Exception:  # noqa: BLE001 — baza bez grafu dojazdów
        return None
    return round(float(r[0]["minutes"]), 1) if r else None


def nearest_units(lat: float, lon: float, limit: int = 8, only_ready: bool = True, kind: str | None = None,
                  equipment: str | None = None, exclude: set[str] | None = None, mode: str = "real") -> list[dict]:
    """Jednostki z najkrótszym dojazdem do punktu (graf drogowy: `station_reach`, komórka r6 i — gdy pusto — sąsiednie).
    W ćwiczeniu „gotowość” liczona bez zadysponowanych w ćwiczeniu (rejestr sił nietknięty)."""
    ensure()
    c = h3.latlng_to_cell(lat, lon, H3_GRID)
    busy = {r["unit_id"] for r in db.query_rows("""SELECT d.unit_id FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id
                                                  WHERE d.status <> 'zakończony' AND i.mode = %s""", (mode,))}
    busy |= exclude or set()
    where, p = ["true"], []
    if only_ready and mode == "real":
        where.append("u.status = 'gotowa'")
    if kind:
        where.append("u.kind = %s")
        p.append(kind)
    if equipment:
        where.append("EXISTS (SELECT 1 FROM ops_equipment e WHERE e.unit_id = u.id AND e.type = %s AND e.count > 0)")
        p.append(equipment)
    rows: list[dict] = []
    try:
        for k in (0, 1, 2):
            cells = list(h3.grid_disk(c, k))
            rows = db.query_rows(f"""
                WITH r AS (SELECT station_id, min(minutes) minutes FROM station_reach WHERE h3 = ANY(%s) GROUP BY 1)
                SELECT u.id, u.name, u.kind, u.status, round(r.minutes::numeric, 1)::float minutes,
                       round(ST_Y(u.geom)::numeric, 5)::float lat, round(ST_X(u.geom)::numeric, 5)::float lon,
                       coalesce((SELECT jsonb_object_agg(e.type, e.count) FROM ops_equipment e WHERE e.unit_id = u.id), '{{}}') equipment
                FROM r JOIN ops_unit u ON u.station_id = r.station_id
                WHERE {' AND '.join(where)} ORDER BY r.minutes, u.kind DESC LIMIT %s""",
                                 (cells, *p, limit + len(busy) + 5))
            rows = [r for r in rows if r["id"] not in busy]
            if len(rows) >= min(3, limit):
                break
    except Exception:  # noqa: BLE001 — bez grafu: odległość w linii prostej × 1,4 przy 50 km/h
        rows = []
    if not rows:
        rows = db.query_rows(f"""
            SELECT u.id, u.name, u.kind, u.status,
                   round((ST_DistanceSphere(u.geom, ST_SetSRID(ST_MakePoint(%s, %s), 4326)) * 1.4 / 1000 / 50 * 60)::numeric, 1)::float minutes,
                   round(ST_Y(u.geom)::numeric, 5)::float lat, round(ST_X(u.geom)::numeric, 5)::float lon,
                   coalesce((SELECT jsonb_object_agg(e.type, e.count) FROM ops_equipment e WHERE e.unit_id = u.id), '{{}}') equipment
            FROM ops_unit u WHERE {' AND '.join(where)}
            ORDER BY u.geom <-> ST_SetSRID(ST_MakePoint(%s, %s), 4326) LIMIT %s""",
                             (lon, lat, *p, lon, lat, limit + len(busy) + 5))
        rows = [{**r, "estimated": True} for r in rows if r["id"] not in busy]
    return rows[:limit]
