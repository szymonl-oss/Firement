"""Warstwa AI: asystent offline (intencje, zakres obszaru), propozycje (przyjęcie wykonuje działanie i trafia do dziennika
zmian, odrzucenie nic nie zmienia, rola asystent nie zatwierdza, wygasanie), odczyt meldunków, obserwator, czat SSE,
@AI w wątku, pętla Claude na atrapie klienta (tool_use → tool_result → end_turn, odmowa, max_tokens, złe wejście)."""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from pozoga import auth, db, live, team
from pozoga.ai import observer, proposals, providers, reports, store, team_ai, tools

from test_live import KOSCIERZYNA, PW, _client, _new, _unit_status, ldb  # noqa: F401 — fixture

EV_T = {"sources": [{"zrodlo": "test", "metoda": "propozycja testowa"}]}   # jawna podstawa (kontrakt „Na podstawie”)


@pytest.fixture()
def adb(ldb, monkeypatch):
    monkeypatch.setattr(store, "_DONE", False)
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "offline")
    providers.set_client(None)
    auth.create_user("bot", PW, "asystent", "Agent zewnętrzny", None, "woj:22")
    yield
    providers.set_client(None)


def _user(login):
    return db.query_rows("SELECT * FROM app_user WHERE login = %s", (login,))[0]


def _chat(ctx, text):
    evs = list(providers.chat(ctx, text))
    return "".join(e["text"] for e in evs if e["type"] == "text"), evs


def test_offline_chat_and_scope(adb):
    a = _client("dyz")
    iid = _new(a)["id"]
    ctx = tools.Ctx(user=_user("dyz"), area_id="woj:22")
    txt, evs = _chat(ctx, f"Kto ma najbliżej do #{iid}?")
    assert "JRG Kościerzyna" in txt and "6 min" in txt and "tryb bez modelu" in txt
    assert any(e["type"] == "tool" and e["name"] == "najblizsze_jednostki" for e in evs)
    assert any(e["type"] == "link" and e["kind"] == "unit" and e["id"] == "psp-1" for e in evs)
    assert evs[-1] == {"type": "done", "provider": "offline", "model": None}
    txt, _ = _chat(tools.Ctx(user=_user("dyz"), area_id="woj:22", incident_id=iid), "jaki jest stan akcji?")
    assert f"#{iid}" in txt and "zgłoszone" in txt and "brak w akcji" in txt
    txt, evs = _chat(ctx, f"zaproponuj zastęp do #{iid}")
    assert "Propozycja czeka na decyzję" in txt and [e for e in evs if e["type"] == "proposal"]
    # Kraków nie widzi zdarzenia z Pomorza — także przez asystenta
    txt, _ = _chat(tools.Ctx(user=_user("krk"), area_id="woj:12"), f"stan #{iid}")
    assert "spoza obszaru" in txt
    out, err = tools.run(tools.Ctx(user=_user("krk"), area_id="woj:12"), "sytuacja_obszaru", {"obszar": "woj:22"})
    assert err and "poza zakresem" in out
    out, err = tools.run(ctx, "najblizsze_jednostki", {"zdarzenie_id": "x"})
    assert err and "typ" in out
    # wyniki narzędzi bez nazwisk
    out, _ = tools.run(ctx, "zdarzenie", {"id": iid})
    assert "Nowak" not in out and json.loads(out)["os_czasu"][0]["autor"] == "człowiek"


def test_proposal_accept_reject_expire(adb):
    a, b, bot = _client("dyz"), _client("dyz2"), _client("bot")
    iid = _new(a)["id"]
    # agent z rolą asystent może tylko proponować — i tylko z podstawą w danych
    r = bot.post("/api/ai/proposals", json={"rodzaj": "dysponowanie", "zdarzenie_id": iid, "jednostka_id": "psp-1",
                                            "uzasadnienie": "najkrótszy dojazd"})
    assert r.status_code == 409 and "podstaw" in r.text
    assert db.query_rows("SELECT count(*) n FROM ai_rejected")[0]["n"] >= 1
    BASIS = [{"zrodlo": "rejestr sił", "rekord": "psp-1", "metoda": "najkrótszy dojazd"}]
    r = bot.post("/api/ai/proposals", json={"rodzaj": "dysponowanie", "zdarzenie_id": iid, "jednostka_id": "psp-1",
                                            "uzasadnienie": "najkrótszy dojazd", "podstawa": BASIS})
    assert r.status_code == 200, r.text
    assert any(x.get("zrodlo") == "rejestr sił" for x in r.json()["basis"])
    p1 = r.json()
    assert p1["status"] == "oczekuje" and "JRG Kościerzyna" in p1["title"] and p1["params"]["minutes"] == 6.5
    assert bot.post(f"/api/ai/proposals/{p1['id']}/decide", json={"accept": True}).status_code == 403
    assert _client("krk").post(f"/api/ai/proposals/{p1['id']}/decide", json={"accept": True}).status_code == 403
    assert _unit_status("psp-1") == "gotowa"
    # duplikat nie powstaje
    assert bot.post("/api/ai/proposals", json={"rodzaj": "dysponowanie", "zdarzenie_id": iid, "jednostka_id": "psp-1",
                                               "uzasadnienie": "jeszcze raz", "podstawa": BASIS}).status_code == 409
    # odrzucenie nic nie zmienia
    p2 = proposals.create("dysponowanie", {"unit_id": "osp-3"}, "test", incident_id=iid, source="test", evidence=EV_T)
    r = b.post(f"/api/ai/proposals/{p2['id']}/decide", json={"accept": False, "note": "za daleko"})
    assert r.json()["status"] == "odrzucona" and not live.dispatches(iid)
    # przyjęcie wykonuje działanie istniejącą ścieżką i trafia do dziennika zmian
    r = b.post(f"/api/ai/proposals/{p1['id']}/decide", json={"accept": True})
    assert r.status_code == 200 and r.json()["status"] == "przyjęta" and r.json()["decided_by_name"] == "mł. kpt. Ewa Lis"
    assert _unit_status("psp-1") == "w akcji" and live.dispatches(iid)[0]["note"] == f"z propozycji AI #{p1['id']}"
    aud = db.query_rows("SELECT payload FROM audit_log WHERE action = 'ai_proposal_accept'")[0]["payload"]
    assert aud["proposed_by"] == "Asystent AI" and "Ewa Lis" in aud["approved_by"]
    assert b.post(f"/api/ai/proposals/{p1['id']}/decide", json={"accept": True}).status_code == 409
    assert auth.verify_chain()["ok"]
    # wygasanie: jednostka zajęta w międzyczasie
    p3 = proposals.create("dysponowanie", {"unit_id": "osp-2"}, "test", incident_id=iid, source="test", evidence=EV_T)
    live.dispatch(iid, "osp-2", _user("dyz"))
    r = b.post(f"/api/ai/proposals/{p3['id']}/decide", json={"accept": True})
    assert r.status_code == 409 and "nieaktualna" in r.json()["detail"]
    assert proposals.get(p3["id"])["status"] == "wygasła"
    # „Zmień”: przyjęcie z inną jednostką
    p4 = proposals.create("wpis", {"text": "Uwaga: wiatr"}, "test", incident_id=iid, source="test", evidence=EV_T)
    r = b.post(f"/api/ai/proposals/{p4['id']}/decide", json={"accept": True, "text": "Uwaga: silny wiatr z zachodu"})
    assert r.status_code == 200 and live.log(iid)[-1]["text"] == "Uwaga: silny wiatr z zachodu"
    kinds = [e["kind"] for e in team.events(None, lambda x: [], 0, 200)]
    assert "proposal" in kinds and "proposal_decision" in kinds


@pytest.mark.parametrize("text,needs,state,cas", [
    ("Pożar w pełnym rozwoju, potrzebna drabina i cysterna", ["SCD", "GCBA"], "rozwój", None),
    ("Pożar opanowany, 2 osoby poszkodowane przekazane ZRM", [], "opanowane", 2),
    ("Drzewo na jezdni, prosimy o pilarkę i agregat do oświetlenia", ["AGR", "PIL"], None, None),
    ("Działania zakończone, zastępy w powrocie", [], "zakończone", None),
    ("Rozpoznanie: brak zagrożenia dla ludzi", [], None, None),
])
def test_parse_offline(text, needs, state, cas):
    x = reports.parse_offline(text, [])
    assert sorted(x["potrzeby_sprzetu"]) == sorted(needs) and x["stan"] == state and x["poszkodowani"] == cas


def test_report_from_log(adb):
    a = _client("dyz")
    iid = _new(a)["id"]
    live.dispatch(iid, "psp-1", _user("dyz"))
    r = a.post(f"/api/live/incidents/{iid}/log", json={"text": "JRG Kościerzyna na miejscu, pożar opanowany, potrzebna cysterna"})
    assert r.status_code == 200
    log = live.log(iid)
    ai = [l for l in log if l["author_kind"] == "ai"]
    assert ai and ai[-1]["text"].startswith("AI odczytało:") and "opanowana" in ai[-1]["text"]
    ps = proposals.pending(None, lambda x: [], iid)
    kinds = sorted(p["kind"] for p in ps)
    assert kinds == ["dysponowanie", "etap", "status_zdarzenia"], ps
    assert next(p for p in ps if p["kind"] == "dysponowanie")["params"]["unit_id"] == "osp-3"     # GCBA
    assert next(p for p in ps if p["kind"] == "etap")["params"]["stage"] == "na miejscu"
    d = a.post(f"/api/ai/incidents/{iid}/draft").json()
    assert d["provider"] == "offline" and "MELDUNEK" in d["text"] and "JRG Kościerzyna" in d["text"]


def test_observer_rules(adb):
    a = _client("dyz")
    iid = _new(a)["id"]
    inc = live.get(iid)
    assert observer.check_incident(inc, area_rules=False) == []
    db.execute("UPDATE op_incident SET created_at = now() - interval '5 minutes' WHERE id = %s", (iid,))
    ps = observer.check_incident(live.get(iid), area_rules=False)
    assert [p["kind"] for p in ps] == ["dysponowanie"] and ps[0]["params"]["unit_id"] == "psp-1"
    assert observer.check_incident(live.get(iid), area_rules=False) == []            # bez duplikatu
    proposals.decide(ps[0]["id"], _user("dyz"), False, "już dzwonię")
    assert observer.check_incident(live.get(iid), area_rules=False) == []            # odrzucona — nie wraca
    live.dispatch(iid, "psp-1", _user("dyz"))
    ps = observer.check_incident(live.get(iid), area_rules=False)                    # jedyny PSP w rejestrze → luka
    assert [p["kind"] for p in ps] == ["komunikat"] and "Luka pokrycia" in ps[0]["params"]["text"]
    live.dispatch_status(iid, "psp-1", "na miejscu", _user("dyz"))
    db.execute("UPDATE op_dispatch SET onscene_at = now() - interval '25 minutes' WHERE incident_id = %s", (iid,))
    db.execute("UPDATE op_log SET at = now() - interval '30 minutes' WHERE incident_id = %s", (iid,))
    ps = observer.check_incident(live.get(iid), area_rules=False)
    assert [p["kind"] for p in ps] == ["przypomnienie"] and "Brak meldunku" in ps[0]["title"]
    r = observer.run()
    assert r["created"] >= 0


def _sse(resp):
    out = []
    for block in resp.text.split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.split("\n") if ": " in l)
        if "data" in lines:
            out.append(json.loads(lines["data"]))
    return out


def test_chat_sse(adb):
    a = _client("dyz")
    iid = _new(a)["id"]
    r = a.post("/api/ai/chat", json={"text": "najbliższe zastępy", "incident_id": iid})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    evs = _sse(r)
    assert evs[0]["type"] == "start" and evs[-1]["type"] == "done"
    assert "JRG Kościerzyna" in "".join(e["text"] for e in evs if e["type"] == "text")
    cid = evs[0]["conversation_id"]
    conv = a.get(f"/api/ai/conversations/{cid}").json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    assert _client("dyz2").get(f"/api/ai/conversations/{cid}").status_code == 404
    assert _client("krk").post("/api/ai/chat", json={"text": "stan", "incident_id": iid}).status_code == 403
    assert _client("obs").post("/api/ai/chat", json={"text": "akcje"}).status_code == 200
    m = a.get("/api/ai/meta").json()
    assert m["provider"] == "offline" and m["daily_limit"] > 0
    h = a.get("/api/ai/handover/woj:22").json()
    assert "Otwarte akcje: 1" in h["text"]


def test_at_ai_in_thread(adb, monkeypatch):
    got = {}
    monkeypatch.setattr(team, "reco", lambda rid: {"title": "Przygotuj pompy", "area_id": "woj:22"})
    monkeypatch.setattr(team, "comment", lambda rid, u, body: got.update(rid=rid, user=u, body=body) or {"id": 1})
    assert team_ai.wants_ai("@AI co z tym?") and not team_ai.wants_ai("mail@ai.pl")
    a = _client("dyz")
    _new(a)
    team_ai.reply_in_thread("r1", "@AI jakie akcje są otwarte?", _user("dyz"))
    assert got["rid"] == "r1" and got["user"]["role"] == "asystent" and "Otwarte zdarzenia: 1" in got["body"]


# ------------------------------------------------------------------ Claude na atrapie klienta
class FakeStream:
    def __init__(self, events, final):
        self.events, self.final = events, final

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for e in self.events:
            if isinstance(e, Exception):
                raise e
            yield e

    def get_final_message(self):
        return self.final


class FakeClient:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=lambda o: o.__dict__)))
        return self.turns.pop(0)


def _msg(blocks, stop):
    return NS(content=blocks, stop_reason=stop, model="claude-opus-5-5",
              usage=NS(input_tokens=1200, output_tokens=80, cache_read_input_tokens=1000, cache_creation_input_tokens=0))


def test_anthropic_loop_mock(adb, monkeypatch):
    monkeypatch.setenv("POZOGA_AI_PROVIDER", "anthropic")
    a = _client("dyz")
    iid = _new(a)["id"]
    use = NS(type="tool_use", id="tu_1", name="najblizsze_jednostki", input={"zdarzenie_id": iid, "limit": 2})
    prop = NS(type="tool_use", id="tu_2", name="zaproponuj",
              input={"rodzaj": "dysponowanie", "zdarzenie_id": iid, "jednostka_id": "psp-1", "wartosc": None,
                     "uzasadnienie": "dojazd 6,5 min"})
    fc = FakeClient([
        FakeStream([NS(type="text", text="Sprawdzam. "), NS(type="content_block_start", content_block=use)],
                   _msg([NS(type="text", text="Sprawdzam. "), use], "tool_use")),
        FakeStream([NS(type="content_block_start", content_block=prop)], _msg([prop], "tool_use")),
        FakeStream([NS(type="text", text="Najbliżej jest JRG Kościerzyna.")],
                   _msg([NS(type="text", text="Najbliżej jest JRG Kościerzyna.")], "end_turn")),
    ])
    providers.set_client(fc)
    ctx = tools.Ctx(user=_user("dyz"), area_id="woj:22", incident_id=iid)
    txt, evs = _chat(ctx, "kto najbliżej?")
    assert txt == "Sprawdzam. \n\nNajbliżej jest JRG Kościerzyna."
    assert [e["name"] for e in evs if e["type"] == "tool"] == ["najblizsze_jednostki", "zaproponuj"]
    assert evs[-1]["provider"] == "anthropic" and [e for e in evs if e["type"] == "proposal"]
    k = fc.calls[0]
    assert k["thinking"] == {"type": "adaptive"} and k["output_config"] == {"effort": "medium"}
    assert k["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in k["betas"]
    assert k["tool_choice"] == {"type": "auto"} and k["cache_control"] == {"type": "ephemeral"}
    t = {x["name"]: x for x in k["tools"]}
    assert t["zaproponuj"]["strict"] is True and "eager_input_streaming" not in t["zaproponuj"]
    assert t["zdarzenie"]["eager_input_streaming"] is True
    assert "<kontekst>" in k["messages"][0]["content"] and "Nowak" not in json.dumps(fc.calls)
    res = fc.calls[1]["messages"][-1]["content"][0]
    assert res["type"] == "tool_result" and res["tool_use_id"] == "tu_1" and "JRG Kościerzyna" in res["content"]
    assert store.used_today("anthropic") == 3
    # odmowa: koniec bez wykonania narzędzia
    bad = NS(type="tool_use", id="tu_3", name="zaproponuj", input={"rodzaj": "dysponowanie"})
    providers.set_client(FakeClient([FakeStream([], _msg([bad], "refusal"))]))
    n = len(proposals.pending(None, lambda x: []))
    _, evs = _chat(tools.Ctx(user=_user("dyz"), area_id="woj:22"), "x")
    assert any(e["type"] == "notice" and "odmówił" in e["text"] for e in evs)
    # max_tokens z niedokończonym narzędziem: nie wykonujemy
    providers.set_client(FakeClient([FakeStream([], _msg([bad], "max_tokens"))]))
    _, evs = _chat(tools.Ctx(user=_user("dyz"), area_id="woj:22"), "x")
    assert any(e["type"] == "error" for e in evs) and len(proposals.pending(None, lambda x: [])) == n
    # złe wejście narzędzia → tool_result z błędem, model kończy
    worse = NS(type="tool_use", id="tu_4", name="zdarzenie", input={"id": "abc"})
    fc = FakeClient([FakeStream([], _msg([worse], "tool_use")), FakeStream([], _msg([NS(type="text", text="ok")], "end_turn"))])
    providers.set_client(fc)
    _chat(tools.Ctx(user=_user("dyz"), area_id="woj:22"), "x")
    r = fc.calls[1]["messages"][-1]["content"][0]
    assert r["is_error"] is True
    # niepoprawny JSON w strumieniu → ponowienie tury
    fc = FakeClient([FakeStream([ValueError("bad json")], None),
                     FakeStream([NS(type="text", text="ok")], _msg([NS(type="text", text="ok")], "end_turn"))])
    providers.set_client(fc)
    txt, _ = _chat(tools.Ctx(user=_user("dyz"), area_id="woj:22"), "x")
    assert txt == "ok" and len(fc.calls) == 2
    # błąd sieci przed odpowiedzią → tryb bez modelu
    providers.set_client(FakeClient([FakeStream([ConnectionError("down")], None)]))
    txt, evs = _chat(tools.Ctx(user=_user("dyz"), area_id="woj:22"), "jakie akcje są otwarte")
    assert "Otwarte zdarzenia" in txt and evs[-1]["provider"] == "offline"
    # limit dobowy → offline z komunikatem
    monkeypatch.setenv("POZOGA_AI_DAILY_LIMIT", "1")
    _, evs = _chat(tools.Ctx(user=_user("dyz"), area_id="woj:22"), "akcje")
    assert evs[0]["type"] == "notice" and "Limit" in evs[0]["text"] and evs[-1]["provider"] == "offline"


def test_parse_needs_only_in_request():
    x = reports.parse_offline("GBA na miejscu, pożar rozwinięty, potrzebna drabina SD", [])
    assert x["potrzeby_sprzetu"] == ["SCD"] and x["stan"] == "rozwój"
    x = reports.parse_offline("Potrzebny dodatkowy zastęp, GCBA na miejscu", [])
    assert x["potrzeby_sprzetu"] == ["GBA"]
