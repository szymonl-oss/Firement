"""Dysponowanie według ramowych wytycznych (Tabela 1 — pożary, Tabela 2 — miejscowe zagrożenia; `data/dysponowanie.json`).

* `match` — wiersz tabeli dla zdarzenia: rodzaj P/MZ, kod obiektu, kondygnacje, powierzchnia lasu/uprawy, liczba
  zagrożonych osób; wiersz wybrany ręcznie (`psp.row`) ma pierwszeństwo. Gdy danych brak — wariant ostrożniejszy
  (więcej sił) i wprost o tym informacja; las bez powierzchni = powyżej 1 ha (przypis 6 tabeli 1);
* `requirement` — siły minimalne wiersza + dodatki dla potwierdzonych okoliczności (pożar dachu, osoby zagrożone,
  substancje niebezpieczne, działania na wodzie, katastrofa budowlana…): pojazdy, zestawy, grupy SGR, ratownicy;
* `gap` — porównanie z zadysponowanymi zastępami (pojazdy i zestawy z rejestru sił, ratownicy = obsada gotowa,
  grupy z `ops_group`). Uproszczenie: zadysponowana jednostka wysyła potrzebne pojazdy ze swojego wyposażenia;
  GCBA może zastąpić brakujący GBA (grupa cięższa), nigdy odwrotnie;
* `propose` — najbliższe wolne jednostki, które domykają braki (z przypisami: „nie dysponować OSP” przy CBRN,
  OSP do IZRM tylko z zestawem R1 i ratownikami KPP — rejestr nie zna uprawnień, więc OSP z R1 jest oznaczana „sprawdź”).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import db, live

PATH = Path(__file__).parent / "data" / "dysponowanie.json"
# wymaganie → typy w rejestrze, które je spełniają (kolejność = preferencja)
SATISFY = {"GBA": ("GBA", "GCBA"), "GCBA": ("GCBA",), "SD/SH": ("SCD", "SH"), "SRt": ("SRt", "SCRt"),
           "SLRt": ("SLRt", "SRt", "SCRt"), "GPr": ("GPr",)}
KITS = ("POM", "R1", "HYD")
DEFAULT_ROW = {"cbrne": "MZ-5.1", "medyczne": "MZ-7.1"}   # wiele wierszy dla rodzaju — domyślny, reszta do wyboru
CAUTIOUS_PERSONS = {"mz_drogowe", "budowlane", "chemiczne", "co_gaz", "woda_lod"}   # brak liczby osób → „pojedyncze osoby”


@lru_cache(maxsize=1)
def T() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8"))


def row(rid: str) -> dict | None:
    return next((r for r in T()["wiersze"] if r["id"] == rid), None)


def _in(v, rng) -> bool:
    lo, hi = rng
    return (lo is None or v >= lo) and (hi is None or v <= hi)


def _in_ha(v, rng) -> bool:            # „do 1 ha” = ≤ 1, „powyżej 1 ha” = > 1
    lo, hi = rng
    return (lo is None or v > lo) and (hi is None or v <= hi)


def match(kind: str, category: str | None, params: dict | None = None) -> dict:
    """Wiersz tabeli i uzasadnienie wyboru. Zwraca {row, why, auto, candidates}; row = None, gdy tabela nie obejmuje zdarzenia."""
    p = params or {}
    rows = T()["wiersze"]
    if p.get("row"):
        r = row(p["row"])
        if r:
            return {"row": r, "why": "wiersz wybrany ręcznie", "auto": False, "candidates": [r["id"]]}
    if category not in ("P", "MZ"):
        return {"row": None, "why": "alarm fałszywy — bez wymagań dysponowania" if category == "AF" else "brak rodzaju zdarzenia",
                "auto": True, "candidates": []}
    if category == "P":
        code = p.get("object_code")
        cand = [r for r in rows if r["tab"] == "P" and code and code in r["kody"]]
        why = [f"kod obiektu {code}"] if code else []
        if not cand and kind == "pozar_lasu":
            cand = [r for r in rows if r["nr"] == "6.1"]
            why = ["pożar lasu"]
        if not cand:
            return {"row": None, "why": "podaj kod obiektu (ewidencja) albo wybierz wiersz tabeli 1", "auto": True, "candidates": []}
        if any("ha" in r for r in cand):
            ha = p.get("area_ha")
            if ha is None:
                cand = [r for r in cand if r.get("ha", [None, None])[0] is not None] or cand
                why.append("powierzchnia nieznana — przyjęto powyżej 1 ha (przypis 6)")
            else:
                cand = [r for r in cand if "ha" not in r or _in_ha(float(ha), r["ha"])] or cand
                why.append(f"{ha} ha")
        if any("kondygnacje" in r for r in cand):
            fl = p.get("floors")
            if fl is None:
                cand = sorted(cand, key=lambda r: -r["ratownicy_max"])[:1]
                why.append("liczba kondygnacji nieznana — przyjęto wariant z większymi siłami")
            else:
                cand = [r for r in cand if "kondygnacje" not in r or _in(int(fl), r["kondygnacje"])] or cand
                why.append(f"{fl} kondygn.")
    else:
        cand = [r for r in rows if r["tab"] == "MZ" and kind in r["rodzaje"]]
        why = []
        if kind in DEFAULT_ROW:
            cand.sort(key=lambda r: r["id"] != DEFAULT_ROW[kind])
            why.append("wiersz domyślny dla rodzaju — doprecyzuj, jeśli to inne zdarzenie z tej grupy")
        if not cand:
            return {"row": None, "why": "tabela 2 nie obejmuje tego rodzaju zdarzenia — dysponuj wg oceny (np. SGPR przy poszukiwaniach)",
                    "auto": True, "candidates": []}
        if any("osoby" in r for r in cand):
            n = p.get("persons")
            if n is None:
                n = 1 if kind in CAUTIOUS_PERSONS else 0
                why.append("liczba zagrożonych osób nieznana — przyjęto " + ("pojedyncze osoby" if n else "tylko mienie"))
            else:
                why.append(f"zagrożone osoby: {n}")
            cand = [r for r in cand if "osoby" not in r or _in(int(n), r["osoby"])] or cand
    r = cand[0]
    return {"row": r, "why": ", ".join(why) or "rodzaj zdarzenia", "auto": True, "candidates": [c["id"] for c in cand]}


def requirement(r: dict, circ: list[str] | None = None) -> dict:
    """Siły minimalne wiersza + dodatki okoliczności."""
    veh = dict(r["pojazdy"])
    kits, groups, notes = [], [], list(r.get("przypisy") or [])
    resc = r["ratownicy"]
    if r.get("sgr"):
        groups.append(r["sgr"])
    used = []
    for c in circ or []:
        d = r["dodatkowo"].get(c)
        if not d:
            continue
        used.append(c)
        for t, n in (d.get("poj") or {}).items():
            veh[t] = veh.get(t, 0) + n
        if d.get("zestaw") and d["zestaw"] not in kits:
            kits.append(d["zestaw"])
        if d.get("sgr") and d["sgr"] not in groups:
            groups.append(d["sgr"])
        if d.get("uwaga"):
            notes.append(d["uwaga"])
        resc += d.get("rat", 0)
    if r["nr"] == "7.1" and r["tab"] == "MZ":
        kits.append("R1")
    return {"vehicles": veh, "kits": kits, "groups": groups, "rescuers": resc, "notes": notes, "circ": used,
            "osp": r.get("osp", True)}


def ensure() -> None:
    global _READY
    if not _READY:
        from .delta import resources
        live.ensure()
        resources.ensure_extended_sample()
        _READY = True


_READY = False


def _unit(d: dict) -> dict:
    """Wiersz dysponowania (live.dispatches) albo jednostki → wspólny opis do pokrycia wymagań."""
    return {"id": d.get("unit_id") or d.get("id"), "name": d.get("unit_name") or d.get("name"),
            "kind": d.get("unit_kind") or d.get("kind"), "eq": d.get("equipment") or d.get("eq") or {},
            "staff": int(d.get("staff") or 0), "groups": list(d.get("groups") or [])}


def _units_info(ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    rows = db.query_rows("""SELECT u.id, u.name, u.kind, coalesce(u.staff_ready, 0) staff,
                              coalesce((SELECT jsonb_object_agg(e.type, e.count) FROM ops_equipment e WHERE e.unit_id = u.id), '{}') eq,
                              coalesce((SELECT jsonb_agg(g.kind) FROM ops_group g WHERE g.unit_id = u.id AND g.ready), '[]') groups
                            FROM ops_unit u WHERE u.id = ANY(%s)""", (ids,))
    return {r["id"]: _unit(r) for r in rows}


def _cover(req: dict, units: list[dict]) -> dict:
    """Ile wymagań pokrywają jednostki: pojazdy (z zamiennikami), zestawy, grupy, ratownicy."""
    pool: dict[str, int] = {}
    for u in units:
        for t, n in (u.get("eq") or {}).items():
            pool[t] = pool.get(t, 0) + int(n or 0)
    have, miss = {}, {}
    # najpierw wymagania „wąskie” (GCBA, SD/SH…), na końcu GBA (może je uzupełnić GCBA)
    for t in sorted(req["vehicles"], key=lambda k: len(SATISFY.get(k, (k,)))):
        need = req["vehicles"][t]
        got = 0
        for s in SATISFY.get(t, (t,)):
            take = min(pool.get(s, 0), need - got)
            pool[s] = pool.get(s, 0) - take
            got += take
            if got >= need:
                break
        have[t] = got
        if got < need:
            miss[t] = need - got
    kits_have = [k for k in req["kits"] if any((u.get("eq") or {}).get(k) for u in units)]
    groups_have = [g for g in req["groups"] if any(g in (u.get("groups") or []) for u in units)]
    resc = sum(int(u.get("staff") or 0) for u in units)
    return {"vehicles": have, "missing": miss, "kits": kits_have, "kits_missing": [k for k in req["kits"] if k not in kits_have],
            "groups": groups_have, "groups_missing": [g for g in req["groups"] if g not in groups_have],
            "rescuers": resc, "rescuers_missing": max(0, req["rescuers"] - resc)}


def _ok(c: dict) -> bool:
    return not c["missing"] and not c["kits_missing"] and not c["groups_missing"] and not c["rescuers_missing"]


def _deficit(c: dict) -> int:
    return sum(c["missing"].values()) + len(c["kits_missing"]) + len(c["groups_missing"]) + (1 if c["rescuers_missing"] else 0)


def _osp_violations(req: dict, units: list[dict]) -> list[str]:
    out = []
    for u in units:
        if u["kind"] != "OSP":
            continue
        if req["osp"] is False:
            out.append(f"{u['name']}: wytyczne — nie dysponować OSP do tego zdarzenia")
        elif req["osp"] == "KPP" and not (u.get("eq") or {}).get("R1"):
            out.append(f"{u['name']}: OSP do IZRM tylko z zestawem R1 + AED i 2 ratownikami KPP")
        elif req["osp"] == "KPP":
            out.append(f"{u['name']}: sprawdź, czy w obsadzie są 2 ratownicy z ważnym tytułem KPP")
    return out


def evaluate(inc: dict, disp: list[dict], ewid: dict) -> dict:
    """Wymagania i braki dla zdarzenia (bez zapisu). `disp` — wiersze live.dispatches (z obsadą i grupami)."""
    # parametry ręczne mają pierwszeństwo przed wyliczonymi z akcji (np. liczba poszkodowanych z kart)
    params = {**(ewid.get("auto") or {}), **(ewid.get("params") or {})}
    m = match(inc["kind"], ewid.get("category"), params)
    out = {"row": None, "why": m["why"], "auto": m["auto"], "candidates": m["candidates"], "ok": None,
           "circ": params.get("circ") or []}
    if not m["row"]:
        return out
    r = m["row"]
    req = requirement(r, params.get("circ") or [])
    units = [_unit(d) for d in disp if d["status"] != "zakończony"]
    cov = _cover(req, units)
    out.update({"row": {k: r.get(k) for k in ("id", "tab", "nr", "grupa", "obiekt", "warunek", "przypisy")},
                "circ_available": {c: T()["okolicznosci"][r["tab"]].get(c, c) for c in r["dodatkowo"]},
                "requirement": req, "cover": cov, "ok": _ok(cov), "osp_warnings": _osp_violations(req, units),
                "summary": summary(req, cov)})
    return out


def summary(req: dict, cov: dict | None = None) -> str:
    v = " + ".join(f"{n} {t}" for t, n in req["vehicles"].items())
    extra = [*req["groups"], *[k for k in req["kits"]]]
    s = f"{v}{' + ' + ', '.join(extra) if extra else ''}, min. {req['rescuers']} ratowników"
    if cov is not None:
        miss = [f"{n} {t}" for t, n in cov["missing"].items()] + cov["groups_missing"] + cov["kits_missing"]
        if cov["rescuers_missing"]:
            miss.append(f"ratownicy {cov['rescuers']}/{req['rescuers']}")
        s += (" — brakuje: " + ", ".join(miss)) if miss else " — spełnione"
    return s


def propose_units(inc: dict, disp: list[dict], ewid: dict, limit: int = 6) -> dict | None:
    """Najbliższe wolne jednostki domykające braki (zachłannie po czasie dojazdu). None, gdy nic nie brakuje."""
    ensure()
    ev = evaluate(inc, disp, ewid)
    if not ev.get("row") or ev.get("ok"):
        return None
    req = ev["requirement"]
    active = [d["unit_id"] for d in disp if d["status"] != "zakończony"]
    chosen = [_unit(d) for d in disp if d["status"] != "zakończony"]
    near = live.nearest_units(inc["lat"], inc["lon"], limit=25, mode=inc["mode"],
                              kind="PSP" if req["osp"] is False else None)
    info = _units_info([u["id"] for u in near])
    picks = []
    for u in near:
        x = info.get(u["id"])
        if not x:
            continue
        if req["osp"] == "KPP" and x["kind"] == "OSP" and not x["eq"].get("R1"):
            continue
        before, after = _cover(req, chosen), _cover(req, chosen + [x])
        if _deficit(after) >= _deficit(before) and after["rescuers_missing"] >= before["rescuers_missing"]:
            continue
        chosen.append(x)
        picks.append({"unit_id": x["id"], "unit_name": x["name"], "unit_kind": x["kind"], "minutes": u.get("minutes"),
                      "estimated": bool(u.get("estimated"))})
        if _ok(_cover(req, chosen)) or len(picks) >= limit:
            break
    # grupy specjalistyczne zwykle daleko — osobne wyszukiwanie najbliższej gotowej grupy
    for g in _cover(req, chosen)["groups_missing"]:
        rows = db.query_rows("""SELECT u.id FROM ops_group gr JOIN ops_unit u ON u.id = gr.unit_id
                                WHERE gr.kind = %s AND gr.ready AND u.geom IS NOT NULL AND NOT (u.id = ANY(%s))
                                  AND (u.status = 'gotowa' OR %s = 'exercise')
                                  AND NOT EXISTS (SELECT 1 FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id
                                                  WHERE d.unit_id = u.id AND d.status <> 'zakończony' AND i.mode = %s)
                                ORDER BY u.geom <-> ST_SetSRID(ST_MakePoint(%s, %s), 4326) LIMIT 1""",
                             (g, [p["unit_id"] for p in picks] + active, inc["mode"], inc["mode"], inc["lon"], inc["lat"]))
        if rows:
            x = _units_info([rows[0]["id"]])[rows[0]["id"]]
            eta = live.nearest_units(inc["lat"], inc["lon"], limit=40, mode=inc["mode"])
            m = next((n.get("minutes") for n in eta if n["id"] == x["id"]), None)
            chosen.append(x)
            picks.append({"unit_id": x["id"], "unit_name": x["name"], "unit_kind": x["kind"], "minutes": m,
                          "group": g, "estimated": m is None})
    if not picks:
        return None
    return {"evaluation": ev, "units": picks, "after": _cover(req, chosen), "ok_after": _ok(_cover(req, chosen))}


# ------------------------------------------------------------------ propozycja „dysponowanie wg wytycznych”
def _busy(unit_id: str, mode: str) -> bool:
    return bool(db.query_rows("""SELECT 1 FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id
                                 WHERE d.unit_id = %s AND d.status <> 'zakończony' AND i.mode = %s""", (unit_id, mode)))


def _p_check(p: dict) -> str | None:
    try:
        inc = live.get(int(p["incident_id"]))
    except (LookupError, KeyError, TypeError, ValueError):
        return "zdarzenie usunięte"
    if inc["status"] == "zakończone":
        return "zdarzenie zakończone"
    free = [u for u in p.get("unit_ids") or [] if not _busy(u, inc["mode"])]
    if not free:
        return "wszystkie proponowane zastępy są już w akcji"
    d = live.detail(inc["id"])
    if (d.get("wym") or {}).get("ok"):
        return "wymagania już spełnione"
    return None


def _p_validate(p: dict) -> dict:
    ids = [str(u) for u in (p.get("unit_ids") or []) if u]
    if not p.get("incident_id") or not ids:
        raise ValueError("dysponowanie wg wytycznych wymaga zdarzenia i co najmniej jednego zastępu")
    return {**p, "unit_ids": ids[:12]}


def _p_title(p: dict) -> str:
    names = {r["id"]: r["name"] for r in db.query_rows("SELECT id, name FROM ops_unit WHERE id = ANY(%s)", (p["unit_ids"],))}
    n = len(p["unit_ids"])
    lst = ", ".join(names.get(u, u) for u in p["unit_ids"][:4]) + (f" i {n - 4} inne" if n > 4 else "")
    return f"#{p['incident_id']} Dysponuj wg wytycznych ({p.get('row') or '—'}): {lst}"


def _p_execute(p: dict, user, tag: str) -> None:
    iid = int(p["incident_id"])
    inc = live.get(iid)
    done, errs = 0, []
    for u in p["unit_ids"]:
        if _busy(u, inc["mode"]):
            continue
        try:
            live.dispatch(iid, u, user, note=f"wg wytycznych {p.get('row') or ''} ({tag})".replace("  ", " "))
            done += 1
        except (ValueError, LookupError) as e:
            errs.append(str(e))
    if not done:
        raise ValueError("Nie zadysponowano żadnego zastępu" + (": " + "; ".join(errs) if errs else ""))


def propose(iid: int, source: str = "obserwator") -> dict | None:
    """Propozycja zestawu sił domykającego braki wg wytycznych (do akceptacji człowieka)."""
    from .ai import proposals
    ensure()
    inc = live.get(iid)
    if inc["status"] == "zakończone":
        return None
    d = live.detail(iid)
    res = propose_units(inc, d["dispatches"], d["ewid"])
    if not res:
        return None
    ev = res["evaluation"]
    ids = [u["unit_id"] for u in res["units"]]
    parts = [f"{u['unit_name']} ({u['unit_kind']}" + (f", {u['group']}" if u.get("group") else "")
             + (f", ok. {u['minutes']:.0f} min" if u.get("minutes") else "") + ")" for u in res["units"]]
    reason = (f"Wiersz {ev['row']['id']} ramowych wytycznych dysponowania ({ev['row']['obiekt']}"
              + (f", {ev['row']['warunek']}" if ev["row"]["warunek"] else "") + f"): {summary(ev['requirement'])}. "
              f"Teraz: {summary(ev['requirement'], ev['cover']).split(' — ')[-1]}. Dobór: {', '.join(parts)}."
              + ("" if res["ok_after"] else f" Po przyjęciu nadal: {summary(ev['requirement'], res['after']).split(' — ')[-1]}.")
              + f" Wybór wiersza: {ev['why']}.")
    return proposals.create("dysponowanie_wg", {"incident_id": iid, "row": ev["row"]["id"], "unit_ids": ids,
                                                "minutes": {u["unit_id"]: u.get("minutes") for u in res["units"]}},
                            reason, incident_id=iid, source=source,
                            evidence={"row": ev["row"]["id"], "requirement": ev["requirement"], "cover": ev["cover"]},
                            dedup=f"wg:{iid}:{ev['row']['id']}:{','.join(sorted(ids))}", ttl_min=20)


def observe(inc: dict) -> list[dict]:
    """Obserwator: przy brakach wg wytycznych — jedna oczekująca propozycja zestawu na zdarzenie."""
    if db.query_rows("SELECT 1 FROM ai_proposal WHERE incident_id = %s AND kind = 'dysponowanie_wg' AND status = 'oczekuje'",
                     (inc["id"],)):
        return []
    p = propose(inc["id"])
    return [p] if p else []


def _register() -> None:
    from .ai import proposals
    proposals.register("dysponowanie_wg", "dysponowanie wg ramowych wytycznych", check=_p_check, title=_p_title,
                       validate=_p_validate, execute=_p_execute)


_register()
