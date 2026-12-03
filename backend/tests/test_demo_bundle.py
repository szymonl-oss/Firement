"""Potok demo: cięcie i składanie paczek z sumami sha256, walidacja eksportu przed publikacją, paczka i wskaźnik."""
from __future__ import annotations

import json
import os
import tarfile
from datetime import date

import pytest

from pozoga import demo_bundle as b


def test_split_join_roundtrip_and_tamper(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "CHUNK", 1000)
    src = tmp_path / "ref.dump"
    src.write_bytes(os.urandom(2500))
    out = tmp_path / "out"
    out.mkdir()
    parts = b._split(src, out)
    assert [p["bytes"] for p in parts] == [1000, 1000, 500]
    entry = {"name": "ref.dump", "sha256": b._sha(src), "parts": parts}
    dest = tmp_path / "dest"
    dest.mkdir()
    assert b._join(out, entry, dest).read_bytes() == src.read_bytes()
    (out / parts[1]["name"]).write_bytes(b"x" * 1000)                    # podmieniona część
    with pytest.raises(ValueError, match="części ref.dump.part001"):
        b._join(out, entry, dest)


def _export(root, issued="2026-12-04", cells=True, n=3000):
    (root / "delta").mkdir(parents=True)
    (root / "team").mkdir()
    (root / "area").mkdir()
    (root / "delta" / "meta.json").write_text(json.dumps({"issued": issued}))
    (root / "delta" / "hazards__k-0.json").write_text(json.dumps([{"h3": "x", "mx": 2, "p": 0.4}] if cells else []))
    for f in ("team/events.json", "area/index.json", "delta/recommendations.json", "meta.json"):
        (root / f).write_text("{}")
    fill = root / "fill"
    fill.mkdir()
    for i in range(n):
        (fill / f"{i}.json").write_text("{}")


def test_validate(tmp_path):
    ok = tmp_path / "ok"
    _export(ok)
    assert b.validate(ok, date(2026, 12, 4)) == []
    errs = b.validate(ok, date(2026, 12, 5))
    assert len(errs) == 1 and "≠ dziś" in errs[0]                       # wczorajsze wydanie — nie publikujemy
    empty = tmp_path / "empty"
    _export(empty, cells=False, n=10)
    errs = b.validate(empty, date(2026, 12, 4))
    assert any("brak komórek" in e for e in errs) and any("za mało plików" in e for e in errs)
    assert b.validate(tmp_path / "none", date(2026, 12, 4))[0].startswith("brak delta/meta.json")


def test_pack_and_pointer(tmp_path):
    d = tmp_path / "data"
    _export(d, n=5)
    tar = tmp_path / "demo-data-2026-12-04.tar.gz"
    info = b.pack(d, tar)
    with tarfile.open(tar) as t:
        names = t.getnames()
    assert "delta/meta.json" in names and not any(n.startswith("/") or ".." in n for n in names)
    ptr = tmp_path / "demo-data.json"
    p = b.pointer(d, tar, "https://github.com/o/r/releases/download/demo-data/demo-data-2026-12-04.tar.gz", ptr)
    assert p["sha256"] == info["sha256"] and p["issued"] == "2026-12-04" and json.loads(ptr.read_text())["bytes"] == info["bytes"]


def test_quantile_maps_fallback(tmp_path, monkeypatch):
    """Szczupła instancja (bez surowych paczek SYNOP): mapy kwantyli z pliku zapisanego przez pełną instancję."""
    from pozoga.delta import impact
    monkeypatch.setattr(impact, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(impact, "_CACHE", {})

    def boom(*a, **k):
        raise RuntimeError("brak archiwum")
    monkeypatch.setattr(impact.db, "query_df", boom)
    assert impact.quantile_maps() == {}
    (tmp_path / "impact_qmap.json").write_text(json.dumps({"gust_max": [[0, 50, 100], [0, 40, 90]]}))
    monkeypatch.setattr(impact, "_CACHE", {})
    m = impact.quantile_maps()
    assert list(m) == ["gust_max"] and m["gust_max"][1].tolist() == [0, 40, 90]
