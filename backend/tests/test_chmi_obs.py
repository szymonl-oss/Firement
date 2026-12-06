"""CHMI (Czechy): parsowanie prawdziwych odpowiedzi opendata.chmi.cz (przycięte do kilku wierszy)."""
import json
from datetime import datetime, timezone
from pathlib import Path

from pozoga.ingest import chmi_obs

FIX = json.loads((Path(__file__).parent / "fixtures" / "chmi_sample.json").read_text())


def test_meta_tylko_pas_przygraniczny():
    st = chmi_obs.parse_meta(FIX["meta1"])
    names = {s["name"] for s in st}
    assert "Liberec" in names and "Orlické Záhoří - vodárna" in names
    assert "Reykjavik" not in names and "Cheb" not in names   # poza pasem granicy z Polską
    s = next(x for x in st if x["name"] == "Liberec")
    assert 50.6 < s["lat"] < 50.9 and 14.9 < s["lon"] < 15.2 and s["alt"] is not None


def test_dane_pola_jednostki_i_czas():
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    v = chmi_obs.parse_data(FIX["data_11406"], now)
    fields = {f for _, f, _, _ in v}
    assert fields <= {"wind", "gust", "wdir", "temp", "rh", "precip10"} and {"wind", "wdir", "temp"} <= fields
    assert all(ts <= now and (now - ts).total_seconds() <= 3 * 3600 for _, _, ts, _ in v)
    assert all(0 <= val <= 360 for _, f, _, val in v if f == "wdir")
    # element spoza listy (Casmax — czas maksimum) nie trafia do pomiarów
    assert not any(f == "Casmax" for _, f, _, _ in v)


def test_stare_i_przyszle_pomijane():
    late = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)   # > 3 h po ostatnim pomiarze
    assert chmi_obs.parse_data(FIX["data_11406"], late) == []
    early = datetime(2026, 12, 6, 11, 0, tzinfo=timezone.utc)  # wszystkie pomiary „z przyszłości”
    assert chmi_obs.parse_data(FIX["data_11406"], early) == []
