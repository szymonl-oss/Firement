"""Obiekty ważne dla PSP: katalog kategorii, obiekty w pobliżu (ze źródłem) i jawna kompletność danych.

- `catalog()` — kategorie z `data/obiekty_psp.json` (ludzie, materiały, pożar/wybuch, dziedzictwo, krytyczna, dostęp);
- `near(lat, lon, km, categories)` — obiekty z tabeli `infra` w promieniu, każdy ze źródłem (OSM / BDOT10k / GIOŚ),
  identyfikatorem, datą wyciągu i dokładnością położenia; obiekt potwierdzony w drugim źródle (ten sam rodzaj
  ≤ MATCH_M) ma `potwierdzone`;
- `completeness(bbox | None)` — dla każdego rodzaju: liczba z każdego źródła, liczba budynków BDOT10k z odpowiednikiem w OSM,
  rozbieżność (gdy źródła różnią się o > DIFF_FRAC — założenie) i tekst ostrzeżenia.
Nic nie jest dopowiadane: rodzaj bez danych ma liczbę 0 i dopisek „brak danych w źródłach”.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from . import db

CAT = Path(__file__).parent / "data" / "obiekty_psp.json"
MATCH_M = float(os.environ.get("POZOGA_OBJ_MATCH_M", "150"))     # założenie: ten sam obiekt w dwóch źródłach
DIFF_FRAC = float(os.environ.get("POZOGA_OBJ_DIFF", "0.3"))      # założenie: próg „rozbieżność — do weryfikacji”
NOTE = "OSM nie jest kompletny; brak obiektu na mapie ≠ brak obiektu w terenie."
UNITS = ("BDOT10k liczy budynki (obiekt z kilkoma budynkami = kilka wpisów), OSM — obiekty, RSPO/SIO — adresy placówek "
         "(kilka szkół pod jednym adresem = jeden wpis), NID — wpisy rejestru zabytków; liczby nie są wprost porównywalne.")
CAP = 3000            # górny limit obiektów w jednym zapytaniu (gęste śródmieście); przekroczenie jest zgłaszane


@lru_cache(maxsize=1)
def catalog() -> dict:
    c = json.loads(CAT.read_text(encoding="utf-8"))
    from .ingest.infra import KINDS
    for k in c["kategorie"]:
        for r in k["rodzaje"]:
            r["nazwa"] = KINDS.get(r["kind"], (r["kind"],))[0]
    return c


def kind_category() -> dict[str, str]:
    return {r["kind"]: k["id"] for k in catalog()["kategorie"] for r in k["rodzaje"]}


def _source(attrs: dict | None, osm: str | None, kind: str) -> str:
    a = attrs or {}
    if a.get("source"):
        return a["source"]
    if kind.startswith("seveso"):
        return "GIOŚ (wykaz Seveso)"
    return "OSM" if osm else "inne"


def near(lat: float, lon: float, km: float = 2.0, categories: list[str] | None = None, limit: int = 40) -> dict:
    """Obiekty z katalogu PSP w promieniu `km` (od najbliższych w kategorii „ludzie” i „materiały”)."""
    kc = kind_category()
    kinds = [k for k, c in kc.items() if not categories or c in categories]
    r = max(0.1, min(float(km), 15.0))
    rows = db.query_rows("""SELECT id, osm, kind, sector, name, ref, attrs, crit, lat, lon, isok, t_psp,
                                   ST_Distance(geom::geography, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography) m
                            FROM infra WHERE kind = ANY(%s)
                              AND ST_DWithin(geom::geography, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)
                            ORDER BY m LIMIT %s""", (lon, lat, kinds, lon, lat, r * 1000, CAP))
    objs = []
    for x in rows:
        src = _source(x["attrs"], x["osm"], x["kind"])
        objs.append({"id": x["id"], "rodzaj": x["kind"], "nazwa_rodzaju": catalog_name(x["kind"]), "kategoria": kc.get(x["kind"]),
                     "nazwa": x["name"], "lat": x["lat"], "lon": x["lon"], "odleglosc_m": round(x["m"]),
                     "zrodlo": src, "identyfikator": x["osm"] or x["ref"] or x["id"],
                     "dokladnosc": (x["attrs"] or {}).get("dokladnosc") or ("położenie z OSM (punkt lub środek obrysu)" if src == "OSM" else None),
                     "dane_z": (x["attrs"] or {}).get("pobrano"), "atrybuty": _attrs_brief(x["attrs"]),
                     "strefa_zalewowa_isok": {3: "Q10%", 2: "Q1%", 1: "Q0,2%"}.get(x["isok"]), "krytycznosc": x["crit"]})
    _confirm(objs)
    order = {"ludzie": 0, "materialy": 1, "pozar": 2, "dziedzictwo": 3, "krytyczna": 4, "dostep": 5}
    objs.sort(key=lambda o: (order.get(o["kategoria"], 9), o["odleglosc_m"]))
    by_cat: dict[str, int] = {}
    for o in objs:
        by_cat[o["kategoria"]] = by_cat.get(o["kategoria"], 0) + 1
    out = {"promien_km": r, "liczba": len(objs), "wg_kategorii": by_cat, "obiekty": objs[:limit],
           "pominiete": max(0, len(objs) - limit), "uwaga": NOTE}
    if len(rows) >= CAP:
        out["uwaga_limit"] = f"w promieniu jest co najmniej {CAP} obiektów — pokazano najbliższe; zawęź promień lub kategorie"
    return out


def inside(geom: dict, categories: list[str] | None = None, limit: int = 50) -> list[dict]:
    """Obiekty z katalogu PSP wewnątrz geometrii (GeoJSON, np. strefa zagrożenia) — ze źródłem i identyfikatorem."""
    kc = kind_category()
    kinds = [k for k, c in kc.items() if not categories or c in categories]
    rows = db.query_rows("""SELECT id, osm, kind, name, ref, attrs, lat, lon FROM infra
                            WHERE kind = ANY(%s) AND ST_Intersects(geom, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))
                            ORDER BY crit DESC NULLS LAST, id LIMIT %s""", (kinds, json.dumps(geom), limit))
    return [{"id": x["id"], "rodzaj": x["kind"], "nazwa_rodzaju": catalog_name(x["kind"]), "kategoria": kc.get(x["kind"]),
             "nazwa": x["name"], "lat": x["lat"], "lon": x["lon"], "zrodlo": _source(x["attrs"], x["osm"], x["kind"]),
             "identyfikator": x["osm"] or x["ref"] or x["id"], "dane_z": (x["attrs"] or {}).get("pobrano")} for x in rows]


def catalog_name(kind: str) -> str:
    from .ingest.infra import KINDS
    return KINDS.get(kind, (kind,))[0]


def _attrs_brief(a: dict | None) -> dict:
    a = a or {}
    keep = ("funkcja", "kondygnacje", "pow_zabudowy_m2", "building:levels", "building:material", "heritage", "ref:nid",
            "capacity", "beds", "content", "operator", "fuel:lpg", "uczniowie", "placowki", "material", "drewniany",
            "datowanie", "rejestr", "adres", "lokalizacja")
    return {k: a[k] for k in keep if a.get(k) not in (None, "")}


def _confirm(objs: list[dict]) -> None:
    """Ten sam rodzaj z dwóch różnych źródeł ≤ MATCH_M → oba `potwierdzone` (nazwa drugiego źródła)."""
    from .weather.obs import km
    for i, a in enumerate(objs):
        for b in objs[i + 1:]:
            if a["rodzaj"] == b["rodzaj"] and a["zrodlo"] != b["zrodlo"] and km(a["lat"], a["lon"], b["lat"], b["lon"]) * 1000 <= MATCH_M:
                a.setdefault("potwierdzone", b["zrodlo"])
                b.setdefault("potwierdzone", a["zrodlo"])


def _coverage() -> list[dict]:
    """Wpisy rejestrów (NID, SIO), których nie ma na mapie, bo położenie znamy tylko w przybliżeniu (ulica, miejscowość)."""
    try:
        rows = db.query_rows("""SELECT source, kind, sum(total) total, sum(on_map) on_map, sum(street_only) street_only,
                                       sum(town_only) town_only, sum(not_found) not_found, max(stan) stan
                                FROM registry_coverage GROUP BY 1, 2""")
    except Exception:  # noqa: BLE001 — rejestry jeszcze nie wczytane
        return []
    from .ingest.rejestry import SRC
    return [{**r, "source_label": SRC.get(r["source"], {}).get("label", r["source"]),
             **{k: int(r[k] or 0) for k in ("total", "on_map", "street_only", "town_only", "not_found")}} for r in rows]


def completeness(bbox: tuple[float, float, float, float] | None = None) -> dict:
    """Kompletność per rodzaj: liczby z każdego źródła, potwierdzone w obu (≤ MATCH_M), rozbieżność.
    bbox = (minlon, minlat, maxlon, maxlat) — np. obszar KP/województwa; None = cały kraj."""
    kc = kind_category()
    where, args = "kind = ANY(%s)", [list(kc)]
    if bbox:
        where += " AND geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)"
        args += list(bbox)
    rows = db.query_rows(f"""SELECT kind, CASE WHEN attrs->>'source' IS NOT NULL THEN attrs->>'source'
                                              WHEN kind LIKE 'seveso%%' THEN 'GIOŚ (wykaz Seveso)' ELSE 'OSM' END src,
                                    count(*) n, max(attrs->>'pobrano') pobrano
                             FROM infra WHERE {where} GROUP BY 1, 2""", tuple(args))
    bwhere = "a.kind = ANY(%s)" + (" AND a.geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)" if bbox else "")
    both = db.query_rows(f"""SELECT a.kind, count(DISTINCT a.id) n FROM infra a JOIN infra b
                               ON a.kind = b.kind AND a.id LIKE 'bdot:%%' AND b.id NOT LIKE 'bdot:%%'
                              AND ST_DWithin(a.geom::geography, b.geom::geography, %s)
                             WHERE {bwhere} GROUP BY 1""", (MATCH_M, *args))
    conf = {r["kind"]: r["n"] for r in both}
    by: dict[str, dict] = {}
    for r in rows:
        by.setdefault(r["kind"], {})[r["src"]] = {"n": r["n"], "pobrano": r["pobrano"]}
    cov = _coverage()
    out = []
    for cat in catalog()["kategorie"]:
        for rd in cat["rodzaje"]:
            k = rd["kind"]
            s = by.get(k, {})
            ns = {kk: v["n"] for kk, v in s.items() if v["n"]}
            diff = None
            if len(ns) >= 2 and (max(ns.values()) - min(ns.values())) / max(ns.values()) > DIFF_FRAC:
                unit = lambda src: "budynków" if src == "BDOT10k" else ("placówek pod adresem" if "SIO" in src else "obiektów")  # noqa: E731
                diff = "rozbieżność — do weryfikacji: " + ", ".join(f"{kk} {v} {unit(kk)}" for kk, v in sorted(ns.items()))
            reg = [dict(c) for c in cov if c["kind"] == k] if not bbox else []
            out.append({"kategoria": cat["id"], "rodzaj": k, "nazwa": rd["nazwa"], "zrodla": {kk: v["n"] for kk, v in s.items()},
                        "bdot_z_odpowiednikiem_osm": conf.get(k, 0), "rozbieznosc": diff,
                        "rejestry_poza_mapa": [{"zrodlo": c["source_label"], "wpisy": c["total"], "na_mapie": c["on_map"],
                                                "tylko_przyblizone": c["street_only"] + c["town_only"], "nie_znalezione": c["not_found"],
                                                "stan": c["stan"]} for c in reg if c["total"] > c["on_map"]],
                        "uwaga": None if s else "brak danych w źródłach (nie znaczy, że obiektów nie ma)",
                        "zrodla_katalog": rd["zrodla"], "regula": rd.get("regula")})
    return {"uwaga": NOTE, "jednostki": UNITS, "rodzaje": out, "prog_dopasowania_m": MATCH_M, "prog_rozbieznosci": DIFF_FRAC}
