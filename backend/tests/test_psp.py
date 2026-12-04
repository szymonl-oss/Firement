"""Słownik PSP i wielkość zdarzenia wg „Zasad ewidencjonowania zdarzeń w SWD PSP” (2024): przypadki graniczne,
pierwszeństwo kryteriów, MZ/M i MZ/GlK, walidacja rodzaju, zgodność kopii słownika w przeglądarce."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pozoga import psp_dict as P


@pytest.mark.parametrize("params,cls", [
    ({"area_m2": 70}, "P/M"), ({"area_m2": 70.5}, "P/Ś"), ({"area_m2": 71}, "P/Ś"), ({"area_m2": 300}, "P/Ś"),
    ({"area_m2": 301}, "P/D"), ({"area_m2": 1000}, "P/D"), ({"area_m2": 1001}, "P/BD"),
    ({"volume_m3": 350}, "P/M"), ({"volume_m3": 351}, "P/Ś"), ({"volume_m3": 5001}, "P/BD"),
    ({"area_ha": 1}, "P/M"), ({"area_ha": 1.01}, "P/Ś"), ({"area_ha": 10}, "P/Ś"), ({"area_ha": 10.5}, "P/D"),
    ({"area_ha": 100.1}, "P/BD"),
    ({"streams": 4}, "P/M"), ({"streams": 5}, "P/Ś"), ({"streams": 12}, "P/Ś"), ({"streams": 13}, "P/D"), ({"streams": 37}, "P/BD"),
    ({"area_m2": 50, "volume_m3": 400}, "P/Ś"),          # wystarczy przekroczenie jednego parametru
    ({"area_m2": 50, "streams": 20}, "P/M"),             # prądy tylko, gdy kryteriów powierzchni nie da się zastosować
])
def test_fire_size(params, cls):
    assert P.size_class("P", params)["class"] == cls


@pytest.mark.parametrize("params,cls", [
    ({"zastepy": 1}, "MZ/L"), ({"zastepy": 4}, "MZ/L"), ({"zastepy": 5}, "MZ/Ś"), ({"zastepy": 12}, "MZ/Ś"), ({"zastepy": 13}, "MZ/D"),
    ({"fatalities": 1}, "MZ/L"), ({"fatalities": 2}, "MZ/Ś"), ({"fatalities": 3}, "MZ/Ś"), ({"fatalities": 4}, "MZ/D"),
    ({"zrm": 3}, "MZ/L"), ({"zrm": 4}, "MZ/Ś"), ({"zrm": 10}, "MZ/Ś"), ({"zrm": 11}, "MZ/D"),
    ({"zastepy": 2, "sgr": 1}, "MZ/Ś"), ({"zastepy": 3, "zrm": 5}, "MZ/Ś"),
    ({"zastepy": 30, "battalion": True}, "MZ/GlK"),
    ({"zastepy": 6, "limited": True}, "MZ/M"),           # MZ/M: o klasie decyduje zakres działań, nie liczba zastępów
    ({"zastepy": 2, "limited": True, "fatalities": 1}, "MZ/L"),
])
def test_mz_size(params, cls):
    assert P.size_class("MZ", params)["class"] == cls


def test_size_explains_and_af():
    s = P.size_class("P", {"streams": 9})
    assert s["why"] == "9 prądów gaśniczych jednocześnie (5–12)" and s["label"] == "średni"
    assert P.size_class("MZ", {"zastepy": 6, "zrm": 2})["why"].startswith("6 zastępów")
    assert P.size_class("AF", {"zastepy": 3}) is None and P.size_class("P", {}) is None


def test_validate_and_defaults():
    P.validate("AF", af_type="dobra_wiara")
    with pytest.raises(ValueError, match="podtypu"):
        P.validate("AF")
    with pytest.raises(ValueError):
        P.validate("P", mz_types=["a"])
    with pytest.raises(ValueError):
        P.validate("MZ", subtype="99")
    with pytest.raises(ValueError):
        P.validate("MZ", object_code="999")
    d = P.defaults("mz_drogowe")
    assert d["category"] == "MZ" and d["mz_types"] == ["k"]
    assert P.defaults("poszukiwania")["object_code"] == "818" and P.defaults("nieznany")["category"] == "MZ"
    assert P.label("MZ", "20", ["k", "j"]) == "MZ · Wypadek · w transporcie drogowym, medyczne"


def test_dictionary_complete_and_shared():
    d = P.D()
    assert len(d["dzialania"]) == 44 and len(d["sprzet"]) == 31 and len(d["miejsce"]) == 11
    assert len(d["przyczyny"]["P"]) == 37 and len(d["przyczyny"]["MZ"]) == 38 and len(d["rodzaje_mz"]) == 14
    assert len(d["podrodzaje"]["P"]) == 12 and len(d["podrodzaje"]["MZ"]) == 22
    from pozoga import live
    assert set(d["rodzaje_live"]) == set(live.KINDS)
    web = Path(__file__).resolve().parents[2] / "web" / "src" / "live" / "data" / "psp_slownik.json"
    assert json.loads(web.read_text(encoding="utf-8")) == d, "skopiuj backend/pozoga/data/psp_slownik.json do web/src/live/data/"


@pytest.mark.parametrize("n,word", [(1, "osoba"), (2, "osoby"), (4, "osoby"), (5, "osób"), (12, "osób"), (14, "osób"),
                                    (22, "osoby"), (25, "osób"), (2.5, "osoby")])
def test_plural(n, word):
    from pozoga.psp_dict import plural
    assert plural(n, ("osoba", "osoby", "osób")) == word
