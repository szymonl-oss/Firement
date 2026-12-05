"""Kontrakt „Na podstawie”: propozycja bez danych odrzucona, nieaktualne źródło → bez autonomii, walidator liczb w czacie."""
from __future__ import annotations

from pozoga import db, live  # noqa: F401 — live przed ai (kolejność rejestracji)
from pozoga.ai import proposals, tools
from pozoga.ai import evidence as EV

from test_live import _client, _new, ldb  # noqa: F401 — fixture


def test_proposal_without_basis_is_rejected_and_logged(ldb):
    a = _client("dyz")
    iid = _new(a)["id"]
    assert proposals.create("wpis", {"text": "coś"}, "bez danych", incident_id=iid, source="rój") is None
    r = db.query_rows("SELECT kind, why FROM ai_rejected ORDER BY id DESC LIMIT 1")
    assert r and r[0]["kind"] == "wpis" and "podstawy" in r[0]["why"]
    p = proposals.create("wpis", {"text": "coś"}, "z danymi", incident_id=iid, source="rój",
                         evidence={"sources": [{"zrodlo": "IMGW synop", "rekord": "12345", "czas": "2026-12-05T10:00Z",
                                                "wartosc": "wiatr 12 m/s", "metoda": "pomiar"}]})
    assert p and p["basis"][0]["zrodlo"] == "IMGW synop" and p["basis"][0]["typ"] == "pomiar"


def test_stale_source_blocks_auto(ldb, monkeypatch):
    a = _client("dyz")
    iid = _new(a)["id"]
    monkeypatch.setattr(EV, "_status", lambda: {"icon_d2": "nieaktualne"})
    b = EV.build("wpis", {"text": "x"}, "r", {"sources": [{"source": "ICON-D2 (DWD)", "id": "bieg 06", "method": "prognoza"}]},
                 "rój")
    assert b.ok and b.stale
    b2 = EV.build("wpis", {"text": "x"}, "r", {"sources": [{"source": "pomiar IMGW"}], "usable_for_auto": False}, "rój")
    assert b2.stale
    from pozoga.swarm import agent as A
    with A.acting("sytuacja"):
        p = proposals.create("wpis", {"text": "Wiatr skręca"}, "t", incident_id=iid, source="rój",
                             evidence={"sources": [{"source": "ICON-D2 (DWD)", "id": "bieg 06"}]})
    assert p and not p.get("auto") and "dane nieaktualne" in (p.get("labels") or [])


def test_chat_number_validator():
    out = ['{"jednostki": [{"nazwa": "JRG 1", "dojazd_min": 6.5}], "poryw_kmh": 54}']
    assert EV.unverified_numbers("Dojazd 6,5 min (ok. 7 min), poryw 54 km/h.", out) == []
    assert EV.unverified_numbers("Poryw 80 km/h, 12 osób w budynku.", out) == ["80", "12"]
    assert EV.unverified_numbers("Zdarzenie #44 o 12:30 dnia 2026-12-05.", out) == []


def test_assistant_proposal_needs_tool_data(ldb):
    a = _client("dyz")
    iid = _new(a)["id"]
    ctx = tools.Ctx(user=None, area_id="pl", source="asystent")
    d = tools.zaproponuj(ctx, "wpis", iid, None, "tekst", "bo tak")
    assert d["utworzono"] is False and "podstaw" in d["powod"]
    ctx.tools_used.append("zdarzenie")
    d = tools.zaproponuj(ctx, "wpis", iid, None, "tekst", "z karty zdarzenia")
    assert d["utworzono"] is True
