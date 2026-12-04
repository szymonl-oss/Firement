"""Kolejka zgłoszeń masowych: odczyt słownikiem, priorytet, duplikat → propozycja scalenia, planer przydziału
(sprzęt, trasa), przyjęcie pakietem → zdarzenie z zastępem, zakończenie → kolejne zgłoszenie z trasy, ćwiczenie
nie rusza rejestru sił, obszar konta."""
from __future__ import annotations

import pytest

from pozoga import calls, db
from pozoga.ai import proposals, store

from test_live import KOSCIERZYNA, PW, _client, _unit_status, ldb  # noqa: F401 — fixture

LAT, LON = KOSCIERZYNA


@pytest.fixture()
def cdb(ldb, monkeypatch):
    monkeypatch.setattr(store, "_DONE", False)
    monkeypatch.setattr(calls, "_DONE", False)
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    # pilarka w JRG i OSP Wąglikowice, pompa w OSP Skorzewo
    db.execute("INSERT INTO ops_equipment VALUES ('psp-1', 'PIL', 2), ('osp-2', 'PIL', 1), ('osp-3', 'PNP', 1)")
    yield


@pytest.mark.parametrize("text,cat,flags", [
    ("Powalone drzewo leży na drodze, cała jezdnia zablokowana", "drzewo_droga", {"droga"}),
    ("Konar spadł na samochód przed domem", "drzewo_budynek", {"budynek"}),
    ("Zerwana linia energetyczna na ulicy, iskrzy", "linia", {"energia", "droga"}),
    ("Zerwało dach z garażu, blacha lata", "dach", {"budynek"}),
    ("Woda w piwnicy, zalana posesja", "zalanie_piwnica", set()),
    ("Drzewo przygniotło auto, w środku są ludzie", "drzewo_budynek", {"zycie", "budynek"}),
])
def test_classify_offline(text, cat, flags):
    c = calls.classify_offline(text)
    assert c["category"] == cat
    assert flags <= set(c["flags"])


def test_score_orders_life_and_roads():
    life = calls.score("drzewo_budynek", ["zycie", "budynek"], None)
    road = calls.score("drzewo_droga", ["droga"], {"road": {"kind": "droga_krajowa", "ref": "20", "name": None, "m": 10,
                                                            "weight": 3}, "sensitive": []})
    plain = calls.score("drzewo_droga", ["droga"], None)
    cellar = calls.score("zalanie_piwnica", [], None)
    assert life[0] == 1 and road[0] == 1 and plain[0] == 2 and cellar[0] == 3
    assert life[1] > road[1] > plain[1] > cellar[1]
    assert "krajowa 20" in road[2]
    hosp = calls.score("drzewo_droga", ["droga"], {"road": None, "sensitive": [
        {"kind": "szpital", "label": "szpital", "name": "Szpital Specjalistyczny", "m": 300}]})
    assert hosp[0] == 1 and "szpital" in hosp[2]


def test_queue_merge_plan_batch_and_route(cdb):
    a = _client("dyz")
    mk = lambda text, dlat=0.0, dlon=0.0: a.post("/api/live/calls", json={  # noqa: E731
        "text": text, "lat": LAT + dlat, "lon": LON + dlon, "mode": "exercise"})
    r1 = mk("Drzewo leży na drodze, nieprzejezdna")
    assert r1.status_code == 200, r1.text
    c1 = r1.json()
    assert c1["category"] == "drzewo_droga" and c1["status"] == "nowe" and c1["kppsp_id"]
    # ten sam punkt, ta sama grupa → propozycja scalenia
    c2 = mk("Złamany świerk blokuje jezdnię", 0.0003).json()
    merge = [p for p in a.get("/api/ai/proposals").json() if p["kind"] == "scalenie"]
    assert len(merge) == 1 and merge[0]["params"] == {"call_id": c2["id"], "into": c1["id"]}
    c3 = mk("Drugie drzewo na drodze gminnej", 0.02).json()
    c4 = mk("Konar na drodze dojazdowej", -0.02).json()
    c5 = mk("Zalana piwnica w domu jednorodzinnym", 0.01, 0.01).json()
    # scalenie przez decyzję człowieka
    r = a.post(f"/api/ai/proposals/{merge[0]['id']}/decide", json={"accept": True})
    assert r.status_code == 200, r.text
    assert a.get(f"/api/live/calls/{c2['id']}").json()["status"] == "scalone"
    assert a.get(f"/api/live/calls/{c1['id']}").json()["reporters"] == 2
    # planer: drzewa → zastępy z pilarką, piwnica → zastęp z pompą
    r = a.post("/api/live/calls/plan", json={"mode": "exercise"})
    assert r.status_code == 200, r.text
    props = [p for p in a.get("/api/ai/proposals").json() if p["kind"] == "przydzial"]
    by_unit = {p["params"]["unit_id"]: p["params"]["calls"] for p in props}
    assert by_unit.get("osp-3") == [c5["id"]]
    trees = sorted(c for u, cs in by_unit.items() if u != "osp-3" for c in cs)
    assert trees == sorted([c1["id"], c3["id"], c4["id"]])
    assert "osp-3" not in by_unit or all(c != c1["id"] for c in by_unit["osp-3"])
    # ponowny plan nie dubluje propozycji
    a.post("/api/live/calls/plan", json={"mode": "exercise"})
    assert len([p for p in a.get("/api/ai/proposals").json() if p["kind"] == "przydzial"]) == len(props)
    # przyjęcie pakietem
    r = a.post("/api/ai/proposals/decide-batch", json={"ids": [p["id"] for p in props], "accept": True})
    assert r.status_code == 200, r.text
    assert len(r.json()["done"]) == len(props) and not r.json()["skipped"]
    q = {c["id"]: c for c in a.get("/api/live/calls?mode=exercise").json()}
    assert q[c5["id"]]["status"] == "w realizacji" and q[c5["id"]]["unit_id"] == "osp-3"
    inc = a.get(f"/api/live/incidents/{q[c5['id']]['incident_id']}").json()
    assert inc["kind"] == "podtopienie" and inc["mode"] == "exercise"
    assert [d["unit_id"] for d in inc["dispatches"]] == ["osp-3"]
    assert _unit_status("osp-3") == "gotowa"            # ćwiczenie nie rusza rejestru
    # trasa zastępu z ≥ 2 zgłoszeniami: zakończenie pierwszego → start drugiego
    multi = next(((u, cs) for u, cs in by_unit.items() if len(cs) >= 2), None)
    if multi:
        uid, cs = multi
        assert q[cs[0]]["status"] == "w realizacji" and q[cs[1]]["status"] == "przydzielone"
        r = a.post(f"/api/live/calls/{cs[0]}/done")
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "załatwione"
        nxt = a.get(f"/api/live/calls/{cs[1]}").json()
        assert nxt["status"] == "w realizacji" and nxt["incident_id"]
        if c1["id"] == cs[0]:                            # scalone zgłoszenie zamyka się razem z głównym
            assert a.get(f"/api/live/calls/{c2['id']}").json()["status"] == "załatwione"
    # zamknięcie zdarzenia z karty też załatwia zgłoszenie
    iid = q[c5["id"]]["incident_id"]
    assert a.post(f"/api/live/incidents/{iid}/status", json={"status": "zakończone"}).status_code == 200
    assert a.get(f"/api/live/calls/{c5['id']}").json()["status"] == "załatwione"
    s = a.get("/api/live/calls/summary?mode=exercise").json()
    assert s["by_status"]["scalone"] == 0 or s["by_status"]["załatwione"] >= 1
    assert s["by_status"]["załatwione"] >= 1


def test_no_unit_for_urgent_gives_notice(cdb):
    db.execute("DELETE FROM ops_equipment WHERE type = 'PIL'")
    a = _client("dyz")
    a.post("/api/live/calls", json={"text": "Drzewo przygniotło samochód, uwięziona osoba", "lat": LAT, "lon": LON,
                                    "mode": "exercise"})
    a.post("/api/live/calls/plan", json={"mode": "exercise"})
    ps = a.get("/api/ai/proposals").json()
    assert any(p["kind"] == "komunikat" and "Brak wolnych zastępów" in p["params"]["text"] for p in ps)
    assert not any(p["kind"] == "przydzial" for p in ps)


def test_area_and_stale(cdb):
    a, krk, obs = _client("dyz"), _client("krk"), _client("obs")
    c = a.post("/api/live/calls", json={"text": "Drzewo na drodze", "lat": LAT, "lon": LON, "mode": "exercise"}).json()
    assert krk.post("/api/live/calls", json={"text": "Drzewo", "lat": LAT, "lon": LON}).status_code == 403
    assert krk.get(f"/api/live/calls/{c['id']}").status_code == 403
    assert obs.post("/api/live/calls", json={"text": "Drzewo", "lat": LAT, "lon": LON}).status_code == 403
    assert all(x["id"] != c["id"] for x in krk.get("/api/live/calls").json())
    a.post("/api/live/calls/plan", json={"mode": "exercise"})
    p = next(p for p in a.get("/api/ai/proposals").json() if p["kind"] == "przydzial")
    # ręczny przydział innego zastępu → propozycja nieaktualna
    a.post("/api/live/calls/assign", json={"calls": [c["id"]], "unit_id": "osp-2" if p["params"]["unit_id"] != "osp-2"
                                           else "psp-1"})
    r = a.post(f"/api/ai/proposals/{p['id']}/decide", json={"accept": True})
    assert r.status_code == 409 and "nieaktualna" in r.json()["detail"]
    assert proposals.get(p["id"])["status"] == "wygasła"
    # odrzucenie zgłoszenia w realizacji niedozwolone
    assert a.post(f"/api/live/calls/{c['id']}/status", json={"status": "odrzucone"}).status_code == 400
