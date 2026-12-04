"""Służba: gotowość (pojazdy niesprawne poza dysponowaniem, obsada zmiany, przeglądy, CSV), prewencja (karty obiektów,
czynności kontrolno-rozpoznawcze, terminy, karta przy zdarzeniu → wiersz wytycznych) i zestawienie dobowe."""
from __future__ import annotations

from datetime import date, timedelta

from pozoga import db

from test_live import KOSCIERZYNA, _client, _new, ldb  # noqa: F401 — fixture


def _disp(a, iid, uid):
    return next(x for x in a.get(f"/api/live/incidents/{iid}").json()["dispatches"] if x["unit_id"] == uid)


def test_readiness_vehicles_and_shift(ldb):
    a, obs, krk = _client("dyz"), _client("obs"), _client("krk")
    today = date.today()
    # pojazdy psp-1: 2 × GBA w rejestrze, jeden w naprawie → do dysponowania 1
    r = a.post("/api/readiness/vehicles", json={"unit_id": "psp-1", "type": "GBA", "mark": "301[G]21", "state": "w naprawie",
                                                 "inspection_due": (today + timedelta(days=5)).isoformat(), "note": "pompa"})
    assert r.status_code == 200, r.text
    a.post("/api/readiness/vehicles", json={"unit_id": "psp-1", "type": "GBA", "mark": "301[G]22",
                                             "inspection_due": (today - timedelta(days=2)).isoformat(), "kits": ["R1"]})
    assert a.post("/api/readiness/vehicles", json={"unit_id": "psp-1", "type": "XYZ"}).status_code == 400
    assert a.post("/api/readiness/vehicles", json={"unit_id": "psp-1", "type": "GBA", "state": "zepsuty"}).status_code == 400
    assert obs.post("/api/readiness/vehicles", json={"unit_id": "psp-1", "type": "GBA"}).status_code == 403
    assert krk.post("/api/readiness/vehicles", json={"unit_id": "psp-1", "type": "GBA"}).status_code == 403   # spoza obszaru
    near = a.get(f"/api/live/nearest?lat={KOSCIERZYNA[0]}&lon={KOSCIERZYNA[1]}").json()
    assert next(u for u in near if u["id"] == "psp-1")["equipment"]["GBA"] == 1
    # obsada zmiany: 4 osoby zamiast rejestru, walidacja liczb
    assert a.post("/api/readiness/shift", json={"unit_id": "psp-1", "shift": "II", "staff": 4, "kpp": 6}).status_code == 400
    assert a.post("/api/readiness/shift", json={"unit_id": "psp-1", "shift": "IV", "staff": 4}).status_code == 400
    assert a.post("/api/readiness/shift", json={"unit_id": "psp-1", "shift": "II", "staff": 4, "kpp": 2, "drivers": 2}).status_code == 200
    a.post("/api/readiness/shift", json={"unit_id": "osp-3", "shift": "dzień", "ready": False, "note": "brak kierowcy"})
    inc = _new(a, kind="mz_drogowe")
    a.post(f"/api/live/incidents/{inc['id']}/dispatch", json={"unit_id": "psp-1"})
    d = _disp(a, inc["id"], "psp-1")
    assert d["staff"] == 4 and d["equipment"]["GBA"] == 1
    # podsumowanie obszaru
    s = a.get("/api/readiness/summary?area=kppsp:1331913").json()
    assert s["vehicles"]["w naprawie"] == 1 and s["vehicles"]["sprawny"] == 1
    assert [x["mark"] for x in s["due"]] == ["301[G]21"] and [x["mark"] for x in s["overdue"]] == ["301[G]22"]
    osp = next(x for x in s["units"] if x["kind"] == "OSP" and x["ksrg"] is False)
    assert osp["declared"] == 1 and osp["declared_ready"] == 0
    units = a.get("/api/readiness/units?area=kppsp:1331913").json()
    p1 = next(u for u in units if u["id"] == "psp-1")
    assert p1["shift"]["staff"] == 4 and len(p1["vehicles"]) == 2
    # CSV: eksport → zmiana → import
    csv = a.get("/api/readiness/vehicles.csv?area=kppsp:1331913").text
    assert "301[G]21" in csv and csv.splitlines()[0].lstrip("﻿").startswith("id;unit_id;type")
    fixed = csv.lstrip("﻿").replace(";w naprawie;", ";sprawny;")
    r = a.post("/api/readiness/vehicles.csv", content=fixed.encode(), headers={"Content-Type": "text/csv"}).json()
    assert r["imported"] == 2 and not r["errors"]
    assert _disp(a, inc["id"], "psp-1")["equipment"]["GBA"] == 2
    assert {"vehicle_set", "shift_set"} <= {r["action"] for r in db.query_rows("SELECT action FROM audit_log")}


def test_objects_inspections_and_incident(ldb):
    p, a, obs = _client("prew"), _client("dyz"), _client("obs")
    body = {"name": "Szpital Specjalistyczny", "address": "ul. Piechowskiego 36", "lat": KOSCIERZYNA[0] + 0.0003,
            "lon": KOSCIERZYNA[1], "object_code": "103", "floors": 5, "persons": 240, "zl": "ZL II",
            "hydrants": "H1 przy wjeździe od ul. Piechowskiego", "cutoffs": "wyłącznik prądu: rozdzielnia -1",
            "substances": ["1072"], "phones": [{"function": "kierownik zmiany ochrony", "phone": "+48 58 000 00 00"}]}
    assert a.post("/api/objects", json=body).status_code == 403                         # dyżurny tylko czyta
    assert p.post("/api/objects", json={**body, "object_code": "999"}).status_code == 400
    assert p.post("/api/objects", json={**body, "phones": [{"function": "x", "phone": "abc"}]}).status_code == 400
    assert p.post("/api/objects", json={**body, "substances": ["12"]}).status_code == 400
    r = p.post("/api/objects", json=body)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["area_id"].startswith("gmi:") and o["object_label"].startswith("służby zdrowia") and o["status"] == "zweryfikowana"
    assert [x["name"] for x in a.get("/api/objects?area=kppsp:1331913").json()] == ["Szpital Specjalistyczny"]
    assert not a.get("/api/objects?area=woj:12").json()
    # czynność kontrolno-rozpoznawcza z nieprawidłowością → terminy
    today = date.today()
    r = p.post("/api/inspections", json={"object_id": o["id"], "kind": "planowa", "done": today.isoformat(), "status": "przeprowadzona",
                                          "scope": "drogi pożarowe, hydranty", "findings": [{"text": "zastawiona droga pożarowa",
                                                                                              "due": (today + timedelta(days=10)).isoformat()}]})
    assert r.status_code == 200, r.text
    ins = r.json()["inspections"][0]
    p.post("/api/inspections", json={"object_id": o["id"], "kind": "sprawdzająca", "planned": (today + timedelta(days=12)).isoformat(),
                                     "parent_id": ins["id"]})
    dl = a.get("/api/objects/deadlines?area=kppsp:1331913").json()
    assert [f["text"] for f in dl["findings"]] == ["zastawiona droga pożarowa"] and dl["planned"][0]["kind"] == "sprawdzająca"
    bad = {**{k: ins[k] for k in ("kind", "done", "scope")}, "status": "zakończona", "findings": ins["findings"]}
    assert p.post(f"/api/inspections/{ins['id']}", json=bad).status_code == 400            # nieusunięta nieprawidłowość
    ok = {**bad, "findings": [{**ins["findings"][0], "fixed": True}]}
    assert p.post(f"/api/inspections/{ins['id']}", json=ok).status_code == 200
    assert not a.get("/api/objects/deadlines?area=kppsp:1331913").json()["findings"]
    assert obs.post(f"/api/inspections/{ins['id']}", json=ok).status_code == 403
    # zdarzenie przy obiekcie: karta w karcie zdarzenia, kod obiektu → wiersz wytycznych i pkt 8 IzZ
    inc = _new(a, kind="pozar_budynku")
    d = a.get(f"/api/live/incidents/{inc['id']}").json()
    assert d["object"]["name"] == "Szpital Specjalistyczny" and d["object"]["distance_m"] < 75
    assert d["ewid"]["auto"]["object_code"] == "103" and d["ewid"]["auto"]["floors"] == 5
    assert d["wym"]["row"] and d["wym"]["row"]["tab"] == "P"
    rep = a.get(f"/api/live/incidents/{inc['id']}/report").json()
    assert rep["values"]["p8_kod"].startswith("103")
    # karta do weryfikacji nie steruje dysponowaniem
    p.post(f"/api/objects/{o['id']}", json={"status": "do weryfikacji"})
    assert "object_code" not in a.get(f"/api/live/incidents/{inc['id']}").json()["ewid"]["auto"]
    assert p.delete(f"/api/objects/{o['id']}").json() == {"ok": True}
    assert "object" not in a.get(f"/api/live/incidents/{inc['id']}").json()


def test_daily_summary(ldb):
    a = _client("dyz")
    i1 = _new(a, kind="mz_drogowe")["id"]
    a.post(f"/api/live/incidents/{i1}/dispatch", json={"unit_id": "psp-1"})
    a.post(f"/api/live/incidents/{i1}/units/psp-1", json={"stage": "na miejscu"})
    a.post(f"/api/live/incidents/{i1}/casualties", json={"color": "czarny", "age": 50})
    a.post(f"/api/live/incidents/{i1}/casualties", json={"color": "żółty", "age": 8, "outcome": "zrm", "evacuated": True})
    i2 = _new(a, kind="pozar_budynku")["id"]
    a.post(f"/api/live/incidents/{i2}/dispatch", json={"unit_id": "osp-2"})
    s = a.get("/api/daily?area=kppsp:1331913&mode=real&zastepy=1").json()
    assert s["total"] == 2 and s["by_category"] == {"MZ": 1, "P": 1}
    assert s["casualties"]["smiertelni"] == 1 and s["casualties"]["ranni"] == 1 and s["casualties"]["ranni_dzieci"] == 1
    up = {x["id"]: x["why"] for x in s["report_up"]}
    assert "ofiara śmiertelna" in up[i1] and "ewakuacja" in up[i1] and any("zastęp" in w for w in up[i2])
    assert s["arrivals"] and s["arrivals"][0]["n"] == 1 and sum(s["by_hour"]) == 2
    assert a.get("/api/daily?area=kppsp:1331913&mode=exercise").json()["total"] == 0
    assert a.get("/api/daily?days=40").status_code == 400
