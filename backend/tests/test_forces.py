"""Siły w akcji: tablica „kto gdzie”, pokrycie rejonu przed akcją i teraz, przesunięcie z sąsiedniej komendy
(propozycja → przyjęcie → pokrycie wraca → koniec przesunięcia), podmiana po czasie pracy i zwolnienie zluzowanego.
Własny rejestr sił w schemacie testowym; siatka komórek z bazy (bez niej — pomijane)."""
from __future__ import annotations

import pytest

from pozoga import db, forces_live, live
from pozoga.ai import observer, proposals, store

from test_live import KOSCIERZYNA, PW, _client, _unit_status, ldb  # noqa: F401 — fixture

SCHEMA = "pozoga_test_live"
BYTOW = (54.17, 17.49)


@pytest.fixture()
def fdb(ldb, monkeypatch):
    if not db.query_rows("SELECT 1 FROM public.grid_cell WHERE kppsp_id = 'kppsp:1331913' AND population > 0 LIMIT 1"):
        pytest.skip("brak siatki")
    monkeypatch.setattr(store, "_DONE", False)
    monkeypatch.setattr(forces_live, "_DONE", False)
    monkeypatch.setattr(forces_live, "COVER_LOST", 100.0)
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    monkeypatch.setenv("POZOGA_AUTONOMY_DEFAULT", "auto_low")      # praca na propozycjach (autonomia: test_autonomy.py)
    db.execute(f"UPDATE {SCHEMA}.ops_unit SET ksrg = true")
    db.execute(f"""INSERT INTO {SCHEMA}.ops_unit (id, station_id, name, kind, ksrg, geom) VALUES
                   ('psp-9', 9, 'JRG Bytów', 'PSP', true, ST_SetSRID(ST_MakePoint(%s, %s), 4326))""", (BYTOW[1], BYTOW[0]))
    yield


def _all_busy(a):
    r = a.post("/api/live/incidents", json={"kind": "wichura", "lat": KOSCIERZYNA[0], "lon": KOSCIERZYNA[1], "mode": "exercise"})
    iid = r.json()["id"]
    for u in ("psp-1", "osp-2", "osp-3"):
        assert a.post(f"/api/live/incidents/{iid}/dispatch", json={"unit_id": u}).status_code == 200
    return iid


def test_coverage_move_and_board(fdb):
    a, krk = _client("dyz"), _client("krk")
    base = forces_live.coverage("kppsp:1331913", "exercise")
    assert base["pop_lost"] == 0 and base["pop_now"] == base["pop_base"] > 0
    iid = _all_busy(a)
    cov = a.get("/api/live/coverage?mode=exercise").json()
    kp = next(c for c in cov if c["kppsp_id"] == "kppsp:1331913")
    assert kp["pop_lost"] > 0 and kp["busy"] == 3 and any(c["state"] == "luka" for c in kp["cells"])
    assert krk.get("/api/live/coverage?mode=exercise").json() == []
    # obserwator: przesunięcie JRG Bytów do pustej strażnicy
    observer.run()
    ps = [p for p in a.get("/api/ai/proposals").json() if p["kind"] == "przesuniecie"]
    assert len(ps) == 1 and ps[0]["params"]["unit_id"] == "psp-9" and ps[0]["params"]["gain"] > 0
    assert "Luka pokrycia" in ps[0]["reason"]
    r = a.post(f"/api/ai/proposals/{ps[0]['id']}/decide", json={"accept": True})
    assert r.status_code == 200, r.text
    assert _unit_status("psp-9") == "gotowa"                       # rejestr bez zmian (stoi gdzie indziej)
    kp2 = next(c for c in a.get("/api/live/coverage?mode=exercise").json() if c["kppsp_id"] == "kppsp:1331913")
    assert kp2["pop_now"] > kp["pop_now"]
    b = a.get("/api/live/forces?mode=exercise").json()
    assert b["counts"]["in_action"] == 3 and len(b["moves"]) == 1 and b["moves"][0]["unit_id"] == "psp-9"
    assert {u["unit_id"] for u in b["units"]} == {"psp-1", "osp-2", "osp-3"}
    assert krk.get("/api/live/forces?mode=exercise").json()["counts"]["in_action"] == 0
    # drugi przebieg nie dubluje (luka mniejsza albo ten sam cel zajęty)
    observer.run()
    assert len([p for p in a.get("/api/ai/proposals").json() if p["kind"] == "przesuniecie"]) == 0
    # koniec przesunięcia
    mid = b["moves"][0]["id"]
    assert krk.post(f"/api/live/moves/{mid}/end").status_code == 403
    assert a.post(f"/api/live/moves/{mid}/end").status_code == 200
    assert a.post(f"/api/live/moves/{mid}/end").status_code == 404
    assert a.get("/api/live/forces?mode=exercise").json()["moves"] == []
    # ręczne przesunięcie zajętego zastępu — błąd
    assert a.post("/api/live/moves", json={"unit_id": "psp-1", "to_lat": 54.1, "to_lon": 17.9, "mode": "exercise"}).status_code == 400
    assert db.query_rows("SELECT count(*) n FROM audit_log WHERE action IN ('unit_move', 'unit_move_end')")[0]["n"] == 2
    live.set_status(iid, "zakończone", None)


def test_rotation(fdb, monkeypatch):
    a = _client("dyz")
    r = a.post("/api/live/incidents", json={"kind": "pozar_budynku", "lat": KOSCIERZYNA[0], "lon": KOSCIERZYNA[1], "mode": "exercise"})
    iid = r.json()["id"]
    a.post(f"/api/live/incidents/{iid}/dispatch", json={"unit_id": "osp-2"})
    for st in ("w drodze", "na miejscu"):
        a.post(f"/api/live/incidents/{iid}/units/osp-2", json={"stage": st})
    db.execute("UPDATE op_dispatch SET onscene_at = now() - interval '5 hours' WHERE incident_id = %s", (iid,))
    b = a.get("/api/live/forces?mode=exercise").json()
    assert b["units"][0]["rotate"] and b["units"][0]["on_scene"] >= 299 and b["counts"]["rotate"] == 1
    observer.run()
    ps = [p for p in a.get(f"/api/ai/proposals?incident_id={iid}").json() if p["kind"] == "podmiana"]
    assert len(ps) == 1 and ps[0]["params"]["relieves"] == "osp-2" and "pracuje na miejscu od 5.0 h" in ps[0]["reason"]
    relief = ps[0]["params"]["unit_id"]
    assert a.post(f"/api/ai/proposals/{ps[0]['id']}/decide", json={"accept": True}).status_code == 200
    d = a.get(f"/api/live/incidents/{iid}").json()
    assert relief in {x["unit_id"] for x in d["dispatches"]}
    assert any("podmiana za OSP Wąglikowice" in l["text"] for l in d["log"])
    for st in ("w drodze", "na miejscu"):
        a.post(f"/api/live/incidents/{iid}/units/{relief}", json={"stage": st})
    observer.run()
    back = [p for p in a.get(f"/api/ai/proposals?incident_id={iid}").json() if p["kind"] == "etap"]
    assert len(back) == 1 and back[0]["params"] == {"unit_id": "osp-2", "stage": "powrót"}
