"""BDOT10k cała Polska: budowle OT_BUZT/OT_BUWT → rodzaje PSP, kategoria wysokości z kondygnacji (§ 8 WT)."""
from __future__ import annotations

import gzip

from pozoga.ingest import bdot


def _feat(layer, lid, rodzaj, info="", pos="470000 720000 470010 720000 470010 720010 470000 720000", stan="eksploatowany"):
    geo = f"<gml:posList>{pos}</gml:posList>" if len(pos.split()) > 2 else f"<gml:pos>{pos}</gml:pos>"
    extra = f"<ot:informacjaDodatkowa>{info}</ot:informacjaDodatkowa>" if info else ""
    return (f"<ot:{layer} gml:id='x'><ot:lokalnyId>{lid}</ot:lokalnyId><ot:kategoriaIstnienia>{stan}</ot:kategoriaIstnienia>"
            f"<ot:rodzaj>{rodzaj}</ot:rodzaj>{extra}<ot:geometria>{geo}</ot:geometria></ot:{layer}>")


def test_kat_wysokosci():
    assert [bdot.kat_wysokosci(f) for f in (None, 0, 1, 4, 5, 9, 10, 18, 19, 40)] == \
        [None, None, "N", "N", "SW", "SW", "W", "W", "WW", "WW"]


def test_parse_buzt_rules(tmp_path):
    feats = [
        _feat("OT_BUZT_A", "a1", "zbiornik", "zbiornik na chlor"),
        _feat("OT_BUZT_A", "a2", "zbiornik", "Zbiornik przeciwpożarowy"),
        _feat("OT_BUZT_A", "a3", "zbiornik", "gaz propan"),
        _feat("OT_BUZT_A", "a4", "zbiornik", "olej napędowy"),
        _feat("OT_BUZT_A", "a5", "zbiornik", ""),                       # bez opisu → pominięty (policzony)
        _feat("OT_BUZT_A", "a6", "silos"),
        _feat("OT_BUWT_P", "p1", "maszt lub wieża telekomunikacyjna", pos="470100 720100"),
        _feat("OT_BUZT_A", "a7", "silos", stan="projektowany"),        # nie istnieje → pominięty
    ]
    p = tmp_path / "1234_BUZT.xml.gz"
    with gzip.open(p, "wt", encoding="utf-8") as f:
        f.write("<root>" + "".join(feats) + "</root>")
    skipped: dict = {}
    rows = {r["id"].split(":")[1]: r for r in bdot.parse_buzt(p, skipped)}
    assert rows["a1"]["kind"] == "zbiornik_chemiczny"
    assert rows["a2"]["kind"] == "zbiornik_ppoz"
    assert rows["a3"]["kind"] == "zbiornik_gazu"
    assert rows["a4"]["kind"] == "zbiornik_paliw"
    assert rows["a6"]["kind"] == "silos"
    assert rows["p1"]["kind"] == "maszt_telekom" and rows["p1"]["layer"] == "OT_BUWT_P"
    assert (rows["p1"]["x"], rows["p1"]["y"]) == (470100.0, 720100.0)
    assert "a5" not in rows and "a7" not in rows and skipped == {"zbiornik": 1}
    # środek obrysu (bez powtórzonego punktu zamykającego)
    assert abs(rows["a6"]["x"] - 470006.667) < 0.01


def test_new_kinds_in_catalog():
    from pozoga.ingest.infra import KINDS
    from pozoga.objects_psp import catalog
    kinds = {r["kind"] for c in catalog()["kategorie"] for r in c["rodzaje"]}
    for k in ("zbiornik_chemiczny", "zbiornik_ppoz", "zbiornik_gazu", "zbiornik_paliw", "silos", "maszt_telekom"):
        assert k in kinds and k in KINDS, k


def test_woj_list_complete():
    assert len(bdot.WOJ) == 16 and len(set(bdot.WOJ)) == 16
