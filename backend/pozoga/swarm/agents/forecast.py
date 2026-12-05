"""Prognosta: co będzie za 30–60 min i co trzeba przygotować teraz.

Źródła (od najważniejszego):
1. prognoza ćwiczeniowa (fakt `prognoza_cwiczeniowa`, ustawiany w ćwiczeniu — oznaczony jako dane ćwiczeniowe);
2. pogoda w punkcie zdarzenia (`weather.point`): „teraz” z najbliższej stacji pomiarowej (IMGW/DWD, z odległością
   i wiekiem pomiaru), dalej ICON-D2/ICON-EU z DWD skorygowany o zmierzony błąd — z etykietami braków
   (POZOGA_SWARM_FETCH=0 wyłącza); gdy brak prognozy DWD na serwerze — zapasowo Open-Meteo (oznaczone);
3. nowcasting siatkowy (`nowcast_cell`, porywy / burze w komórce zdarzenia).

Fakty na tablicy: `wiatr_za_60` (teraz → za 60 min, zmiana kierunku), `burza_eta`, `ogien_za_60` (wielobok zasięgu
ognia za 60 min z wiatrem prognozowanym — tylko pożary z modelem na siatce). Przy istotnej zmianie wiatru (≥ 45° albo
≥ 15 km/h — założenie, POZOGA_SWARM_WIND_DEG / _KMH) — wpis do dziennika (autopilot, z „Cofnij”). Prognosta nie
proponuje działań operacyjnych: z jego faktów korzystają Teren i Krytyk.
"""
from __future__ import annotations

import logging
import math
import os
from datetime import datetime, timedelta, timezone

from ... import db
from .. import blackboard as B
from ..agent import Agent, register

log = logging.getLogger(__name__)
SHIFT_DEG = float(os.environ.get("POZOGA_SWARM_WIND_DEG", "45"))
SHIFT_KMH = float(os.environ.get("POZOGA_SWARM_WIND_KMH", "15"))
DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
DIRS_PL = {"N": "północy", "NE": "północnego wschodu", "E": "wschodu", "SE": "południowego wschodu", "S": "południa",
           "SW": "południowego zachodu", "W": "zachodu", "NW": "północnego zachodu"}


def compass(deg: float) -> str:
    return DIRS[int(((deg % 360) + 22.5) // 45) % 8]


def angle_diff(a: float, b: float) -> float:
    """Najmniejsza różnica kątów (0–180)."""
    return abs((b - a + 180) % 360 - 180)


def _point_forecast(inc: dict, now: datetime) -> list[dict] | None:
    """Prognoza godzinowa w punkcie zdarzenia: [{min, kmh, from, gust}] na 0–3 h. Cache: fakt `prognoza_punkt`."""
    if os.environ.get("POZOGA_SWARM_FETCH", "1") == "0" or inc.get("mode") != "real":
        return None
    cached = B.get("prognoza_punkt", incident_id=inc["id"])
    if cached:
        return cached
    try:
        import httpx

        from ...config import HTTP_HEADERS
        from ...ingest.nowcast import _url
        url, extra = _url()
        r = httpx.get(url, params={"latitude": inc["lat"], "longitude": inc["lon"], "forecast_hours": 4, "timezone": "UTC",
                                   "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m", "wind_speed_unit": "kmh",
                                   **extra}, headers=HTTP_HEADERS, timeout=8)
        r.raise_for_status()
        h = r.json()["hourly"]
    except Exception as e:  # noqa: BLE001 — bez sieci prognosta korzysta z innych źródeł
        log.info("prognosta: prognoza punktowa niedostępna: %s", e)
        return None
    out = []
    for t, k, d, g in zip(h["time"], h["wind_speed_10m"], h["wind_direction_10m"], h["wind_gusts_10m"]):
        ts = datetime.fromisoformat(t).replace(tzinfo=timezone.utc)
        out.append({"min": round((ts - now).total_seconds() / 60), "kmh": k, "from": d, "gust": g})
    B.put("prognosta", "prognoza_punkt", out, incident_id=inc["id"], ttl_min=30, now=now)
    return out


def _point_weather(inc: dict, now: datetime) -> dict | None:
    """Pogoda w punkcie zdarzenia (obserwacja + ICON z korektą), cache 15 min na tablicy (`pogoda_punkt`)."""
    if os.environ.get("POZOGA_SWARM_FETCH", "1") == "0" or inc.get("mode") != "real":
        return None
    cached = B.get("pogoda_punkt", incident_id=inc["id"])
    if cached:
        return cached
    try:
        from ...weather import point as WP
        p = WP.point(inc["lat"], inc["lon"], now, hours=6)
    except Exception as e:  # noqa: BLE001
        log.info("prognosta: pogoda w punkcie niedostępna: %s", e)
        return None
    B.put("prognosta", "pogoda_punkt", p, incident_id=inc["id"], ttl_min=15, now=now)
    return p


def _at(series: list[dict], minute: float) -> dict | None:
    """Wartość z szeregu na minutę `minute` (interpolacja liniowa; kierunek po najkrótszym łuku)."""
    s = sorted(series, key=lambda x: x["min"])
    if not s:
        return None
    if minute <= s[0]["min"]:
        return dict(s[0])
    for a, b in zip(s, s[1:]):
        if a["min"] <= minute <= b["min"]:
            f = (minute - a["min"]) / max(1, b["min"] - a["min"])
            d = (b["from"] - a["from"] + 180) % 360 - 180
            return {"min": minute, "kmh": a["kmh"] + f * (b["kmh"] - a["kmh"]), "from": (a["from"] + f * d) % 360,
                    "gust": (a.get("gust") or 0) + f * ((b.get("gust") or 0) - (a.get("gust") or 0))}
    return dict(s[-1])


def outlook(ctx) -> dict | None:
    """Wiatr teraz i za 60 min (+ chwila zmiany). None — brak prognozy."""
    inc, now = ctx.inc, ctx.now
    cond = ctx.conditions or {}
    ex = ctx.fact("prognoza_cwiczeniowa")
    if ex and ex.get("wind"):
        t0 = datetime.fromisoformat(ex["at"]) if ex.get("at") else now
        el = (now - t0).total_seconds() / 60
        base = {"min": 0, "kmh": cond.get("wind_kmh", 10), "from": cond.get("wind_from", 270)}
        # wpis z min ≤ 0 w ćwiczeniu określa też wiatr „teraz” (ćwiczenie niezależne od pogody w dniu nagrania)
        series = ([] if any(w["min"] <= 0 for w in ex["wind"]) else [base]) \
            + [{"min": w["min"] - el, "kmh": w["kmh"], "from": w["from"]} for w in ex["wind"]]
        source = "prognoza ćwiczeniowa" + (f" ({ex['note']})" if ex.get("note") else "")
    else:
        pw = _point_weather(inc, now)
        series, source, evidence, labels, usable = None, None, [], [], True
        if pw and pw["forecast"]["rows"]:
            series = [{"min": round(r["in_h"] * 60), "kmh": r["value"]["wind"], "from": r["value"]["wdir"], "gust": r["value"].get("gust")}
                      for r in pw["forecast"]["rows"] if r["value"].get("wind") is not None and r["value"].get("wdir") is not None
                      and r["in_h"] <= 4]
            nw, nd = pw["now"].get("wind", {}), pw["now"].get("wdir", {})
            if nw.get("near") and nd.get("near"):   # „teraz” = pomiar, nie prognoza
                series = [{"min": 0, "kmh": nw["value"], "from": nd["value"]}] + [x for x in series if x["min"] > 0]
                source = (f"pomiar {nw['station']} ({nw['source']}, {nw['dist_km']} km, {nw['age_min']} min temu) + "
                          f"{pw['forecast']['label']}")
            else:
                source = f"{pw['forecast']['label']} (brak bliskiej obserwacji wiatru)"
            evidence, labels, usable = pw["evidence"], pw["labels"], pw["usable_for_auto"]
        if not series:
            series = _point_forecast(inc, now)
            source = "prognoza godzinowa Open-Meteo (zapas — brak prognozy DWD; licencja niekomercyjna)"
            labels = ["źródło zapasowe"]
        if not series:
            return None
        # „teraz” wg meldunku z miejsca, jeśli KDR podał wiatr
        if (cond.get("override") or {}).get("wind_from") is not None:
            series = [{"min": 0, "kmh": cond["wind_kmh"], "from": cond["wind_from"]}] + [x for x in series if x["min"] > 0]
    w0, w60 = _at(series, 0), _at(series, 60)
    if not w0 or not w60:
        return None
    eta = None
    for m in range(5, 65, 5):
        w = _at(series, m)
        if angle_diff(w0["from"], w["from"]) >= SHIFT_DEG or abs(w["kmh"] - w0["kmh"]) >= SHIFT_KMH:
            eta = m
            break
    shift = angle_diff(w0["from"], w60["from"])
    out = {"now": {"kmh": round(w0["kmh"]), "from": round(w0["from"])},
           "t60": {"kmh": round(w60["kmh"]), "from": round(w60["from"]), "gust": round(w60.get("gust") or 0) or None},
           "shift_deg": round(shift), "eta_min": eta, "significant": eta is not None, "source": source}
    if not (ex and ex.get("wind")):
        out.update({"sources": evidence, "labels": labels, "usable_for_auto": usable})
    else:
        out.update({"sources": [{"source": "prognoza ćwiczeniowa", "id": f"zdarzenie #{inc['id']}", "time": ex.get("at"),
                                 "value": f"{len(ex['wind'])} kroków", "method": "dane ćwiczeniowe (nie prognoza rzeczywista)"}],
                    "labels": ["ćwiczenie"], "usable_for_auto": True})
    return out


def _wind_text(o: dict) -> str:
    a, b = o["now"], o["t60"]
    s = (f"wiatr teraz {a['kmh']} km/h z {compass(a['from'])}, za 60 min {b['kmh']} km/h z {compass(b['from'])}")
    if o["significant"]:
        s += f" — zmiana od ok. {o['eta_min']} min" + (f" (o {o['shift_deg']}°)" if o["shift_deg"] >= SHIFT_DEG else "")
    return s


def _storm(ctx) -> dict | None:
    ex = ctx.fact("prognoza_cwiczeniowa")
    if ex and ex.get("storm"):
        st = ex["storm"]
        t0 = datetime.fromisoformat(ex["at"]) if ex.get("at") else ctx.now
        eta = st["eta_min"] - (ctx.now - t0).total_seconds() / 60
        return {"eta_min": max(0, round(eta)), "level": st.get("level", 2), "what": st.get("what", "burza z silnym wiatrem"),
                "source": "prognoza ćwiczeniowa"} if eta > -30 else None
    import h3
    from ...config import H3_GRID
    try:
        cell = h3.latlng_to_cell(ctx.inc["lat"], ctx.inc["lon"], H3_GRID)
        r = db.query_rows("""SELECT ts, level, hazard FROM nowcast_cell WHERE h3 = %s AND ts > %s AND ts <= %s
                             AND level >= 2 ORDER BY ts LIMIT 1""", (cell, ctx.now, ctx.now + timedelta(hours=2)))
    except Exception:  # noqa: BLE001
        return None
    if not r:
        return None
    what = {"wind": "silny wiatr (porywy)", "storm": "burza", "rain": "intensywny opad"}.get(r[0]["hazard"], r[0]["hazard"])
    return {"eta_min": round((r[0]["ts"] - ctx.now).total_seconds() / 60), "level": r[0]["level"], "what": what,
            "source": "nowcasting ICON (siatka)"}


def _fire(ctx, o: dict | None) -> dict | None:
    from ... import tactical
    if ctx.inc["kind"] not in tactical.SPREAD_KINDS:
        return None
    cond = dict(ctx.conditions or {})
    if o:
        cond["wind_kmh"], cond["wind_from"] = o["t60"]["kmh"], o["t60"]["from"]
    started = ctx.inc.get("created_at")
    t0 = datetime.fromisoformat(started) if isinstance(started, str) else (started or ctx.now)
    el_h = max(0.0, (ctx.now - t0).total_seconds() / 3600)
    model = tactical.spread_model(ctx.inc, cond)
    if model is None:
        return None
    g = model.isochrone(el_h + 1.0)
    return {"geometry": g, "hours": round(el_h + 1.0, 2), "wind_kmh": cond.get("wind_kmh"), "wind_from": cond.get("wind_from"),
            "text": f"zasięg ognia za 60 min (wiatr {cond.get('wind_kmh'):.0f} km/h z {compass(cond.get('wind_from', 0))}, "
                    "model na siatce, bez działań gaśniczych)"} if g else None


def observe(ctx) -> list:
    from ...ai import proposals
    out = []
    o = outlook(ctx)
    if o:
        o["text"] = _wind_text(o)
        B.put("prognosta", "wiatr_za_60", o, incident_id=ctx.iid, ttl_min=20, now=ctx.now)
        if o["significant"]:
            b = o["t60"]
            p = proposals.create(
                "wpis", {"text": f"Prognoza: za ok. {o['eta_min']} min wiatr {b['kmh']} km/h z {DIRS_PL[compass(b['from'])]} "
                                 f"(teraz {o['now']['kmh']} km/h z {DIRS_PL[compass(o['now']['from'])]}). Sprawdź SD, PPS, "
                                 "drogi ewakuacji i stanowiska rot od strony zawietrznej.", "log_kind": "uwaga"},
                f"{o['source']}: zmiana kierunku o {o['shift_deg']}°, prędkości o {b['kmh'] - o['now']['kmh']:+d} km/h.",
                incident_id=ctx.iid, source="rój", evidence=o,
                dedup=f"prog:wiatr:{ctx.iid}:{compass(b['from'])}:{b['kmh'] // 10}", ttl_min=60)
            if p:
                out.append(p)
    st = _storm(ctx)
    if st:
        st["text"] = f"{st['what']} za ok. {st['eta_min']} min ({st['source']})"
        B.put("prognosta", "burza_eta", st, incident_id=ctx.iid, ttl_min=20, now=ctx.now)
        if st["eta_min"] <= 60:
            p = proposals.create(
                "wpis", {"text": f"Prognoza: {st['what']} nad rejonem działań za ok. {st['eta_min']} min — zabezpiecz "
                                 "stanowiska na wysokości i drabiny, ogranicz pracę pod drzewami.", "log_kind": "uwaga"},
                f"{st['source']}, poziom {st['level']}.", incident_id=ctx.iid, source="rój", evidence=st,
                dedup=f"prog:burza:{ctx.iid}:{st['level']}", ttl_min=60)
            if p:
                out.append(p)
    try:
        f = _fire(ctx, o)
    except Exception as e:  # noqa: BLE001 — model pożaru bez danych
        log.info("prognosta: zasięg ognia #%s: %s", ctx.iid, e)
        f = None
    if f:
        B.put("prognosta", "ogien_za_60", f, incident_id=ctx.iid, ttl_min=20, now=ctx.now)
    return out


def set_exercise(iid: int, wind: list[dict] | None = None, storm: dict | None = None, note: str | None = None,
                 now: datetime | None = None) -> None:
    """Prognoza ćwiczeniowa dla zdarzenia (dane ćwiczeniowe, nie prognoza rzeczywista)."""
    now = now or datetime.now(timezone.utc)
    B.put("prognosta", "prognoza_cwiczeniowa", {"wind": wind or [], "storm": storm, "note": note or "dane ćwiczeniowe",
                                               "at": now.isoformat()}, incident_id=iid, ttl_min=240, now=now)


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Azymut z punktu 1 do punktu 2 [°]."""
    p = math.pi / 180
    y = math.sin((lon2 - lon1) * p) * math.cos(lat2 * p)
    x = math.cos(lat1 * p) * math.sin(lat2 * p) - math.sin(lat1 * p) * math.cos(lat2 * p) * math.cos((lon2 - lon1) * p)
    return (math.atan2(y, x) / p) % 360


register(Agent("prognosta", "Prognosta", "Co będzie za 30–60 min: zmiana wiatru, burza, zasięg ognia — i co przygotować "
               "teraz.", "cloud", "incident", 10, observe, kinds=("wpis",)))
