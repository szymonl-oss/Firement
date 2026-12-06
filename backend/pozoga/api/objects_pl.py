"""API obiektów PSP dla całej Polski (`psp_object`, objects_merge): punkty województwa per kategoria w zwartym
formacie (z tym, co potrzebne do karty), gęstość w heksagonach H3 r5 (widok kraju), karta i kompletność powiatu.
Ten sam format zapisuje eksport demo (export_static objects_pl) — pliki objects/pl/…"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException

from .. import objects_merge as M
from .ops import _cached

router = APIRouter(prefix="/api/objects/pl")

# zwarte wiersze (demo: ~150 B na obiekt). rodzaj = indeks w meta.rodzaje, zrodla = maska bitowa SRC_BITS
COLS = ["rodzaj", "lat", "lon", "nazwa", "kryt", "zrodla", "identyfikatory", "dane_z", "kat_wys", "kond", "pow_m2",
        "uczniowie", "drewniany", "datowanie", "isok", "t_psp", "hydrant_m", "hydranty_200m", "woda_m", "funkcja", "powiat"]
SRC_BITS = {"OSM": 1, "BDOT10k": 2, "NID": 4, "SIO": 8, "GIOŚ": 16}


def kinds_index() -> list[str]:
    from ..objects_psp import catalog
    return [r["kind"] for c in catalog()["kategorie"] for r in c["rodzaje"]]


DENSITY_RES = 5
WOJ_RE = re.compile(r"^\d{2}$")


def _clip(v, n=70):
    return v[:n] if isinstance(v, str) else v


def woj_rows(woj: str, cat: str) -> dict:
    from ..ingest.bdot import kat_wysokosci
    ki = {k: i for i, k in enumerate(kinds_index())}
    rows = M.db.query_rows("""SELECT id, kind, lat, lon, name, crit, sources, members, attrs, isok, t_psp,
                                     hydrant_m, hydrants_200m, water_m, pow FROM psp_object
                              WHERE woj = %s AND kategoria = %s ORDER BY crit DESC NULLS LAST, id""", (woj, cat))
    out = []
    for r in rows:
        a = r["attrs"] or {}
        mem = r["members"] or []
        dates = [m.get("dane_z") for m in mem if m.get("dane_z")]
        floors = a.get("kondygnacje") or a.get("building:levels")
        try:
            floors = int(float(floors)) if floors not in (None, "") else None
        except ValueError:
            floors = None
        func = a.get("funkcja")
        if func and func.replace(" ", "_") in (r["kind"],):
            func = None
        out.append([ki.get(r["kind"], -1), round(r["lat"], 5), round(r["lon"], 5), _clip(r["name"], 60), r["crit"],
                    sum(SRC_BITS.get(x, 0) for x in (r["sources"] or [])),
                    "|".join(str(m.get("identyfikator")) for m in mem if m.get("zrodlo") != "SIO")[:120] or None,
                    max(dates) if dates else None,
                    a.get("kat_wysokosci") or kat_wysokosci(floors), floors, a.get("pow_zabudowy_m2"),
                    a.get("uczniowie"), 1 if a.get("drewniany") else 0, _clip(a.get("datowanie"), 30), r["isok"] or 0,
                    round(r["t_psp"]) if r["t_psp"] is not None else None, r["hydrant_m"], r["hydrants_200m"], r["water_m"],
                    _clip(func, 40), r["pow"]])
    return {"woj": woj, "kategoria": cat, "cols": COLS, "rows": out}


def density() -> dict:
    import h3
    rows = M.db.query_rows("SELECT h3, kategoria, count(*) n FROM psp_object WHERE h3 IS NOT NULL GROUP BY 1, 2")
    agg: dict[str, dict] = {}
    for r in rows:
        p = h3.cell_to_parent(r["h3"], DENSITY_RES)
        d = agg.setdefault(p, {})
        d[r["kategoria"]] = d.get(r["kategoria"], 0) + r["n"]
    tot = M.db.query_rows("""SELECT woj, kategoria, count(*) n, count(*) FILTER (WHERE confirmed) c
                             FROM psp_object GROUP BY 1, 2""")
    return {"res": DENSITY_RES, "cells": [{"h": k, "c": v} for k, v in agg.items()],
            "woj": [{"woj": r["woj"], "kategoria": r["kategoria"], "n": r["n"], "potwierdzone": r["c"]} for r in tot]}


def meta() -> dict:
    from ..objects_psp import catalog
    wb = M.db.query_rows("""SELECT code woj, name, ST_XMin(geom) x0, ST_YMin(geom) y0, ST_XMax(geom) x1, ST_YMax(geom) y1
                            FROM admin_unit WHERE level = 'woj' ORDER BY 1""")
    tot = M.db.query_rows("""SELECT count(*) n, count(*) FILTER (WHERE confirmed) c, max(m->>'dane_z') d
                             FROM psp_object, LATERAL (SELECT members->0 m) x""")[0]
    src = M.db.query_rows("SELECT u.s zrodlo, count(*) n FROM psp_object, unnest(sources) u(s) GROUP BY 1 ORDER BY 2 DESC")
    return {"woj": [{"woj": r["woj"], "name": r["name"], "bbox": [round(r["x0"], 3), round(r["y0"], 3), round(r["x1"], 3), round(r["y1"], 3)]}
                    for r in wb],
            "kategorie": [{"id": c["id"], "nazwa": c["nazwa"], "kolor": c.get("kolor"), "dlaczego": c.get("dlaczego"),
                           "rodzaje": [{"kind": r["kind"], "nazwa": r.get("nazwa")} for r in c["rodzaje"]]}
                          for c in catalog()["kategorie"]],
            "obiekty": tot["n"], "potwierdzone": tot["c"], "zrodla": src, "cols": COLS, "rodzaje": kinds_index(),
            "src_bits": SRC_BITS,
            "laczenie_m": M.MATCH_M, "hydrant_m": M.HYDRANT_M}


@router.get("/meta")
def objects_meta():
    return _cached("objpl:meta", 3600, meta)


@router.get("/woj/{woj}")
def objects_woj(woj: str, cat: str):
    if not WOJ_RE.match(woj):
        raise HTTPException(400, "woj = kod TERYT województwa (2 cyfry)")
    return _cached(f"objpl:{woj}:{cat}", 3600, lambda: woj_rows(woj, cat))


@router.get("/density")
def objects_density():
    return _cached("objpl:density", 3600, density)


@router.get("/card/{oid:path}")
def objects_card(oid: str):
    c = M.card(oid)
    if not c:
        raise HTTPException(404, "nie ma takiego obiektu")
    return c


@router.get("/coverage/{teryt}")
def objects_coverage(teryt: str):
    if teryt != "pl" and not re.match(r"^\d{4}$", teryt):
        raise HTTPException(400, "teryt = kod powiatu (4 cyfry) albo pl")
    return _cached(f"objpl:cov:{teryt}", 3600, lambda: M.coverage(None if teryt == "pl" else teryt))
