"""Eksport dojazdu z modelu dla karty wyjazdowej w demo (delta/reach/{H3 r3}.json) — bez bazy."""
import h3

from pozoga import export_static as X


class _Ex:
    def __init__(self):
        self.files = {}

    def write(self, path, data):
        self.files[path] = data

    def save(self, url):
        self.files[url] = "saved"


def test_export_reach_shards(monkeypatch):
    a = h3.latlng_to_cell(50.15, 19.93, 6)          # Kraków
    b = h3.latlng_to_cell(54.35, 18.65, 6)          # Gdańsk — inny shard r3
    rows = {
        "grid": [{"h3": a, "t_psp": 4.66, "t_osp": 7.61, "n_psp_20": 19, "hydrants": 35},
                 {"h3": b, "t_psp": None, "t_osp": 12.0, "n_psp_20": 0, "hydrants": 0}],
        "reach": [{"h3": a, "name": "JRG 1 Kraków", "minutes": 4.81, "lat": 50.0612345, "lon": 19.9381234, "kind": "PSP"},
                  {"h3": a, "name": "OSP Zielonki", "minutes": 5.24, "lat": 50.12, "lon": 19.92, "kind": "OSP"}],
    }
    monkeypatch.setattr(X.db, "query_rows", lambda sql, *p: rows["grid"] if "FROM grid_cell" in sql else rows["reach"])
    ex = _Ex()
    X.export_reach(ex)
    pa, pb = h3.cell_to_parent(a, X.CELL_SHARD_RES), h3.cell_to_parent(b, X.CELL_SHARD_RES)
    assert set(ex.files) == {f"delta/reach/{pa}.json", f"delta/reach/{pb}.json", "/api/delta/sor"}
    sa = ex.files[f"delta/reach/{pa}.json"]
    # jednostki ze współrzędnymi i rodzajem (początek trasy w karcie wyjazdowej)
    assert sa["u"] == [["JRG 1 Kraków", 50.06123, 19.93812, "PSP"], ["OSP Zielonki", 50.12, 19.92, "OSP"]]
    assert sa["c"][a] == [4.7, 7.6, 19, 35, [[0, 4.8], [1, 5.2]]]
    # brak dojazdu PSP zostaje brakiem (null), nie zerem; brak najbliższych → pusta lista
    assert ex.files[f"delta/reach/{pb}.json"]["c"][b] == [None, 12.0, 0, 0, []]


def test_export_reach_no_cells(monkeypatch):
    monkeypatch.setattr(X.db, "query_rows", lambda sql, *p: [])
    ex = _Ex()
    X.export_reach(ex)
    assert ex.files == {}


def test_ksrg_by_woj(monkeypatch):
    """Średnio na rok wg rodzaju i rozkład miesięczny pożarów / MZ; złe kody TERYT pomijane."""
    from pozoga import ksrg_hist as K
    rows = [{"teryt6": "120617", "kind": "fire", "m": 4, "n": 50}, {"teryt6": "120617", "kind": "mz", "m": 7, "n": 100},
            {"teryt6": "120617", "kind": "wind", "m": 7, "n": 25}, {"teryt6": "120617", "kind": "inne", "m": 1, "n": 9},
            {"teryt6": "", "kind": "fire", "m": 1, "n": 3}, {"teryt6": "221501", "kind": "fire", "m": 1, "n": 5}]
    monkeypatch.setattr(K.db, "query_rows", lambda sql, p=None: rows)
    r = K.by_woj()
    assert set(r) == {"12", "22"}
    g = r["12"]["g"]["120617"]
    assert g["r"] == {"fire": 10.0, "mz": 20.0, "wind": 5.0}          # 5 lat: 2021–2025
    assert g["mP"][3] == 50 and g["mMZ"][6] == 100 and sum(g["mP"]) == 50
    assert r["12"]["lata"] == [2021, 2025]
