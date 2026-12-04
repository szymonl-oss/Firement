"""Pulpit obszaru: jeden obraz sytuacji dla każdego szczebla — kraj (KG PSP) → województwo (KW PSP) →
komenda powiatowa/miejska PSP → gmina.

Obszar to zbiór komórek siatki H3 r6 (`grid_cell`): województwo i komenda po swoich kolumnach, gmina po
`gmi_id`; mała gmina bez środka żadnej komórki dostaje komórkę zawierającą swój punkt (wynik przybliżony —
oznaczany `approx`). Hierarchia (komenda → województwo, gmina → komenda) to większość komórek; liczona raz
i trzymana w pamięci.

Rekomendacje Delty powstają na poziomie komendy i województwa (scalone KW), więc dla obszaru:
* kraj — wszystkie; województwo — jego KW i komendy (`woj_id`);
* komenda — swoje oraz te z poziomu województwa, których komórki obejmują komendę;
* gmina — rekomendacje jej komendy i województwa, których komórki obejmują gminę.
"""
from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache

import h3
import pandas as pd
from fastapi import APIRouter, HTTPException

from .. import db
from ..delta import actions, engine, scenarios
from ..delta.infra_exposure import RELEVANT_POINTS
from .ops import _cache, _cached

router = APIRouter(prefix="/api/area")

LEVELS = ("pl", "woj", "kppsp", "gmi")
CHILD = {"pl": "woj", "woj": "kppsp", "kppsp": "gmi", "gmi": None}
LEVEL_LABEL = {"pl": "kraj", "woj": "województwo", "kppsp": "komenda PSP", "gmi": "gmina"}
PL_BBOX = [14.07, 49.0, 24.15, 54.84]
SIMPLIFY = {"woj": 0.004, "kppsp": 0.002, "gmi": 0.001}
GMI_TYPE = {"1": "gmina miejska", "2": "gmina wiejska", "3": "gmina miejsko-wiejska"}
OPEN = ("nowa", "przyjęta")
_H: dict = {}


def short_name(name: str, level: str, aid: str = "") -> str:
    if level == "kppsp":
        return (name.replace("Komenda Powiatowa Państwowej Straży Pożarnej", "KP PSP")
                .replace("Komenda Miejska Państwowej Straży Pożarnej", "KM PSP"))
    if level == "woj":
        return f"woj. {name}"
    return name


def gmina_type(aid: str) -> str | None:
    return GMI_TYPE.get(aid[-1:]) if aid.startswith("gmi:") else None


def hierarchy() -> dict:
    """Komórki i rodzice każdej jednostki (pamięć procesu, odświeżana co godzinę)."""
    if _H and time.time() - _H["at"] < 3600:
        return _H
    cells = db.query_rows("SELECT h3, woj_id, kppsp_id, gmi_id FROM grid_cell")
    by: dict[str, list[str]] = defaultdict(list)
    for c in cells:
        for k in ("woj_id", "kppsp_id", "gmi_id"):
            if c[k]:
                by[c[k]].append(c["h3"])
    cell = {c["h3"]: c for c in cells}
    units = {u["id"]: u for u in db.query_rows("""
        SELECT id, level, name, ST_Y(ST_PointOnSurface(geom)) lat, ST_X(ST_PointOnSurface(geom)) lon
        FROM admin_unit WHERE level IN ('woj', 'kppsp', 'gmi')""")}
    approx = set()
    for uid, u in units.items():            # mała gmina: komórka zawierająca jej punkt
        if not by.get(uid):
            c = h3.latlng_to_cell(u["lat"], u["lon"], 6)
            if c in cell:
                by[uid].append(c)
                approx.add(uid)
    parent: dict[str, str] = {}
    for uid, u in units.items():
        col = {"kppsp": "woj_id", "gmi": "kppsp_id"}.get(u["level"])
        if col and by.get(uid):
            top = Counter(cell[c][col] for c in by[uid] if cell[c][col]).most_common(1)
            if top:
                parent[uid] = top[0][0]
    for uid, u in units.items():
        if u["level"] == "woj":
            parent[uid] = "pl"
    children: dict[str, list[str]] = defaultdict(list)
    for uid, p in parent.items():
        children[p].append(uid)
    _H.clear()
    _H.update({"at": time.time(), "cells": dict(by), "units": units, "parent": parent, "children": dict(children),
               "approx": approx, "all_cells": list(cell),
               "by_cell": {h: (c["woj_id"], c["kppsp_id"], c["gmi_id"]) for h, c in cell.items()}})
    return _H


def unit(aid: str) -> dict:
    H = hierarchy()
    if aid == "pl":
        return {"id": "pl", "level": "pl", "name": "Polska", "short": "Polska", "level_label": LEVEL_LABEL["pl"],
                "parents": [], "bbox": PL_BBOX, "lat": 52.0, "lon": 19.3, "cells": H["all_cells"], "approx": False}
    u = H["units"].get(aid)
    if u is None:
        raise HTTPException(404, "Nieznany obszar")
    chain, p = [], H["parent"].get(aid)
    while p:
        chain.insert(0, p)
        p = H["parent"].get(p) if p != "pl" else None
    parents = [{"id": x, "level": "pl" if x == "pl" else H["units"][x]["level"],
                "short": "Polska" if x == "pl" else short_name(H["units"][x]["name"], H["units"][x]["level"])} for x in chain]
    cells = H["cells"].get(aid, [])
    lats = [h3.cell_to_latlng(c)[0] for c in cells] or [u["lat"]]
    lons = [h3.cell_to_latlng(c)[1] for c in cells] or [u["lon"]]
    return {"id": aid, "level": u["level"], "name": u["name"], "short": short_name(u["name"], u["level"]),
            "type": gmina_type(aid), "level_label": LEVEL_LABEL[u["level"]], "parents": parents,
            "bbox": [round(min(lons) - 0.06, 3), round(min(lats) - 0.04, 3), round(max(lons) + 0.06, 3), round(max(lats) + 0.04, 3)],
            "lat": round(u["lat"], 4), "lon": round(u["lon"], 4), "cells": cells, "approx": aid in H["approx"]}


def ancestors(aid: str) -> list[str]:
    H, out, p = hierarchy(), [], hierarchy()["parent"].get(aid)
    while p and p != "pl":
        out.append(p)
        p = H["parent"].get(p)
    return out


# ------------------------------------------------------------------ rekomendacje w zakresie obszaru
def scoped_recommendations(scope: str, scenario: str, issued: date, limit: int = 300) -> list[dict]:
    """Rekomendacje Delty dla obszaru (reguły w docstringu modułu); z poziomu wyższego oznaczone `scope_from`."""
    u = unit(scope)
    where, p = ["issued = %s", "scenario = %s"], [issued, scenario]
    up = ancestors(scope)
    if u["level"] == "woj":
        where.append("(area_id = %s OR payload->>'woj_id' = %s)")
        p += [scope, scope]
    elif u["level"] == "kppsp":
        where.append("(area_id = %s OR (area_id = ANY(%s) AND payload->'cells' ?| %s))")
        p += [scope, up, u["cells"]]
    elif u["level"] == "gmi":
        where.append("(area_id = ANY(%s) AND payload->'cells' ?| %s)")
        p += [up, u["cells"]]
    rows = [r["payload"] for r in db.query_rows(
        f"SELECT payload FROM delta_reco WHERE {' AND '.join(where)} ORDER BY rank LIMIT %s", p + [limit])]
    names = hierarchy()["units"]
    for r in rows:
        a = r.get("area_id") or ""
        if u["level"] in ("kppsp", "gmi") and a != scope and a in names:
            r["scope_from"] = LEVEL_LABEL[names[a]["level"]]
    return rows


def with_status(rows: list[dict]) -> list[dict]:
    ids = [r["id"] for r in rows]
    cur, prev = actions.current(ids), actions.previous(ids)
    for r in rows:
        c = cur.get(r["id"])
        r["status"] = c["status"] if c else "nowa"
        r["status_info"] = c
        r["prev_status"] = prev.get(r["id"])
    return rows


# ------------------------------------------------------------------ agregaty
def _when(d: date | None, d0: date) -> str:
    if d is None:
        return ""
    k = (d - d0).days
    return {0: "dziś", 1: "jutro", 2: "pojutrze"}.get(k, d.strftime("%d.%m"))


def _hazard_cells(scenario: str, d0: date, cells: list[str] | None) -> list[dict]:
    """Per komórka × zagrożenie (poziom ≥ 2): maks. poziom i najwcześniejszy dzień tego poziomu."""
    f, p = ("AND h3 = ANY(%s)", [cells]) if cells is not None else ("", [])
    return db.query_rows(f"""
        SELECT h3, hazard, max(level) mx, (array_agg(date ORDER BY level DESC, date))[1] d
        FROM hazard_cell WHERE scenario = %s AND date >= %s AND level >= 2 {f} GROUP BY 1, 2""", [scenario, d0] + p)


# komórki obiektu: obrys (wszystkie pokryte komórki r6) albo komórka punktu
_CELLS_AREA = """SELECT id, h3 FROM infra_area_cell UNION ALL
                 SELECT id, h3 FROM infra x WHERE length_km IS NULL AND NOT EXISTS (SELECT 1 FROM infra_area_cell a WHERE a.id = x.id)"""
_CELLS_POINT = "SELECT id, h3 FROM infra WHERE length_km IS NULL"


def _cells_sql() -> str:
    try:
        return _cached("infra:area_cell", 600, lambda: _CELLS_AREA if db.query_rows(
            "SELECT 1 FROM pg_tables WHERE tablename = 'infra_area_cell'") else _CELLS_POINT)
    except Exception:  # noqa: BLE001
        return _CELLS_POINT


def _infra_hot(scenario: str, d0: date, cells: list[str] | None) -> list[dict]:
    """Obiekty (krytyczność ≥ 2) w komórkach z zagrożeniem ≥ wysokie, na które to zagrożenie działa
    (te same reguły co rekomendacja „ochrona infrastruktury”); jeden wiersz na obiekt — najgroźniejsze zagrożenie."""
    from ..ingest.infra import KINDS
    f, p = ("AND h3 = ANY(%s)", [cells]) if cells is not None else ("", [])
    _CELLS = _cells_sql()
    try:
        rows = db.query_rows(f"""
            WITH hot AS (SELECT h3, hazard, max(level) lv, min(date) d FROM hazard_cell
                         WHERE scenario = %s AND date >= %s AND level >= 3 {f} GROUP BY 1, 2)
            SELECT i.id, i.kind, i.sector, i.name, i.crit, i.lat, i.lon, i.isok, i.h3, hot.hazard, hot.lv level, hot.d date
            FROM infra i JOIN ({_CELLS}) ic ON ic.id = i.id JOIN hot ON hot.h3 = ic.h3
            WHERE i.crit >= 2 AND i.length_km IS NULL AND (hot.hazard <> 'flood' OR i.isok >= 2)
            ORDER BY hot.lv DESC, i.crit DESC, i.isok DESC""", [scenario, d0] + p)
    except Exception:  # noqa: BLE001 — brak tabeli infra
        return []
    seen, out = set(), []
    for r in rows:
        rel = RELEVANT_POINTS.get(r["hazard"])
        if r["id"] in seen or (rel is not None and r["kind"] not in rel):
            continue
        seen.add(r["id"])
        r["label"] = KINDS[r["kind"]][0]
        r["hazard_name"] = engine.HAZARDS.get(r["hazard"], r["hazard"])
        r["date"] = r["date"].isoformat()
        out.append(r)
    return out


HZ_SHORT = {"wildfire": "pożary", "flood": "powódź", "wind": "wichury i burze", "heat": "upał i susza", "cold": "mróz i oblodzenie"}


def _fire_day(day: date | None) -> date:
    """Dzień analizy mapy pożarowej — jak `default_day` w /api/meta."""
    if day:
        return day
    r = db.query_rows("""SELECT COALESCE((SELECT min(date) FROM weather_daily WHERE is_forecast AND date >= current_date),
                                         (SELECT max(date) FROM risk_daily WHERE date <= current_date)) d""")
    return (r and r[0]["d"]) or date.today()


def _risk_by_cell(d: date) -> dict[str, int]:
    """Klasa ryzyka pożaru (model) per komórka dla dnia — jedno zapytanie po indeksie daty (cache 10 min)."""
    return _cached(f"area:risk:{d}", 600, lambda: {r["h3"]: r["risk_class"] for r in db.query_rows(
        "SELECT h3, risk_class FROM risk_daily WHERE date = %s", (d,))})


VULNERABLE = ("szpital", "pogotowie", "dps", "przedszkole", "szkola")


def _area_admin(cells: list[str] | None) -> set[str] | None:
    """Powiaty i województwa, w których leżą komórki obszaru (ostrzeżenia IMGW wydawane są na powiat / województwo)."""
    if cells is None:
        return None
    return {x for r in db.query_rows("SELECT DISTINCT pow_id, woj_id FROM grid_cell WHERE h3 = ANY(%s)", (cells,))
            for x in (r["pow_id"], r["woj_id"]) if x}


def _area_warnings(scenario: str, d0: date, admin: set[str] | None) -> dict:
    """Ostrzeżenia IMGW (i syntetyczne w ćwiczeniu) obowiązujące w obszarze: jedno na zdarzenie × stopień, do kiedy."""
    w = _cached(f"area:warn:{d0}:{scenario}", 600, lambda: engine._active_warnings(d0, scenarios.get(scenario)).to_dict("records"))
    by: dict[tuple, dict] = {}
    for r in w:
        areas = [a for a in (r["areas"] or []) if admin is None or a in admin]
        if not areas:
            continue
        lvl = max(0, int(r["level"] or 0)) if r["level"] == r["level"] else 0
        ev = str(r["event"]).removeprefix(scenarios.TAG) if hasattr(scenarios, "TAG") else str(r["event"])
        k = (ev, lvl, r["source"])
        vt = str(r["valid_to"])[:16].replace("T", " ")
        x = by.setdefault(k, {"event": ev, "level": lvl, "source": r["source"], "hazard": engine.warning_hazard(r["event"]),
                              "valid_to": vt, "n_areas": 0, "synthetic": str(r["id"]).startswith("x:")})
        x["n_areas"] += len(areas)
        x["valid_to"] = max(x["valid_to"], vt)
    rows = sorted(by.values(), key=lambda x: (-x["level"], x["event"]))
    for x in rows:
        if x["valid_to"] >= "2099":
            x["valid_to"] = None          # do odwołania
    return {"total": len(rows), "items": rows[:12]}


def _area_hydro(scenario: str, d0: date, cells: list[str] | None) -> dict:
    """Wodowskazy w komórkach obszaru i sąsiednich ze stanem ≥ 2 (blisko ostrzegawczego i rośnie) — najgroźniejsze najpierw."""
    def load():
        out = []
        for r in engine._hydro_status(scenarios.get(scenario), d0).itertuples():
            lvl, why = engine.hydro_level(r)
            if lvl >= 2:
                out.append({"id": r.id, "name": r.name, "river": r.river, "level": lvl, "why": why,
                            "level_cm": float(r.level_cm), "lat": float(r.lat), "lon": float(r.lon),
                            "h3": h3.latlng_to_cell(r.lat, r.lon, 6)})
        return out
    rows = _cached(f"area:hydro:{d0}:{scenario}", 600, load)
    if cells is not None:
        near = set(cells)
        for c in cells:
            near.update(h3.grid_disk(c, 1))
        rows = [r for r in rows if r["h3"] in near]
    rows = sorted(rows, key=lambda r: (-r["level"], r["name"] or ""))
    return {"alarm": sum(r["level"] >= 4 for r in rows), "warn": sum(r["level"] == 3 for r in rows),
            "rising": sum(r["level"] == 2 for r in rows), "items": [{k: v for k, v in r.items() if k != "h3"} for r in rows[:12]]}


def _vulnerable(cells: list[str], hot: dict[str, set[str]], lv: str) -> dict:
    """Obiekty wrażliwe (OSM): szpitale (z SOR), pogotowie, DPS, przedszkola, szkoły; flagi: strefa zalewowa ISOK Q 1%,
    komórka z prognozowanym zagrożeniem ≥ wysokie w 72 h (powódź — tylko obiekt w strefie Q 1%, jak dla infrastruktury)."""
    from ..ingest.infra import KINDS
    try:
        rows = db.query_rows("""SELECT id, kind, name, crit, isok, h3, lat, lon, (attrs->>'emergency') = 'yes' sor
                                FROM infra WHERE kind = ANY(%s) AND h3 = ANY(%s)""", (list(VULNERABLE), cells))
    except Exception:  # noqa: BLE001 — brak tabeli infra
        return {"kinds": [], "items": [], "flagged": 0}
    for r in rows:
        q1 = (r["isok"] or 0) >= 2
        hz = [z for z in sorted(hot.get(r["h3"], ())) if z != "flood" or q1]
        r["hazard"] = engine.HAZARDS.get(hz[0], hz[0]) if hz else None
    kinds = []
    for k in VULNERABLE:
        rs = [r for r in rows if r["kind"] == k]
        kinds.append({"kind": k, "label": KINDS[k][0], "n": len(rs), "in_q1": sum((r["isok"] or 0) >= 2 for r in rs),
                      "in_hazard": sum(r["hazard"] is not None for r in rs), "sor": sum(bool(r["sor"]) for r in rs) if k == "szpital" else None})
    for r in rows:
        r["label"] = KINDS[r["kind"]][0]
        r["q1"] = (r.pop("isok") or 0) >= 2
        r.pop("h3")
        r["sor"] = bool(r["sor"])
    order = {k: i for i, k in enumerate(VULNERABLE)}
    rows.sort(key=lambda r: (-(bool(r["hazard"]) + r["q1"]), order[r["kind"]], r["name"] or "~"))
    flagged = [r for r in rows if r["hazard"] or r["q1"]]
    items = rows[:60] if lv == "gmi" else flagged[:30]
    return {"kinds": kinds, "items": items, "flagged": len(flagged)}


@lru_cache(maxsize=1)
def _pop() -> pd.DataFrame:
    """Ludność komórek (Kontur → GUS) i udział zabudowy w strefie Q 1% — do „~N mieszkańców w strefie”."""
    try:
        return db.query_df("""SELECT h3, coalesce(population, 0) population, coalesce(buildings, 0) buildings,
                                      coalesce(bld_q1, 0) bld_q1 FROM grid_cell""").set_index("h3")
    except Exception:  # noqa: BLE001 — przed `make population`
        return pd.DataFrame(columns=["population", "buildings", "bld_q1"])


def _people(cells: list[str], hazard: str) -> int:
    from ..delta.engine import people
    pop = _pop()
    return people(pop.reindex([c for c in cells if c in pop.index]), hazard) if len(pop) else 0


def build(aid: str, scenario: str, d0: date, day: date | None = None) -> dict:
    u = unit(aid)
    cells = None if aid == "pl" else u["cells"]
    lv = u["level"]

    # zagrożenia 72 h
    hc = _hazard_cells(scenario, d0, cells)
    per: dict[str, dict] = {}
    for r in hc:
        x = per.setdefault(r["hazard"], {"mx": 0, "d": None, "c2": 0, "c3": 0, "h2": [], "h3": []})
        x["c2"] += 1
        x["c3"] += r["mx"] >= 3
        x["h2"].append(r["h3"])
        if r["mx"] >= 3:
            x["h3"].append(r["h3"])
        if r["mx"] > x["mx"] or (r["mx"] == x["mx"] and r["d"] < x["d"]):
            x["mx"], x["d"] = r["mx"], r["d"]
    f, p = ("AND h3 = ANY(%s)", [cells]) if cells is not None else ("", [])
    reasons: dict[str, list[str]] = {}
    for r in db.query_rows(f"""SELECT hazard, rs, count(*) n FROM hazard_cell, unnest(reasons) rs
                               WHERE scenario = %s AND date >= %s AND level >= 2 {f}
                               GROUP BY 1, 2 ORDER BY 1, 3 DESC""", [scenario, d0] + p):
        lst = reasons.setdefault(r["hazard"], [])
        txt = r["rs"].split(":")[0] if r["rs"].startswith("wodowskaz") and lv == "pl" else r["rs"]
        if len(lst) < 2 and txt not in lst:
            lst.append(txt)
    hazards = []
    for hz, name in engine.HAZARDS.items():
        x = per.get(hz, {"mx": 0, "d": None, "c2": 0, "c3": 0})
        mx = max(1, x["mx"]) if x["mx"] else 1
        hazards.append({"hazard": hz, "name": name, "level": mx, "level_name": engine.LEVELS[mx],
                        "date": x["d"].isoformat() if x["d"] else None, "when": _when(x["d"], d0),
                        "cells_2plus": x["c2"], "cells_3plus": x["c3"], "reasons": reasons.get(hz, []),
                        "people_2plus": _people(x.get("h2", []), hz), "people_3plus": _people(x.get("h3", []), hz)})
    worst = sorted(hazards, key=lambda h: (-h["level"], h["date"] or "9"))[0]
    status = {"level": worst["level"], "level_name": worst["level_name"], "hazard": worst["hazard"] if worst["level"] >= 2 else None,
              "text": (f"{worst['name']} — {worst['level_name']} {worst['when']}".strip() if worst["level"] >= 2
                       else "Brak istotnych zagrożeń w najbliższych 72 h"),
              "also": [f"{HZ_SHORT.get(h['hazard'], h['name'])} — {h['level_name']} {h['when']}".strip()
                       for h in hazards if h is not worst and h["level"] >= 2]}
    status["people"] = (worst["people_3plus"] if worst["level"] >= 3 else worst["people_2plus"]) if worst["level"] >= 2 else 0
    pop = _pop()
    population = int(pop.population.sum() if cells is None else pop.population.reindex(cells).fillna(0).sum()) if len(pop) else None

    # najbliższe godziny (tylko stan rzeczywisty)
    nowcast = []
    if not scenario:
        try:
            for r in db.query_rows(f"""SELECT hazard, max(level) mx, min(ts) FILTER (WHERE level >= 2) first,
                                              (array_agg(reasons[1] ORDER BY level DESC))[1] reason
                                       FROM nowcast_cell WHERE ts >= now() - interval '1 hour' {f}
                                       GROUP BY 1 ORDER BY 2 DESC""", p):
                nowcast.append({"hazard": r["hazard"], "name": engine.HAZARDS.get(r["hazard"], r["hazard"]),
                                "level": r["mx"], "level_name": engine.LEVELS[r["mx"]],
                                "first": r["first"].isoformat() if r["first"] else None, "reason": r["reason"]})
        except Exception:  # noqa: BLE001 — brak nowcastu
            nowcast = []

    # do zrobienia
    recs = with_status(scoped_recommendations(aid, scenario, d0))
    by_status = Counter(r["status"] for r in recs)
    open_recs = [r for r in recs if r["status"] in OPEN]
    deficits = [r["title"] for r in open_recs if r.get("kind") == "sprzęt"][:3]

    # infrastruktura
    hot = _infra_hot(scenario, d0, cells)
    sectors = Counter(r["sector"] for r in hot)
    try:
        q1 = db.query_rows(f"""SELECT count(*) n FROM infra WHERE crit >= 3 AND length_km IS NULL AND isok >= 2 {f}""", p)[0]["n"]
    except Exception:  # noqa: BLE001
        q1 = None

    # siły i środki (rejestr Delty) oraz jednostki w obszarze
    geo = "" if aid == "pl" else "JOIN admin_unit a ON a.id = %s AND ST_Contains(a.geom, u.geom)"
    gp = [] if aid == "pl" else [aid]
    try:
        units = db.query_rows(f"""SELECT u.kind, u.status, count(*) n, bool_or(u.sample) sample FROM ops_unit u {geo}
                                  GROUP BY 1, 2 ORDER BY 1, 2""", gp)
    except Exception:  # noqa: BLE001
        units = []
    forces = {"units": units, "ready": sum(x["n"] for x in units if x["status"] == "gotowa"),
              "total": sum(x["n"] for x in units), "sample": any(x["sample"] for x in units), "deficits": deficits}

    # pożary (dzień analizy mapy pożarowej)
    fd = _fire_day(day)
    col = {"woj": "woj_id", "kppsp": "kppsp_id", "gmi": "gmi_id"}.get(lv)
    inc_f, inc_p = (f"AND {col} = %s", [aid]) if col else ("", [])
    fires = db.query_rows(f"""
        SELECT (SELECT count(*) FROM incident WHERE start_ts::date <= %s AND end_ts >= (%s::date - interval '36 hours') {inc_f}) active,
               (SELECT count(*) FROM hotspot WHERE NOT is_static AND acq_date BETWEEN %s::date - 1 AND %s
                  {'AND h3_r6 = ANY(%s)' if cells is not None else ''}) hs_24h
    """, [fd, fd] + inc_p + [fd, fd] + ([cells] if cells is not None else []))[0]
    risk = _risk_by_cell(fd)
    rv = [risk[c] for c in (u["cells"] if cells is not None else risk) if c in risk]
    fires["risk_max"] = max(rv) if rv else None
    fires["risk_high_cells"] = sum(v >= 3 for v in rv)
    fires["day"] = fd.isoformat()

    # jednostki ochrony przeciwpożarowej na terenie i dojazd PSP (komenda, gmina)
    stations = None
    if lv in ("kppsp", "gmi"):
        st = db.query_rows("""SELECT f.name, f.kind FROM fire_station f JOIN admin_unit a ON a.id = %s
                              AND ST_Contains(a.geom, f.geom) ORDER BY (f.kind = 'PSP') DESC, f.name""", (aid,))
        reach = db.query_rows("""SELECT min(x.m) best, max(x.m) worst FROM (
                                   SELECT sr.h3, min(sr.minutes) m FROM station_reach sr JOIN fire_station s ON s.id = sr.station_id
                                   WHERE s.kind = 'PSP' AND sr.h3 = ANY(%s) GROUP BY 1) x""", (u["cells"],))[0]
        stations = {"psp": sum(s["kind"] == "PSP" for s in st), "osp": sum(s["kind"] != "PSP" for s in st),
                    "list": st[:40] if lv == "gmi" else [],
                    "psp_minutes": [round(float(reach["best"]), 1), round(float(reach["worst"]), 1)] if reach["best"] is not None else None}

    # ostrzeżenia, wodowskazy, obiekty wrażliwe
    warnings = _area_warnings(scenario, d0, _area_admin(cells))
    hydro = _area_hydro(scenario, d0, cells)
    vulnerable = None
    if lv in ("kppsp", "gmi"):
        hot_cells: dict[str, set[str]] = defaultdict(set)
        for r in hc:
            if r["mx"] >= 3:
                hot_cells[r["h3"]].add(r["hazard"])
        vulnerable = _vulnerable(u["cells"], hot_cells, lv)

    # zmiany od poprzedniego wydania (archiwum; wspólne dla wszystkich użytkowników)
    issue_changes = None
    if not scenario:
        from ..delta import archive
        H = hierarchy()
        kids = {k: short_name(H["units"][k]["name"], H["units"][k]["level"]) for k in H["children"].get(aid, [])
                if k in H["units"]}
        kp = next((p for p in ancestors(aid) if p.startswith("kppsp:")), None) if lv == "gmi" else None
        issue_changes = archive.changes(aid, cells, kids, kp)

    outline = None
    if aid != "pl":
        g = db.query_rows(f"SELECT ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, {SIMPLIFY[lv]}), 4) g FROM admin_unit WHERE id = %s",
                          (aid,))
        outline = json.loads(g[0]["g"]) if g and g[0]["g"] else None

    return {"area": {k: v for k, v in u.items() if k != "cells"}, "n_cells": len(u["cells"]), "issued": d0.isoformat(),
            "population": population,
            "scenario": scenario, "status": status, "hazards": hazards, "nowcast": nowcast,
            "recommendations": {"total": len(recs), "open": len(open_recs), "by_status": dict(by_status), "top": open_recs[:5],
                                "open_ids": [r["id"] for r in open_recs]},
            "infra": {"total": len(hot), "crit3": sum(r["crit"] >= 3 for r in hot), "by_sector": dict(sectors.most_common()),
                      "top": hot[:8], "crit3_in_q1": q1},
            "forces": forces, "fires": fires, "stations": stations, "outline": outline,
            "warnings": warnings, "hydro": hydro, "vulnerable": vulnerable, "issue_changes": issue_changes,
            "child_level": CHILD[lv], "child_label": LEVEL_LABEL.get(CHILD[lv] or "", None),
            # komórki obszaru — do zawężania list w demo statycznym (bez serwera)
            "cells": u["cells"] if lv != "pl" else None}


def build_children(aid: str, scenario: str, d0: date, day: date | None = None) -> list[dict]:
    u = unit(aid)
    cl = CHILD[u["level"]]
    if not cl:
        return []
    H = hierarchy()
    kids = H["children"].get(aid, [])
    cell_kids: dict[str, list[str]] = defaultdict(list)
    for k in kids:
        for c in H["cells"].get(k, []):
            cell_kids[c].append(k)
    cells = None if aid == "pl" else u["cells"]
    if cells is not None:
        cells = list(set(cells) | set(cell_kids))
    agg = {k: {"mx": 1, "hazard": None, "d": None, "c3": 0} for k in kids}
    for r in _hazard_cells(scenario, d0, cells):
        for k in cell_kids.get(r["h3"], []):
            a = agg[k]
            a["c3"] += r["mx"] >= 3
            if r["mx"] > a["mx"] or (r["mx"] == a["mx"] and a["d"] and r["d"] < a["d"]):
                a.update(mx=r["mx"], hazard=r["hazard"], d=r["d"])
    # otwarte rekomendacje
    recs = with_status(scoped_recommendations(aid, scenario, d0))
    n_open: Counter = Counter()
    for r in recs:
        if r["status"] not in OPEN:
            continue
        a = r.get("area_id") or ""
        if cl == "woj":
            hit = {a if a.startswith("woj:") else r.get("woj_id")}
        elif cl == "kppsp" and a.startswith("kppsp:"):
            hit = {a}
        else:
            hit = {k for c in r.get("cells", []) for k in cell_kids.get(c, [])}
        for k in hit:
            if k in agg:
                n_open[k] += 1
    infra = Counter(k for r in _infra_hot(scenario, d0, cells) for k in cell_kids.get(r["h3"], []))
    col = {"woj": "woj_id", "kppsp": "kppsp_id", "gmi": "gmi_id"}[cl]
    fd = _fire_day(day)
    fires = {r["k"]: r["n"] for r in db.query_rows(f"""
        SELECT {col} k, count(*) n FROM incident WHERE start_ts::date <= %s AND end_ts >= (%s::date - interval '36 hours')
        AND {col} = ANY(%s) GROUP BY 1""", (fd, fd, kids))}
    out = []
    for k in kids:
        a, nm = agg[k], H["units"][k]
        out.append({"id": k, "level": cl, "name": nm["name"], "short": short_name(nm["name"], cl), "type": gmina_type(k),
                    "level_max": a["mx"], "level_name": engine.LEVELS[a["mx"]], "hazard": a["hazard"],
                    "hazard_name": engine.HAZARDS.get(a["hazard"]) if a["hazard"] else None,
                    "when": _when(a["d"], d0), "cells_3plus": a["c3"], "open_recs": n_open[k], "infra_hot": infra[k],
                    "fires": fires.get(k, 0), "approx": k in H["approx"]})
    out.sort(key=lambda x: (-x["level_max"], -x["open_recs"], -x["infra_hot"], -x["cells_3plus"], x["short"]))
    return out


def clear_cache() -> None:
    for k in [k for k in _cache if k.startswith("area:")]:
        _cache.pop(k, None)


def _ctx(scenario: str | None):
    from .delta import _issued, _scn
    s = _scn(scenario)
    return s, _issued(s)


def at_cell(h: str) -> list[dict]:
    """Jednostki obejmujące komórkę siatki: gmina, komenda PSP, województwo (do linków „Pulpit: …”)."""
    H = hierarchy()
    ids = H["by_cell"].get(h)
    if not ids:
        raise HTTPException(404, "Nieznana komórka")
    return [{"id": i, "level": H["units"][i]["level"], "short": short_name(H["units"][i]["name"], H["units"][i]["level"])}
            for i in reversed(ids) if i and i in H["units"]]


@router.get("/at/{h}")
def area_at(h: str):
    """Gmina, komenda PSP i województwo dla komórki H3 r6."""
    return at_cell(h)


@router.get("/{aid}")
def area(aid: str, scenario: str | None = None, day: date | None = None):
    """Pulpit obszaru: status, zagrożenia 72 h, najbliższe godziny, do zrobienia, infrastruktura, siły, pożary."""
    s, d0 = _ctx(scenario)
    unit(aid)
    return _cached(f"area:{aid}:{s}:{day}", 300, lambda: build(aid, s, d0, day))


@router.get("/{aid}/children")
def children(aid: str, scenario: str | None = None, day: date | None = None):
    """Podjednostki (kraj → województwa → komendy → gminy) od najbardziej zagrożonej."""
    s, d0 = _ctx(scenario)
    unit(aid)
    return _cached(f"area:ch:{aid}:{s}:{day}", 300, lambda: build_children(aid, s, d0, day))


@router.get("")
def search_areas(q: str = "", level: str | None = None, limit: int = 20):
    """Wyszukiwarka obszarów: województwa, komendy PSP, gminy (z komendą i województwem)."""
    H = hierarchy()
    ql = q.strip().lower()
    out = []
    for uid, u in H["units"].items():
        if level and u["level"] != level:
            continue
        nm = short_name(u["name"], u["level"])
        if ql and ql not in nm.lower() and ql not in u["name"].lower():
            continue
        par = [short_name(H["units"][p]["name"], H["units"][p]["level"]) for p in ancestors(uid)]
        out.append({"id": uid, "level": u["level"], "short": nm, "type": gmina_type(uid), "parents": par})
    out.sort(key=lambda x: (LEVELS.index(x["level"]), len(x["short"]), x["short"]))
    return out[:limit]
