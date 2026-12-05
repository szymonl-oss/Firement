"""Mapa taktyczna akcji: strefy, sektory, PPS, stanowisko dowodzenia, linie obrony i drogi ewakuacji; punkty czerpania
wody; poglądowe rozprzestrzenianie pożaru lasu 1/3/6 h; analiza strefy zagrożenia (ludność, budynki, obiekty
wrażliwe, zakłady Seveso).

* Rysunek (`op_feature`) to wspólny obraz akcji: widzą go wszyscy dyżurni (strumień zespołu), każda zmiana w dzienniku.
* Warunki (wiatr, ISI) z prognozy siatkowej dla komórki zdarzenia; dowodzący może je nadpisać z meldunku (np. wiatr
  na miejscu) — wtedy elipsy liczą się od nowa.
* Rozprzestrzenianie to model eliptyczny (`analytics/spread.py`) — poglądowy: jednorodne paliwo, stały wiatr, bez
  działań gaśniczych. Służy do pytania „czy w ciągu 3 h ogień może dojść do zabudowy / drogi ewakuacji”, nie do
  wyznaczania linii obrony.
* Ostrzeżenia AI trafiają jako propozycje wpisu do osi czasu — człowiek decyduje.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date

from . import auth, db, live, team
from .analytics.spread import ellipse

log = logging.getLogger(__name__)

FEATURES = {   # rodzaj → (geometria, etykieta)
    "strefa": ("Polygon", "strefa zagrożenia"),
    "sektor": ("Polygon", "sektor / odcinek bojowy"),
    "linia": ("LineString", "linia obrony"),
    "ewakuacja": ("LineString", "droga ewakuacji"),
    "pps": ("Point", "punkt przyjęcia sił (PPS)"),
    "sd": ("Point", "stanowisko dowodzenia"),
    "woda": ("Point", "punkt czerpania wody"),
    "lkp": ("Point", "ostatnie miejsce widzenia (LKP)"),
    "sektor_p": ("Polygon", "sektor poszukiwań"),
    "zamkniecie": ("Point", "droga zamknięta"),
    "zbiorka": ("Point", "miejsce zbiórki ewakuowanych"),
    "trasa": ("LineString", "trasa dojazdu"),
    "przetlaczanie": ("LineString", "linia przetłaczania / dowozu wody"),
}
SPREAD_KINDS = {"pozar_lasu"}
HOURS = (1, 3, 6)
SENSITIVE = {"szpital": "szpital", "dps": "DPS", "szkola": "szkoła", "przedszkole": "przedszkole", "pogotowie": "pogotowie",
             "stacja_paliw": "stacja paliw", "baza_paliw": "baza paliw", "stacja_gazowa": "stacja gazowa",
             "stacja_wn": "stacja WN", "elektrownia": "elektrownia", "seveso_zdr": "Seveso ZDR", "seveso_zzr": "Seveso ZZR",
             "suw": "ujęcie wody", "maszt_telekom": "maszt telekom."}
ROADS = {"autostrada": "autostrada", "droga_ekspresowa": "droga ekspresowa", "droga_krajowa": "droga krajowa",
         "droga_glowna": "droga główna", "linia_kolejowa": "linia kolejowa"}
SEVESO = {"seveso_zdr": "zakład dużego ryzyka (ZDR)", "seveso_zzr": "zakład zwiększonego ryzyka (ZZR)"}
WATER_KM = 3.0
SEVESO_KM = 2.0

DDL = """
ALTER TABLE op_incident ADD COLUMN IF NOT EXISTS tactical jsonb;
CREATE TABLE IF NOT EXISTS op_feature (id bigserial PRIMARY KEY, incident_id bigint NOT NULL REFERENCES op_incident(id),
  kind text NOT NULL, label text, geom jsonb NOT NULL, props jsonb, created_by int, at timestamptz NOT NULL DEFAULT now(),
  removed_at timestamptz, removed_by int);
CREATE INDEX IF NOT EXISTS op_feature_inc ON op_feature (incident_id) WHERE removed_at IS NULL;
"""
_DONE = False


def ensure() -> None:
    global _DONE
    if not _DONE:
        live.ensure()
        db.execute(DDL)
        _DONE = True


def _iso(r: dict) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}


# ------------------------------------------------------------------ warunki
def conditions(inc: dict) -> dict:
    """Wiatr i ISI dla komórki zdarzenia (prognoza siatkowa na dziś / najbliższy dzień) + nadpisanie z meldunku."""
    ensure()
    w = db.query_rows("""
        SELECT w.date, w.wind_noon, w.wdir_noon, w.isi, w.fwi, w.t_noon, w.rh_noon, g.lc_forest, g.lc_grass, g.lc_urban
        FROM grid_cell g LEFT JOIN weather_daily w ON w.point_id = g.weather_point
        WHERE g.h3 = %s ORDER BY abs(w.date - %s) NULLS LAST, w.is_forecast LIMIT 1""", (inc["h3"], date.today()))
    r = w[0] if w else {}
    forest = r.get("lc_forest") or 0
    lc = "las" if forest >= 0.5 else "las mieszany" if forest >= 0.2 else "trawy"
    out = {"source": "prognoza siatkowa", "date": r.get("date").isoformat() if r.get("date") else None,
           "wind_kmh": round(r["wind_noon"], 1) if r.get("wind_noon") is not None else 10.0,
           "wind_from": round(r["wdir_noon"]) if r.get("wdir_noon") is not None else 270,
           "isi": round(r["isi"], 1) if r.get("isi") is not None else 5.0,
           "fwi": round(r["fwi"], 1) if r.get("fwi") is not None else None,
           "t": r.get("t_noon"), "rh": r.get("rh_noon"), "landcover": lc, "forest": round(forest, 2), "override": None}
    ov = (_tac(inc["id"]) or {}).get("conditions")
    if ov:
        for k in ("wind_kmh", "wind_from", "isi"):
            if ov.get(k) is not None:
                out[k] = ov[k]
        if ov.get("landcover"):
            out["landcover"] = ov["landcover"]
        out["source"] = "meldunek z miejsca" + (f" ({ov['note']})" if ov.get("note") else "")
        out["override"] = ov
    return out


def _tac(iid: int) -> dict | None:
    r = db.query_rows("SELECT tactical FROM op_incident WHERE id = %s", (iid,))
    return r[0]["tactical"] if r else None


def set_conditions(iid: int, user: dict | None, wind_kmh: float | None = None, wind_from: float | None = None,
                   isi: float | None = None, landcover: str | None = None, note: str | None = None) -> dict:
    ensure()
    inc = live.get(iid)
    tac = _tac(iid) or {}
    if wind_kmh is None and wind_from is None and isi is None and not landcover:
        tac.pop("conditions", None)
        txt = "Warunki: powrót do prognozy siatkowej"
    else:
        if wind_kmh is not None and not 0 <= wind_kmh <= 150:
            raise ValueError("wiatr 0–150 km/h")
        if isi is not None and not 0 <= isi <= 80:
            raise ValueError("ISI 0–80")
        if landcover and landcover not in ("las", "las mieszany", "trawy"):
            raise ValueError("paliwo: las | las mieszany | trawy")
        tac["conditions"] = {"wind_kmh": wind_kmh, "wind_from": (wind_from % 360) if wind_from is not None else None, "isi": isi,
                             "landcover": landcover, "note": (note or "")[:120] or None}
        parts = [f"wiatr {wind_kmh:.0f} km/h" if wind_kmh is not None else None,
                 f"z kierunku {_dir(wind_from)}" if wind_from is not None else None,
                 f"ISI {isi:g}" if isi is not None else None, landcover]
        txt = "Warunki z miejsca akcji: " + ", ".join(p for p in parts if p) + (f" — {note}" if note else "")
    db.execute("UPDATE op_incident SET tactical = %s::jsonb, updated_at = now() WHERE id = %s",
               (json.dumps(tac, ensure_ascii=False), iid))
    live.add_log(iid, user, txt, "uwaga", {"tactical": "conditions"}, emit=False)
    team.emit("tactical", f"#{iid} {inc['title']} — {txt}", inc["area_id"], "incident", str(iid), user)
    auth.audit("tactical_conditions", "incident", str(iid), tac.get("conditions") or {}, inc["area_id"], user=user)
    return conditions(live.get(iid))


DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
DIRS_PL = {"N": "północy", "NE": "północnego wschodu", "E": "wschodu", "SE": "południowego wschodu", "S": "południa",
           "SW": "południowego zachodu", "W": "zachodu", "NW": "północnego zachodu"}


def _dir(deg: float | None) -> str:
    if deg is None:
        return "—"
    return DIRS_PL[DIRS[int(((deg % 360) + 22.5) // 45) % 8]]


# ------------------------------------------------------------------ rysunek
def features(iid: int) -> list[dict]:
    ensure()
    rows = db.query_rows("""SELECT f.id, f.kind, f.label, f.geom, f.props, f.at, u.display_name author
                            FROM op_feature f LEFT JOIN app_user u ON u.id = f.created_by
                            WHERE f.incident_id = %s AND f.removed_at IS NULL ORDER BY f.id""", (iid,))
    return [{**_iso(r), "kind_label": FEATURES.get(r["kind"], ("", r["kind"]))[1]} for r in rows]


def _check_geom(kind: str, geom: dict) -> dict:
    want = FEATURES[kind][0]
    if not isinstance(geom, dict) or geom.get("type") != want:
        raise ValueError(f"{FEATURES[kind][1]}: wymagana geometria {want}")
    c = geom.get("coordinates")
    try:
        if want == "Point":
            pts = [c]
        elif want == "LineString":
            pts = c
            if len(pts) < 2:
                raise ValueError("linia: co najmniej 2 punkty")
        else:
            pts = c[0]
            if len(pts) < 3:
                raise ValueError("obszar: co najmniej 3 punkty")
            if pts[0] != pts[-1]:
                pts = pts + [pts[0]]
                geom = {"type": "Polygon", "coordinates": [pts]}
        if len(pts) > 500:
            raise ValueError("za dużo punktów (≤ 500)")
        for x, y in pts:
            if not (13 <= float(x) <= 25 and 48.5 <= float(y) <= 55.5):
                raise ValueError("punkt poza Polską")
    except (TypeError, ValueError) as e:
        raise ValueError(f"niepoprawna geometria: {e}") from e
    return geom


def add_feature(iid: int, user: dict | None, kind: str, geom: dict, label: str | None = None, props: dict | None = None) -> dict:
    ensure()
    if kind not in FEATURES:
        raise ValueError(f"rodzaj: {', '.join(FEATURES)}")
    inc = live.get(iid)
    if inc["status"] == "zakończone":
        raise ValueError("Zdarzenie jest zakończone")
    geom = _check_geom(kind, geom)
    if kind == "sektor_p":
        props = {"status": "nieprzeszukany", "team": None, "pct": 0, **(props or {})}
    r = db.query_rows("""INSERT INTO op_feature (incident_id, kind, label, geom, props, created_by)
                         VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s) RETURNING id""",
                      (iid, kind, (label or "").strip()[:80] or None, json.dumps(geom),
                       json.dumps(props or {}, ensure_ascii=False), (user or {}).get("id")))[0]
    name = FEATURES[kind][1] + (f" „{label.strip()}”" if label and label.strip() else "")
    live.add_log(iid, user, f"Mapa taktyczna: dodano {name}", "uwaga", {"feature": r["id"], "kind": kind}, emit=False)
    team.emit("tactical", f"#{iid} {inc['title']} — mapa taktyczna: {name}", inc["area_id"], "incident", str(iid), user)
    auth.audit("tactical_feature_add", "incident", str(iid), {"feature": r["id"], "kind": kind, "label": label, "geom": geom},
               inc["area_id"], user=user)
    return next(f for f in features(iid) if f["id"] == r["id"])


def remove_feature(iid: int, fid: int, user: dict | None) -> None:
    ensure()
    inc = live.get(iid)
    r = db.query_rows("""UPDATE op_feature SET removed_at = now(), removed_by = %s WHERE id = %s AND incident_id = %s
                         AND removed_at IS NULL RETURNING kind, label""", ((user or {}).get("id"), fid, iid))
    if not r:
        raise LookupError(f"Nie ma elementu #{fid}")
    name = FEATURES.get(r[0]["kind"], ("", r[0]["kind"]))[1] + (f" „{r[0]['label']}”" if r[0]["label"] else "")
    live.add_log(iid, user, f"Mapa taktyczna: usunięto {name}", "uwaga", {"feature": fid}, emit=False)
    team.emit("tactical", f"#{iid} — mapa taktyczna: usunięto {name}", inc["area_id"], "incident", str(iid), user)
    auth.audit("tactical_feature_remove", "incident", str(iid), {"feature": fid}, inc["area_id"], user=user)


def restore_feature(fid: int, user: dict | None, note: str | None = None) -> None:
    """Przywrócenie usuniętego elementu rysunku (cofnięcie czynności AI)."""
    ensure()
    r = db.query_rows("""UPDATE op_feature SET removed_at = NULL, removed_by = NULL WHERE id = %s AND removed_at IS NOT NULL
                         RETURNING incident_id, kind, label""", (fid,))
    if not r:
        return
    name = FEATURES.get(r[0]["kind"], ("", r[0]["kind"]))[1] + (f" „{r[0]['label']}”" if r[0]["label"] else "")
    live.add_log(r[0]["incident_id"], user, f"Mapa taktyczna: przywrócono {name}" + (f" ({note})" if note else ""), "uwaga",
                 {"feature": fid}, emit=False)


# ------------------------------------------------------------------ analiza obszaru
def exposure(geom: dict, with_roads: bool = True, evac: list[dict] | None = None) -> dict:
    """Ludność i budynki (komórki siatki × udział powierzchni), obiekty wrażliwe i Seveso w obszarze, przecięte drogi
    główne / kolej i narysowane drogi ewakuacji."""
    g = json.dumps(geom)
    cells = db.query_rows("""
        WITH a AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326) g)
        SELECT sum(c.population * ST_Area(ST_Intersection(c.geom, a.g)) / nullif(ST_Area(c.geom), 0)) pop,
               sum(c.buildings * ST_Area(ST_Intersection(c.geom, a.g)) / nullif(ST_Area(c.geom), 0)) bld,
               sum(coalesce(c.buildings_wui, 0) * ST_Area(ST_Intersection(c.geom, a.g)) / nullif(ST_Area(c.geom), 0)) wui,
               ST_Area(a.g::geography) / 10000 ha
        FROM a LEFT JOIN grid_cell c ON c.geom && a.g AND ST_Intersects(c.geom, a.g) GROUP BY a.g""", (g,))
    c = cells[0] if cells else {}
    objs = db.query_rows("""
        WITH a AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326) g)
        SELECT i.id, i.kind, i.name, i.lat, i.lon FROM infra i, a
        WHERE i.kind = ANY(%s) AND i.geom && a.g AND ST_Intersects(i.geom, a.g) ORDER BY i.kind, i.name LIMIT 60""",
                         (g, list(SENSITIVE)))
    roads = []
    if with_roads:
        roads = db.query_rows("""
            WITH a AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326) g)
            SELECT i.kind, coalesce(i.ref, i.name) name, count(*) n FROM infra i, a
            WHERE i.kind = ANY(%s) AND i.geom && a.g AND ST_Intersects(i.geom, a.g)
            GROUP BY 1, 2 ORDER BY 1, 2 LIMIT 20""", (g, list(ROADS)))
    ev = []
    for f in evac or []:
        if db.query_rows("SELECT ST_Intersects(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326), ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)) x",
                         (g, json.dumps(f["geom"])))[0]["x"]:
            ev.append({"id": f["id"], "label": f["label"] or "droga ewakuacji"})
    return {"ha": round(c.get("ha") or 0, 1), "population": round(c.get("pop") or 0), "buildings": round(c.get("bld") or 0),
            "buildings_wui": round(c.get("wui") or 0),
            "objects": [{"id": o["id"], "kind": o["kind"], "label": SENSITIVE[o["kind"]], "name": o["name"], "lat": o["lat"],
                         "lon": o["lon"]} for o in objs],
            "seveso": [{"id": o["id"], "kind": o["kind"], "name": o["name"]} for o in objs if o["kind"] in SEVESO],
            "roads": [{"kind": r["kind"], "label": ROADS[r["kind"]], "name": r["name"]} for r in roads],
            "evac": ev}


def water(lat: float, lon: float, km: float = WATER_KM, limit: int = 12, hydrants: bool = True) -> list[dict]:
    """Punkty wody w promieniu: punkty czerpania / zbiorniki ppoż. (OSM), zbiorniki i jeziora (infra) oraz hydranty
    (`ops_hydrant`, gdy wczytane — z rodzajem, średnicą i wydajnością, jeśli są w OSM)."""
    pt = "ST_SetSRID(ST_MakePoint(%s, %s), 4326)"
    hyd = hydrants and bool(db.query_rows("SELECT to_regclass('ops_hydrant') t")[0]["t"])
    hsql = f"""UNION ALL
          SELECT 'hyd:' || id, 'hydrant', coalesce(name, ''), ST_Y(geom), ST_X(geom), ST_DistanceSphere(geom, {pt}),
                 type, diameter, flow_lpm FROM ops_hydrant WHERE geom && ST_Expand({pt}, %s)""" if hyd else ""
    args = [lon, lat, lon, lat, km / 70, lon, lat, lon, lat, lon, lat, km / 70]
    if hyd:
        args += [lon, lat, lon, lat, km / 70]
    rows = db.query_rows(f"""
        SELECT * FROM (
          SELECT 'osm:' || id id, coalesce(subkind, 'woda') sub, name, ST_Y(geom) lat, ST_X(geom) lon,
                 ST_DistanceSphere(geom, {pt}) m, NULL::text htype, NULL::int diameter, NULL::int flow_lpm FROM ops_point
          WHERE kind = 'woda' AND geom && ST_Expand({pt}, %s)
          UNION ALL
          SELECT id, kind, name, lat, lon, ST_DistanceSphere(ST_ClosestPoint(geom, {pt}), {pt}) m, NULL, NULL, NULL FROM infra
          WHERE kind IN ('zbiornik', 'jezioro') AND geom && ST_Expand({pt}, %s) {hsql}) x
        WHERE m <= %s ORDER BY m LIMIT %s""", (*args, km * 1000, limit))
    sub = {"hydrant": "hydrant", "fire_hydrant": "hydrant", "water_tank": "zbiornik ppoż.", "suction_point": "punkt czerpania",
           "zbiornik": "zbiornik wodny", "jezioro": "jezioro", "pond": "staw", "fire_water_pond": "zbiornik ppoż.", "woda": "woda"}
    htype = {"underground": "podziemny", "pillar": "nadziemny", "wall": "ścienny", "pipe": "rura"}
    out = []
    for r in rows:
        x = {"id": r["id"], "kind": sub.get(r["sub"], r["sub"]), "name": r["name"] or None, "lat": r["lat"], "lon": r["lon"],
             "m": round(r["m"])}
        if r["sub"] == "hydrant":
            x.update({"hydrant_type": htype.get(r["htype"], r["htype"]), "diameter": r["diameter"], "flow_lpm": r["flow_lpm"]})
        out.append(x)
    return out


def seveso_near(lat: float, lon: float, km: float = SEVESO_KM) -> list[dict]:
    pt = "ST_SetSRID(ST_MakePoint(%s, %s), 4326)"
    rows = db.query_rows(f"""SELECT id, kind, name, lat, lon, round(ST_DistanceSphere(geom, {pt})::numeric)::int m FROM infra
                             WHERE kind IN ('seveso_zdr', 'seveso_zzr') AND geom && ST_Expand({pt}, %s)
                               AND ST_DistanceSphere(geom, {pt}) <= %s ORDER BY m LIMIT 5""",
                         (lon, lat, lon, lat, km / 70, lon, lat, km * 1000))
    return [{**r, "label": SEVESO[r["kind"]]} for r in rows]


SPREAD_NOTE = {
    "siatka": "Poglądowo: siatka 30 m — paliwo z pokrycia terenu (WorldCover, sosna wg BDL), rzeźba z NMT (stok przyspiesza "
              "ogień pod górę), wody i zabudowa zatrzymują; stały wiatr, bez działań gaśniczych i przerzutów.",
    "elipsa": "Poglądowo: model eliptyczny, jednorodne paliwo, stały wiatr, bez działań gaśniczych.",
}


def spread_model(inc: dict, cond: dict | None = None):
    """Model na siatce (czas dojścia ognia) — None, gdy brak danych o paliwie (wtedy elipsa)."""
    from .analytics import spread_grid
    cond = cond or conditions(inc)
    return spread_grid.run(inc["lat"], inc["lon"], cond, max(HOURS))


def spread(inc: dict, cond: dict | None = None, evac: list[dict] | None = None, model=None) -> list[dict]:
    cond = cond or conditions(inc)
    model = model if model is not None else spread_model(inc, cond)
    out = []
    for h in HOURS:
        f = model.feature(float(h)) if model else None
        if f is None:
            f = ellipse(inc["lat"], inc["lon"], float(cond["isi"]), float(cond["wind_kmh"]), float(cond["wind_from"]), float(h),
                        cond["landcover"])
            f["properties"]["model"] = "elipsa"
        f["properties"]["exposure"] = exposure(f["geometry"], evac=evac)
        out.append(f)
    return out


def tactical(iid: int) -> dict:
    """Pełny obraz taktyczny zdarzenia: warunki, rysunek z analizą stref, rozprzestrzenianie (pożar lasu), woda, Seveso."""
    ensure()
    inc = live.get(iid)
    cond = conditions(inc)
    feats = features(iid)
    evac = [f for f in feats if f["kind"] == "ewakuacja"]
    for f in feats:
        if f["kind"] in ("strefa", "sektor"):
            f["analysis"] = exposure(f["geom"], with_roads=f["kind"] == "strefa", evac=evac)
    sp = spread(inc, cond, evac) if inc["kind"] in SPREAD_KINDS else []
    from . import hazmat, search
    sp_model = (sp[0]["properties"].get("model") if sp else None) or "elipsa"
    out = {"incident_id": iid, "kind": inc["kind"], "conditions": cond, "features": feats, "spread": sp,
           "water": water(inc["lat"], inc["lon"]), "seveso": seveso_near(inc["lat"], inc["lon"]),
           "hours": list(HOURS), "spread_note": SPREAD_NOTE[sp_model], "spread_model": sp_model,
           "hazmat": hazmat.block(inc, cond, exposure), "search": search.summary(feats)}
    out["warnings"] = warnings(inc, out) + hazmat.warnings(out["hazmat"])
    out["terrain"] = _terrain(iid)
    out["swarm"] = _swarm(iid)
    return out


SWARM_FACTS = ("wiatr_za_60", "ogien_za_60", "burza_eta", "woda_min", "potrzeby_woda", "plan_sil")


def _swarm(iid: int) -> dict | None:
    """Co rój wie o zdarzeniu (fakty z tablicy): wiatr i ogień za 60 min, burza, woda w cysternach — dla mapy i widoku KDR."""
    try:
        from .swarm import blackboard
        fs = {f["key"]: {**(f["value"] or {}), "agent": f["agent"], "at": f["at"]} for f in blackboard.facts(iid)
              if f["key"] in SWARM_FACTS}
        return fs or None
    except Exception as e:  # noqa: BLE001
        log.debug("rój #%s: %s", iid, e)
        return None


def _terrain(iid: int) -> dict | None:
    """Ostatni plan terenowy (AI: trasy, ewakuacja, SD/PPS) — liczony przez obserwatora albo na żądanie."""
    try:
        from .routing import plan
        return plan.compact(plan.latest(iid))
    except Exception as e:  # noqa: BLE001 — brak grafu / tabeli nie może zepsuć mapy taktycznej
        log.debug("plan terenowy #%s: %s", iid, e)
        return None


def warnings(inc: dict, t: dict) -> list[dict]:
    """Ostrzeżenia dla dowodzącego (te same, które obserwator AI zamienia w propozycje)."""
    w = []
    for f in t["spread"]:
        e, h = f["properties"]["exposure"], f["properties"]["hours"]
        reach = []
        if e["buildings"] >= 3:
            reach.append(f"zabudowy (ok. {e['buildings']} bud., {e['population']} os.)")
        if e["objects"]:
            reach.append(", ".join(sorted({o["label"] for o in e["objects"]})))
        if e["evac"]:
            reach.append("drogi ewakuacji " + ", ".join(f"„{x['label']}”" for x in e["evac"]))
        if e["roads"]:
            reach.append("drogi " + ", ".join(sorted({(r["name"] or r["label"]) for r in e["roads"]}))[:80])
        if reach:
            w.append({"code": f"spread{h:g}", "hours": h, "level": "critical" if h <= 3 else "serious",
                      "text": f"W ciągu {h:g} h (poglądowo, wiatr {t['conditions']['wind_kmh']:g} km/h z {_dir(t['conditions']['wind_from'])}) "
                              f"ogień może dojść do: {'; '.join(reach)}."})
            if h <= 3:
                break
    for f in t["features"]:
        a = f.get("analysis")
        if f["kind"] == "strefa" and a and a["seveso"]:
            w.append({"code": f"seveso_zone{f['id']}", "level": "critical",
                      "text": f"W strefie „{f['label'] or 'zagrożenia'}” zakład Seveso: " + "; ".join(s["name"] or s["kind"] for s in a["seveso"])
                              + " — uzgodnij działania z operatorem zakładu (plan operacyjno-ratowniczy)."})
    if t["seveso"] and inc["kind"] in ("pozar_lasu", "pozar_budynku", "chemiczne"):
        s = t["seveso"][0]
        w.append({"code": f"seveso_near{s['id']}", "level": "serious",
                  "text": f"{s['label'].capitalize()} {s['name'] or ''} {s['m']} m od zdarzenia — sprawdź kierunek wiatru i plan zakładu."})
    return w


# ------------------------------------------------------------------ obserwator
def check(inc: dict) -> list[dict]:
    """Ostrzeżenia mapy taktycznej → propozycje wpisu do osi czasu (raz na zmianę warunków / rysunku)."""
    from .ai import proposals
    if inc["kind"] not in SPREAD_KINDS and inc["kind"] not in ("pozar_budynku", "chemiczne"):
        if not db.query_rows("""SELECT 1 FROM op_feature WHERE incident_id = %s AND removed_at IS NULL AND kind = 'strefa'
                                UNION ALL SELECT 1 FROM op_incident WHERE id = %s AND tactical ? 'hazmat'""",
                             (inc["id"], inc["id"])):
            return []
    try:
        t = tactical(inc["id"])
    except Exception as e:  # noqa: BLE001 — brak warstw (siatka, infrastruktura) nie zatrzymuje obserwatora
        log.debug("mapa taktyczna #%s: %s", inc["id"], e)
        return []
    out = []
    c = t["conditions"]
    sig = hashlib.sha1(json.dumps([c["wind_kmh"], c["wind_from"], c["isi"], c["landcover"]]).encode()).hexdigest()[:8]
    for w in t["warnings"]:
        if w["code"].startswith("hz_obj"):      # obiekty w strefach hazmat → propozycja polecenia ewakuacji (hazmat.observe)
            continue
        dedup = f"tac:{inc['id']}:{w['code']}:{sig if w['code'].startswith('spread') else ''}"
        p = proposals.create("wpis", {"text": "Ostrzeżenie: " + w["text"], "log_kind": "uwaga"},
                             "Mapa taktyczna: " + ("rozprzestrzenianie (model eliptyczny) przecina zabudowę / obiekty / drogi."
                                                   if w["code"].startswith("spread") else "substancja niebezpieczna (strefy od KDR)."
                                                   if w["code"].startswith("hz_") else "zakład Seveso w strefie lub w pobliżu."),
                             incident_id=inc["id"], source="mapa taktyczna", evidence={"code": w["code"], "conditions": c},
                             dedup=dedup, ttl_min=60)
        if p:
            out.append(p)
    return out
