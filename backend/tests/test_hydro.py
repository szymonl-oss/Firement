"""Sieć wodna z BDOT10k: parsowanie rzek, kanałów i wód (z wyspami), progi przybliżenia, kafle MVT czytelne dla GDAL."""
from __future__ import annotations

import gzip

import pytest

from pozoga.ingest import hydro as H

RING = "470000 720000 470000 721000 471000 721000 471000 720000 470000 720000"
HOLE = "470400 720400 470600 720400 470600 720600 470400 720600 470400 720400"
XML = f"""<root>
<ot:OT_SWRS_L gml:id="a"><ot:lokalnyId>r1</ot:lokalnyId><ot:szerokosc uom="m">14.0</ot:szerokosc><ot:nazwa>Łeba</ot:nazwa>
 <ot:geometria><gml:Curve><gml:segments><gml:LineStringSegment><gml:posList>469000 719000 472000 722000</gml:posList>
 </gml:LineStringSegment></gml:segments></gml:Curve></ot:geometria><ot:rodzaj>rzeka</ot:rodzaj><ot:identyfikatorMPHP>476</ot:identyfikatorMPHP></ot:OT_SWRS_L>
<ot:OT_SWRS_L gml:id="b"><ot:lokalnyId>s1</ot:lokalnyId><ot:geometria><gml:Curve><gml:segments><gml:LineStringSegment>
 <gml:posList>470100 720100 470200 720300</gml:posList></gml:LineStringSegment></gml:segments></gml:Curve></ot:geometria>
 <ot:rodzaj>strumień, potok lub struga</ot:rodzaj></ot:OT_SWRS_L>
<ot:OT_SWKN_L gml:id="c"><ot:lokalnyId>k1</ot:lokalnyId><ot:kategoriaIstnienia>eksploatowany</ot:kategoriaIstnienia><ot:nazwa>Kanał Reda</ot:nazwa>
 <ot:geometria><gml:Curve><gml:segments><gml:LineStringSegment><gml:posList>470000 720500 471000 720500</gml:posList>
 </gml:LineStringSegment></gml:segments></gml:Curve></ot:geometria></ot:OT_SWKN_L>
<ot:OT_PTWP_A gml:id="d"><ot:lokalnyId>w1</ot:lokalnyId><ot:nazwa>Jezioro Testowe</ot:nazwa><ot:geometria><gml:Polygon>
 <gml:exterior><gml:LinearRing><gml:posList>{RING}</gml:posList></gml:LinearRing></gml:exterior>
 <gml:interior><gml:LinearRing><gml:posList>{HOLE}</gml:posList></gml:LinearRing></gml:interior>
 </gml:Polygon></ot:geometria><ot:rodzaj>woda stojąca</ot:rodzaj></ot:OT_PTWP_A>
</root>"""


def test_parse(tmp_path):
    p = tmp_path / "2215_HYDRO.xml.gz"
    with gzip.open(p, "wt", encoding="utf-8") as f:
        f.write(XML)
    lines, areas = H.parse(p)
    by = {r["id"]: r for r in lines}
    assert by["r1"]["k"] == "rzeka" and by["r1"]["n"] == "Łeba" and by["r1"]["s"] == 14.0 and by["r1"]["mphp"] == "476"
    assert by["s1"]["k"] == "strumien" and by["k1"]["k"] == "kanal"
    (a,) = areas
    assert a["r"] == "s" and a["n"] == "Jezioro Testowe"
    assert a["geom"].area == pytest.approx(1e6 - 4e4)          # wyspa wycięta


def test_minzoom():
    assert H.area_minzoom("s", 500) == 5 and H.area_minzoom("s", 50) == 8 and H.area_minzoom("s", 0.2) == 11
    assert H.area_minzoom("m", 0.1) == 5
    assert H.line_minzoom("rzeka", 60, 1) == 5 and H.line_minzoom("rzeka", None, 1) == 9
    assert H.line_minzoom("strumien", None, 9) == 10 and H.line_minzoom("kanal", 16, 1) == 9


def test_tiles_decode(tmp_path, monkeypatch):
    pyogrio = pytest.importorskip("pyogrio")
    import geopandas as gpd
    from shapely import LineString, Polygon
    monkeypatch.setattr(H, "OUT_LINES", tmp_path / "l.parquet")
    monkeypatch.setattr(H, "OUT_AREAS", tmp_path / "a.parquet")
    monkeypatch.setattr(H, "STATS", tmp_path / "s.json")
    gpd.GeoDataFrame([{"id": "r1", "k": "rzeka", "n": "Łeba", "s": 50.0, "mphp": None, "km": 4.2,
                       "geom": LineString([(469000, 719000), (472000, 722000)])}], geometry="geom", crs=2180).to_parquet(H.OUT_LINES)
    ring = [(470000, 720000), (470000, 721000), (471000, 721000), (471000, 720000)]
    hole = [(470400, 720400), (470600, 720400), (470600, 720600), (470400, 720600)]
    gpd.GeoDataFrame([{"id": "w1", "r": "s", "n": "Jezioro Testowe", "ha": 400.0, "geom": Polygon(ring, [hole])}],
                     geometry="geom", crs=2180).to_parquet(H.OUT_AREAS)
    st = H.tiles(tmp_path / "t", 5, 11)
    assert st["tiles"] >= 7
    tile = next((tmp_path / "t" / "11").rglob("*.pbf"))
    layers = {n for n, _ in pyogrio.list_layers(str(tile))}
    assert {"woda", "cieki", "woda_n"} <= layers
    w = pyogrio.read_dataframe(str(tile), layer="woda")
    assert w.n.iloc[0] == "Jezioro Testowe" and w.geometry.iloc[0].is_valid
    assert len(w.geometry.iloc[0].geoms[0].interiors) == 1 if w.geometry.iloc[0].geom_type == "MultiPolygon" \
        else len(w.geometry.iloc[0].interiors) == 1
    c = pyogrio.read_dataframe(str(tile), layer="cieki")
    assert c.k.iloc[0] == "rzeka" and c.n.iloc[0] == "Łeba"


def test_merge_named_lake_parts_and_skip_territorial_sea():
    import geopandas as gpd
    from shapely.geometry import box
    from pozoga.ingest.hydro import merge_named
    a = gpd.GeoDataFrame({
        "id": ["a", "b", "c", "d", "e"], "r": ["s", "s", "s", "m", "m"],
        "n": ["Śniardwy", "Śniardwy", "Śniardwy", "Morze Bałtyckie", "Zalew Wiślany"], "teryt": ["2801"] * 5,
        "geom": [box(0, 0, 10, 10), box(10, 0, 20, 10), box(100, 100, 110, 110), box(0, 50, 50, 60), box(0, 70, 5, 75)]},
        geometry="geom", crs=2180)
    out = merge_named(a)
    sn = out[out.n == "Śniardwy"]
    assert len(sn) == 2                                   # dwa stykające się kawałki → jeden; odległy zostaje osobno
    assert sorted(round(g.area) for g in sn.geom) == [100, 200]
    assert "Morze Bałtyckie" not in set(out.n) and "Zalew Wiślany" in set(out.n)
    assert out.id.is_unique
