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
    # rój: takty z migawką agentów, auto-wpisy, korekta SD od Krytyka po zmianie wiatru, punkt czerpania od Wody
    assert len(rec["agents"]) >= 10 and any(e["type"] == "swarm" and e["snap"]["agents"] for e in ev)
    by = {(p["kind"], p.get("agent")) for p in props.values()}
    assert {("korekta_miejsca", "krytyk"), ("punkt_wody", "woda"), ("wpis", "prognosta")} <= by
    assert all(not p.get("auto") for p in props.values() if p["kind"] in ("korekta_miejsca", "punkt_wody", "dysponowanie"))
    assert any(p.get("auto") and p["kind"] == "wpis" for p in props.values())
    pw = next(p for p in props.values() if p["kind"] == "punkt_wody")
    assert pw["params"]["options"] and pw["params"]["budget"]["minutes"] < 20
    # plan działań zdarzenia: migawka przy każdej zmianie obrazu taktycznego, 3 zdania, sekcje z podstawą, mapa z kadrem
    plans = [e for e in ev if e["type"] == "plan"]
    assert plans and len(plans) == sum(e["type"] == "tactical" for e in ev)
    p = plans[-1]["plan"]
    assert len(p["summary"]) == 3 and p["map"]["bbox"] and p["actions"]["items"]
    assert all(p[k]["basis"] for k in ("recon", "conditions", "forces", "actions"))
    assert any(l["label"] == "ćwiczenie" for l in p["limits"])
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
    tac = [e for e in ev if e["type"] == "tactical" and e["iid"] == 1]   # takt roju dokłada obraz także dla #2 (wichura)
    assert tac and len(tac[-1]["snap"]["spread"]) == 3 and tac[-1]["snap"]["conditions"]["wind_kmh"] == 55
    # obiekty z propozycji terenowych (SD, zbiórka, trasa) składa odtwarzacz z decyzji oglądającego — nie ma ich w migawkach;
    # zamknięcie drogi narysowane w scenariuszu (meldunek patrolu) jest
    assert {f["kind"] for f in tac[-1]["snap"]["features"]} == {"pps", "strefa", "zamkniecie"}
    assert not any(f["kind"] in ("sd", "zbiorka", "trasa") for e in tac for f in e["snap"]["features"])
    terr = [e["snap"]["terrain"] for e in tac if e["snap"].get("terrain")]
    assert terr and terr[-1]["available"] and any(t["approach"]["routes"] for t in terr)   # po dojeździe trasy znikają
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
    # Optymalizator: jeden plan dla dwóch zdarzeń z porównaniem do „najbliższego wolnego”; pojedyncze dysponowania zastąpione
    byid = {p["id"]: p for p in props}
    plan = next(p for p in props if p["kind"] == "dysponowanie_plan")
    assert plan["agent"] == "optymalizator" and len(plan["params"]["incidents"]) == 2 and plan["params"]["rows"]
    assert {"opt_minutes", "greedy_minutes", "opt_emptied", "greedy_emptied"} <= set(plan["params"]["compare"])
    sup = [e for e in ev if e["type"] == "supersede"]
    assert sup and all(e["by"] == plan["id"] and byid[e["pid"]]["kind"].startswith("dysponowanie") for e in sup)
    assert any(p["kind"] == "punkt_wody" for p in props)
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
    # hazmat + zmiana wiatru: Krytyk przenosi SD; cofnięcie auto-wpisu Prognosty; Prognosta przełączony na propozycje
    assert any(p["kind"] == "korekta_miejsca" for p in props.values())
    und = [e for e in ev if e["type"] == "undo"]
    assert len(und) == 1 and props[und[0]["pid"]]["auto"] and props[und[0]["pid"]]["agent"] == "prognosta"
    assert next(a for a in [e for e in ev if e["type"] == "swarm"][-1]["snap"]["agents"] if a["id"] == "prognosta")["level"] == "propose"
    assert daily["exercise"]["id"] == "wypadek-autobusu" and daily["total"] == 1 and daily["report_up"]
    assert not db.query_rows("SELECT 1 FROM pg_namespace WHERE nspname = 'pozoga_live_rec'")


def test_record_autonomy(tmp_path, monkeypatch):
    """Ćwiczenie „Zgłoszenie od zera”: pilne zgłoszenie → zdarzenie AI → pakiet wykonany samodzielnie (siły, strefa, SD/PPS),
    potwierdzenia, cofnięcie zastępu, poziom „propozycje” dla komendy → kolejne zdarzenie tylko z propozycjami."""
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    monkeypatch.setenv("POZOGA_SWARM_FETCH", "0")
    try:
        db.query_rows("SELECT 1 FROM ops_unit LIMIT 1")
        from pozoga.api import area
        area.hierarchy()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"brak bazy lub rejestru sił: {e}")
    live_record.run(tmp_path, only=["zgloszenie-autonomia"])
    rec = json.loads((tmp_path / "live" / "zgloszenie-autonomia.json").read_text())
    assert rec["autonomy"] == "auto"
    ev = rec["events"]
    creates = [e for e in ev if e["type"] == "create"]
    assert len(creates) == 4 and creates[0]["t"] == 0 and creates[0]["incident"]["kind"] == "pozar_budynku"
    first = creates[0]["incident"]["id"]
    props = [e["p"] for e in ev if e["type"] == "proposal"]
    p1 = [p for p in props if p["incident_id"] == first]
    auto1 = {p["kind"] for p in p1 if p["auto"] and p["status"] == "przyjęta"}
    assert {"dysponowanie", "strefa_wstepna", "miejsce_sd", "miejsce_pps"} <= auto1
    assert all(p["risk"] != "never" for p in props if p["auto"])                  # nieodwracalne nigdy same
    assert any(e["type"] == "undo" for e in ev) and sum(e["type"] == "confirm" for e in ev) >= 3
    assert any(e["type"] == "level" and e["level"] == "propose" for e in ev)
    cas = [p for p in props if p["incident_id"] == creates[1]["incident"]["id"] and p["kind"] == "strefa_wstepna"]
    assert cas and cas[0]["auto"] and "klin" in cas[0]["title"]
    last = creates[3]["incident"]["id"]
    assert not any(p["auto"] for p in props if p["incident_id"] == last)
    tac = [e for e in ev if e["type"] == "tactical" and e["iid"] == first]
    assert tac                                                                   # mapa taktyczna zdarzenia z pilnego zgłoszenia
    assert any(p["agent"] == "kw" and p["kind"] == "meldunek_zbiorczy" for p in props)
