"""Ćwiczenie na żywo w demo: nagranie scenariusza przez prawdziwy backend (osobny schemat, dostawca offline).
Sprawdza spójność nagrania, które odtwarza przeglądarka: zdarzenia w kolejności czasu, propozycje dla kluczy
scenariusza, zależności `requires` wskazują nagrane propozycje, odpowiedzi czatu kończą się `done`. Bez bazy — pomijane."""
from __future__ import annotations

import json

import pytest

from pozoga import db, live_record


def test_record_scenario(tmp_path, monkeypatch):
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    try:
        db.query_rows("SELECT 1 FROM ops_unit LIMIT 1")
        from pozoga.api import area
        area.hierarchy()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"brak bazy lub rejestru sił: {e}")
    idx = live_record.run(tmp_path, only=["pozar-koscierzyna"])
    assert [x["id"] for x in idx] == ["pozar-koscierzyna"]
    rec = json.loads((tmp_path / "live" / "pozar-koscierzyna.json").read_text())
    ev = rec["events"]
    assert ev[0]["type"] == "create" and ev[0]["nearest"], "zdarzenie z listą najbliższych jednostek"
    assert [e["t"] for e in ev] == sorted(e["t"] for e in ev)
    props = {e["p"]["id"]: e["p"] for e in ev if e["type"] == "proposal"}
    assert len(props) >= 4
    assert any(p["kind"] == "dysponowanie" for p in props.values())
    for e in ev:
        if e.get("requires") is not None:
            assert e["requires"] in props and e["dt"] >= 0
    assert rec["questions"] and all(rec["chats"][q["q"]] for q in rec["questions"])
    for answers in rec["chats"].values():
        for a in answers:
            assert a["events"][-1]["type"] == "done" and any(x["type"] == "text" for x in a["events"])
    # nagranie nie zostawia śladów w bazie produkcyjnej (osobny schemat)
    assert not db.query_rows("SELECT 1 FROM pg_namespace WHERE nspname = 'pozoga_live_rec'")
    idx_file = json.loads((tmp_path / "live" / "index.json").read_text())
    assert idx_file[0]["provider"] == "offline"


def test_record_wichura(tmp_path, monkeypatch):
    """Ćwiczenie z kolejką: zgłoszenia, scalenie, trasy, obraz taktyczny pożaru, przesunięcie i macierz pokrycia."""
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    try:
        db.query_rows("SELECT 1 FROM ops_unit LIMIT 1")
        db.query_rows("SELECT 1 FROM station_reach LIMIT 1")
        from pozoga.api import area
        area.hierarchy()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"brak bazy lub rejestru sił: {e}")
    live_record.run(tmp_path, only=["wichura-pomorze"])
    rec = json.loads((tmp_path / "live" / "wichura-pomorze.json").read_text())
    ev = rec["events"]
    assert [e["t"] for e in ev] == sorted(e["t"] for e in ev)
    calls = [e["c"] for e in ev if e["type"] == "call"]
    assert len(calls) == 27 and all(c["kppsp_id"] == "kppsp:1331913" for c in calls)
    assert sum(c["priority"] == 1 for c in calls) >= 3
    props = [e["p"] for e in ev if e["type"] == "proposal"]
    kinds = {p["kind"] for p in props}
    assert {"scalenie", "przydzial", "dysponowanie", "wpis"} <= kinds
    ids = {c["id"] for c in calls}
    for p in props:
        if p["kind"] == "przydzial":
            assert p["params"]["unit_name"] and set(p["params"]["calls"]) <= ids and len(p["params"]["legs"]) == len(p["params"]["calls"])
    tac = [e for e in ev if e["type"] == "tactical"]
    assert tac and len(tac[-1]["snap"]["spread"]) == 3 and tac[-1]["snap"]["conditions"]["wind_kmh"] == 55
    # obiekty z propozycji terenowych (SD, zbiórka, trasa) składa odtwarzacz z decyzji oglądającego — nie ma ich w migawkach;
    # zamknięcie drogi narysowane w scenariuszu (meldunek patrolu) jest
    assert {f["kind"] for f in tac[-1]["snap"]["features"]} == {"pps", "strefa", "zamkniecie"}
    assert not any(f["kind"] in ("sd", "zbiorka", "trasa") for e in tac for f in e["snap"]["features"])
    terr = [e["snap"]["terrain"] for e in tac if e["snap"].get("terrain")]
    assert terr and terr[-1]["available"] and terr[-1]["approach"]["routes"]
    assert {"miejsce_sd", "plan_ewakuacji", "trasa"} <= kinds
    tr = next(p for p in props if p["kind"] == "trasa")
    assert len(tr["params"]["geometry"]["coordinates"]) <= 500 and tr["params"]["reason"].startswith("drzewo na jezdni")
    cov = {c["kppsp_id"]: c for c in rec["cover"]}
    assert "kppsp:1331913" in cov
    for c in cov.values():
        assert len(c["T"]) == len(c["units"]) and all(len(r) == len(c["cells"]) for r in c["T"])
    for p in props:
        if p["kind"] == "przesuniecie":
            row = cov[p["params"]["kppsp_id"]]["moves"][str(p["id"])]
            assert len(row) == len(cov[p["params"]["kppsp_id"]]["cells"])
    assert rec["settings"]["work_min"]["drzewo_droga"] > 0
    assert not db.query_rows("SELECT 1 FROM pg_namespace WHERE nspname = 'pozoga_live_rec'")


def test_record_bus_accident(tmp_path, monkeypatch):
    """Ćwiczenie PSP: zestaw wg wytycznych (wiersz MZ-2.3), przypomnienie o „czerwonych”, START, lista działań,
    strefa od KDR, szkic IzZ z klasą MZ/Ś i zestawienie dobowe z ćwiczenia."""
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    try:
        db.query_rows("SELECT 1 FROM ops_unit LIMIT 1")
        from pozoga.api import area
        area.hierarchy()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"brak bazy lub rejestru sił: {e}")
    live_record.run(tmp_path, only=["wypadek-autobusu"])
    rec = json.loads((tmp_path / "live" / "wypadek-autobusu.json").read_text())
    ev = rec["events"]
    assert [e["t"] for e in ev] == sorted(e["t"] for e in ev)
    props = {e["p"]["id"]: e["p"] for e in ev if e["type"] == "proposal"}
    wg = next(p for p in props.values() if p["kind"] == "dysponowanie_wg")
    assert wg["params"]["row"].startswith("MZ-2.3") and len(wg["params"]["units"]) >= 2
    assert all(u["unit_id"] and u["minutes"] is not None for u in wg["params"]["units"])
    assert any(p["kind"] == "przypomnienie" and "czerwon" in p["title"] for p in props.values())
    cas = [e for e in ev if e["type"] == "cas"]
    assert len(cas[0]["data"]["items"]) == 6 and len(cas[-1]["data"]["items"]) == 12
    assert sum(x.get("outcome") == "zrm" for x in cas[-1]["data"]["items"]) == 4
    assert [e for e in ev if e["type"] == "act"][-1]["data"]["done"]
    assert any(e["type"] == "tactical" and e["snap"].get("hazmat") for e in ev)
    rep = next(e for e in ev if e["type"] == "report")["data"]
    assert rep["values"]["p8_kod"].startswith("502") and rep["values"]["p29_przyczyna"] == "18"
    assert "MZ/Ś" in json.dumps(rep, ensure_ascii=False)
    for e in ev:
        if e.get("requires") is not None:
            assert e["requires"] in props
    daily = json.loads((tmp_path / "daily" / "exercise" / "wypadek-autobusu.json").read_text())
    assert daily["exercise"]["id"] == "wypadek-autobusu" and daily["total"] == 1 and daily["report_up"]
    assert not db.query_rows("SELECT 1 FROM pg_namespace WHERE nspname = 'pozoga_live_rec'")
