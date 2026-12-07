"""API systemu Delta: wspólny obraz sytuacji (wszystkie zagrożenia, siły, ostrzeżenia) i rekomendacje."""
from __future__ import annotations

import json

import pandas as pd
from datetime import date, timedelta

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field

from .. import db
from ..delta import actions, engine, llm, resources, scenarios
from .ops import _audit, _author, _cache, _cached, _guard_write

router = APIRouter(prefix="/api/delta")


def _scn(scenario: str | None) -> str:
    """'' = stan rzeczywisty; id ćwiczenia; albo wydanie odtworzenia „powodz2024@2024-09-12”."""
    s = scenario or ""
    if s:
        try:
            x = scenarios.get(s)
        except KeyError:
            x = None
        if x is None or (x.kind == "replay" and scenarios.SEP not in s):
            raise HTTPException(404, "Nieznany scenariusz")
    return s


def _issued(scenario: str = "") -> date:
    r = db.query_rows("SELECT max(issued) d FROM delta_reco WHERE scenario = %s", (scenario,))
    h = db.query_rows("SELECT min(date) d FROM hazard_cell WHERE scenario = %s AND date >= current_date - 1", (scenario,))
    return (r and r[0]["d"]) or (h and h[0]["d"]) or date.today()


def _scenario_label(s: str) -> str | None:
    if not s:
        return None
    x = scenarios.get(s)
    return f"{x.name} (wydanie {s.partition(scenarios.SEP)[2]})" if x.kind == "replay" else x.name


@router.get("/meta")
def meta():
    d0 = _issued()
    res = db.query_rows("SELECT bool_or(sample) s, count(*) n FROM ops_unit")[0]
    return {"issued": d0.isoformat(), "days": [(d0 + timedelta(days=k)).isoformat() for k in range(engine.HORIZON)],
            "hazards": engine.HAZARDS, "levels": engine.LEVELS, "equipment": resources.EQUIPMENT,
            "unit_status": resources.STATUS, "llm_provider": llm.provider_name(), "sample_resources": bool(res["s"]),
            "units": res["n"], "scenarios": [x.as_meta() for x in scenarios.SCENARIOS.values()],
            "replays": [x.as_meta() for x in scenarios.REPLAYS.values()],
            "thresholds": {"gust_kmh": engine.GUST, "tmax_c": engine.TMAX, "tmin_c": engine.TMIN,
                                               "snow_cm": engine.SNOW, "precip_mm": engine.PRECIP, "calibrated": engine.CALIBRATED}}


@router.get("/hazards")
def hazards(k: int = 0, scenario: str | None = None):
    """Komórki z poziomem ≥ 1 na dzień k (0..3): poziomy dla każdego zagrożenia."""
    s = _scn(scenario)
    d = _issued(s) + timedelta(days=k)
    rows = db.query_rows("""SELECT h3, jsonb_object_agg(hazard, level) lv, max(level) mx,
                                   (array_agg(hazard ORDER BY score DESC))[1] top, round(max(prob)::numeric, 2) p,
                                   jsonb_object_agg(hazard, round(prob::numeric, 2)) FILTER (WHERE prob IS NOT NULL) pr
                            FROM hazard_cell WHERE date = %s AND scenario = %s GROUP BY h3""", (d, s))
    out = []
    for r in rows:
        x = {"h3": r["h3"], "lv": r["lv"], "mx": r["mx"], "top": r["top"]}
        if r["p"] is not None:
            x["p"] = float(r["p"])      # P(≥ umiarkowane): prognoza zespołowa / model skutków (maks. i per zagrożenie)
            x["pr"] = r["pr"]
        out.append(x)
    return out


@router.get("/issues")
def issues(limit: int = 60):
    """Archiwum wydań stanu rzeczywistego (najnowsze najpierw): czas, statystyki zagrożeń, liczba zadań."""
    from ..delta import archive
    return archive.issues(min(limit, 500))


@router.get("/quality")
def quality():
    """Jakość Delty: kalibracja progów na interwencjach PSP, rzetelność klas ryzyka pożarowego, ocena miesięczna wydań."""
    from ..delta import calibrate, verify
    db.execute(calibrate.DDL)
    db.execute(verify.DDL)
    cal = db.query_rows("SELECT * FROM delta_calibration ORDER BY hazard DESC, variable, level")
    fire = db.query_rows("SELECT * FROM delta_fire_reliability ORDER BY risk_class")
    skill = db.query_rows("SELECT * FROM delta_skill_monthly ORDER BY month DESC, hazard, lead, level")
    return {"calibration": cal, "fire": fire, "skill": skill, "calibrated": engine.CALIBRATED,
            "impact": _impact_summary(), "ensemble": _ensemble_info(), "gfm": _gfm_validation(), "rain_obs": _rain_obs_info(),
            "winter": _winter_eval(),
            "thresholds": {"gust_max": engine.GUST, "precip": engine.PRECIP, "snow": engine.SNOW},
            "expert": {"gust_max": engine.GUST_DEFAULT, "precip": engine.PRECIP_DEFAULT, "snow": engine.SNOW_DEFAULT}}


def _winter_eval() -> dict | None:
    """Zima na skutkach (delta/winter_eval.py → winter_eval.json): ocena reguł przed/po, zdarzenia, progi w użyciu."""
    from ..delta import winter_eval
    w = winter_eval.load()
    if not w or not w.get("eval"):
        return None
    return {**w, "tmin": engine.TMIN, "tmin_expert": engine.TMIN_DEFAULT, "freezing": engine.FREEZING_RULE}


def _impact_summary() -> dict:
    from ..delta import impact
    m = impact.meta()
    return {"p_level": m.get("p_level"), "hazards": {
        h: {k: v[k] for k in ("adopted", "label", "variable", "eval", "eval_synop", "gauge", "period", "importance", "deciles") if k in v}
        for h, v in m.get("hazards", {}).items()}}


def _rain_obs_info() -> dict | None:
    """Opad obserwowany: kalibracja radaru do posterunków telemetrycznych, aktywne posterunki, progi doby 0."""
    from ..delta import observed
    from ..ingest import radar as rd
    from ..ingest import telemetry
    try:
        db.execute(telemetry.DDL)
        st = db.query_rows("""SELECT count(DISTINCT station) n, max(ts) t, min(ts) t0 FROM tele_obs
                              WHERE ts >= now() - interval '24 hours'""")[0]
        days = db.query_rows("SELECT count(DISTINCT date) n FROM tele_daily")[0]["n"]
    except Exception:  # noqa: BLE001
        return None
    return {"calibration": rd.calibration(), "stations_24h": st["n"], "last": st["t"].isoformat() if st["t"] else None,
            "since": st["t0"].isoformat() if st["t0"] else None, "days_collected": days,
            "thresholds": {str(k): v for k, v in observed.RAIN.items()}}


def _ensemble_info() -> dict | None:
    from ..ingest import ensemble
    x = ensemble.info()
    for k in ("fetched_at", "run"):
        if x and x.get(k):
            x[k] = x[k].isoformat()
    return x


def _gfm_validation() -> dict | None:
    from pathlib import Path
    p = Path(engine.__file__).with_name("gfm_validation.json")
    return json.loads(p.read_text()) if p.exists() else None


@router.get("/impact")
def impact_view(scenario: str | None = None):
    """Model skutków: ocena na 2025 (CSI model vs progi), ważność cech, kalibracja w decylach, spodziewane interwencje
    komend PSP w bieżącym wydaniu (mediana i zakres 10–90% z członków prognozy zespołowej)."""
    s = _scn(scenario)
    try:
        rows = db.query_rows("""SELECT i.kppsp_id, a.name, i.date, i.hazard, i.n, i.n_lo, i.n_hi, i.p2, i.p3, i.ens
                                FROM delta_impact i LEFT JOIN admin_unit a ON a.id = i.kppsp_id
                                WHERE i.scenario = %s AND i.date >= %s ORDER BY i.n DESC LIMIT 400""", (s, _issued(s)))
    except Exception:  # noqa: BLE001 — tabela jeszcze nie istnieje
        rows = []
    for r in rows:
        r["date"] = r["date"].isoformat()
        for k in ("n", "n_lo", "n_hi", "p2", "p3"):
            r[k] = None if r[k] is None or (k in ("p2", "p3") and not r["ens"]) else round(float(r[k]), 2)
    return {**_impact_summary(), "forecast": rows, "ensemble": _ensemble_info()}


@router.get("/observed")
def observed(date: str | None = None):
    """Zalew zaobserwowany z satelity (GFM / Sentinel-1): ostatnia obserwacja nie starsza niż 4 dni przed `date`
    (domyślnie dziś) — komórki r6 z powierzchnią zalewu i budynkami w zalewie."""
    from datetime import date as _d
    try:
        day = _d.fromisoformat(date) if date else _d.today()
    except ValueError:
        raise HTTPException(400, "Zła data")
    try:
        m = db.query_rows("""SELECT day, window_days, fetched_at, obs_km2, bld_obs, cells FROM gfm_meta
                             WHERE day BETWEEN %s AND %s AND tiles > 0 ORDER BY day DESC LIMIT 1""", (day - timedelta(days=4), day))
    except Exception:  # noqa: BLE001
        m = []
    if not m:
        return {"day": None, "cells": []}
    x = m[0]
    cells = db.query_rows("SELECT h3, round(obs_km2::numeric, 2) km2, round(bld_obs::numeric) bld FROM gfm_cell WHERE day = %s",
                          (x["day"],))
    w = x["window_days"] or 3
    return {"day": x["day"].isoformat(), "from": (x["day"] - timedelta(days=w - 1)).isoformat(), "window_days": w,
            "obs_km2": round(float(x["obs_km2"] or 0), 1), "bld_obs": round(float(x["bld_obs"] or 0)),
            "cells": [{"h3": c["h3"], "km2": float(c["km2"]), "bld": int(c["bld"])} for c in cells]}


@router.get("/archive/hazards")
def archive_hazards(date: str):
    """Siatka zagrożeń na dzień przeszły — z ostatniego wydania wydanego tego dnia (historia na osi czasu)."""
    from datetime import date as _d
    from ..delta import archive
    try:
        day = _d.fromisoformat(date)
    except ValueError:
        raise HTTPException(400, "Zła data")
    issue, cells = archive.hazards_on(day)
    return {"issue": issue, "cells": cells}


@router.get("/cell/{h3}")
def cell(h3: str, scenario: str | None = None):
    s = _scn(scenario)
    rows = db.query_rows("""SELECT date, hazard, level, reasons, prob FROM hazard_cell WHERE h3 = %s AND date >= %s
                            AND scenario = %s ORDER BY date, level DESC""", (h3, _issued(s), s))
    g = db.query_rows("""SELECT g.h3, g.t_psp, g.t_osp, g.n_psp_20, g.hydrants, g.buildings, g.lc_forest,
                                g.bld_q10, g.bld_q1, g.bld_q02, g.flood_q1_km2,
                                a.name pow, k.name kppsp
                         FROM grid_cell g LEFT JOIN admin_unit a ON a.id = g.pow_id LEFT JOIN admin_unit k ON k.id = g.kppsp_id
                         WHERE g.h3 = %s""", (h3,))
    if not g:
        raise HTTPException(404, "Nieznana komórka")
    reach = db.query_rows("""SELECT u.id, u.name, u.status, r.minutes, ST_Y(s.geom) lat, ST_X(s.geom) lon, s.kind,
                                    coalesce((SELECT jsonb_object_agg(type, count) FROM ops_equipment e WHERE e.unit_id = u.id), '{}') equipment
                             FROM station_reach r JOIN ops_unit u ON u.station_id = r.station_id
                             LEFT JOIN fire_station s ON s.id = r.station_id
                             WHERE r.h3 = %s ORDER BY r.minutes LIMIT 8""", (h3,))
    for r in rows:
        r["date"] = r["date"].isoformat()
    return {"cell": g[0], "hazards": rows, "nearest_psp": reach, "infra": _cell_infra(h3),
            "radar24": _cell_radar(h3) if not s else None}


_OBS: dict = {}


def _obs_field(hours: int) -> dict:
    """Pole opadu obserwowanego {h3: mm} z pamięcią 120 s (szczegóły komórek i eksport demo pytają wielokrotnie)."""
    import time
    from ..ingest import radar as rd
    hit = _OBS.get(hours)
    if hit and time.monotonic() - hit[0] < 120:
        return hit[1]
    df = rd.sums(hours)
    v = {} if df.empty else dict(zip(df.h3, df.mm.astype(float)))
    _OBS[hours] = (time.monotonic(), v)
    return v


def _cell_radar(h3: str) -> dict | None:
    """Opad obserwowany w komórce: 1 / 3 / 24 h (radar po kalibracji; przy posterunku — skorygowany pomiarem)."""
    from ..ingest import radar as rd
    try:
        out = {}
        for hrs in (1, 3, 24):
            out[f"h{hrs}"] = round(_obs_field(hrs).get(h3, 0.0), 1)
        if not any(out.values()) and not db.query_rows("SELECT 1 FROM radar_accum WHERE h3 = %s LIMIT 1", (h3,)):
            return None
    except Exception:  # noqa: BLE001 — brak tabel
        return None
    cal = rd.calibration()
    return {**out, "mm": out["h24"], "calibrated": cal["calibrated"]}


def _cell_infra(h3: str) -> dict:
    """Infrastruktura w komórce: obiekty (krytyczność ≥ 2 imiennie, reszta zliczona) i km linii."""
    from ..ingest.infra import KINDS
    try:
        pts = db.query_rows("""SELECT id, kind, name, crit, isok FROM infra WHERE h3 = %s AND length_km IS NULL
                               ORDER BY crit DESC, isok DESC, name LIMIT 400""", (h3,))
        ln = db.query_rows("""SELECT i.kind, round(sum(c.km)::numeric, 1) km, round(sum(c.km_q1)::numeric, 1) km_q1
                              FROM infra_line_cell c JOIN infra i USING (id) WHERE c.h3 = %s GROUP BY 1 ORDER BY 2 DESC""", (h3,))
    except Exception:  # noqa: BLE001 — brak tabel infra
        return {"objects": [], "counts": {}, "lines": []}
    counts: dict[str, int] = {}
    for p in pts:
        counts[KINDS[p["kind"]][0]] = counts.get(KINDS[p["kind"]][0], 0) + 1
    return {"objects": [{**p, "label": KINDS[p["kind"]][0]} for p in pts if p["crit"] >= 2][:25], "counts": counts,
            "lines": [{"label": KINDS[r["kind"]][0], "km": float(r["km"]), "km_q1": float(r["km_q1"] or 0)} for r in ln]}


@router.get("/recommendations")
def recommendations(area: str | None = None, hazard: str | None = None, limit: int = 300, scenario: str | None = None,
                    scope: str | None = None):
    """`area` — dokładnie ta jednostka; `scope` — obszar pulpitu (pl / woj / komenda / gmina, z rekomendacjami
    z poziomu wyższego, które go obejmują; patrz api/area.py)."""
    s = _scn(scenario)
    if scope and scope != "pl":
        from . import area as area_api
        rows = area_api.scoped_recommendations(scope, s, _issued(s), limit=1000)
        if hazard:
            rows = [r for r in rows if r.get("hazard") == hazard]
        return area_api.with_status(rows[:limit])
    where, p = ["issued = %s", "scenario = %s"], [_issued(s), s]
    if area:
        where.append("area_id = %s")
        p.append(area)
    if hazard:
        where.append("hazard = %s")
        p.append(hazard)
    rows = [r["payload"] for r in db.query_rows(
        f"SELECT payload FROM delta_reco WHERE {' AND '.join(where)} ORDER BY rank LIMIT %s", p + [limit])]
    ids = [r["id"] for r in rows]
    cur, prev = actions.current(ids), actions.previous(ids)
    for r in rows:
        c = cur.get(r["id"])
        r["status"] = c["status"] if c else "nowa"
        r["status_info"] = c
        r["prev_status"] = prev.get(r["id"])
    return rows


class RecoStatusIn(BaseModel):
    status: str
    comment: str | None = Field(default=None, max_length=500)
    author: str | None = Field(default=None, max_length=80)


def _who(u: dict | None) -> str:
    return (u or {}).get("display_name") or (u or {}).get("login") or "dyżurny"


def _team_emit(kind, text, area, ref_type, ref_id, u) -> None:
    """Zdarzenie dla zespołu (dzwonek, Sztab, SSE). Błąd strumienia nie może zablokować decyzji."""
    try:
        from .. import team
        team.emit(kind, text, area, ref_type, ref_id, u)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("team.emit")


@router.post("/recommendations/{reco_id:path}/status")
def reco_status(reco_id: str, body: RecoStatusIn):
    """Decyzja o rekomendacji. Przy kontach podpisuje ją konto (dyżurny / admin) z obszaru rekomendacji."""
    u = _guard_write("reco")
    area = db.query_rows("SELECT area_id FROM delta_reco WHERE id = %s", (reco_id,))
    if u is not None:
        from .auth import require_area
        if not area:
            raise HTTPException(404, "nieznana rekomendacja")
        require_area(u, area[0]["area_id"])
    try:
        out = actions.set_status(reco_id, body.status, body.comment, _author(u, body.author), (u or {}).get("id"))
        _audit("reco_status", "reco", reco_id, {"status": body.status, "comment": body.comment},
               area[0]["area_id"] if area else None)
        t = db.query_rows("SELECT payload->>'title' t FROM delta_reco WHERE id = %s", (reco_id,))
        _team_emit("reco_status", f"{_who(u) if u else (body.author or 'dyżurny')}: {body.status} — "
                   f"{(t[0]['t'] if t else None) or reco_id}" + (f" ({body.comment})" if body.comment else ""),
                   area[0]["area_id"] if area else None, "reco", reco_id, u)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    for k in [k for k in _cache if k.startswith(("brief:", "area:"))]:
        _cache.pop(k, None)                      # briefing i pulpity pokazują statusy — odśwież
    return out


@router.get("/recommendations/{reco_id:path}/log")
def reco_log(reco_id: str):
    return actions.history(reco_id)


@router.get("/journal")
def journal(scenario: str | None = None, limit: int = 100):
    return actions.journal(_scn(scenario), min(limit, 500))


def hazard_summary(d0: date, scenario: str = "") -> list[dict]:
    rows = db.query_rows("""
        SELECT hazard, max(level) mx, count(DISTINCT h3) FILTER (WHERE level >= 2) c2,
               count(DISTINCT h3) FILTER (WHERE level >= 3) c3,
               (array_agg(date ORDER BY level DESC, date))[1] peak
        FROM hazard_cell WHERE date >= %s AND scenario = %s GROUP BY hazard""", (d0, scenario))
    reasons = db.query_rows("""
        SELECT hazard, r, count(*) n FROM hazard_cell, unnest(reasons) r WHERE date >= %s AND level >= 2 AND scenario = %s
        GROUP BY 1, 2 ORDER BY 1, 3 DESC""", (d0, scenario))
    top: dict[str, list[str]] = {}
    for r in reasons:
        if len(top.setdefault(r["hazard"], [])) < 3:
            top[r["hazard"]].append(r["r"].split(":")[0] if r["r"].startswith("wodowskaz") else r["r"])
    by = {r["hazard"]: r for r in rows}
    out = []
    for hz, name in engine.HAZARDS.items():
        r = by.get(hz, {"mx": 0, "c2": 0, "c3": 0, "peak": None})
        out.append({"hazard": hz, "name": name, "max_level": r["mx"], "level_name": engine.LEVELS[r["mx"]],
                    "cells_2plus": r["c2"], "cells_3plus": r["c3"], "peak_date": r["peak"].isoformat() if r["peak"] else None,
                    "top_reasons": list(dict.fromkeys(top.get(hz, [])))})
    return out


@router.get("/summary")
def summary(scenario: str | None = None):
    s = _scn(scenario)
    d0 = _issued(s)
    return {"issued": d0.isoformat(), "scenario": s, "hazards": hazard_summary(d0, s), "resources": resources.summary(),
            "recommendations": db.query_rows("SELECT kind, count(*) n FROM delta_reco WHERE issued = %s AND scenario = %s GROUP BY 1",
                                             (d0, s))}


@router.get("/warnings")
def warnings(scenario: str | None = None):
    """Ostrzeżenia IMGW w horyzoncie z geometrią obszarów (uproszczoną); w ćwiczeniu + ostrzeżenia syntetyczne."""
    s = _scn(scenario)
    d0 = _issued(s)
    return _cached(f"warn:{d0}:{s}", 600, lambda: _warnings(d0, s))


def _warnings(d0: date, scenario: str = "") -> dict:
    wdf = engine._active_warnings(d0, scenarios.get(scenario))
    ws = [{k: (None if (isinstance(v, float) and v != v) else v) for k, v in r.items()} for r in wdf.to_dict("records")]
    for w in ws:
        w["text"] = (w.get("text") or "")[:600]
        w["level"] = int(w["level"] or 0)
        w["probability"] = int(w.get("probability") or 0)
    ws.sort(key=lambda w: (-w["level"], str(w["valid_from"])))
    areas = sorted({a for w in ws for a in (w["areas"] or [])})
    geo = db.query_rows("""SELECT id, name, ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, 0.01), 3) g
                           FROM admin_unit WHERE id = ANY(%s)""", (areas,))
    by = {g["id"]: g for g in geo}
    feats = []
    for a in areas:
        if a not in by:
            continue
        here = [w for w in ws if a in (w["areas"] or [])]
        hz = [engine.warning_hazard(w["event"]) for w in here]
        # poziom obszaru tylko ze zdarzeń przypisanych do zjawiska (mgła, przymrozki: na liście, bez koloru na mapie)
        lvs = [engine.warning_level(w["source"], w["level"], w["event"]) for w, h in zip(here, hz) if h]
        if not lvs:
            continue
        lv = max(lvs)
        feats.append({"type": "Feature", "geometry": json.loads(by[a]["g"]),
                      "properties": {"id": a, "name": by[a]["name"], "level": lv, "hazards": sorted({h for h in hz if h}),
                                     "events": sorted({w["event"] for w in here})}})
    for w in ws:
        w["valid_from"], w["valid_to"] = pd.Timestamp(w["valid_from"]).isoformat(), pd.Timestamp(w["valid_to"]).isoformat()
        w["hazard"] = engine.warning_hazard(w["event"])
        w["n_areas"] = len(w.pop("areas") or [])
    return {"warnings": ws, "areas": {"type": "FeatureCollection", "features": feats}}


@router.get("/hydro")
def hydro(scenario: str | None = None):
    s = _scn(scenario)
    rows = engine._hydro_status(scenarios.get(s), _issued(s))
    out = []
    for r in rows.itertuples():
        lvl, why = engine.hydro_level(r)
        out.append({"id": r.id, "name": r.name, "river": r.river, "lat": round(r.lat, 4), "lon": round(r.lon, 4),
                    "level_cm": r.level_cm, "warn_cm": None if r.warn_cm != r.warn_cm else r.warn_cm,
                    "alarm_cm": None if r.alarm_cm != r.alarm_cm else r.alarm_cm, "status": lvl, "why": why,
                    "ts": r.ts.isoformat()})
    return out


@router.get("/units")
def units(kind: str | None = None):
    """Kompaktowa lista jednostek na mapę: [id, nazwa, rodzaj, ksrg, status, lat, lon, {sprzęt}]."""
    return [[u["id"], u["name"], u["kind"], u["ksrg"], u["status"], u["lat"], u["lon"], u["equipment"]]
            for u in resources.list_units(kind=kind)]


@router.get("/units/{uid}")
def unit(uid: str):
    u = resources.list_units_by_id(uid)
    if not u:
        raise HTTPException(404, "Nieznana jednostka")
    return u


@router.get("/nowcast/meta")
def nowcast_meta():
    """Nowcast 0–12 h: godziny, czas przebiegu, rekomendacje „najbliższe godziny”."""
    from ..delta import nowcast
    from ..ingest import nowcast as ing
    db.execute(ing.DDL)
    run = db.query_rows("SELECT max(run_at) r FROM nowcast_raw")[0]["r"]
    return {"run_at": run.isoformat() if run else None, "hours": nowcast.hours(), "step_deg": ing.STEP,
            "source": "Open-Meteo, ICON-D2 / ICON-EU (icon_seamless)", "recommendations": nowcast.recommendations()}


@router.get("/radar")
def radar():
    """Burze z radaru IMGW: czas skanu, aktualność i komórki ≥ 45 dBZ z trajektorią 0–120 min."""
    from datetime import datetime, timezone
    from ..ingest import radar as rd
    db.execute(rd.DDL)
    m = db.query_rows("SELECT ts, prev_ts, fetched_at, n_cells, source FROM radar_meta WHERE id = 1")
    if not m:
        return {"ts": None, "cells": [], "stale": True}
    m = m[0]
    age = (datetime.now(timezone.utc) - m["ts"]).total_seconds() / 60
    cells = db.query_rows("""SELECT id, lat, lon, area_km2, dbz_max, rain_mmh, speed_kmh, dir_deg, matched, track
                             FROM radar_cell ORDER BY dbz_max DESC""")
    return {"ts": m["ts"].isoformat(), "prev_ts": m["prev_ts"].isoformat() if m["prev_ts"] else None,
            "age_min": round(age), "stale": age > rd.MAX_AGE_MIN, "source": m["source"],
            "thresholds": {"storm_dbz": rd.STORM_DBZ, "core_dbz": rd.CORE_DBZ}, "cells": cells}


@router.get("/radar/accum")
def radar_accum(hours: int = 24):
    """Opad obserwowany z ostatnich `hours` godzin (1 / 3 / 6 / 24): radar CMAX (Z–R) × współczynnik kalibracji do
    posterunków telemetrycznych IMGW, przy posterunkach skorygowany ich pomiarem; do tego punkty posterunków."""
    from ..ingest import radar as rd
    from ..ingest import telemetry
    hours = max(1, min(hours, 72))
    db.execute(rd.DDL)
    db.execute(telemetry.DDL)
    df = rd.sums(hours)
    cal = df.attrs.get("calibration", {})
    gauges = df.attrs.get("gauges")
    span = db.query_rows("""SELECT min(hour) a, max(hour) b, count(DISTINCT hour) n FROM radar_accum
                            WHERE hour >= date_trunc('hour', now()) - %s::interval""", (f"{hours - 1} hours",))[0]
    cells = [] if df.empty else [{"h3": r.h3, "mm": round(float(r.mm), 1)} for r in df[df.mm >= 0.5].itertuples()]
    g = [] if gauges is None or gauges.empty else [
        {"id": r.station, "name": r.name, "lat": round(float(r.lat), 4), "lon": round(float(r.lon), 4),
         "mm": round(float(r.mm), 1)} for r in gauges.itertuples()]
    last = telemetry.latest()
    return {"hours": hours, "from": span["a"].isoformat() if span["a"] else None,
            "to": span["b"].isoformat() if span["b"] else None, "hours_covered": span["n"] or 0,
            "calibration": cal, "max_mm": max((c["mm"] for c in cells), default=0), "cells": cells, "gauges": g,
            "telemetry_at": last.isoformat() if last else None}


@router.get("/nowcast")
def nowcast_cells(h: int = 0):
    """Komórki z poziomem ≥ 1 w godzinie h (0 = bieżąca) — format jak /hazards."""
    from ..delta import nowcast
    hrs = nowcast.hours()
    if not 0 <= h < len(hrs):
        return []
    rows = db.query_rows("""SELECT h3, jsonb_object_agg(hazard, level) lv, max(level) mx,
                                   (array_agg(hazard ORDER BY level DESC))[1] top
                            FROM nowcast_cell WHERE ts = %s GROUP BY h3""", (hrs[h],))
    return [{"h3": r["h3"], "lv": r["lv"], "mx": r["mx"], "top": r["top"]} for r in rows]


@router.get("/nowcast/cell/{h3}")
def nowcast_cell(h3: str):
    rows = db.query_rows("SELECT ts, hazard, level, reasons FROM nowcast_cell WHERE h3 = %s ORDER BY ts, hazard", (h3,))
    for r in rows:
        r["ts"] = r["ts"].isoformat()
    return rows


@router.get("/eval")
def evaluation(scenario: str = "powodz2024"):
    """Ocena odtworzenia (wyprzedzenie sygnału per komenda) i backtest progów."""
    if scenario not in scenarios.REPLAYS:
        raise HTTPException(404, "Nieznane odtworzenie")
    from ..delta import replay
    db.execute(replay.DDL)
    from ..delta import backtest
    db.execute(backtest.DDL)
    df = db.query_df("SELECT * FROM delta_eval WHERE scenario = %s", (scenario,))
    rows = []
    for r in df.to_dict("records"):
        for c in ("obs_warn", "obs_alarm", "first_signal"):
            r[c] = r[c].isoformat() if r[c] is not None and not pd.isna(r[c]) else None
        for c in ("lead_days", "first_signal_level"):
            r[c] = None if r[c] is None or pd.isna(r[c]) else int(r[c])
        r["stations"] = r["stations"] if isinstance(r["stations"], list) else json.loads(r["stations"] or "[]")
        rows.append(r)
    bt = db.query_rows("SELECT * FROM delta_backtest ORDER BY hazard, variable, level, lead")
    return {"scenario": scenario, "rows": rows, "summary": replay.summarize(df), "backtest": bt}


@router.get("/floodzones")
def floodzones():
    """Komórki r6 ze strefą zagrożenia powodziowego ISOK Q 1%: [h3, km², budynki Q10, Q1, Q0,2]."""
    try:
        rows = db.query_rows("""SELECT h3, flood_q1_km2 km2, bld_q10, bld_q1, bld_q02 FROM grid_cell
                                WHERE flood_q1_km2 >= 0.05 ORDER BY h3""")
    except Exception:  # noqa: BLE001 — przed pierwszym przebiegiem ISOK
        return []
    return [[r["h3"], round(r["km2"], 2), round(r["bld_q10"]), round(r["bld_q1"]), round(r["bld_q02"])] for r in rows]


@router.get("/points")
def points():
    try:
        return db.query_rows("""SELECT id, kind, subkind, name, round(ST_Y(geom)::numeric, 5) lat, round(ST_X(geom)::numeric, 5) lon
                                FROM ops_point""")
    except Exception:  # noqa: BLE001 — przed pierwszym przebiegiem OSM
        return []


@router.get("/briefing")
def briefing(scenario: str | None = None, scope: str | None = None):
    """Briefing kraju albo — ze `scope` — obszaru pulpitu (zagrożenia i rekomendacje tylko z tego obszaru)."""
    s = _scn(scenario)
    d0 = _issued(s)
    scope = None if scope in (None, "", "pl") else scope

    def make():
        recs = recommendations(limit=15, scenario=s, scope=scope)
        ws = _warnings(d0, s)["warnings"]
        hs = hazard_summary(d0, s)
        area_name = None
        if scope:
            from . import area as area_api
            a = area_api.build(scope, s, d0)
            area_name = a["area"]["name"]
            by = {h["hazard"]: h for h in a["hazards"]}
            hs = [{**h, "max_level": by[h["hazard"]]["level"], "level_name": by[h["hazard"]]["level_name"],
                   "cells_2plus": by[h["hazard"]]["cells_2plus"], "cells_3plus": by[h["hazard"]]["cells_3plus"],
                   "peak_date": by[h["hazard"]]["date"], "top_reasons": by[h["hazard"]]["reasons"]} for h in hs]
        ctx = {"issued": d0.isoformat(), "hazard_summary": hs, "recommendations": recs, "area": area_name,
               "warnings": list(dict.fromkeys(f"{w['event']} ({w['n_areas']} obsz.)" for w in ws if w["level"] != -1)),
               "sample_resources": meta()["sample_resources"],
               "exercise": _scenario_label(s)}
        return llm.briefing(ctx)
    return _cached(f"brief:{d0}:{s}:{scope}", 900, make)


# ------------------------------------------------------------------ zapis (rejestr sił i środków)
class UnitIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(PSP|OSP|inna)$")
    lat: float = Field(ge=48.9, le=55.0)
    lon: float = Field(ge=14.0, le=24.3)
    ksrg: bool = True
    staff_ready: int | None = Field(default=None, ge=0, le=500)
    status: str = "gotowa"
    status_note: str | None = Field(default=None, max_length=300)
    equipment: dict[str, int] = {}


@router.put("/units/{uid}")
def put_unit(uid: str, body: UnitIn):
    u = _guard_write("units")
    _unit_area_check(u, uid, body.lat, body.lon)
    if body.status not in resources.STATUS:
        raise HTTPException(422, f"status: {', '.join(resources.STATUS)}")
    bad = [t for t in body.equipment if t not in resources.EQUIPMENT]
    if bad:
        raise HTTPException(422, f"nieznany sprzęt: {', '.join(bad)}")
    out = resources.upsert_unit({**body.model_dump(), "id": uid})
    _audit("unit", "unit", uid, {"name": body.name, "status": body.status, "equipment": body.equipment})
    return out


class StatusIn(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=300)


@router.post("/units/{uid}/status")
def post_status(uid: str, body: StatusIn):
    u = _guard_write("units")
    _unit_area_check(u, uid)
    try:
        resources.set_status(uid, body.status, body.note)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    area = _unit_area(uid)
    _audit("unit_status", "unit", uid, {"status": body.status, "note": body.note}, area)
    out = resources.list_units_by_id(uid)
    _team_emit("unit_status", f"{_who(u)}: {out.get('name') or uid} — {body.status}"
               + (f" ({body.note})" if body.note else ""), area, "unit", uid, u)
    return out


@router.delete("/units/{uid}")
def del_unit(uid: str):
    u = _guard_write("units")
    _unit_area_check(u, uid)
    resources.delete_unit(uid)
    _audit("unit_delete", "unit", uid, {})
    return {"ok": True}


@router.post("/units/import")
def import_units(csv_text: str = Body(..., media_type="text/csv", max_length=5_000_000)):
    u = _guard_write("units")
    if u is not None and u["area_id"] != "pl":
        raise HTTPException(403, "Import rejestru jednostek — tylko konto z obszarem całego kraju")
    try:
        out = resources.import_csv(csv_text)
        _audit("units_import", "unit", None, {"result": out})
        return out
    except Exception as e:  # noqa: BLE001 — błędny plik
        raise HTTPException(422, f"nie udało się odczytać CSV: {e}") from e


@router.post("/run")
def run_engine(scenario: str | None = None):
    _guard_write("run")
    out = engine.run(scenario=_scn(scenario))
    _audit("run", "delta", scenario or "", {})
    return out


def _unit_area_check(u: dict | None, uid: str, lat: float | None = None, lon: float | None = None) -> None:
    """Jednostka (siły i środki) w obszarze konta: komenda powiatowa PSP z położenia jednostki."""
    if u is None or u["area_id"] == "pl":
        return
    from .auth import require_area
    require_area(u, _unit_area(uid, lat, lon))


def _unit_area(uid: str, lat: float | None = None, lon: float | None = None) -> str | None:
    """Komenda powiatowa PSP z położenia jednostki (None — jednostka bez położenia lub poza obszarami)."""
    if lat is None:
        r = db.query_rows("SELECT ST_Y(geom) lat, ST_X(geom) lon FROM ops_unit WHERE id = %s", (uid,))
        if not r or r[0]["lat"] is None:
            return None
        lat, lon = r[0]["lat"], r[0]["lon"]
    k = db.query_rows("""SELECT id FROM admin_unit WHERE level = 'kppsp'
                         AND ST_Contains(geom, ST_SetSRID(ST_MakePoint(%s, %s), 4326)) LIMIT 1""", (lon, lat))
    return k[0]["id"] if k else None


@router.get("/sor")
def sor():
    """Szpitale z SOR / izbą przyjęć wg OpenStreetMap (emergency=yes) — karta wyjazdowa; lista niepełna."""
    rows = db.query_rows("""SELECT DISTINCT ON (round(lat::numeric, 3), round(lon::numeric, 3)) name, lat, lon FROM infra
                            WHERE kind = 'szpital' AND attrs->>'emergency' = 'yes' AND lat IS NOT NULL
                            ORDER BY round(lat::numeric, 3), round(lon::numeric, 3), name NULLS LAST""")
    return {"zrodlo": "OpenStreetMap — szpitale z emergency=yes (SOR / izba przyjęć); lista niepełna",
            "s": [[r["name"] or "szpital (bez nazwy w OSM)", round(float(r["lat"]), 5), round(float(r["lon"]), 5)] for r in rows]}


@router.get("/ksrg/{woj}")
def ksrg(woj: str):
    """Historia interwencji KSRG w gminach województwa (2021–2025)."""
    from .. import ksrg_hist
    if not (len(woj) == 2 and woj.isdigit()):
        raise HTTPException(400, "Kod województwa: 2 cyfry")
    return ksrg_hist.by_woj(woj).get(woj) or {"lata": [ksrg_hist.Y0, ksrg_hist.Y1], "zrodlo": ksrg_hist.SOURCE, "g": {}}
