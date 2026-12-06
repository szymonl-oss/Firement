"""Plan reagowania dla zagrożenia z prognozy 72 h (Delta): obszar × zagrożenie → jeden dokument z mapą.

Plan niczego nie liczy od nowa ani nie wymyśla: składa to, co już policzyły silnik Delty (rekomendacje i komórki
zagrożenia), rejestr sił (czasy dojazdu `station_reach`, jednostki i sprzęt), katalog obiektów PSP (`obiekty_psp.json`)
i warstwa infrastruktury. Każda sekcja ma `basis` w formacie „Na podstawie” (`ai/evidence._rec`): źródło, rekord, czas,
metoda i typ (pomiar / prognoza / dane / procedura / założenie / ćwiczenie). Wartości progowe silnika (np. minimalny
zestaw sprzętu dla zagrożenia) mają typ „założenie”, a rejestr sił w demo — etykietę „dane przykładowe”.

Działania wg faz pochodzą wyłącznie z list działań silnika (`engine.ACTIONS` / `COLD_ACTIONS`), sektorów
infrastruktury (`infra_exposure.ACTIONS`), rekomendacji sprzętu, dojazdu, luk i wody oraz z opisu „dlaczego ważne”
kategorii obiektów PSP. Faza „po zdarzeniu” nie jest dopisywana z głowy — w danych jej nie ma.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

import h3

from .. import db, objects_psp
from ..ai.evidence import _rec
from . import engine, scenarios

CELL_CAP = 1500        # komórki na mapie planu (najwyższe poziomy najpierw); przekroczenie jest zgłaszane
OBJ_CAP = 120          # obiekty z katalogu PSP na mapie planu
UNIT_MIN = 30          # założenie: jednostki „w rejonie” = dojazd do strefy ≤ 30 min (jak tytuł rekomendacji sprzętu)
GAP_PSP, GAP_OSP = 20, 15   # luka pokrycia: te same progi co rekomendacja „luka pokrycia” (engine)
CAT_ORDER = ["ludzie", "materialy", "pozar", "dziedzictwo", "krytyczna", "dostep"]

KIND_ORDER = ["gotowość", "sprzęt", "luka pokrycia", "dojazd", "woda", "infrastruktura"]


# ------------------------------------------------------------------ pomocnicze
def _scenario_basis(scenario: str) -> list[dict]:
    if not scenario:
        return []
    try:
        x = scenarios.get(scenario)
        name = x.name if x else scenario
    except KeyError:
        name = scenario
    return [_rec("scenariusz ćwiczenia", name, metoda="dane syntetyczne scenariusza, nie stan rzeczywisty", typ="ćwiczenie")]


REASON_SOURCES = [
    (r"wodowskaz", "IMGW-PIB — wodowskazy", "pomiar"),
    (r"ostrzeż", "IMGW-PIB — ostrzeżenia meteorologiczne i hydrologiczne", "prognoza"),
    (r"ISOK", "ISOK — mapy zagrożenia powodziowego (Wody Polskie)", "dane"),
    (r"satelit|Sentinel|GFM", "Copernicus GFM — zalew z satelity", "pomiar"),
    (r"ENS|zespoł", "ECMWF IFS ENS — prognoza zespołowa", "prognoza"),
    (r"radar", "IMGW-PIB — radar POLRAD", "pomiar"),
    (r"model skutków|interwencj", "model skutków Delty (interwencje PSP z lat ubiegłych)", "prognoza"),
    (r"posterun|opad", "IMGW-PIB — posterunki opadowe i prognoza siatkowa", "pomiar"),
]


def _reason_basis(reason: str, issued: date) -> dict:
    for pat, src, typ in REASON_SOURCES:
        if re.search(pat, reason, re.I):
            return _rec(src, reason, czas=issued.isoformat(), typ=typ)
    return _rec("prognoza siatkowa Delty (Open-Meteo, progi silnika)", reason, czas=issued.isoformat(), typ="prognoza")


def _when(d: date | None, d0: date) -> str:
    if d is None:
        return ""
    k = (d - d0).days
    return {0: "dziś", 1: "jutro", 2: "pojutrze"}.get(k, d.strftime("%d.%m"))


def _area_label(area_id: str, fallback: str | None) -> str:
    from ..api import area as A
    try:
        return A.unit(area_id)["short"]
    except Exception:  # noqa: BLE001 — obszar scalony (KW PSP) albo spoza hierarchii
        return (fallback or area_id).replace("Komenda Powiatowa Państwowej Straży Pożarnej", "KP PSP").replace(
            "Komenda Miejska Państwowej Straży Pożarnej", "KM PSP")


def _recs(issued: date, scenario: str, area_id: str, hazard: str) -> list[dict]:
    from ..api.area import with_status
    rows = [r["payload"] for r in db.query_rows(
        """SELECT payload FROM delta_reco WHERE issued = %s AND scenario = %s AND area_id = %s AND hazard = %s
           ORDER BY rank""", (issued, scenario, area_id, hazard))]
    try:
        return with_status(rows)
    except Exception:  # noqa: BLE001 — bez tabeli statusów (np. świeża baza testowa)
        for r in rows:
            r.setdefault("status", "nowa")
        return rows


def latest_issue(scenario: str = "") -> date | None:
    r = db.query_rows("SELECT max(issued) d FROM delta_reco WHERE scenario = %s", (scenario,))
    return r[0]["d"] if r else None


# ------------------------------------------------------------------ lista planów
def plans_index(issued: date, scenario: str = "", scope: str | None = None) -> list[dict]:
    """Jeden plan na obszar × zagrożenie z rekomendacjami w wydaniu; najgroźniejsze i najwcześniejsze najpierw."""
    if scope and scope != "pl":
        from ..api.area import scoped_recommendations
        rows = scoped_recommendations(scope, scenario, issued, limit=2000)
    else:
        rows = [r["payload"] for r in db.query_rows(
            "SELECT payload FROM delta_reco WHERE issued = %s AND scenario = %s ORDER BY rank", (issued, scenario))]
    by: dict[tuple, dict] = {}
    for r in rows:
        k = (r["area_id"], r["hazard"])
        x = by.setdefault(k, {"id": f"delta__{r['area_id']}__{r['hazard']}".replace(":", "_"), "kind": "delta",
                              "area_id": r["area_id"], "area_name": _area_label(r["area_id"], r.get("area_name")),
                              "woj": r.get("woj"), "woj_id": r.get("woj_id"), "hazard": r["hazard"], "hazard_name": r.get("hazard_name"),
                              "level": 0, "level_name": None, "date": r.get("date"), "day": r.get("day"),
                              "kinds": [], "n_recs": 0, "people": 0, "lat": r.get("lat"), "lon": r.get("lon"),
                              "priority": 0.0})
        x["n_recs"] += 1
        if r["kind"] not in x["kinds"]:
            x["kinds"].append(r["kind"])
        if (r.get("level") or 0) > x["level"]:
            x["level"], x["level_name"] = r["level"], r.get("level_name")
        if r.get("date") and (not x["date"] or r["date"] < x["date"]):
            x["date"], x["day"] = r["date"], r.get("day")
        x["people"] = max(x["people"], r.get("people") or 0)
        x["priority"] = max(x["priority"], r.get("priority") or 0)
    out = sorted(by.values(), key=lambda x: (-x["level"], x["day"] if x["day"] is not None else 9, -x["priority"]))
    for x in out:
        x["kinds"].sort(key=lambda k: KIND_ORDER.index(k) if k in KIND_ORDER else 99)
        x["title"] = f"{x['hazard_name']} — {x['area_name']}"
    return out


# ------------------------------------------------------------------ sekcje
def _cells(issued: date, scenario: str, area_id: str, hazard: str, recs: list[dict]) -> tuple[list[dict], bool]:
    """Komórki strefy: poziom ≥ 2 w 72 h w obszarze (komenda / województwo), a dla obszaru scalonego — komórki
    rekomendacji. Na komórkę: najwyższy poziom, pierwszy dzień tego poziomu, maks. prawdopodobieństwo z ENS."""
    if area_id.startswith("kppsp:"):
        f, p = "g.kppsp_id = %s", [area_id]
    elif area_id.startswith("woj:"):
        f, p = "g.woj_id = %s", [area_id]
    else:
        cells = sorted({c for r in recs for c in r.get("cells") or []})
        f, p = "g.h3 = ANY(%s)", [cells]
    rows = db.query_rows(f"""
        SELECT c.h3, max(c.level) lv, (array_agg(c.date ORDER BY c.level DESC, c.date))[1] d, max(c.prob) prob,
               min(c.date) d_first, max(c.date) d_last,
               max(g.population) pop, max(g.buildings) bld, max(g.bld_q1) bld_q1, max(g.t_psp) t_psp, max(g.t_osp) t_osp,
               max(g.hydrants) hydrants
        FROM hazard_cell c JOIN grid_cell g ON g.h3 = c.h3
        WHERE c.scenario = %s AND c.hazard = %s AND c.date BETWEEN %s AND %s AND c.level >= 2 AND {f}
        GROUP BY c.h3 ORDER BY lv DESC, d""", [scenario, hazard, issued, issued + timedelta(days=engine.HORIZON - 1)] + p)
    capped = len(rows) > CELL_CAP
    return rows[:CELL_CAP] if capped else rows, capped


def _situation(main: dict, recs: list[dict], cells: list[dict], issued: date, scenario: str) -> dict:
    reasons = list(dict.fromkeys(x for r in recs for x in r.get("reasons") or []))
    lv = max((c["lv"] for c in cells), default=main.get("level") or 0)
    peak = min((c["d"] for c in cells if c["lv"] == lv), default=None)
    first = min((c["d_first"] for c in cells), default=None)
    last = max((c["d_last"] for c in cells), default=None)
    probs = [c["prob"] for c in cells if c["prob"] is not None]
    basis = [_reason_basis(x, issued) for x in reasons[:12]]
    basis.append(_rec("silnik Delta — komórki zagrożenia", f"{len(cells)} komórek H3 (r6) z poziomem ≥ umiarkowane",
                      czas=issued.isoformat(), metoda="progi silnika na prognozie siatkowej; poziom = maks. w 72 h",
                      typ="prognoza"))
    prob = None
    if probs:
        prob = {"max": round(max(probs), 2),
                "opis": "prawdopodobieństwo poziomu ≥ umiarkowane wg prognozy zespołowej ECMWF ENS (maks. w strefie)"}
        basis.append(_rec("ECMWF IFS ENS — prognoza zespołowa", "prawdopodobieństwo w komórkach strefy",
                          wartosc=f"maks. {round(max(probs) * 100)}%", typ="prognoza"))
    fresh = []
    if not scenario:
        try:
            from .. import sources
            want = {"hydro", "warn", "ens", "delta", "gfm", "radar", "forces"}
            fresh = [{"id": s["id"], "name": s["name"], "provider": s["provider"], "status": s["status"], "at": s["at"]}
                     for s in sources.status()["sources"] if s["id"] in want]
        except Exception:  # noqa: BLE001
            fresh = []
    return {"hazard": main["hazard"], "hazard_name": main.get("hazard_name"), "level": lv,
            "level_name": engine.LEVELS[lv] if 0 <= lv < len(engine.LEVELS) else main.get("level_name"),
            "mech": main.get("mech"), "mech_name": main.get("mech_name"),
            "peak": peak.isoformat() if peak else main.get("date"), "peak_when": _when(peak, issued),
            "window": [first.isoformat() if first else None, last.isoformat() if last else None],
            "cells": len(cells), "cells_l3": sum(c["lv"] >= 3 for c in cells), "reasons": reasons, "prob": prob,
            "sources": fresh, "basis": _scenario_basis(scenario) + basis}


def _objects(cell_ids: list[str], hazard: str, issued: date) -> dict:
    """Obiekty z katalogu PSP w komórkach strefy (punkt obiektu w komórce). Powódź: wyróżnione obiekty w strefie
    zalewowej ISOK Q 1% — poza nią sama komórka z zagrożeniem nie znaczy, że woda dojdzie do budynku."""
    cat = objects_psp.catalog()
    kc = objects_psp.kind_category()
    by_cat = {k["id"]: k for k in cat["kategorie"]}
    try:
        rows = db.query_rows("""SELECT id, kind, name, lat, lon, crit, isok, attrs, osm FROM infra
                                WHERE h3 = ANY(%s) AND kind = ANY(%s) AND length_km IS NULL""",
                             (cell_ids, list(kc)))
    except Exception:  # noqa: BLE001 — brak warstwy infrastruktury
        rows = []
    items = []
    for r in rows:
        c = kc[r["kind"]]
        a = r["attrs"] or {}
        items.append({"id": r["id"], "kind": r["kind"], "rodzaj": objects_psp.catalog_name(r["kind"]), "kategoria": c,
                      "name": r["name"], "lat": round(r["lat"], 5), "lon": round(r["lon"], 5), "crit": r["crit"],
                      "q1": (r["isok"] or 0) >= 2, "zrodlo": objects_psp._source(a, r["osm"], r["kind"]),
                      "atrybuty": objects_psp._attrs_brief(a)})
    rank = {c: i for i, c in enumerate(CAT_ORDER)}
    items.sort(key=lambda o: (not (o["q1"] or hazard != "flood"), rank.get(o["kategoria"], 9), -(o["crit"] or 0),
                              -(o["atrybuty"].get("uczniowie") or 0), o["name"] or "~"))
    cats = []
    for cid in CAT_ORDER:
        xs = [o for o in items if o["kategoria"] == cid]
        if not xs:
            continue
        kinds: dict[str, int] = {}
        for o in xs:
            kinds[o["rodzaj"]] = kinds.get(o["rodzaj"], 0) + 1
        pupils = sum(o["atrybuty"].get("uczniowie") or 0 for o in xs)
        cats.append({"id": cid, "nazwa": by_cat[cid]["nazwa"], "kolor": by_cat[cid].get("kolor"),
                     "dlaczego": by_cat[cid].get("dlaczego"), "n": len(xs),
                     "n_q1": sum(o["q1"] for o in xs) if hazard == "flood" else None,
                     "rodzaje": sorted(({"rodzaj": k, "n": n} for k, n in kinds.items()), key=lambda x: -x["n"]),
                     "uczniowie": pupils or None})
    srcs: dict[str, int] = {}
    for o in items:
        srcs[o["zrodlo"]] = srcs.get(o["zrodlo"], 0) + 1
    basis = [_rec(s, f"{n} obiektów w komórkach strefy", metoda="punkt obiektu w komórce H3 strefy", typ="dane")
             for s, n in sorted(srcs.items(), key=lambda x: -x[1])]
    basis.append(_rec("katalog obiektów PSP (obiekty_psp.json)", "kategorie i „dlaczego ważne”", typ="procedura"))
    return {"n": len(items), "categories": cats, "items": items[:OBJ_CAP], "capped": len(items) > OBJ_CAP,
            "note": objects_psp.NOTE, "basis": basis}


def _forces(cell_ids: list[str], hazard: str, recs: list[dict], issued: date) -> dict:
    """Jednostki PSP i OSP KSRG z dojazdem do strefy ≤ UNIT_MIN, bilans sprzętu gotowego wobec minimalnego zestawu
    silnika (założenie), przesunięcia sprzętu z rekomendacji i luki pokrycia."""
    try:
        st = db.query_rows("""
            WITH near AS (SELECT station_id, min(minutes) m FROM station_reach WHERE h3 = ANY(%s) GROUP BY 1)
            SELECT s.id, s.name, s.kind, ST_Y(s.geom) lat, ST_X(s.geom) lon, n.m minutes,
                   count(u.id) units, count(u.id) FILTER (WHERE u.status = 'gotowa') ready,
                   bool_or(u.ksrg) ksrg, bool_or(u.sample) sample
            FROM near n JOIN fire_station s ON s.id = n.station_id LEFT JOIN ops_unit u ON u.station_id = s.id
            WHERE n.m <= %s AND s.kind IN ('PSP', 'OSP')
            GROUP BY s.id, s.name, s.kind, s.geom, n.m ORDER BY n.m""", (cell_ids, UNIT_MIN))
    except Exception:  # noqa: BLE001 — bez czasów dojazdu
        st = []
    st = [s for s in st if s["kind"] == "PSP" or s["ksrg"]]
    # czasy dojazdu są liczone tylko dla PSP — OSP KSRG: jednostki w komórkach strefy i pierścieniu sąsiednich (bez czasu)
    near = set(cell_ids)
    for c in cell_ids:
        near.update(h3.grid_disk(c, 1))
    lat_lon = [h3.cell_to_latlng(c) for c in near]
    if lat_lon:
        try:
            osp = db.query_rows("""
                SELECT s.id, s.name, s.kind, ST_Y(s.geom) lat, ST_X(s.geom) lon, NULL::real minutes,
                       count(u.id) units, count(u.id) FILTER (WHERE u.status = 'gotowa') ready, true ksrg, bool_or(u.sample) sample
                FROM fire_station s JOIN ops_unit u ON u.station_id = s.id AND u.ksrg
                WHERE s.kind = 'OSP' AND s.geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)
                GROUP BY s.id, s.name, s.kind, s.geom""",
                (min(x[1] for x in lat_lon) - 0.1, min(x[0] for x in lat_lon) - 0.1,
                 max(x[1] for x in lat_lon) + 0.1, max(x[0] for x in lat_lon) + 0.1))
            st += [o for o in osp if h3.latlng_to_cell(o["lat"], o["lon"], engine.H3_GRID) in near]
        except Exception:  # noqa: BLE001
            pass
    sample = any(s["sample"] for s in st)
    ids = [s["id"] for s in st]
    eq = {}
    if ids:
        try:
            for r in db.query_rows("""SELECT e.type, sum(e.count) n FROM ops_unit u JOIN ops_equipment e ON e.unit_id = u.id
                                      WHERE u.station_id = ANY(%s) AND u.status = 'gotowa' GROUP BY 1""", (ids,)):
                eq[r["type"]] = int(r["n"])
        except Exception:  # noqa: BLE001
            eq = {}
    from . import resources
    names = {e["id"] if isinstance(e, dict) else e: (e.get("name") if isinstance(e, dict) else e)
             for e in (resources.EQUIPMENT if isinstance(resources.EQUIPMENT, list) else
                       [{"id": k, "name": v} for k, v in dict(resources.EQUIPMENT).items()])}
    need = engine.REQUIRE.get(hazard, {})
    balance = [{"type": t, "name": names.get(t, t), "need": n, "ready": eq.get(t, 0), "short": max(0, n - eq.get(t, 0))}
               for t, n in need.items()]
    moves, gaps, other = [], [], []
    for r in recs:
        if r["kind"] == "sprzęt":
            for u in r.get("units") or []:
                moves.append({**u, "to_lat": r.get("lat"), "to_lon": r.get("lon"), "rec_id": r["id"]})
        elif r["kind"] in ("luka pokrycia", "dojazd", "woda"):
            gaps.append({"kind": r["kind"], "title": r.get("title"), "evidence": r.get("evidence"), "rec_id": r["id"],
                         "status": r.get("status")})
    if moves:
        loc = {x["id"]: x for x in db.query_rows("SELECT id, ST_Y(geom) lat, ST_X(geom) lon FROM ops_unit WHERE id = ANY(%s)",
                                                 ([m["unit_id"] for m in moves if m.get("unit_id")],))}
        for m in moves:
            u = loc.get(m.get("unit_id"))
            m["from_lat"], m["from_lon"] = (round(u["lat"], 5), round(u["lon"], 5)) if u else (None, None)
    basis = [_rec("czasy dojazdu PSP (graf drogowy OSM → komórki H3)", f"{sum(s['kind'] == 'PSP' for s in st)} JRG ≤ {UNIT_MIN} min do strefy",
                  metoda="najkrótszy czas do dowolnej komórki strefy", typ="dane"),
             _rec("OSP KSRG w strefie i komórkach sąsiednich", f"{sum(s['kind'] == 'OSP' for s in st)} jednostek",
                  metoda="położenie remizy (bez czasu dojazdu — liczony tylko dla PSP)", typ="dane"),
             _rec("rejestr sił i środków", "jednostki, status, sprzęt" + (" — dane przykładowe" if sample else ""),
                  typ="założenie" if sample else "dane")]
    if need:
        basis.append(_rec("silnik Delta — minimalny zestaw sprzętu dla zagrożenia (REQUIRE)",
                          ", ".join(f"{t}×{n}" for t, n in need.items()), metoda="reguła silnika, nie norma PSP",
                          typ="założenie"))
    st.sort(key=lambda s: (s["kind"] != "PSP", s["minutes"] if s["minutes"] is not None else 99, s["name"] or ""))
    return {"stations": st[:60], "n_psp": sum(s["kind"] == "PSP" for s in st), "n_osp": sum(s["kind"] == "OSP" for s in st),
            "ready_units": sum(s["ready"] or 0 for s in st), "sample": sample, "reach_min": UNIT_MIN,
            "balance": balance, "moves": moves, "gaps": gaps, "basis": basis,
            "labels": ["dane przykładowe"] if sample else []}


def _infra(recs: list[dict]) -> dict:
    r = next((x for x in recs if x["kind"] == "infrastruktura"), None)
    if not r:
        return {"n": 0, "items": [], "actions": [], "basis": []}
    items = r.get("infra") or []
    ev = r.get("evidence") or {}
    basis = [_rec("OpenStreetMap — infrastruktura krytyczna (9 sektorów)", f"{len(items)} obiektów w strefie", typ="dane")]
    if ev.get("prawdopodobienstwo"):
        basis.append(_rec("ECMWF IFS ENS", ev["prawdopodobienstwo"].get("opis"),
                          wartosc=f"maks. {round(ev['prawdopodobienstwo']['p_zagrozenia_max'] * 100)}%", typ="prognoza"))
    return {"n": len(items), "items": items[:80], "title": r.get("title"), "actions": r.get("actions") or [],
            "rec_id": r["id"], "evidence": ev, "basis": basis}


def _phases(main: dict, recs: list[dict], objs: dict, infra: dict, peak_when: str) -> list[dict]:
    rule = _rec("silnik Delta — lista działań dla zagrożenia", main.get("hazard_name"), typ="procedura")
    phases = [{"id": "teraz", "name": "Teraz — gotowość", "items": [{"text": a, "rec_id": main["id"]} for a in main.get("actions") or []],
               "basis": [rule]}]
    before = []
    for r in recs:
        if r is main or r["kind"] == "infrastruktura":
            continue
        for a in r.get("actions") or []:
            before.append({"text": a, "rec_id": r["id"], "kind": r["kind"]})
    if before:
        phases.append({"id": "przed", "name": f"Przed szczytem ({peak_when}) — siły, sprzęt, dojazd" if peak_when else
                       "Przed szczytem — siły, sprzęt, dojazd", "items": before,
                       "basis": [_rec("rekomendacje Delty: sprzęt, luki pokrycia, dojazd, woda", f"{len(before)} działań",
                                      typ="procedura")]})
    during = []
    for c in objs["categories"]:
        during.append({"text": f"{c['nazwa']}: {c['n']} obiektów w strefie" + (f" ({c['n_q1']} w strefie zalewowej Q 1%)"
                       if c.get("n_q1") else "") + (f", ok. {c['uczniowie']} uczniów" if c.get("uczniowie") else "")
                       + f". {c['dlaczego']}", "category": c["id"]})
    for a in infra.get("actions") or []:
        during.append({"text": a, "rec_id": infra.get("rec_id"), "kind": "infrastruktura"})
    if during:
        phases.append({"id": "w_trakcie", "name": "W trakcie — ludzie i obiekty w strefie, infrastruktura", "items": during,
                       "basis": [_rec("katalog obiektów PSP — „dlaczego ważne”", typ="procedura"),
                                 _rec("infrastruktura krytyczna — działania dla sektorów", typ="procedura")]})
    return phases


def _map(cells: list[dict], objs: dict, forces: dict, infra: dict, recs: list[dict], scenario: str) -> dict:
    # obiekty i infrastruktura są w `impact` (z kategorią i współrzędnymi) — warstwa mapy czyta je stamtąd, bez kopii tutaj
    feats = []
    for s in forces["stations"]:
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(s["lon"], 5), round(s["lat"], 5)]},
                      "properties": {"t": "unit", "kind": s["kind"], "name": s["name"], "minutes": round(s["minutes"]) if s["minutes"] is not None else None,
                                     "ready": s["ready"], "sample": bool(s["sample"])}})
    for m in forces["moves"]:
        if m.get("from_lat") is not None and m.get("to_lat") is not None:
            feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [
                [m["from_lon"], m["from_lat"]], [m["to_lon"], m["to_lat"]]]},
                "properties": {"t": "move", "name": m.get("unit"), "type": m.get("type_name") or m.get("type"),
                               "minutes": round(m.get("minutes") or 0)}})
    cut = set()
    if any(r["kind"] == "dojazd" for r in recs):
        try:
            cut = {r["h3"] for r in db.query_rows("SELECT h3 FROM flood_access WHERE scenario = %s AND t_psp IS NULL AND h3 = ANY(%s)",
                                                   (scenario, [c["h3"] for c in cells]))}
        except Exception:  # noqa: BLE001
            cut = set()
    out_cells = []
    for c in cells:
        x = {"h3": c["h3"], "level": c["lv"], "date": c["d"].isoformat()}
        if (c["t_psp"] or 0) > GAP_PSP and (c["t_osp"] or 0) > GAP_OSP:
            x["gap"] = True
        if c["h3"] in cut:
            x["cut"] = True
        if not c["hydrants"]:
            x["no_water"] = True
        out_cells.append(x)
    pts = [h3.cell_to_latlng(c["h3"]) for c in cells] + [(o["lat"], o["lon"]) for o in objs["items"]] + \
          [(i["lat"], i["lon"]) for i in infra["items"] if i.get("lat") is not None]
    lats, lons = [p[0] for p in pts], [p[1] for p in pts]
    bbox = [round(min(lons) - 0.05, 3), round(min(lats) - 0.04, 3), round(max(lons) + 0.05, 3), round(max(lats) + 0.04, 3)] \
        if lats else None
    return {"cells": out_cells, "features": {"type": "FeatureCollection", "features": feats}, "bbox": bbox,
            "legend": {"cell": "strefa zagrożenia (poziom)", "gap": "luka pokrycia (> 20 min PSP i > 15 min OSP)",
                       "cut": "brak dojazdu PSP przy zalanych drogach", "no_water": "brak hydrantu w komórce (OSM)",
                       "obj": "obiekty PSP w strefie (impact.objects.items)", "unit": f"jednostki ≤ {UNIT_MIN} min", "move": "proponowane przesunięcia sprzętu",
                       "infra": "infrastruktura krytyczna w strefie (impact.infra.items)"}}


def _fmt(n: int | float | None) -> str:
    if not n:
        return "0"
    n = int(n)
    if n >= 10000:
        n = round(n, -3)
    elif n >= 1000:
        n = round(n, -2)
    return f"{n:,}".replace(",", " ")


def _summary(sit: dict, area: str, people: int, objs: dict, infra: dict, decisions: list[dict], forces: dict) -> list[str]:
    s1 = f"{sit['hazard_name']} — poziom {sit['level_name']} w obszarze {area}" + \
         (f", szczyt {sit['peak_when']} ({sit['peak']})" if sit.get("peak") else "") + \
         f"; {sit['cells']} komórek strefy, w tym {sit['cells_l3']} z poziomem ≥ wysokie."
    ludzie = next((c for c in objs["categories"] if c["id"] == "ludzie"), None)
    bits = [f"ok. {_fmt(people)} mieszkańców"] if people else []
    if ludzie and ludzie.get("n_q1") is not None:
        bits.append(f"{ludzie['n_q1']} obiektów z ludźmi w strefie zalewowej Q 1% ({ludzie['n']} w komórkach strefy)")
    elif ludzie:
        bits.append(f"{ludzie['n']} obiektów z ludźmi (szpitale, DPS, szkoły i in.)")
    if infra["n"]:
        bits.append(f"{infra['n']} obiektów infrastruktury krytycznej")
    s2 = ("W strefie: " + ", ".join(bits) + ".") if bits else "W strefie nie ma obiektów z katalogu PSP (OSM może być niekompletny)."
    s2 += f" Siły: {forces['n_psp']} JRG PSP z dojazdem ≤ {forces['reach_min']} min i {forces['n_osp']} OSP KSRG w strefie i obok" + \
          (" (rejestr przykładowy)." if forces["sample"] else ".")
    todo = [d for d in decisions if d["status"] in ("nowa", "odłożona")]
    s3 = f"Najważniejsza decyzja: {todo[0]['title']}." if todo else "Wszystkie rekomendacje tego planu mają już decyzję."
    return [s1, s2, s3]


# ------------------------------------------------------------------ plan
def build(issued: date, area_id: str, hazard: str, scenario: str = "") -> dict | None:
    recs = _recs(issued, scenario, area_id, hazard)
    if not recs:
        return None
    main = next((r for r in recs if r["kind"] == "gotowość"), recs[0])
    cells, capped = _cells(issued, scenario, area_id, hazard, recs)
    cell_ids = [c["h3"] for c in cells] or sorted({c for r in recs for c in r.get("cells") or []})
    area = _area_label(area_id, main.get("area_name"))
    sit = _situation(main, recs, cells, issued, scenario)
    objs = _objects(cell_ids, hazard, issued)
    forces = _forces(cell_ids, hazard, recs, issued)
    infra = _infra(recs)
    ev = main.get("evidence") or {}
    impact = {"people": main.get("people") or ev.get("ludność_w_strefie_ISOK_Q1") or ev.get("ludność_w_strefie") or 0,
              "evidence": ev, "objects": objs, "infra": infra,
              "basis": [_rec("Kontur Population → GUS", "ludność komórek strefy", wartosc=_fmt(ev.get("ludność_w_strefie")),
                             metoda="powódź: część ludności w strefie ISOK Q 1% wg udziału budynków", typ="dane"),
                        _rec("BDOT10k / OSM — budynki", "budynki w komórkach strefy", wartosc=_fmt(ev.get("budynki_w_strefie")),
                             typ="dane")] + objs["basis"] + infra["basis"]}
    decisions = [{"id": r["id"], "kind": r["kind"], "title": r.get("title"), "status": r.get("status", "nowa"),
                  "actions": r.get("actions") or [], "priority": r.get("priority")} for r in recs]
    limits = []
    if forces["sample"]:
        limits.append({"text": "Rejestr sił i sprzętu w tej wersji to dane przykładowe — liczby jednostek i sprzętu "
                               "nie odpowiadają stanowi rzeczywistemu.", "label": "dane przykładowe"})
    limits.append({"text": objs["note"], "label": "dane niekompletne"})
    limits.append({"text": "Brak otwartego rejestru podmiotów leczniczych (RPWDL) — szpitale i DPS tylko z OSM/BDOT10k.",
                   "label": "dane niekompletne"})
    if capped:
        limits.append({"text": f"Strefa ma więcej niż {CELL_CAP} komórek — na mapie i w liczeniu obiektów tylko {CELL_CAP} "
                               "z najwyższym poziomem.", "label": "uproszczenie"})
    if objs["capped"]:
        limits.append({"text": f"Na mapie pierwsze {OBJ_CAP} z {objs['n']} obiektów (najważniejsze kategorie najpierw).",
                       "label": "uproszczenie"})
    if hazard == "flood":
        limits.append({"text": "Komórka z zagrożeniem powodziowym nie oznacza, że woda dojdzie do każdego budynku — "
                               "wyróżnione są obiekty w strefie zalewowej ISOK Q 1%.", "label": "prognoza niepewna"})
    if scenario:
        limits.insert(0, {"text": "Plan dla scenariusza ćwiczenia — dane syntetyczne, nie stan rzeczywisty.", "label": "ćwiczenie"})
    plan = {"id": f"delta__{area_id}__{hazard}".replace(":", "_"), "kind": "delta", "issued": issued.isoformat(),
            "scenario": scenario or None, "area_id": area_id, "area_name": area, "woj": main.get("woj"),
            "hazard": hazard, "hazard_name": main.get("hazard_name"), "level": sit["level"], "level_name": sit["level_name"],
            "title": f"Plan reagowania: {(main.get('hazard_name') or hazard).lower()} — {area}",
            "situation": sit, "impact": impact, "forces": forces, "phases": _phases(main, recs, objs, infra, sit["peak_when"]),
            "decisions": decisions, "limits": limits, "provider": "offline (szablon z danych)"}
    plan["summary"] = _summary(sit, area, impact["people"], objs, infra, decisions, forces)
    plan["map"] = _map(cells, objs, forces, infra, recs, scenario)
    return plan
