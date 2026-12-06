"""Plan działań dla trwającego zdarzenia: jeden dokument (raport + mapa) złożony z tego, co system już liczy.

Źródła sekcji:
* rozpoznanie — karta zdarzenia (rodzaj, kategoria P/MZ/AF, klasa wielkości wg słownika PSP, karta obiektu, obrysy);
* warunki — obraz taktyczny (`tactical.conditions`: prognoza siatkowa / pomiar / ręczna zmiana KDR);
* zagrożenia — ostrzeżenia mapy taktycznej, rozprzestrzenianie (model poglądowy), hazmat (strefy od KDR);
* siły — ramowe wytyczne dysponowania (`dispatch_rules.evaluate`): wymagane, zadysponowane, braki;
* ludzie i obiekty — analiza narysowanych stref (`tactical.exposure`), obiekty PSP w promieniu (`objects_psp.near`),
  poszkodowani (karty START);
* woda — punkty czerpania i hydranty (`tactical.water`);
* teren — dojazd, ewakuacja, miejsca SD/PPS (`routing.plan`, liczone przez obserwatora);
* działania — lista działań dla rodzaju zdarzenia (słownik PSP „działania”) z zaznaczonymi wykonanymi;
* decyzje — oczekujące propozycje AI dla zdarzenia.

Niczego nie dopisuje z głowy: brak danych w sekcji = sekcja pusta z informacją, skąd te dane by pochodziły.
"""
from __future__ import annotations

import logging

from . import db
from .ai.evidence import _rec

log = logging.getLogger(__name__)

OBJ_KM = 1.0           # założenie: obiekty PSP „przy zdarzeniu” = promień 1 km
WATER_N = 8


def _scalars(d: dict, skip=("geometry", "geom")) -> dict:
    return {k: v for k, v in (d or {}).items() if k not in skip and not isinstance(v, (dict, list))}


def _recon(d: dict) -> dict:
    ew = d.get("ewid") or {}
    o = d.get("object")
    basis = [_rec("karta zdarzenia", f"#{d['id']} {d.get('kind_label') or d['kind']}", czas=str(d.get("created_at") or "")[:16],
                  typ="meldunek")]
    if ew.get("label"):
        basis.append(_rec("słownik PSP (ewidencja zdarzeń)", ew["label"], typ="procedura"))
    if o:
        basis.append(_rec("karta obiektu (prewencja)", o.get("name"), wartosc=f"{o.get('distance_m')} m od zdarzenia", typ="dane"))
    return {"kind": d["kind"], "kind_label": d.get("kind_label"), "title": d.get("title"), "address": d.get("address"),
            "status": d.get("status"), "priority_label": d.get("priority_label"), "ewid": ew.get("label"),
            "size": ew.get("size"), "object": o, "within": d.get("within"), "exercise": d.get("mode") == "exercise",
            "basis": basis}


def _conditions(t: dict, inc: dict) -> dict:
    c = t.get("conditions") or {}
    src = c.get("source") or "prognoza siatkowa"
    typ = "pomiar" if "pomiar" in src or "obserw" in src else ("meldunek" if c.get("override") else "prognoza")
    brief = None
    try:
        from .weather import point
        brief = point.brief(point.point(inc["lat"], inc["lon"]))
    except Exception as e:  # noqa: BLE001 — bez prognozy punktowej: warunki z obrazu taktycznego
        log.debug("pogoda punktowa #%s: %s", inc["id"], e)
    basis = [_rec(src, f"wiatr {c.get('wind_kmh')} km/h z {c.get('wind_from')}°", czas=str(c.get("date") or ""), typ=typ)]
    if brief:
        basis.append(_rec("prognoza punktowa (ICON-D2/ICON-EU, korekta na obserwacjach)", brief[:160], typ="prognoza"))
    return {**_scalars(c), "brief": brief, "basis": basis}


def _hazards(t: dict) -> dict:
    sp = []
    for f in t.get("spread") or []:
        e = f["properties"].get("exposure") or {}
        sp.append({"hours": f["properties"].get("hours"), "ha": e.get("ha"), "population": e.get("population"),
                   "buildings": e.get("buildings"), "objects": [o["label"] for o in e.get("objects") or []][:6]})
    hz = t.get("hazmat")
    basis = [_rec("mapa taktyczna — ostrzeżenia", f"{len(t.get('warnings') or [])} ostrzeżeń", typ="dane")]
    if sp:
        basis.append(_rec(f"model rozprzestrzeniania ({t.get('spread_model')})", t.get("spread_note"), typ="założenie"))
    if hz:
        basis.append(_rec("rozpoznanie substancji (KDR)", hz.get("un") or hz.get("kemler") or hz.get("adr_class"),
                          metoda="strefy wyznaczone przez KDR; opis Kemlera/UN ze słownika", typ="meldunek"))
    return {"warnings": t.get("warnings") or [], "spread": sp, "spread_note": t.get("spread_note"),
            "hazmat": {k: v for k, v in (hz or {}).items() if k != "zones"} or None,
            "hazmat_zones": [{"kind": z["kind"], "label": z["label"], "population": (z.get("analysis") or {}).get("population"),
                              "buildings": (z.get("analysis") or {}).get("buildings")} for z in (hz or {}).get("zones") or []],
            "seveso": t.get("seveso") or [], "basis": basis}


def _forces(d: dict) -> dict:
    w = d.get("wym") or {}
    disp = [{"unit": x.get("unit_name"), "kind": x.get("unit_kind"), "status": x.get("status"), "minutes": x.get("minutes"),
             "staff": x.get("staff"), "equipment": x.get("equipment")} for x in d.get("dispatches") or []
            if x.get("status") != "zakończony"]
    cov = w.get("cover") or {}
    missing = [f"{n} {t}" for t, n in (cov.get("missing") or {}).items()] + list(cov.get("groups_missing") or []) + \
              list(cov.get("kits_missing") or [])
    if cov.get("rescuers_missing"):
        missing.append(f"ratownicy {cov.get('rescuers')}/{(w.get('requirement') or {}).get('rescuers')}")
    basis = []
    if w.get("row"):
        r = w["row"]
        basis.append(_rec("Ramowe wytyczne dysponowania sił i środków KSRG (KG PSP)", f"tabela {r['tab']}, wiersz {r['nr']}",
                          wartosc=r.get("obiekt"), metoda="dobór wiersza z rodzaju i parametrów zdarzenia" +
                          (" (automatycznie)" if w.get("auto") else ""), typ="procedura"))
    basis.append(_rec("dziennik dysponowania", f"{len(disp)} jednostek w akcji", typ="dane"))
    sample = bool(db.query_rows("SELECT bool_or(sample) s FROM ops_unit")[0]["s"]) if disp else False
    if sample:
        basis.append(_rec("rejestr sił i środków", "obsada i sprzęt jednostek — dane przykładowe", typ="założenie"))
    return {"summary": w.get("summary"), "ok": w.get("ok"), "why": w.get("why") if not w.get("row") else None,
            "row": w.get("row"), "missing": missing, "osp_warnings": w.get("osp_warnings") or [], "dispatched": disp,
            "sample": sample, "labels": ["dane przykładowe"] if sample else [], "basis": basis}


def _people(d: dict, t: dict, inc: dict) -> dict:
    zones = []
    for f in t.get("features") or []:
        a = f.get("analysis")
        if a:
            zones.append({"id": f["id"], "kind": f["kind"], "label": f.get("label") or f["kind"], "ha": a["ha"],
                          "population": a["population"], "buildings": a["buildings"],
                          "objects": [o["label"] + (f" {o['name']}" if o.get("name") else "") for o in a["objects"]][:10],
                          "roads": [r["name"] or r["label"] for r in a["roads"]][:8]})
    try:
        from . import objects_psp
        near = objects_psp.near(inc["lat"], inc["lon"], OBJ_KM, limit=25)
    except Exception as e:  # noqa: BLE001 — bez warstwy infrastruktury
        log.debug("obiekty PSP #%s: %s", inc["id"], e)
        near = None
    cas = (d.get("cas") or {}).get("stats")
    basis = []
    if zones:
        basis.append(_rec("analiza stref z mapy taktycznej", f"{len(zones)} stref",
                          metoda="ludność i budynki komórek siatki × udział powierzchni strefy (Kontur → GUS, BDOT10k)",
                          typ="dane"))
    if near:
        srcs = sorted({o["zrodlo"] for o in near["obiekty"]})
        basis.append(_rec(", ".join(srcs) or "katalog obiektów PSP", f"{near['liczba']} obiektów ≤ {OBJ_KM:g} km",
                          metoda=f"promień {OBJ_KM:g} km (założenie)", typ="dane"))
    if cas and cas.get("total"):
        basis.append(_rec("karty segregacji START", f"{cas['total']} poszkodowanych", typ="meldunek"))
    return {"zones": zones, "objects": near, "casualties": cas, "basis": basis}


def _water(t: dict) -> dict:
    w = (t.get("water") or [])[:WATER_N]
    return {"items": w, "basis": [_rec("OSM — punkty czerpania, hydranty, zbiorniki", f"{len(w)} najbliższych punktów",
                                       metoda="odległość w linii prostej; wydajność hydrantu tylko gdy jest w OSM",
                                       typ="dane")] if w else []}


def _terrain(t: dict) -> dict:
    tr = t.get("terrain") or {}
    if not tr or not tr.get("available", True) or not (tr.get("approach") or tr.get("sites") or tr.get("evacuation")):
        return {"available": False, "basis": [],
                "note": "Plan terenowy (dojazd, ewakuacja, SD/PPS) liczy obserwator po narysowaniu strefy albo na żądanie."}
    routes = [{**_scalars(r), "streets": [s["name"] for s in (r.get("streets") or []) if s.get("named")][:6]}
              for r in (tr.get("approach") or {}).get("routes") or []]
    sites = tr.get("sites") or {}
    sd = [{k: s[k] for k in ("lat", "lon", "rank", "dist_m", "drive_min", "why") if k in s} for s in (sites.get("sd") or [])[:3]]
    pps = [{k: s[k] for k in ("lat", "lon", "rank", "dist_m", "drive_min", "why") if k in s} for s in (sites.get("pps") or [])[:3]]
    ev = tr.get("evacuation") or {}
    groups = [_scalars(g) for g in ev.get("groups") or []][:6]
    basis = [_rec("graf drogowy OSM (trasowanie z profilami pojazdów)", tr.get("graph"), czas=str(tr.get("computed_at") or "")[:16],
                  typ="dane"),
             _rec("założenia planu terenowego", ", ".join(f"{k}={v}" for k, v in _scalars(tr.get("assumptions") or {}).items()),
                  typ="założenie")]
    return {"available": True, "routes": routes, "sd": sd, "pps": pps, "evacuation": _scalars(ev), "evac_groups": groups,
            "closures": len(tr.get("closures") or []), "basis": basis}


def _actions(d: dict) -> dict:
    from . import psp_dict
    a = d.get("actions") or {}
    names = psp_dict.D().get("dzialania", {})
    done = {x["code"] for x in a.get("done") or []}
    items = [{"code": c, "text": names.get(c, c), "done": c in done} for c in a.get("suggested") or []]
    sp = a.get("special") or {}
    return {"items": items, "hint": sp.get("hint"), "groups": sp.get("groups") or [],
            "basis": [_rec("słownik PSP — działania (lista dla rodzaju zdarzenia)", f"{len(items)} działań, wykonane: {len(done)}",
                           typ="procedura")]}


def _decisions(iid: int) -> list[dict]:
    try:
        from .ai import proposals
        rows = proposals.pending(None, None, incident_id=iid, limit=10)
    except Exception as e:  # noqa: BLE001
        log.debug("propozycje #%s: %s", iid, e)
        return []
    return [{"id": p["id"], "title": p.get("title"), "kind": p.get("kind"), "kind_label": p.get("kind_label"),
             "status": p.get("status"), "agent": p.get("agent_name"), "basis": p.get("basis")} for p in rows]


def _map(inc: dict, t: dict, people: dict, water: dict, terrain: dict) -> dict:
    F = []

    def add(geom, **props):
        if geom:
            F.append({"type": "Feature", "geometry": geom, "properties": props})
    add({"type": "Point", "coordinates": [inc["lon"], inc["lat"]]}, t="incident", name=inc.get("title"))
    for f in t.get("features") or []:
        add(f.get("geom"), t="zone", kind=f["kind"], name=f.get("label"))
    spread = [f for f in t.get("spread") or [] if (f["properties"].get("hours") or 99) <= 3]
    if spread:
        f = spread[-1]
        add(f["geometry"], t="spread", hours=f["properties"].get("hours"))
    for z in (t.get("hazmat") or {}).get("zones") or []:
        add(z.get("geom"), t="hazmat", kind=z["kind"], name=z["label"])
    for w in water["items"]:
        add({"type": "Point", "coordinates": [w["lon"], w["lat"]]}, t="water", kind=w["kind"], m=w["m"])
    for o in ((people.get("objects") or {}).get("obiekty") or []):
        add({"type": "Point", "coordinates": [o["lon"], o["lat"]]}, t="obj", kategoria=o["kategoria"], rodzaj=o["nazwa_rodzaju"],
            name=o["nazwa"])
    tr = t.get("terrain") or {}
    for r in (tr.get("approach") or {}).get("routes") or []:
        add(r.get("geometry"), t="route", name=r.get("unit_name"), eta=r.get("eta_min"))
    ev = tr.get("evacuation") or {}
    add(ev.get("zone"), t="evac_zone", name="strefa ewakuacji")
    for g in ev.get("groups") or []:
        add((g.get("main_route") or {}).get("geometry"), t="evac_route")
    for k in ("sd", "pps"):
        for s in terrain.get(k) or []:
            add({"type": "Point", "coordinates": [s["lon"], s["lat"]]}, t=k, rank=s.get("rank"))
    xs, ys = [], []

    def walk(c):
        if isinstance(c[0], (int, float)):
            xs.append(c[0])
            ys.append(c[1])
        else:
            for x in c:
                walk(x)
    for f in F:
        if f["properties"]["t"] not in ("route",):        # trasa dojazdu bywa długa — kadr na miejsce zdarzenia
            walk(f["geometry"]["coordinates"])
    bbox = [round(min(xs) - 0.004, 4), round(min(ys) - 0.003, 4), round(max(xs) + 0.004, 4), round(max(ys) + 0.003, 4)]
    return {"features": {"type": "FeatureCollection", "features": F}, "bbox": bbox}


def _summary(rec: dict, cond: dict, hz: dict, forces: dict, people: dict, decisions: list[dict], actions: dict) -> list[str]:
    s1 = f"{rec['kind_label'] or rec['kind']}" + (f" — {rec['address']}" if rec.get("address") else "") + \
         (f" ({rec['ewid']})" if rec.get("ewid") else "") + f", status: {rec['status']}."
    bits = []
    if cond.get("wind_kmh") is not None:
        bits.append(f"wiatr {cond['wind_kmh']:g} km/h".replace(".", ","))
    crit = [w for w in hz["warnings"] if w.get("level") == "critical"]
    if crit:
        bits.append(f"{len(crit)} ostrzeżeń krytycznych")
    pop = sum(z["population"] or 0 for z in people["zones"])
    if pop:
        bits.append(f"ok. {pop} osób w narysowanych strefach")
    n = (people.get("objects") or {}).get("liczba")
    if n:
        bits.append(f"{n} obiektów PSP w promieniu {OBJ_KM:g} km")
    s2 = ("Sytuacja: " + ", ".join(bits) + ".") if bits else "Brak ostrzeżeń mapy taktycznej i narysowanych stref."
    if forces.get("summary"):
        s2 += f" Siły wg wytycznych: {forces['summary']}."
    if rec.get("status") == "zakończone":
        s3 = "Zdarzenie zakończone — plan służy do analizy po akcji."
    elif decisions:
        s3 = f"Najważniejsza decyzja: {decisions[0]['title']}."
    elif forces.get("missing"):
        s3 = "Najważniejsza decyzja: dysponowanie brakujących sił (" + ", ".join(forces["missing"][:4]) + ")."
    else:
        todo = [a for a in actions["items"] if not a["done"]]
        s3 = f"Następne działanie z listy: {todo[0]['text']}." if todo else "Lista działań dla rodzaju zdarzenia wykonana."
    return [s1, s2, s3]


def build(iid: int, detail: dict | None = None, tac: dict | None = None) -> dict:
    """Plan działań zdarzenia. `detail` / `tac` — gotowe `live.detail` i `tactical.tactical` (nagranie ćwiczenia)."""
    from . import live, tactical
    d = detail or live.detail(iid)
    t = tac or tactical.tactical(iid)
    rec = _recon(d)
    cond = _conditions(t, d)
    hz = _hazards(t)
    forces = _forces(d)
    people = _people(d, t, d)
    water = _water(t)
    terrain = _terrain(t)
    actions = _actions(d)
    decisions = _decisions(iid)
    limits = []
    if rec["exercise"]:
        limits.append({"text": "Zdarzenie ćwiczebne — dane i siły z ćwiczenia.", "label": "ćwiczenie"})
    if forces["sample"]:
        limits.append({"text": "Rejestr sił w tej wersji to dane przykładowe.", "label": "dane przykładowe"})
    if hz["spread"]:
        limits.append({"text": hz["spread_note"], "label": "założenie"})
    if people.get("objects"):
        limits.append({"text": people["objects"]["uwaga"], "label": "dane niekompletne"})
    if not forces.get("row"):
        limits.append({"text": f"Wymagania wg wytycznych nieustalone: {forces.get('why') or 'brak danych ewidencji'}.",
                       "label": "dane niekompletne"})
    plan = {"id": f"incident__{iid}", "kind": "incident", "incident_id": iid, "title": f"Plan działań: {d.get('title') or rec['kind_label']}",
            "recon": rec, "conditions": cond, "hazards": hz, "forces": forces, "people": people, "water": water,
            "terrain": terrain, "actions": actions, "decisions": decisions, "limits": limits,
            "provider": "offline (szablon z danych)"}
    plan["summary"] = _summary(rec, cond, hz, forces, people, decisions, actions)
    plan["map"] = _map(d, t, people, water, terrain)
    return plan
