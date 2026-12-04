"""Dysponowanie wg ramowych wytycznych (tabele 1 i 2): spisane wiersze (sumy ratowników), dobór wiersza dla zdarzenia,
wymagania z okolicznościami, pokrycie przez zadysponowane zastępy (GCBA zastępuje GBA, nigdy odwrotnie), przypisy OSP,
zgodność kopii pliku w przeglądarce. Bez bazy."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pozoga import dispatch_rules as R


def test_rows_sums_and_ids():
    rows = R.T()["wiersze"]
    assert len(rows) == 83 and len({r["id"] for r in rows}) == len(rows)
    for r in rows:
        total = r["ratownicy"] + sum(d.get("rat", 0) for d in r["dodatkowo"].values())
        assert total == r["ratownicy_max"], r["id"]           # kolumna „standardowo/razem” z tabel
        assert set(r["pojazdy"]) <= set(R.T()["pojazdy"]), r["id"]
        assert set(r["dodatkowo"]) <= set(R.T()["okolicznosci"][r["tab"]]), r["id"]


@pytest.mark.parametrize("rid,veh,resc", [            # próbka przepisana z PDF (pdftotext) — kontrola ręczna
    ("P-2.3", {"GBA": 1, "GCBA": 1}, 7), ("P-2.4-od3", {"GBA": 1, "GCBA": 1, "SD/SH": 1}, 12),
    ("P-6.1-pow1ha", {"GBA": 2, "GCBA": 1}, 12), ("P-8.1", {"GBA": 1}, 4), ("P-3.7", {"GBA": 1, "GCBA": 2, "SD/SH": 1, "SRt": 1}, 12),
    ("MZ-2.2", {"GBA": 1, "SRt": 1}, 7), ("MZ-3.3", {"GBA": 2, "GCBA": 1, "SRt": 1}, 16), ("MZ-7.1", {"GBA": 1}, 3),
    ("MZ-8.1", {"GBA": 1}, 3),
])
def test_sample_rows(rid, veh, resc):
    r = R.row(rid)
    assert r["pojazdy"] == veh and r["ratownicy"] == resc


@pytest.mark.parametrize("kind,cat,params,rid", [
    ("pozar_budynku", "P", {"object_code": "209", "floors": 2}, "P-2.4-do2"),
    ("pozar_budynku", "P", {"object_code": "209", "floors": 3}, "P-2.4-od3"),
    ("pozar_budynku", "P", {"object_code": "209"}, "P-2.4-od3"),          # kondygnacje nieznane → wariant z większymi siłami
    ("pozar_budynku", "P", {"object_code": "103", "floors": 1}, "P-1.3-1k"),
    ("pozar_lasu", "P", {}, "P-6.1-pow1ha"),                              # przypis 6: powierzchnia nieznana → powyżej 1 ha
    ("pozar_lasu", "P", {"area_ha": 1}, "P-6.1-do1ha"),
    ("pozar_lasu", "P", {"area_ha": 1.5}, "P-6.1-pow1ha"),
    ("pozar_budynku", "P", {"object_code": "601", "area_ha": 0.2}, "P-6.1-do1ha"),
    ("mz_drogowe", "MZ", {}, "MZ-2.2"), ("mz_drogowe", "MZ", {"persons": 0}, "MZ-2.1"), ("mz_drogowe", "MZ", {"persons": 3}, "MZ-2.3"),
    ("wichura", "MZ", {}, "MZ-8.1"), ("podtopienie", "MZ", {"persons": 2}, "MZ-8.2"), ("budowlane", "MZ", {}, "MZ-1.2"),
    ("co_gaz", "MZ", {"persons": 5}, "MZ-3.3"), ("cbrne", "MZ", {}, "MZ-5.1"), ("medyczne", "MZ", {}, "MZ-7.1"),
    ("wichura", "MZ", {"row": "MZ-1.3"}, "MZ-1.3"),                       # wybór ręczny ma pierwszeństwo
])
def test_match(kind, cat, params, rid):
    assert R.match(kind, cat, params)["row"]["id"] == rid


@pytest.mark.parametrize("kind,cat,params,hint", [
    ("pozar_budynku", "P", {}, "kod obiektu"), ("poszukiwania", "MZ", {}, "nie obejmuje"), ("mz_drogowe", "AF", {}, "fałszywy"),
])
def test_no_row(kind, cat, params, hint):
    m = R.match(kind, cat, params)
    assert m["row"] is None and hint in m["why"]


def test_requirement_with_circumstances():
    r = R.row("P-2.4-od3")
    q = R.requirement(r, ["dach"])
    assert q["vehicles"] == {"GBA": 1, "GCBA": 2, "SD/SH": 2} and q["rescuers"] == r["ratownicy_max"] and q["circ"] == ["dach"]
    q = R.requirement(R.row("MZ-2.3"), ["woda", "subst", "nieznana"])
    assert "SGRW-N" in q["groups"] and "POM" in q["kits"] and q["circ"] == ["woda", "subst"]
    assert R.requirement(R.row("MZ-4.1"))["groups"] == ["SGRChem"] and R.requirement(R.row("MZ-4.1"))["osp"] is False
    assert "R1" in R.requirement(R.row("MZ-7.1"))["kits"] and R.requirement(R.row("MZ-7.1"))["osp"] == "KPP"


def _u(kind="PSP", staff=6, groups=(), **eq):
    return {"id": f"u{len(eq)}{staff}", "name": "X", "kind": kind, "eq": eq, "staff": staff, "groups": list(groups)}


def test_cover_substitution():
    q = R.requirement(R.row("P-2.3"))                                     # 1 GBA + 1 GCBA, 7 ratowników
    c = R._cover(q, [_u(GCBA=2, staff=8)])
    assert R._ok(c)                                                       # GCBA może zastąpić brakujący GBA
    c = R._cover(q, [_u(GBA=2, staff=8)])
    assert c["missing"] == {"GCBA": 1}                                    # odwrotnie nie
    c = R._cover(R.requirement(R.row("MZ-2.2")), [_u(GBA=1, SCRt=1, staff=4)])
    assert c["missing"] == {} and c["rescuers_missing"] == 3              # SCRt spełnia SRt; za mało ratowników
    c = R._cover(R.requirement(R.row("MZ-2.3"), ["woda"]), [_u(GBA=2, SRt=1, staff=10), _u(groups=["SGRW-N"], staff=5)])
    assert R._ok(c)


def test_osp_rules():
    cb = R.requirement(R.row("MZ-5.1"))
    assert R._osp_violations(cb, [_u(kind="OSP", GBA=1)])
    iz = R.requirement(R.row("MZ-7.1"))
    assert "R1" in R._osp_violations(iz, [_u(kind="OSP", GBA=1)])[0]
    assert "sprawdź" in R._osp_violations(iz, [_u(kind="OSP", GBA=1, R1=1)])[0]
    assert R._osp_violations(R.requirement(R.row("MZ-2.2")), [_u(kind="OSP", GBA=1)]) == []


def test_web_copy_identical():
    web = Path(__file__).resolve().parents[2] / "web" / "src" / "live" / "data" / "dysponowanie.json"
    assert json.loads(web.read_text(encoding="utf-8")) == R.T()
