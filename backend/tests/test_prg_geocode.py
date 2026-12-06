"""Lokalne geokodowanie rejestrów w punktach adresowych PRG: tylko jednoznaczne trafienie do numeru."""
from __future__ import annotations

import pandas as pd

from pozoga.ingest import prg_adresy as P


def test_norm():
    assert P.norm("ul. Długa") == "dluga"
    assert P.norm("Al. Grunwaldzka") == "grunwaldzka"
    assert P.norm("Łódź") == "lodz"
    assert P.norm(None) == "" and P.norm(float("nan")) == ""
    assert P.norm_num("12 A") == "12a" and P.norm_num("5/7") == "5" and P.norm_num("3 lok. 2") == "3"


def test_match(monkeypatch):
    t = pd.DataFrame({"gmi": ["2215011", "2215011", "2205022", "2205033", "2205033"],
                      "msc": ["kartuzy", "kartuzy", "dabrowka", "dabrowka", "dabrowka"],
                      "ulc": ["dluga", "dluga", "", "", ""], "num": ["1", "2", "36", "36", "36"],
                      "kod": [""] * 5, "x": [1.0, 2.0, 3.0, 4.0, 5.0], "y": [10.0, 20.0, 30.0, 40.0, 50.0]})
    monkeypatch.setattr(P, "_cache", t)
    q = pd.DataFrame({"city": ["Kartuzy", "Kartuzy", "Dąbrówka", "Dąbrówka", "Dąbrówka", "Kartuzy"],
                      "street": ["ul. Długa", "Długa", None, "Dąbrówka", None, "Krótka"],
                      "num": ["2", "1", "36", "36", "36", "1"],
                      "teryt": ["2215", "22", "220502", "220503", "2205", "2215"]}, index=[10, 11, 12, 13, 14, 15])
    m = P.match(q)
    assert m.prg.tolist() == [True, True, True, False, False, False]
    assert (m.loc[10, "x"], m.loc[10, "y"]) == (2.0, 20.0)
    assert m.loc[12, "x"] == 3.0                    # wieś bez ulic, właściwa gmina
    # 13: ulica = nazwa wsi → traktowana jak brak ulicy, ale w gminie 220503 są dwa punkty „36” → niejednoznaczne
    # 14: dwie gminy w powiecie mają „Dąbrówka 36” → bez trafienia; 15: nie ma ulicy w PRG
