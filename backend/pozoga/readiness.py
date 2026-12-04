"""Gotowość jednostek: obsada zmiany (same liczby, bez nazwisk), pojazdy ze stanem i terminem przeglądu, gotowość OSP.

* `ops_shift` — jednostka × dzień: zmiana, obsada, liczby uprawnień (dowódcy, kierowcy, KPP, nurkowie, wysokościowcy).
  OSP zgłasza gotowość i liczbę strażaków na dziś. Bez zgłoszenia obowiązuje obsada z rejestru (`staff_ready`).
* `ops_vehicle` — pojazd: typ (jak w rejestrze sprzętu), oznaczenie, stan (sprawny / w naprawie / przegląd), termin
  przeglądu, zestawy. Dysponowanie i pokrycie wymagań wytycznych liczą tylko sprawne pojazdy (`EQ_SQL`) i obsadę
  z dzisiejszej zmiany (`STAFF_SQL`).
* Dane przykładowe: pojazdy wygenerowane z przykładowego rejestru (deterministycznie, `sample = true`).
"""
from __future__ import annotations

import csv
import io
import logging
import time
from datetime import date, timedelta

import h3

from . import auth, db

log = logging.getLogger(__name__)

STATES = ("sprawny", "w naprawie", "przegląd")
VEHICLES = ("GBA", "GCBA", "SCD", "SLRt", "SRt", "SCRt", "GPr")
SHIFTS = ("I", "II", "III", "dzień")
COUNTS = {"staff": "obsada (osoby)", "commanders": "dowódcy", "drivers": "kierowcy", "kpp": "ratownicy KPP",
          "divers": "nurkowie", "height": "ratownicy wysokościowi"}
DUE_DAYS = 14
DDL_SHIFT = """CREATE TABLE IF NOT EXISTS ops_shift (unit_id text NOT NULL, day date NOT NULL, shift text, ready boolean NOT NULL DEFAULT true,
  staff int, commanders int, drivers int, kpp int, divers int, height int, note text, updated_by int,
  updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (unit_id, day));"""
DDL_VEHICLE = """CREATE TABLE IF NOT EXISTS ops_vehicle (id text PRIMARY KEY, unit_id text NOT NULL, type text NOT NULL, mark text,
  state text NOT NULL DEFAULT 'sprawny', inspection_due date, kits text[] NOT NULL DEFAULT '{}', note text,
  sample boolean NOT NULL DEFAULT false, updated_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS ops_vehicle_unit ON ops_vehicle (unit_id);"""
DDL = DDL_SHIFT + "\n" + DDL_VEHICLE
_DONE = False

# sprzęt jednostki bez niesprawnych pojazdów; obsada z dzisiejszej zmiany (albo z rejestru)
EQ_SQL = """coalesce((SELECT jsonb_object_agg(x.type, x.n) FROM (
    SELECT e.type, e.count - coalesce((SELECT count(*) FROM ops_vehicle v WHERE v.unit_id = e.unit_id AND v.type = e.type
                                        AND v.state <> 'sprawny'), 0)::int n
    FROM ops_equipment e WHERE e.unit_id = {u}) x WHERE x.n > 0), '{{}}')"""
STAFF_SQL = """coalesce((SELECT CASE WHEN s.ready THEN s.staff ELSE 0 END FROM ops_shift s WHERE s.unit_id = {u}
                         AND s.day = current_date), {staff}, 0)"""


def ensure() -> None:
    """Tabele tylko, gdy nie są widoczne w search_path (jak rejestr sił — osobny schemat nie przesłania danych)."""
    global _DONE
    if _DONE:
        return
    r = db.query_rows("SELECT to_regclass('ops_shift') s, to_regclass('ops_vehicle') v")[0]
    if r["s"] is None:
        db.execute(DDL_SHIFT)
    if r["v"] is None:
        db.execute(DDL_VEHICLE)
    _DONE = True


def ensure_sample() -> int:
    """Pojazdy przykładowe z przykładowego rejestru (raz, gdy brak pojazdów): stan i termin przeglądu deterministycznie."""
    ensure()
    if db.query_rows("SELECT 1 FROM ops_vehicle LIMIT 1"):
        return 0
    n = db.query_rows(f"""
        WITH ins AS (
          INSERT INTO ops_vehicle (id, unit_id, type, mark, state, inspection_due, sample)
          SELECT e.unit_id || ':' || e.type || ':' || g.i, e.unit_id, e.type, e.type || ' ' || g.i,
                 CASE WHEN x.h < 0.035 THEN 'w naprawie' WHEN x.h < 0.05 THEN 'przegląd' ELSE 'sprawny' END,
                 current_date + (x.h2 * 380)::int - 25, true
          FROM ops_equipment e JOIN ops_unit u ON u.id = e.unit_id AND u.sample, generate_series(1, greatest(e.count, 0)) g(i),
               LATERAL (SELECT abs(hashtext(e.unit_id || e.type || g.i))::float / 2147483647 h,
                               abs(hashtext('p' || e.unit_id || e.type || g.i))::float / 2147483647 h2) x
          WHERE e.type = ANY(%s)
          ON CONFLICT DO NOTHING RETURNING 1)
        SELECT count(*) n FROM ins""", (list(VEHICLES),))[0]["n"]
    log.info("gotowość: %d pojazdów przykładowych", n)
    return n


# ------------------------------------------------------------------ zakres obszaru
_SCOPE: dict = {"t": 0.0, "units": {}}


def _unit_areas() -> dict[str, set[str]]:
    """Jednostka → obszary (gmina, komenda, województwo) z komórki siatki; odświeżane co 10 min."""
    if time.time() - _SCOPE["t"] < 600 and _SCOPE["units"]:
        return _SCOPE["units"]
    from . import live
    from .api import area as area_api
    by_cell = area_api.hierarchy()["by_cell"]
    out = {}
    for r in db.query_rows("SELECT id, ST_Y(geom) lat, ST_X(geom) lon FROM ops_unit WHERE geom IS NOT NULL"):
        c = h3.latlng_to_cell(r["lat"], r["lon"], live.H3_GRID)
        out[r["id"]] = {i for i in (by_cell.get(c) or ()) if i}
    _SCOPE.update(t=time.time(), units=out)
    return out


def unit_ids(area_id: str | None) -> list[str] | None:
    """Jednostki w obszarze (None = cały kraj)."""
    if not area_id or area_id == "pl":
        return None
    return sorted(u for u, a in _unit_areas().items() if area_id in a)


# ------------------------------------------------------------------ odczyt
def summary(area_id: str | None = None, today: date | None = None) -> dict:
    """Gotowość w obszarze: pojazdy wg stanu, przeglądy w ciągu 14 dni i po terminie, niesprawne, zgłoszenia zmian i OSP."""
    ensure()
    today = today or date.today()
    ids = unit_ids(area_id)
    f, p = ("AND v.unit_id = ANY(%s)", [ids]) if ids is not None else ("", [])
    fu, pu = ("AND u.id = ANY(%s)", [ids]) if ids is not None else ("", [])
    veh = db.query_rows(f"""SELECT v.state, count(*)::int n, bool_or(v.sample) sample FROM ops_vehicle v WHERE true {f}
                            GROUP BY v.state""", tuple(p))
    due = db.query_rows(f"""SELECT v.id, v.unit_id, u.name unit_name, v.type, v.mark, v.state, v.inspection_due
                            FROM ops_vehicle v JOIN ops_unit u ON u.id = v.unit_id
                            WHERE v.inspection_due <= %s {f} ORDER BY v.inspection_due, u.name LIMIT 200""",
                        (today + timedelta(days=DUE_DAYS), *p))
    broken = db.query_rows(f"""SELECT v.id, v.unit_id, u.name unit_name, v.type, v.mark, v.state, v.note
                               FROM ops_vehicle v JOIN ops_unit u ON u.id = v.unit_id
                               WHERE v.state <> 'sprawny' {f} ORDER BY u.name, v.type LIMIT 200""", tuple(p))
    units = db.query_rows(f"""SELECT u.kind, coalesce(u.ksrg, false) ksrg, count(*)::int n,
                                     count(*) FILTER (WHERE u.status = 'gotowa')::int ready,
                                     count(s.unit_id)::int declared, count(*) FILTER (WHERE s.unit_id IS NOT NULL AND s.ready)::int declared_ready,
                                     coalesce(sum(CASE WHEN s.unit_id IS NOT NULL THEN CASE WHEN s.ready THEN s.staff ELSE 0 END
                                                       ELSE u.staff_ready END), 0)::int staff
                              FROM ops_unit u LEFT JOIN ops_shift s ON s.unit_id = u.id AND s.day = %s
                              WHERE true {fu} GROUP BY 1, 2 ORDER BY 1 DESC, 2 DESC""", (today, *pu))
    iso = lambda rows: [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()} for r in rows]  # noqa: E731
    by = {r["state"]: r["n"] for r in veh}
    return {"area_id": area_id or "pl", "day": today.isoformat(), "vehicles": {s: by.get(s, 0) for s in STATES},
            "vehicles_total": sum(by.values()), "sample": any(r["sample"] for r in veh),
            "due": iso([r for r in due if r["inspection_due"] >= today]), "overdue": iso([r for r in due if r["inspection_due"] < today]),
            "broken": iso(broken), "units": units, "due_days": DUE_DAYS}


def units(area_id: str | None, today: date | None = None, limit: int = 400) -> list[dict]:
    """Jednostki obszaru z dzisiejszą zmianą i pojazdami (tabela gotowości)."""
    ensure()
    today = today or date.today()
    ids = unit_ids(area_id)
    f, p = ("WHERE u.id = ANY(%s)", [ids]) if ids is not None else ("", [])
    rows = db.query_rows(f"""
        SELECT u.id, u.name, u.kind, coalesce(u.ksrg, false) ksrg, u.status, u.staff_ready, u.sample,
               to_jsonb(s) - 'unit_id' - 'updated_by' shift,
               coalesce((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'type', v.type, 'mark', v.mark, 'state', v.state,
                                 'inspection_due', v.inspection_due, 'kits', v.kits, 'note', v.note) ORDER BY v.type, v.mark)
                         FROM ops_vehicle v WHERE v.unit_id = u.id), '[]') vehicles
        FROM ops_unit u LEFT JOIN ops_shift s ON s.unit_id = u.id AND s.day = %s {f}
        ORDER BY u.kind DESC, u.name LIMIT %s""", (today, *p, limit))
    return [{**r, "shift": r["shift"]} for r in rows]


# ------------------------------------------------------------------ zapis
def _area_of(uid: str) -> str | None:
    a = _unit_areas().get(uid) or set()
    return next((x for x in a if x.startswith("gmi:")), None) or next(iter(a), None)


def set_shift(uid: str, user: dict | None, day: date | None = None, **vals) -> dict:
    ensure()
    if not db.query_rows("SELECT 1 FROM ops_unit WHERE id = %s", (uid,)):
        raise LookupError(f"Nie ma jednostki {uid}")
    day = day or date.today()
    if abs((day - date.today()).days) > 31:
        raise ValueError("dzień: najwyżej 31 dni od dziś")
    shift = vals.pop("shift", None)
    if shift is not None and shift not in SHIFTS:
        raise ValueError(f"zmiana: {', '.join(SHIFTS)}")
    ready = bool(vals.pop("ready", True))
    note = (vals.pop("note", None) or "").strip()[:200] or None
    nums = {}
    for k, v in vals.items():
        if k not in COUNTS:
            raise ValueError(f"nieznane pole {k}")
        if v is not None and not 0 <= int(v) <= 200:
            raise ValueError(f"{COUNTS[k]}: 0–200")
        nums[k] = int(v) if v is not None else None
    staff = nums.get("staff")
    for k, v in nums.items():
        if k != "staff" and v is not None and staff is not None and v > staff:
            raise ValueError(f"{COUNTS[k]} ({v}) więcej niż obsada ({staff})")
    cols = ["shift", "ready", "note", *COUNTS]
    row = {"shift": shift, "ready": ready, "note": note, **{k: nums.get(k) for k in COUNTS}}
    db.execute(f"""INSERT INTO ops_shift (unit_id, day, {', '.join(cols)}, updated_by)
                   VALUES (%s, %s, {', '.join(['%s'] * len(cols))}, %s)
                   ON CONFLICT (unit_id, day) DO UPDATE SET {', '.join(f'{c} = EXCLUDED.{c}' for c in cols)},
                     updated_by = EXCLUDED.updated_by, updated_at = now()""",
               (uid, day, *[row[c] for c in cols], (user or {}).get("id")))
    auth.audit("shift_set", "unit", uid, {"day": day.isoformat(), **row}, _area_of(uid), user=user)
    return row


def upsert_vehicle(user: dict | None, v: dict) -> dict:
    ensure()
    uid = v.get("unit_id")
    if not db.query_rows("SELECT 1 FROM ops_unit WHERE id = %s", (uid,)):
        raise LookupError(f"Nie ma jednostki {uid}")
    typ = v.get("type")
    from .delta import resources
    if typ not in resources.EQUIPMENT:
        raise ValueError(f"typ: {', '.join(resources.EQUIPMENT)}")
    state = v.get("state") or "sprawny"
    if state not in STATES:
        raise ValueError(f"stan: {', '.join(STATES)}")
    due = v.get("inspection_due")
    if isinstance(due, str):
        due = date.fromisoformat(due) if due else None
    kits = [k for k in (v.get("kits") or []) if k]
    bad = [k for k in kits if k not in resources.EQUIPMENT]
    if bad:
        raise ValueError(f"zestawy: nieznane {', '.join(bad)}")
    vid = v.get("id") or f"{uid}:{typ}:{(v.get('mark') or '').strip() or int(time.time() * 1000) % 100000}"
    db.execute("""INSERT INTO ops_vehicle (id, unit_id, type, mark, state, inspection_due, kits, note, sample)
                  VALUES (%s, %s, %s, %s, %s, %s, %s, %s, false)
                  ON CONFLICT (id) DO UPDATE SET unit_id = EXCLUDED.unit_id, type = EXCLUDED.type, mark = EXCLUDED.mark,
                    state = EXCLUDED.state, inspection_due = EXCLUDED.inspection_due, kits = EXCLUDED.kits, note = EXCLUDED.note,
                    sample = false, updated_at = now()""",
               (vid, uid, typ, (v.get("mark") or "").strip()[:40] or None, state, due, kits, (v.get("note") or "").strip()[:200] or None))
    auth.audit("vehicle_set", "vehicle", vid, {"unit_id": uid, "type": typ, "state": state,
                                                "inspection_due": due.isoformat() if due else None}, _area_of(uid), user=user)
    r = db.query_rows("SELECT * FROM ops_vehicle WHERE id = %s", (vid,))[0]
    return {k: (x.isoformat() if hasattr(x, "isoformat") else x) for k, x in r.items()}


CSV_COLUMNS = ["id", "unit_id", "type", "mark", "state", "inspection_due", "kits", "note"]


def export_csv(area_id: str | None) -> str:
    ensure()
    ids = unit_ids(area_id)
    f, p = ("WHERE unit_id = ANY(%s)", (ids,)) if ids is not None else ("", ())
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(CSV_COLUMNS)
    for r in db.query_rows(f"SELECT * FROM ops_vehicle {f} ORDER BY unit_id, type, mark", p):
        w.writerow([r["id"], r["unit_id"], r["type"], r["mark"] or "", r["state"], r["inspection_due"] or "",
                    ",".join(r["kits"] or []), r["note"] or ""])
    return buf.getvalue()


def import_csv(user: dict | None, text: str, allowed=None) -> dict:
    """CSV (separator ; lub ,): id;unit_id;type;mark;state;inspection_due;kits;note. `allowed(unit_id)` — obszar konta."""
    sample = text[:2000]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    ok, errors = 0, []
    for i, row in enumerate(csv.DictReader(io.StringIO(text), delimiter=delim), start=2):
        try:
            if allowed and not allowed(row.get("unit_id")):
                raise ValueError("jednostka spoza obszaru konta")
            upsert_vehicle(user, {**row, "kits": [k.strip() for k in (row.get("kits") or "").replace("|", ",").split(",")],
                                  "id": row.get("id") or None})
            ok += 1
        except (KeyError, ValueError, LookupError) as e:
            errors.append({"line": i, "error": str(e)})
    return {"imported": ok, "errors": errors[:50]}
