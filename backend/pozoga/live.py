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
import logging
from datetime import datetime, timezone

import h3

from . import auth, db, psp_dict, team
from .config import H3_GRID

log_ = logging.getLogger(__name__)
KINDS = {"pozar_budynku": "pożar budynku", "pozar_lasu": "pożar lasu / traw", "mz_drogowe": "zdarzenie drogowe",
         "podtopienie": "podtopienie / powódź", "wichura": "wichura / drzewa", "chemiczne": "zagrożenie chemiczne",
         "co_gaz": "tlenek węgla / ulatnianie gazu", "budowlane": "katastrofa budowlana", "woda_lod": "ratownictwo wodne / lodowe",
         "poszukiwania": "poszukiwanie osób zaginionych", "medyczne": "zdarzenie medyczne (IZRM)",
         "cbrne": "CBRNE / przesyłka / ładunek", "inne": "inne"}
STATUS = ("zgłoszone", "w toku", "opanowane", "zakończone")
OPEN = ("zgłoszone", "w toku", "opanowane")
PRIORITY = {1: "pilne", 2: "zwykłe", 3: "niskie"}
# kolejne etapy zastępu w akcji → kolumna czasu
DISPATCH = {"zadysponowany": "dispatched_at", "w drodze": "enroute_at", "na miejscu": "onscene_at",
            "powrót": "returning_at", "zakończony": "done_at"}
LOG_KINDS = {"zgloszenie": "zgłoszenie", "meldunek": "meldunek", "dysponowanie": "dysponowanie", "status": "status",
             "uwaga": "uwaga", "ai": "asystent AI"}
MODES = ("real", "exercise")
PARAM_LABEL = {"persons": "osoby zagrożone", "area_m2": "powierzchnia [m²]", "volume_m3": "kubatura [m³]", "area_ha": "powierzchnia [ha]",
               "streams": "prądy gaśnicze", "zastepy": "zastępy", "fatalities": "ofiary śmiertelne", "zrm": "zabrani przez ZRM",
               "battalion": "kompania/batalion", "circ": "okoliczności", "object_code": "kod obiektu", "floors": "kondygnacje",
               "row": "wiersz wytycznych", "sgr": "grupy specjalistyczne", "limited": "ograniczenia"}
CLOSE_HOOKS: list = []          # wywoływane po zamknięciu zdarzenia: fn(incident_id, user) — np. kolejka zgłoszeń
CREATE_HOOKS: list = []         # wywoływane po utworzeniu zdarzenia: fn(incident_id) — np. pakiet startowy roju AI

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
-- ewidencja PSP (Zasady ewidencjonowania SWD PSP 2024): rodzaj P/MZ/AF, podrodzaj, rodzaje MZ, flagi, parametry wielkości
ALTER TABLE op_incident ADD COLUMN IF NOT EXISTS category text;
ALTER TABLE op_incident ADD COLUMN IF NOT EXISTS subtype text;
ALTER TABLE op_incident ADD COLUMN IF NOT EXISTS mz_types text[];
ALTER TABLE op_incident ADD COLUMN IF NOT EXISTS af_type text;
ALTER TABLE op_incident ADD COLUMN IF NOT EXISTS flags text[];
ALTER TABLE op_incident ADD COLUMN IF NOT EXISTS psp jsonb;
"""
_DONE = False


def ensure() -> None:
    global _DONE
    if not _DONE:
        from .delta import resources
        team.ensure()
        db.execute(DDL)
        resources.ensure_tables()          # rejestr sił (jednostki, sprzęt, grupy SGR) — karty zdarzeń z niego czytają
        from . import readiness
        readiness.ensure()                 # pojazdy (stan) i zmiany — sprzęt sprawny i obsada na dziś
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
            "priority_label": PRIORITY.get(r["priority"], str(r["priority"])),
            "category_label": psp_dict.label(r.get("category"), r.get("subtype"), r.get("mz_types"), r.get("af_type"))}


# ------------------------------------------------------------------ ewidencja PSP: rodzaj, wielkość
PSP_PARAMS = {"area_m2": float, "volume_m3": float, "area_ha": float, "streams": int, "forest_type": str,
              "fatalities": int, "zrm": int, "zastepy": int, "sgr": int, "battalion": bool, "limited": bool,
              "object_code": str, "floors": int, "persons": int,
              # dysponowanie wg wytycznych: wiersz tabeli wybrany ręcznie i potwierdzone okoliczności (dach, osoby, woda…)
              "row": str, "circ": lambda v: [str(x) for x in v] if isinstance(v, (list, tuple)) else [str(v)]}
PSP_AUTO: list = []      # dodatkowe wartości wyliczane z akcji: fn(iid, dispatches) -> dict (np. poszkodowani → ofiary, ZRM)


def concurrent_units(disp: list[dict]) -> int:
    """Największa liczba zastępów jednocześnie w działaniach (od przybycia — albo zadysponowania — do powrotu)."""
    ev = []
    for d in disp:
        a = d.get("onscene_at") or d.get("dispatched_at")
        b = d.get("returning_at") or d.get("done_at")
        if a:
            ev.append((str(a), 1))
            if b:
                ev.append((str(b), -1))
    n = top = 0
    for _, x in sorted(ev, key=lambda e: (e[0], e[1])):
        n += x
        top = max(top, n)
    return top


def psp_block(inc: dict, disp: list[dict]) -> dict:
    """Ewidencja zdarzenia: rodzaj, podrodzaj, rodzaje MZ, flagi, parametry (ręczne + wyliczone) i wielkość."""
    manual = dict(inc.get("psp") or {})
    auto = {"zastepy": concurrent_units(disp)} if disp else {}
    for f in PSP_AUTO:
        try:
            auto.update({k: v for k, v in (f(inc["id"], disp) or {}).items() if v is not None})
        except Exception:  # noqa: BLE001 — dodatek nie może zablokować karty
            pass
    params = {**auto, **{k: v for k, v in manual.items() if v not in (None, "")}}
    dflt = psp_dict.defaults(inc["kind"]) if not inc.get("category") else {}
    cat = inc.get("category") or dflt.get("category")
    sub = inc.get("subtype") if inc.get("category") else dflt.get("subtype")
    mz = (inc.get("mz_types") or []) if inc.get("category") else dflt.get("mz_types", [])
    size = psp_dict.size_class(cat, params)
    return {"category": cat, "subtype": sub, "mz_types": mz, "af_type": inc.get("af_type"),
            "flags": (inc.get("flags") or []) if inc.get("category") else dflt.get("flags", []), "params": manual, "auto": auto,
            "size": size, "label": psp_dict.label(cat, sub, mz, inc.get("af_type"))}


def set_psp(iid: int, user: dict | None, category: str | None = None, subtype: str | None = None,
            mz_types: list[str] | None = None, af_type: str | None = None, flags: list[str] | None = None,
            params: dict | None = None) -> dict:
    """Zmiana ewidencji: rodzaj/podrodzaj/rodzaje MZ/flagi/parametry wielkości. Pola pominięte (None) bez zmian;
    zmiana rodzaju z AF czyści podtyp AF, a na P/AF czyści rodzaje MZ."""
    ensure()
    inc = get(iid)
    if not inc.get("category"):                       # zdarzenie sprzed ewidencji: domyślne z rodzaju
        d0 = psp_dict.defaults(inc["kind"])
        inc = {**inc, "category": d0["category"], "subtype": d0["subtype"], "mz_types": d0["mz_types"], "flags": d0["flags"]}
    cat = category or inc["category"]
    sub = subtype if subtype is not None else (inc.get("subtype") if cat == inc.get("category") else None)
    mz = mz_types if mz_types is not None else (inc.get("mz_types") or [])
    if cat != "MZ":
        mz = []
    af = af_type if af_type is not None else (inc.get("af_type") if cat == "AF" else None)
    if cat != "AF":
        af = None
    fl = flags if flags is not None else (inc.get("flags") or [])
    new = dict(inc.get("psp") or {})
    for k, v in (params or {}).items():
        if k not in PSP_PARAMS:
            raise ValueError(f"nieznany parametr: {k}")
        if v in (None, ""):
            new.pop(k, None)
            continue
        try:
            v = PSP_PARAMS[k](v)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{k}: zła wartość") from e
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0:
            raise ValueError(f"{k}: wartość ujemna")
        new[k] = v
    if new.get("row") or new.get("circ"):
        from . import dispatch_rules
        if new.get("row") and not dispatch_rules.row(new["row"]):
            raise ValueError(f"nieznany wiersz wytycznych dysponowania: {new['row']}")
        known = {c for t in dispatch_rules.T()["okolicznosci"].values() for c in t}
        bad = [c for c in new.get("circ") or [] if c not in known]
        if bad:
            raise ValueError(f"nieznane okoliczności: {', '.join(bad)}")
    psp_dict.validate(cat, sub or None, mz, af, fl, new.get("object_code"))
    db.execute("""UPDATE op_incident SET category = %s, subtype = %s, mz_types = %s, af_type = %s, flags = %s,
                  psp = %s::jsonb, updated_at = now() WHERE id = %s""",
               (cat, sub or None, mz, af, fl, json.dumps(new, ensure_ascii=False), iid))
    after = get(iid)
    size = psp_block(after, dispatches(iid))["size"]
    changed = []
    if (cat, sub, af) != (inc.get("category"), inc.get("subtype"), inc.get("af_type")) or mz != (inc.get("mz_types") or []):
        changed.append(after["category_label"])
    if params:
        changed.append(", ".join(f"{PARAM_LABEL.get(k, k)}: {', '.join(map(str, v)) if isinstance(v, list) else v}"
                                 for k, v in params.items()))
    txt = "Ewidencja: " + ("; ".join(changed) or "bez zmian") + (f" → {size['class']} ({size['why']})" if size else "")
    add_log(iid, user, txt, "uwaga", {"psp": {"category": cat, "subtype": sub, "mz_types": mz, "af_type": af,
                                               "flags": fl, "params": new}}, emit=False)
    team.emit("incident", f"#{iid} {inc['title']} — {txt}", inc["area_id"], "incident", str(iid), user)
    auth.audit("incident_psp", "incident", str(iid), {"category": cat, "subtype": sub, "mz_types": mz, "af_type": af,
                                                      "flags": fl, "params": params}, inc["area_id"], user=user)
    return detail(iid)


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
    from .readiness import EQ_SQL, STAFF_SQL
    rows = db.query_rows(f"""SELECT d.*, u.name unit_name, u.kind unit_kind, u.status unit_status,
                                   {EQ_SQL.format(u="d.unit_id")} equipment,
                                   {STAFF_SQL.format(u="d.unit_id", staff="u.staff_ready")} staff,
                                   coalesce((SELECT jsonb_agg(g.kind ORDER BY g.kind) FROM ops_group g
                                             WHERE g.unit_id = d.unit_id AND g.ready), '[]') groups
                            FROM op_dispatch d LEFT JOIN ops_unit u ON u.id = d.unit_id
                            WHERE d.incident_id = %s ORDER BY d.dispatched_at, d.id""", (iid,))
    return [{k: _iso(v) for k, v in r.items()} for r in rows]


def detail(iid: int) -> dict:
    inc = get(iid)
    disp = dispatches(iid)
    ewid = psp_block(inc, disp)
    out = {**inc, "log": log(iid), "dispatches": disp, "ewid": ewid}
    try:
        rows = _casualties.list_(iid)
        out["cas"] = {"items": rows, "stats": _casualties.stats(rows)}
    except Exception as e:  # noqa: BLE001
        log_.warning("poszkodowani #%s: %s", iid, e)
    try:
        from . import objects
        o = objects.near(inc["lat"], inc["lon"])
        if o:
            out["object"] = {k: o[k] for k in ("id", "name", "address", "object_code", "object_label", "floors", "height_m", "persons",
                                                "zl", "access", "hydrants", "connections", "cutoffs", "substances", "hazards",
                                                "phones", "notes", "status", "distance_m")}
    except Exception as e:  # noqa: BLE001
        log_.warning("karta obiektu #%s: %s", iid, e)
    try:    # w obrębie dużego obiektu z OSM (lotnisko, kopalnia, jezioro, zakład Seveso)
        from .api.infra import in_shapes
        w = in_shapes(inc["lat"], inc["lon"])
        if w:
            out["within"] = w
    except Exception as e:  # noqa: BLE001
        log_.warning("obrysy #%s: %s", iid, e)
    try:
        from . import actions
        out["actions"] = actions.block(inc)
    except Exception as e:  # noqa: BLE001
        log_.warning("lista działań #%s: %s", iid, e)
    try:
        from . import dispatch_rules
        out["wym"] = dispatch_rules.evaluate(inc, disp, ewid)
    except Exception as e:  # noqa: BLE001 — wymagania to podpowiedź, nie mogą zablokować karty
        log_.warning("wymagania wg wytycznych #%s: %s", iid, e)
    return out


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
           note: str | None = None, priority: int = 2, mode: str = "real", hooks: bool = True) -> dict:
    """Nowe zdarzenie. `hooks=False` — bez haków (wywołujący uzupełnia dane i sam woła `run_create_hooks`)."""
    ensure()
    if kind not in KINDS:
        raise ValueError(f"rodzaj zdarzenia: {', '.join(KINDS)}")
    if mode not in MODES:
        raise ValueError("tryb: real | exercise")
    loc = locate(lat, lon)
    title = (title or "").strip() or f"{KINDS[kind].capitalize()} — {loc['gmina'] or 'brak gminy'}"
    dflt = psp_dict.defaults(kind)
    psp0 = {"object_code": dflt["object_code"]} if dflt["object_code"] else {}
    r = db.query_rows("""INSERT INTO op_incident (kind, title, lat, lon, h3, address, area_id, kppsp_id, woj_id, priority,
                                                  mode, created_by, category, subtype, mz_types, flags, psp)
                         VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb) RETURNING id""",
                      (kind, title[:200], lat, lon, loc["h3"], address, loc["area_id"], loc["kppsp_id"], loc["woj_id"],
                       int(priority), mode, (user or {}).get("id"), dflt["category"], dflt["subtype"], dflt["mz_types"],
                       dflt["flags"], json.dumps(psp0)))[0]
    iid = r["id"]
    db.execute("""INSERT INTO op_log (incident_id, author_id, kind, text, data) VALUES (%s, %s, 'zgloszenie', %s, %s::jsonb)""",
               (iid, (user or {}).get("id"), (note or title).strip()[:4000],
                json.dumps({"address": address, "priority": priority}, ensure_ascii=False)))
    tag = " [ĆWICZENIE]" if mode == "exercise" else ""
    team.emit("incident", f"Nowe zdarzenie #{iid}{tag}: {title} ({PRIORITY.get(int(priority), '')})", loc["area_id"],
              "incident", str(iid), user)
    auth.audit("incident_create", "incident", str(iid), {"kind": kind, "title": title, "lat": lat, "lon": lon,
                                                         "mode": mode, "priority": priority}, loc["area_id"], user=user)
    if hooks:
        run_create_hooks(iid)
    return detail(iid)


def run_create_hooks(iid: int) -> None:
    for hook in list(CREATE_HOOKS):    # pakiet startowy AI: siły, strefa wstępna, SD/PPS, trasy — od razu przy zgłoszeniu
        try:
            hook(iid)
        except Exception as e:  # noqa: BLE001 — błąd AI nie może zablokować przyjęcia zgłoszenia
            logging.getLogger(__name__).exception("hak utworzenia zdarzenia #%s: %s", iid, e)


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


def recall(iid: int, unit_id: str, user: dict | None, note: str | None = None) -> dict:
    """Odwołanie zastępu (cofnięcie zadysponowania): etap „zakończony” z adnotacją „odwołany”, jednostka znów gotowa,
    wpis w dzienniku. Zastęp na miejscu albo w powrocie nie jest odwoływany (to już decyzja KDR)."""
    from .delta import resources
    ensure()
    inc = get(iid)
    rows = db.query_rows("SELECT * FROM op_dispatch WHERE incident_id = %s AND unit_id = %s", (iid, unit_id))
    u = _unit(unit_id)
    if not rows or rows[0]["status"] == "zakończony":
        raise ValueError(f"{u['name']} nie jest już w akcji przy #{iid}")
    if rows[0]["status"] in ("na miejscu", "powrót"):
        raise ValueError(f"{u['name']} jest już {rows[0]['status']} — odwołanie należy do KDR")
    db.execute("""UPDATE op_dispatch SET status = 'zakończony', done_at = now(),
                  note = trim(coalesce(note, '') || ' [odwołany]') WHERE id = %s""", (rows[0]["id"],))
    if inc["mode"] == "real":
        resources.set_status(unit_id, "gotowa", None)
    txt = f"Odwołano: {u['name']}" + (f" ({note})" if note else "")
    add_log(iid, user, txt, "dysponowanie", {"unit_id": unit_id, "recalled": True}, emit=False)
    team.emit("dispatch", f"#{iid} {inc['title']} — {txt}", inc["area_id"], "incident", str(iid), user)
    auth.audit("incident_recall", "incident", str(iid), {"unit_id": unit_id, "unit": u["name"], "note": note},
               inc["area_id"], user=user)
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
    from .readiness import EQ_SQL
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
        where.append(f"({EQ_SQL.format(u='u.id')}) ? %s")
        p.append(equipment)
    rows: list[dict] = []
    try:
        for k in (0, 1, 2):
            cells = list(h3.grid_disk(c, k))
            rows = db.query_rows(f"""
                WITH r AS (SELECT station_id, min(minutes) minutes FROM station_reach WHERE h3 = ANY(%s) GROUP BY 1)
                SELECT u.id, u.name, u.kind, u.status, round(r.minutes::numeric, 1)::float minutes,
                       round(ST_Y(u.geom)::numeric, 5)::float lat, round(ST_X(u.geom)::numeric, 5)::float lon,
                       {EQ_SQL.format(u="u.id")} equipment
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
                   {EQ_SQL.format(u="u.id")} equipment
            FROM ops_unit u WHERE {' AND '.join(where)}
            ORDER BY u.geom <-> ST_SetSRID(ST_MakePoint(%s, %s), 4326) LIMIT %s""",
                             (lon, lat, *p, lon, lat, limit + len(busy) + 5))
        rows = [{**r, "estimated": True} for r in rows if r["id"] not in busy]
    return rows[:limit]


from . import casualties as _casualties  # noqa: E402,F401 — poszkodowani zasilają ewidencję (PSP_AUTO)
from . import ewidencja as _ewidencja  # noqa: E402,F401 — przypomnienie o IzZ przy zamknięciu
from . import hazmat as _hazmat  # noqa: E402,F401 — substancja → okoliczność „subst”, propozycja ewakuacji strefy
from . import objects as _objects  # noqa: E402,F401 — karta obiektu → kod obiektu i kondygnacje (PSP_AUTO)
from .swarm.agents import initial as _initial  # noqa: E402,F401 — pakiet startowy AI przy utworzeniu zdarzenia
