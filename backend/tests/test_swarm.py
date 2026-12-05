"""Rój agentów (etap H): kolejność i podpis agentów, ślad taktu, poziomy autonomii, autopilot niskiego ryzyka
z „Cofnij”, wypychanie przy limicie, unieważnianie przez plan, Krytyk, API — oraz czyste obliczenia agentów:
MILP planu sił wobec „najbliższego wolnego”, budżet wody i warianty zaopatrzenia, zmiana wiatru Prognosty."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from pozoga import auth, db, live
from pozoga.ai import observer, proposals, store
from pozoga.swarm import agent as A
from pozoga.swarm import blackboard, coordinator
from pozoga.swarm.agents import critic, forecast, optimizer, water

from test_live import KOSCIERZYNA, _client, _new, ldb  # noqa: F401 — fixture

EV_T = {"sources": [{"zrodlo": "test", "metoda": "propozycja testowa"}]}   # jawna podstawa (kontrakt „Na podstawie”)


# ------------------------------------------------------------------ czyste obliczenia
def test_registry_order_and_risk():
    ids = [a.id for a in A.ordered()]
    assert ids[0] == "prognosta" and ids[-1] == "krytyk"
    assert ids.index("woda") < ids.index("optymalizator") < ids.index("krytyk")   # zapotrzebowanie Wody trafia do planu w tym samym takcie
    assert {"zgloszenia", "dysponent", "teren", "hazmat", "medyk", "taktyka", "sily", "sytuacja"} <= set(ids)
    assert A.risk("wpis") == "low" and A.risk("przypomnienie") == "low"
    for k in ("dysponowanie", "dysponowanie_plan", "plan_ewakuacji", "trasa", "punkt_wody", "korekta_miejsca"):
        assert A.risk(k) == "ops"                   # siły, trasy, strefy, ewakuacja — zawsze decyzja człowieka
    assert A.priority("ewakuacja_termin") > A.priority("dysponowanie") > A.priority("punkt_wody") > A.priority("wpis")


def _cand(minutes, kind="OSP", eq=None):
    return {"minutes": minutes, "kind": kind, "eq": eq or {"GBA": 1}}


def test_optimizer_milp_beats_greedy():
    # zdarzenie 1 bierze „najbliższy wolny” A, który jest jedynym rozsądnym dla zdarzenia 2 → heurystyka gorsza
    need = {1: {"GBA": 1}, 2: {"GBA": 1}, 3: {"GCBA": 1}}
    cand = {("A", 1): _cand(5), ("B", 1): _cand(7), ("A", 2): _cand(6), ("B", 2): _cand(40),
            ("C", 2): _cand(45), ("D", 3): _cand(12, eq={"GCBA": 1}), ("E", 3): _cand(9, eq={"GCBA": 1})}
    w = {1: 2.0, 2: 2.0, 3: 2.0}
    opt = optimizer.solve(need, w, cand)
    gr = optimizer.greedy(need, cand, [1, 2, 3])
    assert opt["ok"] and not opt["short"]
    assert gr["minutes"] == 5 + 40 + 9 and opt["minutes"] == 7 + 6 + 9 < gr["minutes"]
    used = [u for u, _, _ in opt["assign"]]
    assert len(used) == len(set(used))             # jednostka raz
    by_inc = {i: [u for u, i2, _ in opt["assign"] if i2 == i] for i in need}
    assert by_inc[2] == ["A"] and by_inc[1] == ["B"] and by_inc[3] == ["E"]
    # typ zgodny: GCBA nie przyjdzie z samym GBA
    assert all("GCBA" not in t or cand[(u, i)]["eq"].get("GCBA") for u, i, t in opt["assign"])


def test_optimizer_keeps_kp_reserve_and_reports_short():
    need = {1: {"GBA": 2}}
    cand = {("P1", 1): _cand(4, "PSP"), ("P2", 1): _cand(5, "PSP"), ("O1", 1): _cand(15)}
    home = {"P1": "kp:1", "P2": "kp:1"}
    res = optimizer.solve(need, {1: 2.0}, cand, home, {"kp:1": 2})
    assert res["ok"] and sorted(u for u, _, _ in res["assign"]) == ["O1", "P1"]   # jeden gotowy PSP zostaje w KP
    res = optimizer.solve({1: {"SCD": 1}}, {1: 2.0}, cand)
    assert res["short"] == {(1, "SCD"): 1}          # niepokryte potrzeby są jawne


class _Ctx:
    def __init__(self, inc, active=(), facts=None, now=None):
        self.inc, self.iid, self.active = inc, inc.get("id", 0), list(active)
        self._facts = facts or {}
        self.now = now or datetime.now(timezone.utc)
        self.conditions = {"wind_kmh": 10, "wind_from": 270}

    def fact(self, key):
        return self._facts.get(key)

    def features_of(self, kind):
        return []


def test_water_budget_and_supply():
    inc = {"id": 1, "kind": "pozar_budynku", "lat": 54.12, "lon": 17.98, "psp": {}}
    ctx = _Ctx(inc, [{"unit_id": "x", "unit_name": "JRG 1 GBA 2,5/16", "status": "na miejscu"},
                     {"unit_id": "y", "unit_name": "OSP GCBA 5/32", "status": "na miejscu"}])
    b = water.budget(ctx)
    assert b["litres"] == 7500 and b["streams"] == 2 and b["use_lpm"] == 2 * water.ASSUME["stream_lpm"]
    assert b["minutes"] == round(7500 / (2 * water.ASSUME["stream_lpm"])) and "założenie" in b["streams_source"]
    assert water.budget(_Ctx({**inc, "kind": "wypadek"}, ctx.active)) is None
    near = water.supply(b, {"road_m": 600, "drive_min": 2})
    assert near["mode"] == "przetłaczanie" and near["hoses"] >= 600 / water.ASSUME["hose_m"] and near["relay_pumps"] == 1
    far = water.supply(b, {"road_m": 4000, "drive_min": 6})
    assert far["mode"] == "dowóz" and far["cycle_min"] == 2 * 6 + water.ASSUME["fill_min"]
    assert far["cisterns"] * far["tank_l"] / far["cycle_min"] >= b["use_lpm"]          # dowóz pokrywa zużycie


def test_forecast_shift_from_exercise():
    now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
    ex = {"wind": [{"min": 40, "kmh": 30, "from": 0}], "note": "ćw.", "at": now.isoformat()}
    ctx = _Ctx({"id": 1, "kind": "pozar_lasu", "lat": 54.1, "lon": 17.9}, facts={"prognoza_cwiczeniowa": ex}, now=now)
    o = forecast.outlook(ctx)
    assert o["significant"] and o["now"]["from"] == 270 and o["t60"]["from"] == 0 and 5 <= o["eta_min"] <= 40
    assert "ćwiczeniowa" in o["source"] and forecast.compass(0) == "N" and forecast.angle_diff(350, 10) == 20
    o2 = forecast.outlook(_Ctx(ctx.inc, facts={"prognoza_cwiczeniowa": {**ex, "wind": [{"min": 40, "kmh": 12, "from": 280}]}},
                               now=now))
    assert not o2["significant"] and o2["eta_min"] is None


def test_critic_downwind_sector():
    inc = {"lat": 54.12, "lon": 17.98}
    east = (17.98 + 0.01, 54.12)                   # ok. 650 m na wschód
    assert critic.downwind(inc, *east, wind_from=270)      # wiatr z zachodu niesie na wschód
    assert not critic.downwind(inc, *east, wind_from=90)
    assert not critic.downwind(inc, 17.98 + 0.05, 54.12, wind_from=270)   # dalej niż sektor


# ------------------------------------------------------------------ rój na bazie (schemat testu)
@pytest.fixture()
def sdb(ldb, monkeypatch):
    monkeypatch.setattr(store, "_DONE", False)
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    monkeypatch.setenv("POZOGA_SWARM_FETCH", "0")
    monkeypatch.setenv("POZOGA_AUTONOMY_DEFAULT", "auto_low")      # stary autopilot; pełna autonomia: test_autonomy.py
    yield


def test_tick_attribution_trace_and_levels(sdb):
    a = _client("dyz")
    iid = _new(a)["id"]
    db.execute("UPDATE op_incident SET created_at = now() - interval '5 minutes' WHERE id = %s", (iid,))
    r = coordinator.tick([iid])
    assert set(r["agents"]) >= {"prognosta", "dysponent", "woda", "krytyk"} and "zgloszenia" not in r["agents"]
    tr = db.query_rows("SELECT agent, error FROM swarm_trace WHERE incident_id = %s", (iid,))
    assert {t["agent"] for t in tr} >= {"dysponent", "teren", "woda", "krytyk"} and not any(t["error"] for t in tr)
    ps = db.query_rows("SELECT agent, kind, priority FROM ai_proposal WHERE incident_id = %s", (iid,))
    assert ps and all(p["agent"] for p in ps)
    assert all(p["priority"] == A.priority(p["kind"]) for p in ps)
    # wyłączony agent nic nie robi (i nie ma go w śladzie kolejnego taktu)
    blackboard.set_level("dysponent", "off", f"incident:{iid}")
    db.execute("UPDATE ai_proposal SET status = 'odrzucona', decided_at = now() - interval '2 hours' WHERE incident_id = %s",
               (iid,))
    coordinator.tick([iid])
    assert not db.query_rows("""SELECT 1 FROM ai_proposal WHERE incident_id = %s AND agent = 'dysponent'
                                AND status = 'oczekuje'""", (iid,))
    assert blackboard.level("dysponent", live.get(iid)) == "off" and blackboard.level("woda", live.get(iid)) == "auto_low"


def test_autopilot_low_risk_and_undo(sdb):
    a = _client("dyz")
    iid = _new(a)["id"]
    # poza taktem roju (ręcznie, z czatu, z nagrania) wpis czeka na decyzję
    p = proposals.create("wpis", {"text": "ręcznie"}, "t", incident_id=iid, source="test", evidence=EV_T)
    assert p["status"] == "oczekuje" and not p.get("auto")
    with A.acting("sytuacja"):
        q = proposals.create("wpis", {"text": "Wiatr skręca na N"}, "t", incident_id=iid, source="rój", evidence=EV_T)
        z = proposals.create("dysponowanie", {"unit_id": "osp-2"}, "t", incident_id=iid, source="rój", evidence=EV_T)
    assert q["status"] == "przyjęta" and q["auto"] and q["agent"] == "sytuacja" and q["risk"] == "low"
    assert z["status"] == "oczekuje" and not z.get("auto")     # siły nigdy automatycznie
    lg = [x for x in live.log(iid) if (x.get("data") or {}).get("proposal") == q["id"]]
    assert lg and lg[0]["author_kind"] == "ai" and lg[0]["text"] == "Wiatr skręca na N"
    # poziom „tylko propozycje” — wpis agenta czeka
    blackboard.set_level("sytuacja", "propose", f"incident:{iid}")
    with A.acting("sytuacja"):
        w = proposals.create("wpis", {"text": "Druga uwaga"}, "t", incident_id=iid, source="rój", evidence=EV_T)
    assert w["status"] == "oczekuje"
    # „Cofnij” przez API: wpis zostaje, ale przekreślony
    r = a.post(f"/api/swarm/proposals/{q['id']}/undo")
    assert r.status_code == 200 and r.json()["status"] == "cofnięta"
    lg = [x for x in live.log(iid) if (x.get("data") or {}).get("proposal") == q["id"]]
    assert lg and lg[0]["retracted_at"]
    assert a.post(f"/api/swarm/proposals/{q['id']}/undo").status_code == 409
    assert a.post(f"/api/swarm/proposals/{z['id']}/undo").status_code == 409      # nie-auto nie cofa się
    assert _client("krk").post(f"/api/swarm/proposals/{w['id']}/undo").status_code == 403


def test_push_out_and_supersede(sdb):
    a = _client("dyz")
    iid = _new(a)["id"]
    low = [proposals.create("komunikat", {"text": f"k{k}"}, "t", incident_id=iid, source="test", evidence=EV_T)
           for k in range(proposals.MAX_PER_INCIDENT)]
    assert all(low)
    assert proposals.create("przypomnienie", {"text": "mniej ważne"}, "t", incident_id=iid, source="test", evidence=EV_T) is None
    hi = proposals.create("dysponowanie", {"unit_id": "osp-3"}, "t", incident_id=iid, source="test", evidence=EV_T)
    assert hi and hi["agent"] == "dysponent"
    gone = proposals.get(low[0]["id"])
    assert gone["status"] == "wygasła" and "ustąpiła ważniejszej" in gone["decision_note"]
    proposals.supersede(hi["id"], low[1]["id"], "zastąpiona planem sił")
    s = db.query_rows("SELECT status, superseded_by, decision_note FROM ai_proposal WHERE id = %s", (hi["id"],))[0]
    assert s == {"status": "wygasła", "superseded_by": low[1]["id"], "decision_note": "zastąpiona planem sił"}


def test_critic_conflict_annotation(sdb):
    a = _client("dyz")
    i1, i2 = _new(a)["id"], _new(a, lat=KOSCIERZYNA[0] + 0.01)["id"]
    p1 = proposals.create("dysponowanie", {"unit_id": "osp-2"}, "t", incident_id=i1, source="test", evidence=EV_T)
    p2 = proposals.create("dysponowanie", {"unit_id": "osp-2"}, "t", incident_id=i2, source="test", evidence=EV_T)
    pend = db.query_rows("SELECT * FROM ai_proposal WHERE status = 'oczekuje'")
    assert critic._rule_conflicts(pend) == 2
    assert critic._rule_conflicts(pend) == 0                 # bez powtórzeń
    c = proposals.get(p1["id"])["critique"]
    assert c and c[0]["level"] == "konflikt" and "OSP Wąglikowice" in c[0]["text"] and c[0]["ref"] == p2["id"]


def test_swarm_api_and_autonomy(sdb):
    a = _client("dyz")
    iid = _new(a)["id"]
    db.execute("UPDATE op_incident SET created_at = now() - interval '5 minutes' WHERE id = %s", (iid,))
    observer.run()                                    # alias: takt roju
    r = a.get(f"/api/swarm/incidents/{iid}")
    assert r.status_code == 200
    j = r.json()
    assert [x["id"] for x in j["agents"]][0] == "prognosta" and all(x["level"] == "auto_low" for x in j["agents"])
    assert any(x["last_tick"] for x in j["agents"]) and j["feed"] and all(f["agent_name"] for f in j["feed"])
    assert "Cofnij" in j["note"] and "nieodwracalne" in j["note"]
    assert _client("krk").get(f"/api/swarm/incidents/{iid}").status_code == 403
    r = a.post("/api/swarm/autonomy", json={"agent": "woda", "level": "propose", "incident_id": iid})
    assert r.status_code == 200 and r.json()["scope"] == f"incident:{iid}"
    assert a.get(f"/api/swarm/incidents/{iid}").json()["agents"][[x.id for x in A.ordered()].index("woda")]["level"] == "propose"
    assert a.post("/api/swarm/autonomy", json={"agent": "nikt", "level": "off", "incident_id": iid}).status_code == 404
    assert a.post("/api/swarm/autonomy", json={"agent": "woda", "level": "zawsze", "incident_id": iid}).status_code == 400
    assert a.post("/api/swarm/autonomy", json={"agent": "woda", "level": "off"}).status_code == 403     # globalnie — admin
    assert _client("krk").post("/api/swarm/autonomy", json={"agent": "woda", "level": "off",
                                                            "incident_id": iid}).status_code == 403
    assert _client("obs").post("/api/swarm/autonomy", json={"agent": "woda", "level": "off",
                                                            "incident_id": iid}).status_code == 403
    # prognoza ćwiczeniowa → fakt i wpis Prognosty (zmiana wiatru), od razu w takcie
    r = a.post(f"/api/swarm/incidents/{iid}/exercise-forecast",
               json={"wind": [{"min": 30, "kmh": 35, "from": 0}], "note": "test"})
    assert r.status_code == 200, r.text
    f = blackboard.get("wiatr_za_60", incident_id=iid)
    assert f and f["significant"] and "ćwiczeniowa" in f["source"]
    ws = db.query_rows("SELECT * FROM ai_proposal WHERE incident_id = %s AND agent = 'prognosta'", (iid,))
    assert ws and ws[0]["kind"] == "wpis" and ws[0]["auto"]
    assert a.get("/api/swarm/area").status_code == 200
    assert auth.verify_chain()["ok"]


@pytest.mark.parametrize("ttl,alive", [(5, True), (-1, False)])
def test_blackboard_fact_ttl(sdb, ttl, alive):
    blackboard.put("woda", "woda_min", {"text": "x"}, incident_id=7, ttl_min=ttl)
    assert (blackboard.get("woda_min", incident_id=7) is not None) == alive
    assert bool(blackboard.facts(7)) == alive


def test_optimizer_plan_end_to_end(sdb):
    a = _client("dyz")
    i1, i2 = _new(a)["id"], _new(a, lat=KOSCIERZYNA[0] + 0.01, kind="pozar_lasu")["id"]
    db.execute("UPDATE op_incident SET created_at = now() - interval '5 minutes'")
    single = proposals.create("dysponowanie", {"unit_id": "osp-2"}, "t", incident_id=i1, source="test", evidence=EV_T)
    r = coordinator.tick([i1, i2], only={"optymalizator"})
    assert r["agents"]["optymalizator"] == 1
    pl = db.query_rows("SELECT * FROM ai_proposal WHERE kind = 'dysponowanie_plan'")
    assert len(pl) == 1 and pl[0]["agent"] == "optymalizator" and pl[0]["incident_id"] is None
    p = pl[0]["params"]
    assert set(p["incidents"]) == {i1, i2} and p["rows"] and p["compare"]["opt_minutes"] <= p["compare"]["greedy_minutes"]
    assert len({x["unit_id"] for x in p["rows"]}) == len(p["rows"])                  # jednostka raz
    s = proposals.get(single["id"])
    assert s["status"] == "wygasła" and s["superseded_by"] == pl[0]["id"]
    assert blackboard.get("plan_sil", incident_id=i1)
    # widać ją w panelu obu zdarzeń
    assert any(x["kind"] == "dysponowanie_plan" for x in a.get(f"/api/ai/proposals?incident_id={i2}").json())
    # przyjęcie z odznaczonym wierszem → tylko zaznaczone jednostki
    keep = [0]
    r = a.post(f"/api/ai/proposals/{pl[0]['id']}/decide", json={"accept": True, "selected": keep})
    assert r.status_code == 200, r.text
    row = p["rows"][0]
    assert [d["unit_id"] for d in live.dispatches(row["incident_id"])] == [row["unit_id"]]
    others = [x for k, x in enumerate(p["rows"]) if k not in keep]
    assert all(not live.dispatches(x["incident_id"]) or x["unit_id"] not in
               [d["unit_id"] for d in live.dispatches(x["incident_id"])] for x in others)
    assert any("Plan sił" in x["text"] for x in live.log(row["incident_id"]))
