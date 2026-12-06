"""Jeden obiekt PSP z wielu źródeł: OSM, BDOT10k, NID, RSPO/SIO, GIOŚ (Seveso) → tabela `psp_object`.

Reguła łączenia (jawna):
- łączymy wpisy tego samego rodzaju (albo z jednej rodziny rodzajów, np. obiekt sakralny / drewniany obiekt sakralny)
  odległe o ≤ MATCH_M (`objects_psp.MATCH_M`, założenie), zaczynając od najbliższych par;
- w jednym obiekcie jest najwyżej jeden wpis z danego źródła — dwa budynki z BDOT10k obok siebie zostają dwoma
  obiektami (BDOT10k liczy budynki), a łańcuch „A blisko B blisko C” nie skleja całej ulicy;
- obiekt „potwierdzony” = co najmniej dwa niezależne źródła.
Wpisy źródłowe zostają w `infra` bez zmian; `psp_object` to warstwa do mapy, karty i eksportu demo.
Położenie: obrys BDOT10k (EGiB) > adres z rejestru > OSM. Nazwa: rejestr > OSM > BDOT10k.

Karta obiektu dostaje dane taktyczne policzone raz dla całego kraju: najbliższy hydrant i liczba hydrantów ≤ 200 m
(OSM emergency=fire_hydrant), najbliższy punkt czerpania wody (OSM), powiat i województwo (PRG).
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict

import numpy as np
import pandas as pd

from . import db
from .objects_psp import MATCH_M, _attrs_brief, _source, kind_category

log = logging.getLogger(__name__)

FAMILY = {"drewniany_obiekt_sakralny": "sakralny", "obiekt_sakralny": "sakralny",
          "budynek_wysoki": "wysoki", "budynek_wysokosciowy": "wysoki"}
SPECIFIC = ["drewniany_obiekt_sakralny", "budynek_wysokosciowy"]     # w rodzinie wygrywa rodzaj bardziej szczegółowy
POS_RANK = {"BDOT10k": 0, "NID": 1, "SIO": 1, "GIOŚ": 2, "OSM": 3}
NAME_RANK = {"SIO": 0, "NID": 0, "GIOŚ": 1, "OSM": 2, "BDOT10k": 3}
HYDRANT_M = 200          # założenie: hydranty „przy obiekcie”

DDL = """
CREATE TABLE IF NOT EXISTS psp_object (
  id text PRIMARY KEY, kind text NOT NULL, kategoria text, name text, lat double precision, lon double precision,
  crit int, sources text[], n_sources int, confirmed boolean, members jsonb, attrs jsonb, isok int, t_psp double precision,
  pow text, woj text, hydrant_m int, hydrants_200m int, water_m int, h3 text, geom geometry(Point, 4326));
CREATE INDEX IF NOT EXISTS psp_object_geom ON psp_object USING gist (geom);
CREATE INDEX IF NOT EXISTS psp_object_woj ON psp_object (woj, kategoria);
CREATE INDEX IF NOT EXISTS psp_object_pow ON psp_object (pow);
ALTER TABLE psp_object ADD COLUMN IF NOT EXISTS shape geometry(Geometry, 4326);
ALTER TABLE psp_object ADD COLUMN IF NOT EXISTS shape_src text;
ALTER TABLE psp_object ADD COLUMN IF NOT EXISTS area_m2 real;
"""


def source_key(label: str) -> str:
    """Etykieta źródła z `infra.attrs.source` → krótki klucz (OSM, BDOT10k, NID, SIO, GIOŚ)."""
    if label.startswith("NID"):
        return "NID"
    if "SIO" in label:
        return "SIO"
    if label.startswith("GIOŚ"):
        return "GIOŚ"
    if label.startswith("BDOT"):
        return "BDOT10k"
    return "OSM" if label == "OSM" else label


def cluster(df: pd.DataFrame, match_m: float = MATCH_M) -> np.ndarray:
    """Etykiety grup dla wierszy df (kolumny: fam, src, x, y w metrach). Najbliższe pary najpierw, bez dwóch
    wpisów z jednego źródła w grupie."""
    from scipy.spatial import cKDTree
    n = len(df)
    parent = np.arange(n)
    srcs = [{s} for s in df.src]

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    xy = df[["x", "y"]].to_numpy()
    fam = df.fam.to_numpy()
    for f in np.unique(fam):
        idx = np.flatnonzero(fam == f)
        if len(idx) < 2:
            continue
        pairs = cKDTree(xy[idx]).query_pairs(match_m, output_type="ndarray")
        if not len(pairs):
            continue
        a, b = idx[pairs[:, 0]], idx[pairs[:, 1]]
        d = np.hypot(*(xy[a] - xy[b]).T)
        for k in np.argsort(d, kind="stable"):
            ra, rb = find(a[k]), find(b[k])
            if ra == rb or srcs[ra] & srcs[rb]:
                continue
            parent[rb] = ra
            srcs[ra] |= srcs[rb]
    return np.array([find(i) for i in range(n)])


def _nn(v):
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else v


def _group(rows: list[dict], kc: dict) -> dict:
    """Obiekt z wpisów jednej grupy (lista słowników z `infra` + src)."""
    by_pos = sorted(rows, key=lambda m: (POS_RANK.get(m["src"], 5), m["id"]))
    pos = by_pos[0]
    named = sorted((m for m in rows if m.get("name")), key=lambda m: (NAME_RANK.get(m["src"], 5), m["id"]))
    kinds = {m["kind"] for m in rows}
    kind = next((k for k in SPECIFIC if k in kinds), pos["kind"])
    attrs: dict = {}
    for m in by_pos:
        a = m["attrs"] or {}
        for k, v in _attrs_brief(a).items():
            attrs.setdefault(k, v)
        for k in ("kat_wysokosci", "kat_wysokosci_opis", "wysokosc_m", "egib"):
            if a.get(k) not in (None, ""):
                attrs.setdefault(k, a[k])
    sources = sorted({m["src"] for m in rows})
    members = [{"id": m["id"], "zrodlo": m["src"], "rodzaj": m["kind"], "nazwa": m.get("name") or None,
                "identyfikator": m.get("osm") or m.get("ref") or m["id"], "dane_z": (m["attrs"] or {}).get("pobrano"),
                "dokladnosc": (m["attrs"] or {}).get("dokladnosc") or (
                    "położenie z OSM (punkt lub środek obrysu)" if m["src"] == "OSM" else None)} for m in by_pos]
    crit = [c for c in (_nn(m.get("crit")) for m in rows) if c is not None]
    iso = [c for c in (_nn(m.get("isok")) for m in rows) if c is not None]
    tp = [c for c in (_nn(m.get("t_psp")) for m in rows) if c is not None]
    return {"id": "obj:" + pos["id"], "kind": kind, "kategoria": kc.get(kind), "name": named[0]["name"] if named else None,
            "lat": float(pos["lat"]), "lon": float(pos["lon"]), "crit": int(max(crit)) if crit else None,
            "sources": sources, "n_sources": len(sources), "confirmed": len(sources) >= 2,
            "members": json.dumps(members, ensure_ascii=False), "attrs": json.dumps(attrs, ensure_ascii=False),
            "isok": int(max(iso)) if iso else None, "t_psp": float(min(tp)) if tp else None}


def build(match_m: float = MATCH_M) -> dict:
    """Przelicza `psp_object` dla całego kraju z `infra`."""
    import h3
    from pyproj import Transformer

    from .config import H3_GRID
    kc = kind_category()
    df = pd.DataFrame(db.query_rows("""SELECT id, osm, kind, name, ref, attrs, crit, lat, lon, isok, t_psp FROM infra
                                       WHERE kind = ANY(%s) AND lat IS NOT NULL""", (list(kc),)))
    if df.empty:
        return {"objects": 0}
    df["src"] = [source_key(_source(a, o, k)) for a, o, k in zip(df["attrs"], df.osm, df.kind)]
    df["fam"] = df.kind.map(lambda k: FAMILY.get(k, k))
    tr = Transformer.from_crs(4326, 2180, always_xy=True)
    df["x"], df["y"] = tr.transform(df.lon.to_numpy(), df.lat.to_numpy())
    df["g"] = cluster(df, match_m)
    log.info("obiekty PSP: %d wpisów → %d obiektów", len(df), df.g.nunique())
    groups: dict[int, list[dict]] = defaultdict(list)
    for rec in df.drop(columns=["x", "y", "fam"]).to_dict("records"):
        groups[rec["g"]].append({k: _nn(v) for k, v in rec.items()})
    out = [_group(g, kc) for g in groups.values()]
    od = pd.DataFrame(out)
    od["h3"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(od.lat, od.lon)]
    od["wkt"] = [f"POINT({x:.6f} {y:.6f})" for x, y in zip(od.lon, od.lat)]
    od["sources_pg"] = ["{" + ",".join(x) + "}" for x in od.sources]
    db.execute(DDL)
    db.execute("TRUNCATE psp_object")
    cols = ["id", "kind", "kategoria", "name", "lat", "lon", "crit", "n_sources", "confirmed", "members", "attrs",
            "isok", "t_psp", "h3"]
    db.upsert_df(od[cols + ["wkt", "sources_pg"]], "psp_object", key=["id"], columns=cols + ["wkt", "sources_pg"],
                 geom_sql={"geom": "ST_GeomFromText(wkt, 4326)", "sources": "sources_pg::text[]"})
    enrich()
    shapes()
    res = {"wpisy": len(df), "obiekty": len(od), "potwierdzone": int(od.confirmed.sum()),
           "wg_zrodel": df.src.value_counts().to_dict()}
    db.log_job("psp_object", len(od))
    log.info("psp_object: %s", res)
    return res


def shapes() -> dict:
    """Obrys obiektu (rysowany zamiast punktu, gdy na mapie jest czytelny):
    1) teren z OSM (obszar ≥ 2 ha: kampus szpitala, zakład, lotnisko, jezioro) — największy z wpisów obiektu;
       dla zakładów Seveso teren przemysłowy OSM zawierający punkt z wykazu (obrys przybliżony);
    2) inaczej obrys budynku / budowli z BDOT10k (`bdot_shape`);
    3) inaczej mniejszy obrys z OSM (`osm_shape`: budynek albo działka obiektu < 2 ha)."""
    from .ingest.bdot import SHAPE_DDL
    from .ingest.infra import OSM_SHAPE_DDL
    for q in (*SHAPE_DDL, *OSM_SHAPE_DDL):
        db.execute(q)
    db.execute("UPDATE psp_object SET shape = NULL, shape_src = NULL, area_m2 = NULL")
    db.execute("""UPDATE psp_object p SET shape = x.shape, shape_src = x.src FROM (
                    SELECT p2.id, s.shape, s.src FROM psp_object p2, LATERAL (
                      SELECT i.shape, CASE WHEN i.attrs->>'shape_source' IS NOT NULL THEN 'OSM-przyblizony' ELSE 'OSM' END src
                      FROM jsonb_array_elements(p2.members) m JOIN infra i ON i.id = m->>'id'
                      WHERE i.shape IS NOT NULL ORDER BY ST_Area(i.shape) DESC LIMIT 1) s) x
                  WHERE x.id = p.id""")
    db.execute("""UPDATE psp_object p SET shape = x.geom, shape_src = 'BDOT10k' FROM (
                    SELECT p2.id, s.geom FROM psp_object p2, LATERAL (
                      SELECT b.geom FROM jsonb_array_elements(p2.members) m JOIN bdot_shape b ON b.id = m->>'id'
                      ORDER BY ST_Area(b.geom) DESC LIMIT 1) s WHERE p2.shape IS NULL) x
                  WHERE x.id = p.id""")
    db.execute("""UPDATE psp_object p SET shape = x.geom, shape_src = 'OSM' FROM (
                    SELECT p2.id, s.geom FROM psp_object p2, LATERAL (
                      SELECT o.geom FROM jsonb_array_elements(p2.members) m JOIN osm_shape o ON o.id = m->>'id'
                      ORDER BY ST_Area(o.geom) DESC LIMIT 1) s WHERE p2.shape IS NULL) x
                  WHERE x.id = p.id""")
    db.execute("UPDATE psp_object SET area_m2 = ST_Area(shape::geography) WHERE shape IS NOT NULL")
    r = db.query_rows("SELECT shape_src, count(*) n FROM psp_object WHERE shape IS NOT NULL GROUP BY 1")
    out = {x["shape_src"]: x["n"] for x in r}
    log.info("obrysy obiektów PSP: %s", out)
    return out


def enrich() -> None:
    """Powiat / województwo (PRG), hydranty i punkty czerpania wody (OSM) — liczone w bazie dla całego kraju."""
    db.execute("""UPDATE psp_object p SET pow = a.code, woj = substr(a.code, 1, 2) FROM admin_unit a
                  WHERE a.level = 'pow' AND ST_Intersects(a.geom, p.geom)""")
    # punkty tuż za uproszczoną granicą (wybrzeże, rzeki graniczne) → najbliższy powiat do 2 km
    db.execute("""UPDATE psp_object p SET pow = n.code, woj = substr(n.code, 1, 2) FROM (
                    SELECT p2.id, (SELECT a.code FROM admin_unit a WHERE a.level = 'pow' AND ST_DWithin(a.geom, p2.geom, 0.03)
                                   ORDER BY a.geom <-> p2.geom LIMIT 1) code
                    FROM psp_object p2 WHERE p2.pow IS NULL) n WHERE n.id = p.id AND n.code IS NOT NULL""")
    # filtr po geometrii (indeks GiST) + dokładna odległość po elipsoidzie; 0,005° ≥ 300 m w Polsce
    db.execute(f"""UPDATE psp_object p SET hydrant_m = h.m, hydrants_200m = h.n FROM (
                     SELECT p2.id,
                            (SELECT round(ST_Distance(h.geom::geography, p2.geom::geography))::int FROM ops_hydrant h
                             ORDER BY h.geom <-> p2.geom LIMIT 1) m,
                            (SELECT count(*) FROM ops_hydrant h WHERE h.geom && ST_Expand(p2.geom, 0.005)
                               AND ST_DWithin(h.geom::geography, p2.geom::geography, {HYDRANT_M})) n
                     FROM psp_object p2) h WHERE h.id = p.id""")
    db.execute("""UPDATE psp_object p SET water_m = w.m FROM (
                    SELECT p2.id, (SELECT round(ST_Distance(o.geom::geography, p2.geom::geography))::int FROM ops_point o
                                   WHERE o.kind = 'woda' ORDER BY o.geom <-> p2.geom LIMIT 1) m FROM psp_object p2) w
                  WHERE w.id = p.id""")
    db.execute("ANALYZE psp_object")


def _kat(a: dict) -> str | None:
    from .ingest.bdot import KAT_WYS_OPIS, kat_wysokosci
    try:
        f = int(float(a.get("kondygnacje") or a.get("building:levels") or 0))
    except ValueError:
        f = 0
    k = a.get("kat_wysokosci") or kat_wysokosci(f)
    return f"{k} — {KAT_WYS_OPIS}" if k else None


def card(oid: str) -> dict | None:
    """Karta obiektu: dane z każdego źródła + dane taktyczne. Brak danych = „brak w źródłach”, nigdy wartość domyślna."""
    from .objects_psp import catalog_name
    rows = db.query_rows("SELECT * FROM psp_object WHERE id = %s", (oid,))
    if not rows:
        return None
    o = rows[0]
    a = o["attrs"] or {}
    missing = "brak w źródłach"
    tact = {
        "kondygnacje": a.get("kondygnacje") or a.get("building:levels") or missing,
        "kategoria_wysokosci": _kat(a) or missing,
        "powierzchnia_zabudowy_m2": a.get("pow_zabudowy_m2") or missing,
        "funkcja_egib": a.get("funkcja") or missing,
        "uczniowie_sio": a.get("uczniowie") if a.get("uczniowie") is not None else (missing if o["kind"] in ("szkola", "przedszkole") else None),
        "material": ("drewniany (NID)" if a.get("drewniany") else a.get("material") or a.get("building:material")) or None,
        "datowanie": a.get("datowanie") or None,
        "strefa_zalewowa_isok": {3: "Q10%", 2: "Q1%", 1: "Q0,2%"}.get(o["isok"]) or "poza strefami ISOK",
        "dojazd_psp_min": round(o["t_psp"]) if o["t_psp"] is not None else missing,
        "hydrant_najblizszy_m": o["hydrant_m"] if o["hydrant_m"] is not None else missing,
        f"hydranty_do_{HYDRANT_M}_m": o["hydrants_200m"],
        "punkt_czerpania_wody_m": o["water_m"] if o["water_m"] is not None else missing,
    }
    tact = {k: v for k, v in tact.items() if v is not None}
    members = o["members"] or []
    return {"id": o["id"], "rodzaj": o["kind"], "nazwa_rodzaju": catalog_name(o["kind"]), "kategoria": o["kategoria"],
            "nazwa": o["name"], "lat": o["lat"], "lon": o["lon"], "krytycznosc": o["crit"], "powiat": o["pow"], "woj": o["woj"],
            "zrodla": o["sources"], "potwierdzone": o["confirmed"], "wpisy": members, "dane_taktyczne": tact,
            "na_podstawie": [{"zrodlo": m["zrodlo"], "identyfikator": m["identyfikator"], "dane_z": m.get("dane_z"),
                              "dokladnosc": m.get("dokladnosc")} for m in members],
            "uwagi": [f"Łączenie źródeł: ten sam rodzaj ≤ {MATCH_M:.0f} m (założenie), najwyżej jeden wpis z każdego źródła.",
                      f"Hydranty z OSM (emergency=fire_hydrant) — sieć niepełna; brak hydrantu na mapie ≠ brak w terenie.",
                      "Kategoria wysokości z liczby kondygnacji (BDOT10k) — bez pomiaru wysokości."]}


def coverage(teryt: str | None = None) -> dict:
    """Kompletność powiatu (albo kraju): obiekty per rodzaj i źródło, potwierdzone, stan pobrania BDOT10k i rejestrów."""
    kc = kind_category()
    where, args = ("pow = %s", (teryt,)) if teryt else ("TRUE", ())
    rows = db.query_rows(f"""SELECT kind, count(*) n, count(*) FILTER (WHERE confirmed) conf,
                                    count(*) FILTER (WHERE 'OSM' = ANY(sources)) osm,
                                    count(*) FILTER (WHERE 'BDOT10k' = ANY(sources)) bdot,
                                    count(*) FILTER (WHERE 'NID' = ANY(sources)) nid,
                                    count(*) FILTER (WHERE 'SIO' = ANY(sources)) sio
                             FROM psp_object WHERE {where} GROUP BY 1""", args)
    by = {r["kind"]: r for r in rows}
    bd = None
    if teryt:
        try:
            q = db.query_rows("SELECT status, objects, fetched::text, error FROM bdot_coverage WHERE teryt = %s", (teryt,))
            bd = q[0] if q else {"status": "nie_wczytano"}
        except Exception:  # noqa: BLE001 — tabela jeszcze nie istnieje
            bd = {"status": "nie_wczytano"}
    else:
        try:
            st = db.query_rows("SELECT status, count(*) n FROM bdot_coverage GROUP BY 1")
            bd = {r["status"]: r["n"] for r in st}
        except Exception:  # noqa: BLE001
            bd = {}
    reg = []
    try:
        reg = db.query_rows(f"""SELECT source, kind, sum(total)::int total, sum(on_map)::int on_map,
                                      sum(street_only + town_only)::int przyblizone, sum(not_found)::int nie_znalezione
                               FROM registry_coverage {"WHERE pow = %s" if teryt else ""} GROUP BY 1, 2""",
                            (teryt,) if teryt else ())
    except Exception:  # noqa: BLE001
        pass
    out = []
    from .objects_psp import catalog
    for cat in catalog()["kategorie"]:
        for rd in cat["rodzaje"]:
            r = by.get(rd["kind"])
            out.append({"kategoria": cat["id"], "rodzaj": rd["kind"], "nazwa": rd.get("nazwa"),
                        "obiekty": r["n"] if r else 0, "potwierdzone": r["conf"] if r else 0,
                        "wg_zrodel": {k: r[k.lower() if k != "BDOT10k" else "bdot"] for k in ("OSM", "BDOT10k", "NID", "SIO")
                                      if r and r[k.lower() if k != "BDOT10k" else "bdot"]} if r else {}})
    return {"teryt": teryt, "rodzaje": out, "bdot10k": bd,
            "rejestry_poza_mapa": [x for x in reg if x["total"] > x["on_map"]],
            "brak_otwartych_danych": ["RPWDL (rejestr podmiotów leczniczych) — brak otwartego wydania do pobrania",
                                      "dokumentacja obiektów z SWD PSP (operaty, plany) — nie jest publiczna",
                                      "pełna sieć hydrantów — tylko to, co zmapowano w OSM"]}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(json.dumps(build(), ensure_ascii=False, indent=1))
