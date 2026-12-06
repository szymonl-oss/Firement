"""Eksport dojazdu z modelu dla karty wyjazdowej w demo (delta/reach/{H3 r3}.json) — bez bazy."""
import h3

from pozoga import export_static as X


class _Ex:
    def __init__(self):
        self.files = {}

    def write(self, path, data):
        self.files[path] = data


def test_export_reach_shards(monkeypatch):
    a = h3.latlng_to_cell(50.15, 19.93, 6)          # Kraków
    b = h3.latlng_to_cell(54.35, 18.65, 6)          # Gdańsk — inny shard r3
    rows = {
        "grid": [{"h3": a, "t_psp": 4.66, "t_osp": 7.61, "n_psp_20": 19, "hydrants": 35},
                 {"h3": b, "t_psp": None, "t_osp": 12.0, "n_psp_20": 0, "hydrants": 0}],
        "reach": [{"h3": a, "name": "JRG 1 Kraków", "minutes": 4.81}, {"h3": a, "name": "OSP Zielonki", "minutes": 5.24}],
    }
    monkeypatch.setattr(X.db, "query_rows", lambda sql, *p: rows["grid"] if "FROM grid_cell" in sql else rows["reach"])
    ex = _Ex()
    X.export_reach(ex)
    pa, pb = h3.cell_to_parent(a, X.CELL_SHARD_RES), h3.cell_to_parent(b, X.CELL_SHARD_RES)
    assert set(ex.files) == {f"delta/reach/{pa}.json", f"delta/reach/{pb}.json"}
    sa = ex.files[f"delta/reach/{pa}.json"]
    assert sa["u"] == ["JRG 1 Kraków", "OSP Zielonki"]
    assert sa["c"][a] == [4.7, 7.6, 19, 35, [[0, 4.8], [1, 5.2]]]
    # brak dojazdu PSP zostaje brakiem (null), nie zerem; brak najbliższych → pusta lista
    assert ex.files[f"delta/reach/{pb}.json"]["c"][b] == [None, 12.0, 0, 0, []]


def test_export_reach_no_cells(monkeypatch):
    monkeypatch.setattr(X.db, "query_rows", lambda sql, *p: [])
    ex = _Ex()
    X.export_reach(ex)
    assert ex.files == {}
