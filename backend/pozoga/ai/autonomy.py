"""Autonomia czynności operacyjnych „z oknem Cofnij” (etap I).

Agent z poziomem „auto” wykonuje sam czynności, które da się w pełni cofnąć (`swarm.agent.risk` = ops), np.
pakiet startowy przy nowym zgłoszeniu: zestaw sił, strefa wstępna, SD/PPS, trasy, plan ewakuacji (jako rysunek).
Każde takie wykonanie:

1. przechodzi **bezpieczniki** (`safeguard`): limit zastępów zadysponowanych przez AI na zdarzenie, rezerwa ≥ 1
   gotowego zastępu PSP w komendzie, pewna lokalizacja i rodzaj zdarzenia — inaczej zostaje propozycją;
2. zapisuje **rejestr skutków** (`ai_proposal.effects`): co powstało i co się zmieniło (dysponowania, etapy,
   obiekty mapy taktycznej, wpisy, statusy, zdarzenia, zgłoszenia, przesunięcia, rozpoznanie hazmat) — liczony jako
   różnica stanu przed i po wykonaniu, zawężona do zmian zrobionych przez konto AI;
3. dostaje **okno potwierdzenia** (`confirm_by`, domyślnie 10 min): czynność jest „AI — do potwierdzenia”, dopóki
   człowiek jej nie potwierdzi albo nie cofnie. Po upływie okna nic nie cofamy samoczynnie (odwołanie zastępu po
   10 min byłoby groźniejsze niż jego pozostawienie) — pozycja trafia na listę „Teraz”.

**Cofnij** (`undo_effects`) odwraca skutki w odwrotnej kolejności: odwołuje zastępy (jednostka znów gotowa), przywraca
etapy, usuwa i przywraca obiekty mapy, przywraca rozpoznanie hazmat, status zdarzenia, zgłoszenia w kolejce, kończy
przesunięcia; wpisy w dzienniku zostają przekreślone (dziennik akcji jest niezmienialny).
"""
from __future__ import annotations

import json
import os

from .. import auth, db, live, team

MAX_AUTO_UNITS = int(os.environ.get("POZOGA_AUTONOMY_MAX_UNITS", "6"))
CONFIRM_MIN = float(os.environ.get("POZOGA_AUTONOMY_CONFIRM_MIN", "10"))
DISPATCH_KINDS = ("dysponowanie", "dysponowanie_wg", "dysponowanie_plan")


# ------------------------------------------------------------------ bezpieczniki
def _units_of(kind: str, p: dict) -> list[tuple[int | None, str]]:
    """(zdarzenie, jednostka) z parametrów propozycji dysponowania."""
    if kind == "dysponowanie":
        return [(None, p["unit_id"])]
    if kind == "dysponowanie_wg":
        return [(int(p["incident_id"]), u) for u in p.get("unit_ids") or []]
    if kind == "dysponowanie_plan":
        return [(int(a["incident_id"]), a["unit_id"]) for a in p.get("assign") or [] if a.get("unit_id")]
    return []


def safeguard(kind: str, p: dict, inc: dict | None, ai_id: int | None) -> str | None:
    """Powód, dla którego czynność operacyjna NIE może być wykonana sama (zostaje propozycją), albo None."""
    if inc is not None:
        if not inc.get("area_id"):
            return "niepewna lokalizacja zdarzenia (poza podziałem administracyjnym)"
        if kind in DISPATCH_KINDS and inc.get("category") in (None, "AF"):
            return "rodzaj zdarzenia nieustalony albo alarm fałszywy"
    if kind not in DISPATCH_KINDS:
        return None
    pairs = _units_of(kind, p)
    if not pairs:
        return None
    iids = {i or (inc or {}).get("id") for i, _ in pairs}
    for iid in iids:
        if iid is None:
            continue
        mine = db.query_rows("""SELECT count(*) n FROM op_dispatch WHERE incident_id = %s AND status <> 'zakończony'
                                AND by_user = %s""", (iid, ai_id))[0]["n"]
        add = sum(1 for i, _ in pairs if (i or (inc or {}).get("id")) == iid)
        if mine + add > MAX_AUTO_UNITS:
            return f"limit {MAX_AUTO_UNITS} zastępów zadysponowanych przez AI na zdarzenie"
    # siły spoza województwa zdarzenia — decyzja KW / KCKRiOL, nie autonomia
    from ..forces_live import _woj
    inc_woj = {}
    for iid in iids:
        if iid:
            x = inc if inc and inc.get("id") == iid else live.get(iid)
            inc_woj[iid] = x.get("woj_id")
    # rezerwa: w komendzie macierzystej zostaje co najmniej 1 gotowy zastęp PSP (samochód gaśniczy w gotowej JRG)
    from ..swarm.agents import optimizer
    units = [u for _, u in pairs]
    home = optimizer._home_kp(units)
    kinds = {r["id"]: r["kind"] for r in db.query_rows("SELECT id, kind FROM ops_unit WHERE id = ANY(%s)", (units,))}
    first = next((i for i in iids if i), None)
    mode = (inc or {}).get("mode") or (live.get(first)["mode"] if first else "real")
    ready = optimizer._ready_psp(sorted(set(home.values())), mode, engines=True)
    use: dict[str, int] = {}
    for u in units:
        if kinds.get(u) == "PSP" and home.get(u):
            use[home[u]] = use.get(home[u], 0) + 1
    for i, u in pairs:
        w = inc_woj.get(i or (inc or {}).get("id"))
        hw = _woj(home.get(u))
        if w and hw and hw != w:
            return "zastęp spoza województwa zdarzenia — sprowadzenie sił decyduje KW / KCKRiOL"
    for kp, n in use.items():
        if ready.get(kp, 0) - n < 1:
            return f"po zadysponowaniu w komendzie {optimizer._kp_name(kp)} nie zostałby gotowy zastęp PSP (rezerwa)"
    return None


# ------------------------------------------------------------------ rejestr skutków
def snapshot() -> dict:
    """Stan tabel operacyjnych, z którego liczymy skutki czynności (tylko to, co da się odwrócić)."""
    from .. import calls, forces_live, tactical
    tactical.ensure()
    calls.ensure()
    forces_live.ensure()
    q = db.query_rows
    return {
        "disp": {r["id"]: r for r in q("SELECT id, incident_id, unit_id, status FROM op_dispatch WHERE status <> 'zakończony'")},
        "feat_max": q("SELECT coalesce(max(id), 0) m FROM op_feature")[0]["m"],
        "feat_on": {r["id"] for r in q("SELECT id FROM op_feature WHERE removed_at IS NULL")},
        "log_max": q("SELECT coalesce(max(id), 0) m FROM op_log")[0]["m"],
        "inc_max": q("SELECT coalesce(max(id), 0) m FROM op_incident")[0]["m"],
        "inc": {r["id"]: r for r in q("""SELECT id, status, md5(coalesce(tactical::text, '')) th, tactical
                                         FROM op_incident WHERE status <> 'zakończone'""")},
        "calls": {r["id"]: r for r in q("""SELECT id, status, unit_id, route_seq, incident_id FROM op_call
                                           WHERE status IN ('nowe', 'przydzielone', 'w realizacji')""")},
        "move_max": q("SELECT coalesce(max(id), 0) m FROM op_move")[0]["m"],
    }


def diff(b: dict, ai_id: int | None) -> dict:
    """Skutki: różnica między stanem `b` (przed) a bieżącym, zawężona do zmian zrobionych przez konto AI."""
    a = snapshot()
    q = db.query_rows
    eff: dict = {}
    new_disp = [r for r in q("""SELECT id, incident_id, unit_id, status FROM op_dispatch WHERE status <> 'zakończony'
                                AND by_user IS NOT DISTINCT FROM %s""", (ai_id,)) if r["id"] not in b["disp"]]
    if new_disp:
        eff["dispatch"] = [{"id": r["id"], "incident_id": r["incident_id"], "unit_id": r["unit_id"]} for r in new_disp]
    stage = [{"id": i, "incident_id": r["incident_id"], "unit_id": r["unit_id"], "from": r["status"],
              "to": a["disp"][i]["status"]} for i, r in b["disp"].items() if i in a["disp"] and a["disp"][i]["status"] != r["status"]]
    if stage:
        eff["stage"] = stage
    fnew = [r["id"] for r in q("SELECT id FROM op_feature WHERE id > %s AND created_by IS NOT DISTINCT FROM %s ORDER BY id",
                               (b["feat_max"], ai_id))]
    if fnew:
        eff["features"] = fnew
    frem = sorted(i for i in b["feat_on"] - a["feat_on"])
    if frem:
        eff["features_removed"] = [r["id"] for r in q("""SELECT id FROM op_feature WHERE id = ANY(%s)
                                                          AND removed_by IS NOT DISTINCT FROM %s""", (frem, ai_id))]
    logs = [r["id"] for r in q("SELECT id FROM op_log WHERE id > %s AND author_id IS NOT DISTINCT FROM %s ORDER BY id",
                               (b["log_max"], ai_id))]
    if logs:
        eff["logs"] = logs
    incs = [r["id"] for r in q("SELECT id FROM op_incident WHERE id > %s AND created_by IS NOT DISTINCT FROM %s",
                               (b["inc_max"], ai_id))]
    if incs:
        eff["incidents"] = incs
    st, tac = [], []
    for i, r in b["inc"].items():
        cur = a["inc"].get(i)
        now = cur["status"] if cur else q("SELECT status FROM op_incident WHERE id = %s", (i,))[0]["status"]
        if now != r["status"]:
            st.append({"id": i, "from": r["status"], "to": now})
        if cur and cur["th"] != r["th"]:
            tac.append({"id": i, "prev": r["tactical"], "th": cur["th"]})
    if st:
        eff["status"] = st
    if tac:
        eff["tactical"] = tac
    cs = []
    for i, r in b["calls"].items():
        cur = q("SELECT status, unit_id, route_seq, incident_id FROM op_call WHERE id = %s", (i,))
        if cur and any(cur[0][k] != r[k] for k in ("status", "unit_id", "route_seq", "incident_id")):
            cs.append({"id": i, "from": {k: r[k] for k in ("status", "unit_id", "route_seq", "incident_id")},
                       "to": {k: cur[0][k] for k in ("status", "unit_id", "route_seq", "incident_id")}})
    if cs:
        eff["calls"] = cs
    mv = [r["id"] for r in q("SELECT id FROM op_move WHERE id > %s AND by_user IS NOT DISTINCT FROM %s", (b["move_max"], ai_id))]
    if mv:
        eff["moves"] = mv
    return eff


def summary(eff: dict | None) -> list[str]:
    """Skutki po polsku (karta pakietu, panel roju)."""
    e = eff or {}
    out = []
    if e.get("dispatch"):
        names = {r["id"]: r["name"] for r in db.query_rows("SELECT id, name FROM ops_unit WHERE id = ANY(%s)",
                                                            ([d["unit_id"] for d in e["dispatch"]],))}
        out.append("zadysponowano: " + ", ".join(names.get(d["unit_id"], d["unit_id"]) for d in e["dispatch"]))
    if e.get("incidents"):
        out.append("utworzono zdarzenie " + ", ".join(f"#{i}" for i in e["incidents"]))
    if e.get("features"):
        from ..tactical import FEATURES
        rows = db.query_rows("SELECT kind, label FROM op_feature WHERE id = ANY(%s) ORDER BY id", (e["features"],))
        out.append("na mapie: " + ", ".join((r["label"] or FEATURES.get(r["kind"], ("", r["kind"]))[1]) for r in rows))
    if e.get("calls"):
        out.append("zgłoszenia: " + ", ".join(f"#{c['id']} → {c['to']['status']}" for c in e["calls"]))
    if e.get("moves"):
        out.append(f"przesunięcia: {len(e['moves'])}")
    if e.get("tactical"):
        out.append("rozpoznanie / warunki zdarzenia")
    return out


# ------------------------------------------------------------------ cofnięcie
def undo_effects(eff: dict, user: dict | None, pid: int) -> list[str]:
    """Odwraca skutki czynności AI. Zwraca listę tego, czego nie dało się cofnąć (zmienione w międzyczasie przez ludzi)."""
    from .. import calls, forces_live, tactical
    left: list[str] = []
    note = f"cofnięcie czynności AI #{pid}"
    for c in reversed(eff.get("calls") or []):                       # zgłoszenia w kolejce
        cur = db.query_rows("SELECT status, unit_id, route_seq, incident_id FROM op_call WHERE id = %s", (c["id"],))
        if cur and all(cur[0][k] == v for k, v in c["to"].items()):
            f = c["from"]
            db.execute("""UPDATE op_call SET status = %s, unit_id = %s, route_seq = %s, incident_id = %s, updated_at = now()
                          WHERE id = %s""", (f["status"], f["unit_id"], f["route_seq"], f["incident_id"], c["id"]))
        else:
            left.append(f"zgłoszenie #{c['id']} zmienione w międzyczasie")
    for mid in eff.get("moves") or []:                                # przesunięcia
        try:
            forces_live.end_move(mid, user)
        except (ValueError, LookupError):
            left.append(f"przesunięcie #{mid} już zakończone")
    for d in eff.get("dispatch") or []:                               # zastępy → odwołane
        try:
            live.recall(d["incident_id"], d["unit_id"], user, note)
        except (ValueError, LookupError) as e:
            left.append(str(e))
    for s in eff.get("stage") or []:                                  # etapy zastępów
        n = db.query_rows("""UPDATE op_dispatch SET status = %s WHERE id = %s AND status = %s RETURNING id""",
                          (s["from"], s["id"], s["to"]))
        if not n:
            left.append(f"etap {s['unit_id']} zmieniony w międzyczasie")
    for fid in eff.get("features") or []:                             # obiekty mapy dodane przez AI
        r = db.query_rows("SELECT incident_id FROM op_feature WHERE id = %s AND removed_at IS NULL", (fid,))
        if r:
            tactical.remove_feature(r[0]["incident_id"], fid, user)
    for fid in eff.get("features_removed") or []:                     # obiekty usunięte przez AI → z powrotem
        tactical.restore_feature(fid, user, note)
    for t in eff.get("tactical") or []:                               # rozpoznanie hazmat / warunki
        cur = db.query_rows("SELECT md5(coalesce(tactical::text, '')) th FROM op_incident WHERE id = %s", (t["id"],))
        if cur and cur[0]["th"] == t["th"]:
            db.execute("UPDATE op_incident SET tactical = %s::jsonb, updated_at = now() WHERE id = %s",
                       (json.dumps(t["prev"], ensure_ascii=False) if t["prev"] is not None else None, t["id"]))
        else:
            left.append(f"rozpoznanie #{t['id']} zmienione w międzyczasie")
    for s in eff.get("status") or []:                                 # status zdarzenia
        cur = db.query_rows("SELECT status FROM op_incident WHERE id = %s", (s["id"],))
        if not cur or cur[0]["status"] != s["to"]:
            continue
        if s["from"] == "zgłoszone" and db.query_rows(
                "SELECT 1 FROM op_dispatch WHERE incident_id = %s AND status <> 'zakończony'", (s["id"],)):
            continue                                                  # inne zastępy nadal w akcji — status zostaje
        db.execute("UPDATE op_incident SET status = %s, closed_at = NULL, updated_at = now() WHERE id = %s",
                   (s["from"], s["id"]))
    for iid in eff.get("incidents") or []:                            # zdarzenie utworzone przez AI → zamknięte
        cur = db.query_rows("SELECT status FROM op_incident WHERE id = %s", (iid,))
        if cur and cur[0]["status"] != "zakończone":
            db.execute("UPDATE op_incident SET status = 'zakończone', closed_at = now(), updated_at = now() WHERE id = %s",
                       (iid,))
            live.add_log(iid, user, f"Zdarzenie zamknięte — {note} (utworzone automatycznie ze zgłoszenia)", "status",
                         {"from": cur[0]["status"], "to": "zakończone", "undo": pid}, emit=False)
    if eff.get("incidents"):                                          # czynności AI w zamkniętym zdarzeniu — też cofnięte
        db.execute("""UPDATE ai_proposal SET status = 'cofnięta', decision_note = %s WHERE incident_id = ANY(%s)
                      AND auto AND status = 'przyjęta' AND id <> %s""", (f"{note} (zdarzenie zamknięte)", eff["incidents"], pid))
        db.execute("""UPDATE ai_proposal SET status = 'wygasła', decided_at = now(), decision_note = %s
                      WHERE incident_id = ANY(%s) AND status = 'oczekuje'""", (note, eff["incidents"]))
    if eff.get("logs"):                                               # wpisy AI — przekreślone
        db.execute("""UPDATE op_log SET retracted_at = now(), retracted_by = %s WHERE id = ANY(%s) AND retracted_at IS NULL""",
                   ((user or {}).get("id"), eff["logs"]))
    return left


# ------------------------------------------------------------------ potwierdzenie
def confirm(pid: int, user: dict | None) -> dict:
    from . import proposals
    pr = proposals.get(pid)
    if not pr.get("auto") or pr["status"] != "przyjęta":
        raise ValueError("Potwierdzić można tylko czynność wykonaną automatycznie")
    if pr.get("confirmed_at"):
        return pr
    db.execute("UPDATE ai_proposal SET confirmed_at = now(), confirmed_by = %s WHERE id = %s", ((user or {}).get("id"), pid))
    if pr["incident_id"]:
        live.add_log(pr["incident_id"], user, f"Potwierdzono czynność AI: {pr['title']}", "uwaga",
                     {"proposal": pid, "confirmed": True}, emit=False)
    auth.audit("ai_proposal_confirm", "ai_proposal", str(pid), {"title": pr["title"], "agent": pr.get("agent"),
                                                                "proposed_by": "Asystent AI (autonomia)",
                                                                "approved_by": auth.signature(user)}, pr["area_id"], user=user)
    team.emit("proposal_decision", f"Potwierdzono czynność AI: {pr['title']} ({auth.signature(user) or 'system'})",
              pr["area_id"], "incident" if pr["incident_id"] else "proposal",
              str(pr["incident_id"] or pid), user)
    return proposals.get(pid)


def unconfirmed(area_ids: list[str] | None = None, overdue_only: bool = False) -> list[dict]:
    """Czynności AI czekające na potwierdzenie (lista „Teraz”)."""
    from . import store
    store.ensure()
    rows = db.query_rows(f"""SELECT id, incident_id, area_id, title, agent, at, confirm_by FROM ai_proposal
                             WHERE auto AND status = 'przyjęta' AND confirm_by IS NOT NULL AND confirmed_at IS NULL
                             {"AND confirm_by < now()" if overdue_only else ""} AND at > now() - interval '24 hours'
                             ORDER BY at""")
    return [r for r in rows if area_ids is None or r["area_id"] in area_ids]
