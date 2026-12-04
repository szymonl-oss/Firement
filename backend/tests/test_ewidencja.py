"""Poszkodowani (START, pkt 22–24) i Informacja ze zdarzenia: segregacja, liczniki wg Zasad ewidencjonowania,
odczyt meldunków, walidacja (przyczyna z listy P/MZ, UN 1016 w pożarze, przesyłka → 33), zatwierdzenie. Bez bazy — część."""
from __future__ import annotations

import pytest

from pozoga import casualties as C
from pozoga import ewidencja as E


@pytest.mark.parametrize("ans,color", [
    ({"walks": True}, "zielony"),
    ({"walks": False, "breathes": False, "breathes_after_airway": False}, "czarny"),
    ({"walks": False, "breathes": False, "breathes_after_airway": True}, "czerwony"),
    ({"walks": False, "breathes": True, "rr_over_30": True}, "czerwony"),
    ({"walks": False, "breathes": True, "rr_over_30": False, "perfusion_bad": True}, "czerwony"),
    ({"walks": False, "breathes": True, "rr_over_30": False, "perfusion_bad": False, "obeys": False}, "czerwony"),
    ({"walks": False, "breathes": True, "rr_over_30": False, "perfusion_bad": False, "obeys": True}, "żółty"),
])
def test_start(ans, color):
    assert C.start(**ans)["color"] == color


def test_start_incomplete():
    with pytest.raises(ValueError):
        C.start(False, True)


def _c(code, **kw):
    return {"code": code, "color": None, "person": "inna", "child": False, "age": None, "sex": None, "mdr": False,
            "mdr_ff": False, "evacuated": False, "outcome": "na_miejscu", **kw}


def test_stats_points_22_24():
    rows = [_c("P1", color="czerwony", outcome="zrm", mdr=True, mdr_ff=True, age=40, sex="K"),
            _c("P2", color="żółty", child=True, outcome="zrm", mdr=True, evacuated=True),
            _c("P3", color="czarny", outcome="smierc"),
            _c("P4", color="zielony", person="strazak", outcome="odmowa", mdr=True),
            _c("P5", color="żółty")]
    s = C.stats(rows)
    assert s["p22"] == {"na_terenie": 3, "w_tym_strazacy": 1, "przekazano": 3, "ewakuowano": 1}
    assert s["p23"]["ranni"] == {"ratownicy": 1, "w_tym_strazacy": 1, "inne": 2, "w_tym_dzieci": 1}
    assert s["p23"]["smiertelni"] == {"ratownicy": 0, "w_tym_strazacy": 0, "inne": 1, "w_tym_dzieci": 0}
    assert [x["code"] for x in s["p24"]] == ["P1", "P2", "P3", "P4"] and s["p24"][2]["rodzaj"] == "Ś"
    assert s["to_hand"] == ["P5"] and s["colors"]["żółty"] == 2


def test_clean_rules():
    assert C._clean({"age": 12})["child"] is True
    assert C._clean({"mdr_ff": True})["mdr"] is True
    for bad in ({"color": "fioletowy"}, {"sex": "X"}, {"age": 200}, {"name": "Jan"}, {"outcome": "?"}):
        with pytest.raises(ValueError):
            C._clean(bad)


def test_parse_reports():
    r = E.parse_reports(["KDR: kpt. Jan Kowalski, dowódca JRG. Podano 2 prądy wody i 1 prąd piany, zużyto 3,5 m3 wody.",
                         "Spaleniu uległo 120 m2 poddasza, straty ok. 40 tys. zł, hydrant przy ul. Długiej.",
                         "Las 2,5 ha. KDR mł. bryg. A. Nowak"])
    assert r["p19_prady_wody"] == 2 and r["p19_prady_piany"] == 1 and r["p19_woda_m3"] == 3.5
    assert r["p25_m2"] == 120 and r["p25_ha"] == 2.5 and r["p27_straty"] == 40 and r["p19_hydranty"] is True
    assert r["p31_kdr"] == "mł. bryg. A. Nowak"


def _v(**kw):
    return {"p8_kod": "209", "p29_przyczyna": "34", "p29_opis": "x", "p13_zgloszono": "tel", "p10_zakonczenie": "t",
            "p33_opis": "x", "p31_kdr": "kpt. X", "p25_m2": 10, **kw}


def test_validate():
    inc = {"dispatches_n": 1}
    assert E.validate(inc, {"category": "MZ"}, None, _v()) == ([], [])
    err, _ = E.validate(inc, {"category": "P"}, None, _v(p29_przyczyna="38"))
    assert any("nie jest na liście" in e for e in err)                    # 38 jest tylko na liście MZ
    err, _ = E.validate(inc, {"category": "P"}, None, _v(p29_przyczyna="01", p20_un="1016"))
    assert any("1016" in e for e in err)
    err, _ = E.validate(inc, {"category": "MZ"}, {"row": {"id": "MZ-5.2"}}, _v(p29_przyczyna="34", p20_un="0000"))
    assert any("przyczyna 33" in e for e in err)
    err, _ = E.validate(inc, {"category": "MZ"}, {"row": {"id": "MZ-5.3"}}, _v(p29_przyczyna="33", p20_un="0000"))
    assert any("ładunku" in e for e in err)
    err, warn = E.validate(inc, {"category": "AF"}, None, _v(p29_przyczyna=None, p16_dzialania=["1"]))
    assert not err and any("AF" in w for w in warn)
    err, _ = E.validate(inc, {"category": "MZ"}, None, _v(p13_zgloszono=None, p10_zakonczenie=None, p20_un="12"))
    assert len(err) == 3


def test_coerce():
    assert E._coerce("p16_dzialania", ["1", "10"]) == ["1", "10"]
    assert E._coerce("p27_straty", "1,5") == 1.5
    for k, v in (("p16_dzialania", ["999"]), ("p13_zgloszono", "gołąb"), ("p22", 1), ("p27_straty", -1), ("xx", 1)):
        with pytest.raises(ValueError):
            E._coerce(k, v)


def test_web_copy_identical():
    import json
    from pathlib import Path
    web = Path(__file__).resolve().parents[2] / "web" / "src" / "live" / "data" / "izz_pola.json"
    assert json.loads(web.read_text(encoding="utf-8")) == E.SPEC
    assert {f["k"] for f in E.SPEC["pola"]} >= {"p13_zgloszono", "p29_przyczyna", "p22", "p23", "p24", "p31_kdr"}


def test_kdr_parse_only_names():
    from pozoga.ewidencja import parse_reports
    assert parse_reports(["KDR: kpt. Jan Kowalski. Podano 2 prądy wody."])["p31_kdr"] == "kpt. Jan Kowalski"
    assert parse_reports(["KDR – mł. bryg. Anna Nowak, rozpoznanie zakończone"])["p31_kdr"] == "mł. bryg. Anna Nowak"
    assert "p31_kdr" not in parse_reports(["KDR: autobus na prawym boku w rowie, 12 osób poszkodowanych"])
