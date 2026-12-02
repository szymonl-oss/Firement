"""Analityk w pętli: uwagi do incydentów zmieniają dane wejściowe platformy.

Etykiety:
  industrial      — źródło przemysłowe/statyczne: komórki r8 wykryć trafiają do maski (static_source,
                    source='analyst'), wykrycia są odfiltrowane teraz i w przyszłości, incydent znika.
  not_fire        — fałszywy alarm jednorazowy (np. odbicie, pochodnia): wykrycia wyłączone (excluded),
                    maska komórki bez zmian.
  confirmed_fire  — potwierdzony pożar (np. z meldunku PSP): etykieta zostaje przy incydencie
                    (dane prawdy do walidacji modelu).
  landcover       — korekta klasy terenu incydentu.

Uwagi są przypięte do wykryć (hotspot.id i komórek r8), a nie do id incydentu, bo incydenty
bieżącego roku są przebudowywane co 30 minut. Po każdej przebudowie apply_* nakłada je ponownie.
"""
from __future__ import annotations

import logging

import h3

from .. import db

log = logging.getLogger(__name__)
LABELS = {
    "industrial": "źródło przemysłowe (do maski)",
    "not_fire": "fałszywy alarm",
    "confirmed_fire": "potwierdzony pożar",
    "landcover": "korekta klasy terenu",
}
LANDCOVERS = ("las", "las/mozaika", "łąki/nieużytki", "uprawy", "mozaika rolna", "torfowisko/mokradło", "zabudowa")


def _cell_wkt(cell: str) -> str:
    ring = [(lon, lat) for lat, lon in h3.cell_to_boundary(cell)]
    ring.append(ring[0])
    return "POLYGON((" + ",".join(f"{x} {y}" for x, y in ring) + "))"


def submit(object_type: str, object_id: str, label: str, comment: str | None = None,
           landcover: str | None = None, author: str | None = None) -> dict:
    if label not in LABELS:
        raise ValueError(f"nieznana etykieta: {label}")
    if label == "landcover" and landcover not in LANDCOVERS:
        raise ValueError("podaj poprawną klasę terenu")
    if object_type == "incident":
        hs = db.query_rows("SELECT id, h3_r8 FROM hotspot WHERE incident_id = %s", (int(object_id),))
    elif object_type == "grid_cell":
        if label not in ("industrial", "not_fire"):
            raise ValueError("dla komórki dostępne są etykiety industrial i not_fire")
        hs = db.query_rows("SELECT id, h3_r8 FROM hotspot WHERE h3_r6 = %s AND NOT is_static AND acq_date >= current_date - 365",
                           (object_id,))
    else:
        raise ValueError("uwagi można zgłaszać do incydentów i komórek")
    if not hs:
        raise LookupError("brak wykryć powiązanych z obiektem")
    ids = [r["id"] for r in hs]
    cells = sorted({r["h3_r8"] for r in hs if r["h3_r8"]})
    row = db.query_rows("""INSERT INTO feedback (object_type, object_id, label, landcover, comment, author, hotspot_ids, h3_r8)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, created_at""",
                        (object_type, str(object_id), label, landcover, comment, author, ids, cells))[0]
    effect = apply_one(row["id"])
    db.log_job("feedback", len(ids), message=f"{label} {object_type}:{object_id}")
    return {"id": row["id"], "label": label, "hotspots": len(ids), "cells_r8": len(cells), "effect": effect}


def revoke(fid: int) -> dict:
    fb = db.query_rows("SELECT * FROM feedback WHERE id = %s AND revoked_at IS NULL", (fid,))
    if not fb:
        raise LookupError("brak aktywnej uwagi")
    f = fb[0]
    db.execute("UPDATE feedback SET revoked_at = now() WHERE id = %s", (fid,))
    if f["label"] == "industrial":
        db.execute("DELETE FROM static_source WHERE source = 'analyst' AND h3_r8 = ANY(%s)", (f["h3_r8"],))
        db.execute("""UPDATE hotspot h SET is_static = (h.firms_type = 2 OR EXISTS
                        (SELECT 1 FROM static_source s WHERE s.h3_r8 = h.h3_r8)) WHERE h.h3_r8 = ANY(%s)""", (f["h3_r8"],))
    elif f["label"] == "not_fire":
        db.execute("UPDATE hotspot SET excluded = false WHERE id = ANY(%s)", (f["hotspot_ids"],))
    else:  # etykiety przy incydencie: przywróć stan z modelu, potem nałóż pozostałe aktywne uwagi
        db.execute("""UPDATE incident SET landcover = COALESCE(landcover_model, landcover), landcover_model = NULL,
                      analyst_label = NULL WHERE id IN (SELECT incident_id FROM hotspot WHERE id = ANY(%s))""",
                   (f["hotspot_ids"],))
        apply_incident_feedback()
        return {"id": fid, "revoked": True}
    _rebuild_years(f["hotspot_ids"])
    return {"id": fid, "revoked": True}


def apply_one(fid: int) -> str:
    f = db.query_rows("SELECT * FROM feedback WHERE id = %s", (fid,))[0]
    if f["label"] == "industrial":
        apply_mask_feedback([fid])
        _rebuild_years(f["hotspot_ids"])
        return f"{len(f['h3_r8'])} komórek dodano do maski źródeł statycznych"
    if f["label"] == "not_fire":
        db.execute("UPDATE hotspot SET excluded = true WHERE id = ANY(%s)", (f["hotspot_ids"],))
        _rebuild_years(f["hotspot_ids"])
        return f"{len(f['hotspot_ids'])} wykryć wyłączono z analizy"
    _label_incidents([f])
    return "etykieta zapisana przy incydencie"


def _rebuild_years(hotspot_ids: list[int]) -> None:
    from ..analytics import incidents
    from ..ontology import links
    years = [int(r["y"]) for r in db.query_rows(
        "SELECT DISTINCT extract(year FROM acq_date) y FROM hotspot WHERE id = ANY(%s)", (hotspot_ids,))]
    if years:
        incidents.build(years)
        for y in years:
            links.build(y)


def apply_mask_feedback(ids: list[int] | None = None) -> int:
    """Wstawia komórki z uwag 'industrial' do maski i oznacza ich wykrycia jako statyczne."""
    q = "SELECT id, h3_r8 FROM feedback WHERE label = 'industrial' AND revoked_at IS NULL"
    rows = db.query_rows(q + (" AND id = ANY(%s)" if ids else ""), (ids,) if ids else None)
    cells = sorted({c for r in rows for c in r["h3_r8"]})
    for c in cells:
        db.execute("""INSERT INTO static_source (h3_r8, reason, source, geom)
                      VALUES (%s, 'uwaga analityka', 'analyst', ST_GeomFromText(%s, 4326))
                      ON CONFLICT (h3_r8) DO UPDATE SET source = 'analyst', reason = 'uwaga analityka'""",
                   (c, _cell_wkt(c)))
    if cells:
        db.execute("UPDATE hotspot SET is_static = true WHERE h3_r8 = ANY(%s)", (cells,))
    db.execute("""UPDATE hotspot SET excluded = true WHERE id IN (
                    SELECT unnest(hotspot_ids) FROM feedback WHERE label = 'not_fire' AND revoked_at IS NULL)""")
    return len(cells)


def _label_incidents(rows: list[dict]) -> None:
    for f in rows:
        inc = db.query_rows("SELECT DISTINCT incident_id FROM hotspot WHERE id = ANY(%s) AND incident_id IS NOT NULL",
                            (f["hotspot_ids"],))
        for r in inc:
            if f["label"] == "landcover":
                db.execute("""UPDATE incident SET landcover_model = COALESCE(landcover_model, landcover), landcover = %s,
                              analyst_label = COALESCE(analyst_label, 'landcover') WHERE id = %s""",
                           (f["landcover"], r["incident_id"]))
            else:
                db.execute("UPDATE incident SET analyst_label = %s WHERE id = %s", (f["label"], r["incident_id"]))


def apply_incident_feedback(year: int | None = None) -> None:
    """Po przebudowie incydentów: ponownie nałóż etykiety confirmed_fire i korekty terenu."""
    rows = db.query_rows("""SELECT * FROM feedback WHERE label IN ('confirmed_fire','landcover') AND revoked_at IS NULL""")
    _label_incidents(rows)


def history(object_type: str | None = None, object_id: str | None = None, limit: int = 50) -> list[dict]:
    where, p = ["true"], []
    if object_type == "incident" and object_id:
        where.append("hotspot_ids && (SELECT coalesce(array_agg(id), '{}') FROM hotspot WHERE incident_id = %s)")
        p.append(int(object_id))
    elif object_type and object_id:
        where.append("object_type = %s AND object_id = %s")
        p += [object_type, object_id]
    rows = db.query_rows(f"""SELECT id, object_type, object_id, label, landcover, comment, author, created_at, revoked_at,
                                    cardinality(hotspot_ids) n_hotspots, cardinality(h3_r8) n_cells
                             FROM feedback WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT %s""", (*p, limit))
    for r in rows:
        r["label_name"] = LABELS.get(r["label"], r["label"])
        r["created_at"] = r["created_at"].isoformat()
        r["revoked_at"] = r["revoked_at"].isoformat() if r["revoked_at"] else None
    return rows
