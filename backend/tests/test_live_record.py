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
