"""Autonomia AI (etap I): pakiet startowy przy nowym zdarzeniu, czynności operacyjne „z oknem Cofnij” (rejestr skutków,
cofnięcie, potwierdzenie), czynności nieodwracalne zawsze do decyzji, bezpieczniki (limit, rezerwa KP, lokalizacja),
poziomy z dziedziczeniem po obszarach (zdarzenie → gmina → KP → KW → kraj → ogólny), pilne zgłoszenie → zdarzenie."""
from __future__ import annotations

import pytest

from pozoga import db, live
from pozoga.ai import autonomy, proposals, store
from pozoga.swarm import agent as A
from pozoga.swarm import blackboard

from test_live import KOSCIERZYNA, _client, _new, _unit_status, ldb  # noqa: F401 — fixture

EV_T = {"sources": [{"zrodlo": "test", "metoda": "propozycja testowa"}]}   # jawna podstawa (kontrakt „Na podstawie”)


# ------------------------------------------------------------------ czyste reguły
def test_risk_classes_and_levels():
    for k in ("wpis", "przypomnienie", "meldunek_zbiorczy", "zadanie_kw"):
        assert A.risk(k) == "low"
    for k in ("dysponowanie", "dysponowanie_wg", "strefa_wstepna", "miejsce_sd", "miejsce_pps", "trasa",
              "zdarzenie_ze_zgloszenia", "przesuniecie"):
        assert A.risk(k, {}) == "ops"
    for k in ("ewakuacja_strefy", "ewakuacja_termin", "komunikat", "scalenie"):
        assert A.risk(k) == "never"
    assert A.risk("status_zdarzenia", {"status": "zakończone"}) == "never"
    assert A.risk("przesuniecie", {"cross_woj": True}) == "never"
    assert A.may_auto("dysponowanie", {}, "auto") and not A.may_auto("dysponowanie", {}, "auto_low")
    assert A.may_auto("wpis", {}, "auto_low") and not A.may_auto("wpis", {}, "propose")
    assert not A.may_auto("komunikat", {}, "auto")
    assert set(A.LEVELS) == {"auto", "auto_low", "propose", "off"}


# ------------------------------------------------------------------ na bazie (schemat testu)
@pytest.fixture()
def adb(ldb, monkeypatch):
    from pozoga import calls
    monkeypatch.setattr(store, "_DONE", False)
    monkeypatch.setattr(calls, "_DONE", False)          # kolejka zgłoszeń w schemacie testu (nie w public)
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    monkeypatch.setenv("POZOGA_SWARM_FETCH", "0")
    monkeypatch.setenv("POZOGA_AUTONOMY_ON_CREATE", "1")
    monkeypatch.delenv("POZOGA_AUTONOMY_DEFAULT", raising=False)
    yield


def _props(iid):
    return db.query_rows("SELECT * FROM ai_proposal WHERE incident_id = %s ORDER BY id", (iid,))


def _by(iid, kind, status=None):
    return [p for p in _props(iid) if p["kind"] == kind and (status is None or p["status"] == status)]


def test_reserve_counts_engines(adb, monkeypatch):
    """Rezerwa liczona w zastępach: JRG z 2 GBA może wysłać jeden, JRG z jednym samochodem — nie."""
    from pozoga.ai import autonomy as A
    monkeypatch.setenv("POZOGA_AUTONOMY_ON_CREATE", "0")      # bez pakietu — sprawdzamy sam bezpiecznik
    a = _client("dyz")
    inc = live.get(_new(a, mode="exercise", priority=1)["id"])
    assert A.safeguard("dysponowanie", {"unit_id": "psp-1"}, inc, None) is None
    db.execute("UPDATE ops_equipment SET count = 1 WHERE unit_id = 'psp-1' AND type = 'GBA'")
    assert "rezerwa" in A.safeguard("dysponowanie", {"unit_id": "psp-1"}, inc, None)


def test_start_package_on_create_undo_and_confirm(adb):
    a = _client("dyz")
    db.execute("UPDATE ops_equipment SET count = 1 WHERE unit_id = 'psp-1' AND type = 'GBA'")   # JRG z jednym zastępem
    inc = _new(a, mode="exercise", priority=1)
    iid = inc["id"]
    ps = _props(iid)
    assert ps and all(p["agent"] == "wstepny" for p in ps)
    # bezpiecznik rezerwy: jedyny zastęp PSP komendy zostaje — propozycja z powodem, nie wykonanie
    held = [p for p in ps if not p["auto"] and p["status"] == "oczekuje" and "rezerwa" in (p["reason"] or "")]
    assert held and "psp-1" in str(held[0]["params"])
    # siły (OSP), strefa wstępna, SD, PPS i lista działań — wykonane samodzielnie, z rejestrem skutków
    auto = {p["kind"]: p for p in ps if p["auto"] and p["status"] == "przyjęta"}
    assert {"dysponowanie", "strefa_wstepna", "miejsce_sd", "miejsce_pps", "przypomnienie"} <= set(auto)
    d = auto["dysponowanie"]
    assert d["effects"]["dispatch"] and d["confirm_by"] and not d["confirmed_at"]
    assert _unit_status("osp-2") == "gotowa"         # ćwiczenie: rejestr sił nietknięty
    assert [x["unit_id"] for x in live.dispatches(iid) if x["status"] != "zakończony"] == ["osp-2"]
    z = auto["strefa_wstepna"]
    fid = z["effects"]["features"][0]
    feat = db.query_rows("SELECT kind, props, removed_at FROM op_feature WHERE id = %s", (fid,))[0]
    assert feat["kind"] == "strefa" and feat["props"]["wstepna"] and feat["removed_at"] is None
    lg = [x for x in live.log(iid) if "pakiet startowy" in (x["text"] or "")]
    assert lg and lg[0]["author_kind"] == "ai"
    # lista „do potwierdzenia” i pozycja „Teraz”
    un = a.get("/api/swarm/unconfirmed?area_id=woj:22").json()["items"]
    assert {u["id"] for u in un} >= {d["id"], z["id"]}
    # „Cofnij” zastępu: dysponowanie odwołane, zdarzenie wraca do „zgłoszone”
    r = a.post(f"/api/swarm/proposals/{d['id']}/undo")
    assert r.status_code == 200 and r.json()["status"] == "cofnięta"
    ds = live.dispatches(iid)
    assert all(x["status"] == "zakończony" for x in ds) and live.get(iid)["status"] == "zgłoszone"
    assert any("[odwołany]" in (x.get("note") or "") for x in ds)
    # „Cofnij” strefy: obiekt zdjęty z mapy
    assert a.post(f"/api/swarm/proposals/{z['id']}/undo").status_code == 200
    assert db.query_rows("SELECT removed_at FROM op_feature WHERE id = %s", (fid,))[0]["removed_at"] is not None
    # potwierdzenie SD przez człowieka
    sd = auto["miejsce_sd"]
    r = a.post(f"/api/swarm/proposals/{sd['id']}/confirm")
    assert r.status_code == 200 and r.json()["confirmed_at"]
    assert sd["id"] not in {u["id"] for u in a.get("/api/swarm/unconfirmed?area_id=woj:22").json()["items"]}
    assert a.post(f"/api/swarm/proposals/{held[0]['id']}/confirm").status_code == 409     # nie wykonane przez AI
    assert _client("krk").post(f"/api/swarm/proposals/{sd['id']}/confirm").status_code == 403
    # „Potwierdź wszystko”
    r = a.post("/api/swarm/confirm-all", json={"incident_id": iid})
    assert r.status_code == 200 and auto["miejsce_pps"]["id"] in r.json()["confirmed"]


def test_package_runs_once_and_levels_inherit(adb):
    a = _client("dyz")
    iid = _new(a, mode="exercise")["id"]
    n = len(_props(iid))
    from pozoga.swarm import coordinator
    coordinator.on_new_incident(iid)
    assert len(_by(iid, "strefa_wstepna")) == 1 and len(_props(iid)) >= n     # pakiet tylko raz
    # poziom „propozycje” dla całej komendy (KP) — dziedziczy nowe zdarzenie w gminie tej komendy
    r = a.post("/api/swarm/autonomy", json={"agent": "*", "level": "propose", "area_id": "kppsp:1331913"})
    assert r.status_code == 200 and r.json()["scope"] == "area:kppsp:1331913"
    i2 = _new(a, mode="exercise", lat=KOSCIERZYNA[0] + 0.01)
    info = blackboard.level_info("wstepny", live.get(i2["id"]))
    assert info == {"level": "propose", "scope": "area:kppsp:1331913"}
    ps = _props(i2["id"])
    assert ps and not any(p["auto"] for p in ps) and all(p["status"] == "oczekuje" for p in ps)
    lv = a.get(f"/api/swarm/autonomy?incident_id={i2['id']}").json()
    assert all(x["level"] == "propose" for x in lv["agents"])
    # zdarzenie ustawia własny poziom ponad obszarem; „inherit” wraca do obszaru
    a.post("/api/swarm/autonomy", json={"agent": "wstepny", "level": "auto", "incident_id": i2["id"]})
    assert blackboard.level("wstepny", live.get(i2["id"])) == "auto"
    a.post("/api/swarm/autonomy", json={"agent": "wstepny", "level": "inherit", "incident_id": i2["id"]})
    assert blackboard.level("wstepny", live.get(i2["id"])) == "propose"
    # „wyłączony” — pakiet w ogóle nie powstaje
    a.post("/api/swarm/autonomy", json={"agent": "*", "level": "off", "area_id": "kppsp:1331913"})
    i3 = _new(a, mode="exercise", lat=KOSCIERZYNA[0] - 0.01)
    assert not _props(i3["id"])
    assert _client("krk").post("/api/swarm/autonomy", json={"agent": "*", "level": "auto",
                                                             "area_id": "kppsp:1331913"}).status_code == 403


def test_irreversible_never_auto_and_safeguards(adb, monkeypatch):
    a = _client("dyz")
    iid = _new(a, mode="exercise")["id"]
    with A.acting("taktyka"):
        k = proposals.create("komunikat", {"text": "Komunikat do mieszkańców"}, "t", incident_id=iid, source="rój", evidence=EV_T)
        e = proposals.create("status_zdarzenia", {"status": "zakończone"}, "t", incident_id=iid, source="rój", evidence=EV_T)
    assert k["status"] == "oczekuje" and not k["auto"]
    assert e is None or (e["status"] == "oczekuje" and not e["auto"])
    # limit sił AI na zdarzenie
    monkeypatch.setattr(autonomy, "MAX_AUTO_UNITS", 0)
    with A.acting("dysponent"):
        d = proposals.create("dysponowanie", {"unit_id": "osp-3"}, "t", incident_id=iid, source="rój", evidence=EV_T)
    assert d["status"] == "oczekuje" and "limit" in d["reason"]
    # niepewna lokalizacja / kategoria: bezpiecznik zwraca powód
    inc = live.get(iid)
    assert autonomy.safeguard("dysponowanie", {"unit_id": "osp-3"}, {**inc, "lat": None, "lon": None}, 0)


def test_hazmat_text_gives_wedge_zone(adb):
    a = _client("dyz")
    inc = _new(a, mode="exercise", kind="chemiczne", note="Wyciek z cysterny, tablica 33/1203")
    z = _by(inc["id"], "strefa_wstepna", "przyjęta")
    assert z and z[0]["params"]["substance"]["un"] == "1203" and len(z[0]["params"]["zones"]) == 2   # okrąg + klin
    feats = db.query_rows("SELECT props, label FROM op_feature WHERE id = ANY(%s)", (z[0]["effects"]["features"],))
    assert len(feats) == 2 and all(f["props"]["wstepna"] for f in feats)
    assert any("klin z wiatrem" in f["label"] for f in feats) and "nie odległość normatywna" in z[0]["reason"]


def test_call_text_to_incident_kind():
    from pozoga import calls
    k = lambda t, c="inne": calls.incident_kind({"category": c, "text": t})  # noqa: E731
    assert k("Pali się dom, w środku są ludzie") == "pozar_budynku" and k("Pali się trawa przy lesie") == "pozar_lasu"
    assert k("Wypadek dwóch aut") == "mz_drogowe" and k("Czuć gaz na klatce") == "co_gaz"
    assert k("Wyciek z cysterny 33/1203") == "chemiczne" and k("Zaginął dziadek") == "poszukiwania"
    assert k("coś dziwnego") == "inne" and k("x", "zalanie_piwnica") == "podtopienie" and k("x", "drzewo_droga") == "wichura"
    # pożar w treści wygrywa z kategorią szkody wichurowej; „po schodach” to nie „dach” (regresja z nagrania)
    t = "Pali się dom, z okien leci dym, starsza para nie może zejść po schodach."
    assert calls.classify_offline(t)["category"] == "inne" and k(t, "dach") == "pozar_budynku"
    assert calls.classify_offline("Zerwało dach z garażu")["category"] == "dach" and k("Zerwało dach z garażu", "dach") == "wichura"


def test_urgent_call_becomes_incident_and_undo(adb):
    a = _client("dyz")
    r = a.post("/api/live/calls", json={"text": "Pali się dom, w środku są ludzie", "lat": KOSCIERZYNA[0],
                                        "lon": KOSCIERZYNA[1], "mode": "exercise"})
    assert r.status_code == 200, r.text
    c = r.json()
    cid = c["id"]
    row = db.query_rows("SELECT status, incident_id FROM op_call WHERE id = %s", (cid,))[0]
    assert row["status"] == "w realizacji" and row["incident_id"], \
        db.query_rows("SELECT kind, status, decision_note FROM ai_proposal")
    p = db.query_rows("SELECT * FROM ai_proposal WHERE kind = 'zdarzenie_ze_zgloszenia'")[0]
    assert p["auto"] and p["status"] == "przyjęta" and p["agent"] == "zgloszenia"
    iid = row["incident_id"]
    inc = live.get(iid)
    assert inc["kind"] == "pozar_budynku" and (inc.get("psp") or {}).get("persons") == 1    # z treści: pożar, osoby w środku
    assert _by(iid, "strefa_wstepna")                 # pakiet startowy także dla zdarzenia ze zgłoszenia
    assert a.post(f"/api/swarm/proposals/{p['id']}/undo").status_code == 200
    row = db.query_rows("SELECT status FROM op_call WHERE id = %s", (cid,))[0]
    assert row["status"] == "nowe" and live.get(iid)["status"] == "zakończone"
    assert all(x["status"] in ("cofnięta", "wygasła") for x in _props(iid))


# ------------------------------------------------------------------ szczeble KW i kraj
def test_country_tasks_rule():
    from pozoga.swarm.agents import country
    rec = lambda i, woj, lvl, st="nowa", hz="flood": {"id": f"r{i}", "woj_id": woj, "woj": "pomorskie", "level": lvl,  # noqa: E731
                                                      "status": st, "hazard": hz, "hazard_name": "Powodzie",
                                                      "level_name": "wysokie", "area_id": f"kppsp:{i}", "people": 100,
                                                      "priority": 10 - i, "actions": ["Monitoring wodowskazów"], "date": "2026-12-05"}
    ts = country.tasks([rec(1, "woj:22", 3), rec(2, "woj:22", 4), rec(3, "woj:22", 2), rec(4, "woj:12", 3, "przyjęta"),
                        rec(5, "woj:12", 3, hz="wind")])
    assert [(t["area_id"], t["hazard"], t["level"]) for t in ts] == [("woj:22", "flood", 4), ("woj:12", "wind", 3)]
    assert ts[0]["rec_ids"] == ["r1", "r2"] and "ludność w strefie ~200" in ts[0]["text"] and "SK KW" in ts[0]["text"]


def test_kw_report_auto_and_optimizer_per_woj(adb):
    from pozoga import team
    from pozoga.swarm import coordinator
    a = _client("dyz")
    i1 = _new(a, mode="exercise")["id"]
    _new(a, mode="exercise", lat=KOSCIERZYNA[0] + 0.01)
    coordinator.tick(None, only={"kw"})
    p = db.query_rows("SELECT * FROM ai_proposal WHERE kind = 'meldunek_zbiorczy'")
    assert len(p) == 1 and p[0]["auto"] and p[0]["status"] == "przyjęta" and p[0]["area_id"] == "woj:22"
    assert "Meldunek zbiorczy SK KW" in p[0]["params"]["text"] and "zdarzenia 2" in p[0]["params"]["text"]
    team.ensure()
    ev = db.query_rows("SELECT kind, area_id, text FROM team_event WHERE kind = 'meldunek'")
    assert ev and ev[0]["area_id"] == "woj:22"
    coordinator.tick(None, only={"kw"})          # meldunek co godzinę — bez powtórzenia
    assert len(db.query_rows("SELECT 1 FROM ai_proposal WHERE kind = 'meldunek_zbiorczy'")) == 1
    # poziom „propozycje” dla województwa — meldunek czeka na człowieka
    blackboard.set_level("kw", "propose", "area:woj:22")
    db.execute("DELETE FROM swarm_fact WHERE key LIKE 'meldunek_kw%'")
    db.execute("UPDATE ai_proposal SET dedup = NULL WHERE kind = 'meldunek_zbiorczy'")
    coordinator.tick(None, only={"kw"})
    q = db.query_rows("SELECT status, auto FROM ai_proposal WHERE kind = 'meldunek_zbiorczy' ORDER BY id DESC")[0]
    assert q == {"status": "oczekuje", "auto": False}
    assert live.get(i1)["woj_id"] == "woj:22"


def test_overdue_stays_and_shows_in_now(adb):
    """Po oknie potwierdzenia czynność AI zostaje (nie cofamy sami), a „Teraz” pokazuje ją jako pilną dla KP."""
    from pozoga import attention
    a = _client("dyz")
    iid = _new(a, mode="exercise", priority=1)["id"]
    auto = [p for p in _props(iid) if p["auto"] and p["status"] == "przyjęta" and p["confirm_by"]]
    assert auto
    assert a.get("/api/swarm/unconfirmed?area_id=woj:22&overdue=1").json()["items"] == []
    db.execute("UPDATE ai_proposal SET confirm_by = now() - interval '1 minute' WHERE id = %s", (auto[0]["id"],))
    over = a.get("/api/swarm/unconfirmed?area_id=woj:22&overdue=1").json()["items"]
    assert [x["id"] for x in over] == [auto[0]["id"]]
    assert proposals.get(auto[0]["id"])["status"] == "przyjęta"            # zostaje — człowiek potwierdza albo cofa
    it = next(i for i in attention.build("kppsp:1331913")["items"] if i["id"] == "ai:unconfirmed")
    assert "po oknie potwierdzenia: 1" in it["why"] and it["link"]["params"] == {"panel": "ai"}
