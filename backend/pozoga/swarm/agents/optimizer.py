"""Optymalizator sił: dysponowanie wielu zastępów do wielu zdarzeń naraz (MILP, scipy/HiGHS).

Kiedy: w województwie (szczebel SK KW; tryb rzeczywisty albo ćwiczenie osobno) są ≥ 2 zdarzenia z niezaspokojonymi potrzebami, albo jedno
z brakiem ≥ 3 pojazdów, albo agent Woda zgłosił potrzebę cystern (fakt `potrzeby_woda`).

Potrzeby `need[i, t]` — braki pojazdów wg ramowych wytycznych (`dispatch_rules.evaluate`), zdarzenie bez żadnego
zastępu → 1 GBA, cysterny od agenta Woda → GCBA. Kandydaci — gotowe jednostki najbliższe każdemu zdarzeniu
(`live.nearest_units`, czas dojazdu z grafu). Model:

    zmienne:  y[u,i] ∈ {0,1} — jednostka u jedzie do zdarzenia i;  a[u,i,t] ≥ 0 — pojazdy u na potrzebę t;  s[i,t] ≥ 0 — brak
    cel:      Σ BIG·w_i·s[i,t] + Σ w_i·min[u,i]·y[u,i] + KEEP·Σ y        (w_i — waga priorytetu zdarzenia)
    warunki:  Σ_u a[u,i,t] + s[i,t] ≥ need[i,t];  Σ_u a[u,i,t] ≤ need[i,t];  a[u,i,t] ≤ cap[u,t]·y[u,i];
              Σ_t a[u,i,t] ≤ poj[u]·y[u,i];  Σ_i y[u,i] ≤ 1;  w każdej komendzie zostaje ≥ 1 gotowa jednostka PSP.

Wynik — jedna propozycja `dysponowanie_plan` z porównaniem z heurystyką „najbliższy wolny” (kolejno zdarzenia, każde
bierze najbliższe wolne): łączny czas, niepokryte potrzeby, komendy bez gotowego zastępu PSP. Po przyjęciu — zwykłe
dysponowanie (`live.dispatch`) każdego zaznaczonego wiersza. Oczekujące pojedyncze propozycje dysponowania tych zdarzeń
wygasają jako „zastąpione planem sił”.
"""
from __future__ import annotations

import hashlib
import logging

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from ... import db, live
from .. import blackboard as B
from ..agent import Agent, register

log = logging.getLogger(__name__)
BIG = 1000.0
KEEP = 2.0
VEHICLES = ("GBA", "GCBA", "SCD", "SH", "SRt", "SCRt", "SRw", "SLRt", "PNP", "ZBW", "GPr")
PRIO_W = {1: 3.0, 2: 2.0, 3: 1.0}


def _satisfy():
    from ... import dispatch_rules
    return dispatch_rules.SATISFY


def needs(ctx) -> dict[str, int]:
    """Braki pojazdów zdarzenia (typ → liczba)."""
    from ... import dispatch_rules
    inc = ctx.inc
    out: dict[str, int] = {}
    try:
        ev = dispatch_rules.evaluate(inc, ctx.dispatches, live.psp_block(inc, ctx.dispatches))
    except Exception as e:  # noqa: BLE001
        log.info("optymalizator: wytyczne #%s: %s", ctx.iid, e)
        ev = {}
    if ev.get("row") and not ev.get("ok"):
        out.update({t: int(n) for t, n in (ev["cover"]["missing"] or {}).items() if n})
    elif not ctx.active and inc["status"] != "zakończone":
        out["GBA"] = 1
    # prośba KDR z meldunku („potrzebny podnośnik / dodatkowy zastęp”) — czeka jako pojedyncze dysponowanie
    for p in ctx.pending:
        part = (p.get("dedup") or "").split(":")
        if p["kind"] == "dysponowanie" and part[0] == "need" and len(part) >= 3 and part[2] in VEHICLES and not out.get(part[2]):
            out[part[2]] = 1
    w = ctx.fact("potrzeby_woda")
    if w and w.get("cisterns"):
        out["GCBA"] = out.get("GCBA", 0) + int(w["cisterns"])
    return out


def weight(inc: dict) -> float:
    w = PRIO_W.get(inc.get("priority") or 2, 2.0)
    if ((inc.get("psp") or {}).get("persons") or 0) > 0:
        w *= 1.5
    return w


def _cap(eq: dict, t: str) -> int:
    return sum(int(eq.get(s) or 0) for s in _satisfy().get(t, (t,)))


def _home_kp(unit_ids: list[str]) -> dict[str, str]:
    if not unit_ids:
        return {}
    rows = db.query_rows("""SELECT u.id, (SELECT g.kppsp_id FROM grid_cell g WHERE ST_Intersects(g.geom, u.geom) LIMIT 1) kp
                            FROM ops_unit u WHERE u.id = ANY(%s)""", (unit_ids,))
    return {r["id"]: r["kp"] for r in rows if r["kp"]}


def _ready_psp(kps: list[str], mode: str, engines: bool = False) -> dict[str, int]:
    """Gotowe jednostki PSP w komendach. `engines=True` — w zastępach: jednostka w rejestrze to cała JRG, liczymy jej
    samochody gaśnicze (GBA/GCBA, co najmniej 1); zadysponowanie zabiera z niej jeden zastęp (założenie modelu)."""
    if not kps:
        return {}
    n = ("greatest(1, coalesce((SELECT sum(e.count) FROM ops_equipment e WHERE e.unit_id = u.id "
         "AND e.type IN ('GBA', 'GCBA')), 0))" if engines else "1")
    rows = db.query_rows(f"""
        SELECT g.kppsp_id kp, sum({n})::int n FROM ops_unit u JOIN grid_cell g ON ST_Intersects(g.geom, u.geom)
        WHERE u.kind = 'PSP' AND g.kppsp_id = ANY(%s) AND (u.status = 'gotowa' OR %s = 'exercise')
          AND NOT EXISTS (SELECT 1 FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id
                          WHERE d.unit_id = u.id AND d.status <> 'zakończony' AND i.mode = %s)
        GROUP BY 1""", (kps, mode, mode))
    return {r["kp"]: r["n"] for r in rows}


def candidates(incs: list[dict], mode: str, per: int = 20) -> dict[tuple[str, int], dict]:
    """(unit, incident) → {minutes, name, kind, eq}."""
    out = {}
    for inc in incs:
        for u in live.nearest_units(inc["lat"], inc["lon"], limit=per, mode=mode):
            if u.get("minutes") is None:
                continue
            eq = u.get("equipment") or {}
            if not any(int(eq.get(t) or 0) for t in VEHICLES):
                continue
            out[(u["id"], inc["id"])] = {"minutes": float(u["minutes"]), "name": u["name"], "kind": u["kind"], "eq": eq}
    return out


def solve(need: dict[int, dict[str, int]], w: dict[int, float], cand: dict[tuple[str, int], dict],
          home: dict[str, str] | None = None, ready: dict[str, int] | None = None, time_limit: float = 10.0) -> dict:
    """MILP. Zwraca {"assign": [(unit, incident, [typy])], "short": {(i,t): n}, "minutes": Σ, "ok": bool}."""
    pairs = [(u, i) for (u, i) in cand if need.get(i)]
    a_idx = [(u, i, t) for (u, i) in pairs for t in need[i] if _cap(cand[(u, i)]["eq"], t) > 0]
    s_idx = [(i, t) for i in need for t in need[i]]
    ny, na, ns = len(pairs), len(a_idx), len(s_idx)
    n = ny + na + ns
    if not ny:
        return {"assign": [], "short": {k: need[k[0]][k[1]] for k in s_idx}, "minutes": 0.0, "ok": False}
    py = {p: k for k, p in enumerate(pairs)}
    cost = np.concatenate([[w[i] * cand[(u, i)]["minutes"] + KEEP for (u, i) in pairs], np.zeros(na),
                           [BIG * w[i] for (i, t) in s_idx]])
    integ = np.concatenate([np.ones(ny), np.zeros(na), np.zeros(ns)])
    ub = np.concatenate([np.ones(ny), [float(_cap(cand[(u, i)]["eq"], t)) for (u, i, t) in a_idx],
                         [float(need[i][t]) for (i, t) in s_idx]])
    A = lil_matrix((2 * ns + na + ny + len({u for u, _ in pairs}) + len(ready or {}), n))
    lo, hi = [], []
    r = 0
    for k, (i, t) in enumerate(s_idx):
        cols = [ny + j for j, (u2, i2, t2) in enumerate(a_idx) if i2 == i and t2 == t]
        A[r, cols] = 1
        A[r, ny + na + k] = 1
        lo.append(need[i][t]), hi.append(np.inf)
        r += 1
        if cols:
            A[r, cols] = 1
            lo.append(0), hi.append(need[i][t])
            r += 1
    for j, (u, i, t) in enumerate(a_idx):               # a ≤ cap·y
        A[r, ny + j] = 1
        A[r, py[(u, i)]] = -_cap(cand[(u, i)]["eq"], t)
        lo.append(-np.inf), hi.append(0)
        r += 1
    for (u, i), k in py.items():                         # Σ_t a ≤ pojazdy·y
        cols = [ny + j for j, (u2, i2, _) in enumerate(a_idx) if u2 == u and i2 == i]
        if cols:
            A[r, cols] = 1
            A[r, k] = -sum(int(cand[(u, i)]["eq"].get(s) or 0) for s in VEHICLES)
            lo.append(-np.inf), hi.append(0)
            r += 1
    for u in {u for u, _ in pairs}:                      # jednostka raz
        A[r, [py[p] for p in pairs if p[0] == u]] = 1
        lo.append(0), hi.append(1)
        r += 1
    for kp, nready in (ready or {}).items():             # rezerwa w komendzie
        cols = [py[p] for p in pairs if (home or {}).get(p[0]) == kp and cand[p]["kind"] == "PSP"]
        if cols:
            A[r, cols] = 1
            lo.append(0), hi.append(max(0, nready - 1))
            r += 1
    res = milp(cost, constraints=LinearConstraint(A[:r].tocsr(), lo, hi), integrality=integ,
               bounds=Bounds(np.zeros(n), ub), options={"time_limit": time_limit, "disp": False})
    if res.x is None:
        log.warning("optymalizator: MILP bez rozwiązania (%s)", res.message)
        return {"assign": [], "short": {}, "minutes": 0.0, "ok": False, "error": res.message}
    y = np.round(res.x[:ny]).astype(int)
    av = res.x[ny:ny + na]
    assign = []
    for k, (u, i) in enumerate(pairs):
        if y[k]:
            types = [t for j, (u2, i2, t) in enumerate(a_idx) if u2 == u and i2 == i and av[j] > 0.5]
            assign.append((u, i, types))
    short = {s_idx[k]: round(float(v)) for k, v in enumerate(res.x[ny + na:]) if v > 0.5}
    return {"assign": assign, "short": short, "minutes": sum(cand[(u, i)]["minutes"] for u, i, _ in assign), "ok": True}


def greedy(need: dict[int, dict[str, int]], cand: dict[tuple[str, int], dict], order: list[int]) -> dict:
    """„Najbliższy wolny”: zdarzenia po kolei, każde bierze najbliższe wolne jednostki aż do pokrycia braków."""
    taken: set[str] = set()
    assign, short = [], {}
    for i in order:
        left = dict(need.get(i) or {})
        for (u, i2), c in sorted(((k, v) for k, v in cand.items() if k[1] == i), key=lambda kv: kv[1]["minutes"]):
            if not any(left.values()):
                break
            if u in taken:
                continue
            used = []
            room = sum(int(c["eq"].get(s) or 0) for s in VEHICLES)
            for t in list(left):
                k = min(left[t], _cap(c["eq"], t), room)
                if k > 0:
                    left[t] -= k
                    room -= k
                    used.append(t)
            if used:
                taken.add(u)
                assign.append((u, i, used))
        short.update({(i, t): n for t, n in left.items() if n > 0})
    return {"assign": assign, "short": short, "minutes": sum(cand[(u, i)]["minutes"] for u, i, _ in assign)}


def _emptied(assign: list, cand: dict, home: dict, ready: dict) -> list[str]:
    used: dict[str, int] = {}
    for u, i, _ in assign:
        if cand[(u, i)]["kind"] == "PSP" and home.get(u):
            used[home[u]] = used.get(home[u], 0) + 1
    return sorted(kp for kp, n in used.items() if ready.get(kp, 0) - n <= 0)


def _kp_name(kp: str) -> str:
    try:
        from ... import forces_live
        return forces_live.kp_name(kp)
    except Exception:  # noqa: BLE001
        return kp


def plan(incs: list[dict], ctxs: dict, mode: str) -> dict | None:
    need = {}
    for inc in incs:
        n = needs(ctxs[inc["id"]])
        if n:
            need[inc["id"]] = n
    total = sum(sum(v.values()) for v in need.values())
    water = any((ctxs[i].fact("potrzeby_woda") or {}).get("cisterns") for i in need)
    log.debug("optymalizator (%s): potrzeby %s", mode, need or "brak")
    if not need or not (len(need) >= 2 or total >= 3 or water):
        return None
    sel = [i for i in incs if i["id"] in need]
    w = {i["id"]: weight(i) for i in sel}
    cand = candidates(sel, mode)
    home = _home_kp(sorted({u for u, _ in cand}))
    ready = _ready_psp(sorted(set(home.values())), mode)
    opt = solve(need, w, cand, home, ready)
    order = sorted(need, key=lambda i: next(x for x in sel if x["id"] == i)["created_at"])
    gr = greedy(need, cand, order)
    if not opt["assign"]:
        return None
    wmin = lambda res: sum(w[i] * cand[(u, i)]["minutes"] for u, i, _ in res["assign"])  # noqa: E731
    cmp = {"opt_minutes": round(opt["minutes"], 1), "greedy_minutes": round(gr["minutes"], 1),
           "opt_weighted": round(wmin(opt), 1), "greedy_weighted": round(wmin(gr), 1),
           "opt_short": sum(opt["short"].values()), "greedy_short": sum(gr["short"].values()),
           "opt_emptied": [_kp_name(k) for k in _emptied(opt["assign"], cand, home, ready)],
           "greedy_emptied": [_kp_name(k) for k in _emptied(gr["assign"], cand, home, ready)]}
    byi = {i["id"]: i for i in sel}
    rows = [{"incident_id": i, "incident": f"#{i} {byi[i]['title']}", "unit_id": u, "unit_name": cand[(u, i)]["name"],
             "unit_kind": cand[(u, i)]["kind"], "minutes": round(cand[(u, i)]["minutes"], 1), "types": types}
            for u, i, types in sorted(opt["assign"], key=lambda x: (-w[x[1]], cand[(x[0], x[1])]["minutes"]))]
    return {"rows": rows, "need": {str(k): v for k, v in need.items()}, "weights": {str(k): v for k, v in w.items()},
            "short": [{"incident_id": i, "type": t, "n": n} for (i, t), n in opt["short"].items()], "compare": cmp,
            "incidents": sorted(need), "mode": mode, "selected": list(range(len(rows)))}


def observe(tick: dict) -> int:
    from ...ai import proposals
    made = 0
    incs = [i for i in tick["incidents"] if i["status"] != "zakończone"]
    # szczebel SK KW: osobny plan dla każdego województwa (odwody między KP w województwie; spoza — decyzja człowieka)
    keys = sorted({(i["mode"], i.get("woj_id") or "") for i in incs})
    for mode, woj in keys:
        group = [i for i in incs if i["mode"] == mode and (i.get("woj_id") or "") == woj]
        if not group:
            continue
        p = plan(group, tick["ctxs"], mode)
        if not p:
            continue
        c = p["compare"]
        better = []
        if c["greedy_short"] > c["opt_short"]:
            better.append(f"pokrywa o {c['greedy_short'] - c['opt_short']} potrzeb więcej")
        if c["greedy_emptied"] and len(c["opt_emptied"]) < len(c["greedy_emptied"]):
            better.append("nie zostawia bez gotowego zastępu PSP: " + ", ".join(c["greedy_emptied"]))
        if c["greedy_weighted"] > c["opt_weighted"] + 0.5:
            better.append(f"krótszy ważony czas dojazdu ({c['opt_weighted']:.0f} zamiast {c['greedy_weighted']:.0f})")
        reason = (f"Optymalizacja całościowa {len(p['incidents'])} zdarzeń ({len(p['rows'])} jednostek). "
                  f"Łącznie dojazd {c['opt_minutes']:.0f} min; „najbliższy wolny po kolei” — {c['greedy_minutes']:.0f} min"
                  + (f", niepokryte {c['greedy_short']}" if c["greedy_short"] else "")
                  + (f", puste komendy: {', '.join(c['greedy_emptied'])}" if c["greedy_emptied"] else "") + ". "
                  + ("Przewaga planu: " + "; ".join(better) + "." if better else "Plan równy heurystyce — bez konfliktów.")
                  + (f" Nadal brakuje: {sum(x['n'] for x in p['short'])} pojazdów (brak wolnych w zasięgu)." if p["short"] else ""))
        sig = hashlib.sha1(",".join(f"{r['unit_id']}>{r['incident_id']}" for r in p["rows"]).encode()).hexdigest()[:10]
        first = next(i for i in group if i["id"] == p["incidents"][0])
        kps = {i.get("kppsp_id") for i in group if i["id"] in p["incidents"]}
        aid = (first.get("kppsp_id") or first["area_id"]) if len(kps) == 1 else (woj or first["area_id"])
        r = proposals.create("dysponowanie_plan", p, reason, area_id=aid, source="rój",
                             evidence={"compare": c, "need": p["need"]}, dedup=f"plan:{mode}:{sig}", ttl_min=15)
        if not r:
            continue
        made += 1
        units = {x["unit_id"] for x in p["rows"]}
        for q in db.query_rows("""SELECT id, kind, params, incident_id FROM ai_proposal WHERE status = 'oczekuje'
                                  AND kind IN ('dysponowanie', 'dysponowanie_wg') AND incident_id = ANY(%s)""",
                               (p["incidents"],)):
            qu = set(q["params"].get("unit_ids") or [q["params"].get("unit_id")])
            proposals.supersede(q["id"], r["id"], "zastąpiona planem sił (optymalizacja wielu zdarzeń)"
                                + (" — te same jednostki" if qu & units else ""))
        for i in p["incidents"]:
            B.put("optymalizator", "plan_sil", {"proposal": r["id"], "units": [x["unit_id"] for x in p["rows"] if x["incident_id"] == i],
                                                "text": f"plan sił #{r['id']}: " + ", ".join(
                                                    x["unit_name"] for x in p["rows"] if x["incident_id"] == i)},
                  incident_id=i, ttl_min=15)
    return made


# ------------------------------------------------------------------ propozycja „plan sił”
def _busy(unit_id: str, mode: str) -> bool:
    return bool(db.query_rows("""SELECT 1 FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id
                                 WHERE d.unit_id = %s AND d.status <> 'zakończony' AND i.mode = %s""", (unit_id, mode)))


def _p_check(p):
    rows = [p["rows"][k] for k in p.get("selected", range(len(p["rows"]))) if 0 <= k < len(p["rows"])]
    if not rows:
        return "nic nie zaznaczono"
    if all(_busy(r["unit_id"], p["mode"]) for r in rows):
        return "wszystkie jednostki planu już zadysponowane"
    open_ = {r["id"] for r in db.query_rows("SELECT id FROM op_incident WHERE id = ANY(%s) AND status <> 'zakończone'",
                                            (p["incidents"],))}
    if not open_:
        return "zdarzenia zakończone"
    return None


def _p_validate(p):
    sel = p.get("selected")
    if sel is None:
        p["selected"] = list(range(len(p["rows"])))
    else:
        p["selected"] = sorted({int(k) for k in sel if 0 <= int(k) < len(p["rows"])})
    return p


def _p_title(p):
    n = len(p.get("selected", p["rows"]))
    c = p["compare"]
    return (f"Plan sił: {n} {'jednostka' if n == 1 else 'jednostki' if n < 5 else 'jednostek'} → {len(p['incidents'])} "
            f"zdarz. (dojazd łącznie {c['opt_minutes']:.0f} min" + (f", heurystyka {c['greedy_minutes']:.0f} min" if
                                                                     abs(c['greedy_minutes'] - c['opt_minutes']) >= 1 else "")
            + ")")


def _p_exec(p, user, tag):
    done, skipped = [], []
    for k in p["selected"]:
        r = p["rows"][k]
        if _busy(r["unit_id"], p["mode"]):
            skipped.append(r["unit_name"])
            continue
        try:
            live.dispatch(r["incident_id"], r["unit_id"], user, note=f"plan sił{tag and ' — ' + tag}")
            done.append(r)
        except Exception as e:  # noqa: BLE001 — jedna jednostka nie blokuje reszty planu
            log.warning("plan sił: %s → #%s: %s", r["unit_id"], r["incident_id"], e)
            skipped.append(r["unit_name"])
    for i in {r["incident_id"] for r in done}:
        live.add_log(i, user, "Plan sił (optymalizacja wielu zdarzeń): " + ", ".join(
            f"{r['unit_name']} (ok. {r['minutes']:.0f} min)" for r in done if r["incident_id"] == i)
            + (f"; pominięte (zajęte): {', '.join(skipped)}" if skipped else "") + (f" ({tag})" if tag else ""),
            "dysponowanie", {"plan": True})


def _register():
    from ...ai import proposals
    proposals.register("dysponowanie_plan", "plan sił (wiele zdarzeń)", check=_p_check, title=_p_title,
                       validate=_p_validate, execute=_p_exec, editable=("selected",))


_register()
register(Agent("optymalizator", "Optymalizator sił", "Przydział wielu zastępów do wielu zdarzeń naraz (MILP): pokrycie "
               "potrzeb wg priorytetu, krótszy łączny dojazd, rezerwa w każdej komendzie.", "grid", "area", 75, observe,
               reads=("potrzeby_woda",), kinds=("dysponowanie_plan",)))
