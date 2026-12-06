"""Rejestry NID i SIO: odczyt, rodzaje obiektów, łączenie placówek pod adresem, geokodowanie z filtrem TERYT."""
import pandas as pd

from pozoga.ingest import rejestry as R

NID_COLS = ["INSPIRE_ID", "NAZWA", "FUNKCJA", "MATERIAL_BUDOWY", "CHRONOLOGIA", "WYKAZ_DOKUMENTOW", "LINK",
            "WOJEWODZTWO", "POWIAT", "MIEJSCOWOSC", "ULICA", "NR_ADRESOWY"]


def _nid(tmp_path, monkeypatch):
    rows = [
        ["PL.1.a", "kościół par. pw. św. Jana", "sakralna", "drewniane", "XVIII w.", "A-1", "", "pomorskie", "kartuski", "Sianowo", "", "12"],
        ["PL.1.b", "dwór", "mieszkalna", "murowane", "XIX w.", "A-2", "", "pomorskie", "kartuski", "Kartuzy", "Dworcowa", "3"],
        ["PL.1.c", "park dworski", "park", "", "XIX w.", "A-3", "", "pomorskie", "kartuski", "Kartuzy", "", ""],
        ["PL.1.d", "kościół", "sakralna", "murowane", "XV w.", "A-4", "", "pomorskie", "kartuski", "Żukowo", "", "1"],
        ["PL.1.f", "kościół parafialny pw. Świętego Krzyża", "kościół", "drewniane", "XVII w.", "A-6", "", "pomorskie", "kartuski", "Mirachowo", "", "5"],
        ["PL.1.g", "cmentarz przykościelny", "cmentarz rzymskokatolicki", "", "", "A-7", "", "pomorskie", "kartuski", "Mirachowo", "", ""],
        ["PL.9.e", "kościół", "sakralna", "drewniane", "XVII w.", "A-5", "", "małopolskie", "nowotarski", "Dębno", "", "1"],
    ]
    p = tmp_path / "nid.csv"
    pd.DataFrame(rows, columns=NID_COLS).to_csv(p, sep=";", index=False, encoding="cp1250")
    monkeypatch.setattr(R.db, "query_rows", lambda *a, **k: [{"code": "2205", "name": "powiat kartuski"}])
    return R.read_nid(p, "22")


def test_nid_rodzaje_i_filtr(tmp_path, monkeypatch):
    df = _nid(tmp_path, monkeypatch).set_index("rid")
    assert "nid:PL.1.c" not in df.index            # park — nie budynek
    assert "nid:PL.9.e" not in df.index            # inne województwo
    assert df.loc["nid:PL.1.a", "kind"] == "drewniany_obiekt_sakralny"
    assert df.loc["nid:PL.1.d", "kind"] == "zabytek"   # murowany kościół — zabytek, nie „drewniany”
    assert df.loc["nid:PL.1.b", "kind"] == "zabytek"
    # wezwanie „Świętego Krzyża” w nazwie nie czyni kościoła krzyżem przydrożnym; cmentarz (funkcja) — pominięty
    assert df.loc["nid:PL.1.f", "kind"] == "drewniany_obiekt_sakralny" and "nid:PL.1.g" not in df.index
    assert set(df.teryt) == {"2205"}               # powiat z PRG → filtr wyników geokodowania
    a = df.loc["nid:PL.1.a", "attrs"]
    assert a["drewniany"] is True and a["rejestr"] == "A-1" and "NID" in a["source"] and a["pobrano"]


def test_sio_laczy_placowki_pod_adresem_i_pomija_doroslych(tmp_path):
    cols = ["idTerytWojewodztwo", "idTerytGmina", "Rodzaj szkoły/placówki", "Typ podmiotu", "Kategoria uczniów",
            "Ulica", "Miejscowość", "Numer domu", "Kod pocztowy", "ucz_ogolem", "Nazwa placówki", "RSPO"]
    rows = [
        ["22", "2205011", "szkoła", "Szkoła podstawowa", "Dzieci lub młodzież", "ul. Szkolna", "Sianowo", "2", "83-300", "120", "SZKOŁA PODSTAWOWA W SIANOWIE", "100"],
        ["22", "2205011", "szkoła", "Liceum ogólnokształcące", "Dzieci lub młodzież", "ul. Szkolna", "Sianowo", "2", "83-300", "80", "Liceum w Sianowie", "101"],
        ["22", "2205011", "jednostka złożona", "Zespół szkół", "", "ul. Szkolna", "Sianowo", "2", "83-300", "200", "Zespół", "99"],
        ["22", "2205011", "szkoła", "Liceum ogólnokształcące", "Dorośli", "ul. Szkolna", "Sianowo", "2", "83-300", "30", "LO dla dorosłych", "102"],
        ["22", "2205011", "placówka", "Przedszkole", "Dzieci lub młodzież", "Leśna", "Sianowo", "5", "83-300", "40", "Przedszkole", "103"],
        ["22", "2205011", "placówka", "Specjalny Ośrodek Szkolno-Wychowawczy", "Dzieci lub młodzież", "", "Sianowo", "7", "83-300", "", "SOSW", "104"],
        ["24", "2401011", "szkoła", "Szkoła podstawowa", "Dzieci lub młodzież", "", "Gdzieś", "1", "40-000", "10", "SP", "105"],
    ]
    p = tmp_path / "sio.xlsx"
    pd.DataFrame(rows, columns=cols).to_excel(p, index=False)
    df = R.read_sio(p, "22").set_index("rid")
    assert set(df.kind) == {"szkola", "przedszkole", "placowka_opiekuncza"}
    s = df.loc["sio:szkola:100"]
    # SP + LO pod jednym adresem → jeden obiekt; zespół (jednostka złożona) i LO dla dorosłych pominięte
    assert s["attrs"]["uczniowie"] == 200 and s["attrs"]["rspo"] == ["100", "101"] and s.street == "Szkolna"
    assert s.teryt == "220501" and s["name"].endswith("(+1)")
    assert df.loc["sio:placowka_opiekuncza:104", "attrs"]["uczniowie"] is None   # brak liczby ≠ zero
    assert not any(t.startswith("24") for t in df.teryt)


def _fake_uug(results):
    return lambda client, q: results.get(q, [])


def test_geokodowanie_odrzuca_wynik_spoza_obszaru(monkeypatch):
    # ta sama nazwa i numer w dwóch gminach — wynik z innej gminy nie może zostać przyjęty
    far = {"x": "620000", "y": "300000", "teryt": "260101", "number": "36", "code": "26-000"}
    near = {"x": "460000", "y": "720000", "teryt": "220501", "number": "36", "code": "83-300"}
    monkeypatch.setattr(R, "_uug", _fake_uug({"Dąbrówka 36": [far, near]}))
    r = R.locate(None, "Dąbrówka", "", "36", "83-300", "220501")
    assert r["acc"] == "adres" and r["teryt"] == "220501" and 53 < r["lat"] < 56
    monkeypatch.setattr(R, "_uug", _fake_uug({"Dąbrówka 36": [far]}))
    assert R.locate(None, "Dąbrówka", "", "36", "83-300", "220501")["acc"] is None


def test_geokodowanie_dokladnosc_jawna(monkeypatch):
    street = {"x": "460000", "y": "720000", "teryt": "220501"}
    monkeypatch.setattr(R, "_uug", _fake_uug({
        "Sianowo, Szkolna 2": [{**street, "number": "4"}],   # inny numer → nie „adres”
        "Sianowo, Szkolna": [street]}))
    assert R.locate(None, "Sianowo", "Szkolna", "2", "", "2205")["acc"] == "ulica"
    # kod pocztowy z wpisu bywa kodem poczty, nie miejscowości: przy TERYT gminy nie odrzuca trafienia
    monkeypatch.setattr(R, "_uug", _fake_uug({"Sianowo, Szkolna 2": [{**street, "number": "2", "code": "84-100"}]}))
    assert R.locate(None, "Sianowo", "Szkolna", "2", "83-300", "220501")["acc"] == "adres"
    # przy samym powiecie kod pocztowy rozstrzyga — niezgodny → nie „adres” (tu brak innych wyników → None)
    assert R.locate(None, "Sianowo", "Szkolna", "2", "83-300", "2205")["acc"] is None
