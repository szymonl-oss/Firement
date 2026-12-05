"""Lista „Teraz”: jedna miara ważności dla wszystkiego, co widzi dyżurny — z jawnym powodem przy każdej pozycji.

Pozycja ma tier dla każdego profilu widoku: 1 „działaj teraz”, 2 „obserwuj”, 3 „tło” (tylko licznik z „pokaż”).
Profile: `kp` (dyżurny SK KP — komenda, gmina), `kw` (SK KW — województwo), `kg` (KCKRiOL — kraj), `prewencja`,
`analityk`. Reguły są deterministyczne i opisane w README (tabela „Porządek informacji”); `RULES_VERSION` rośnie
przy każdej zmianie.

Serwer liczy pozycje spoza dziennika akcji: zagrożenia Delty i najbliższe godziny, rekomendacje, ostrzeżenia,
wodowskazy, zagrożoną infrastrukturę, gotowość sił, terminy Służby, stan źródeł. Akcje, propozycje AI i zgłoszenia
dokłada przeglądarka z bieżącego stanu dziennika (te same reguły w `web/src/attention.ts`) — działa to tak samo przy
serwerze i w ćwiczeniu w demo. Serwer podaje też „do zameldowania wyżej” (`daily.report_up`), które na szczeblu KW/KG
podnosi zdarzenie do tieru 1.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

log = logging.getLogger(__name__)

RULES_VERSION = 1
PROFILES = {"kp": "Dyżurny SK KP (komenda)", "kw": "Dyżurny SK KW (województwo)", "kg": "KCKRiOL (kraj)",
            "prewencja": "Prewencja", "analityk": "Analityk"}


def T(kp: int, kw: int, kg: int, prewencja: int | None = None, analityk: int | None = None) -> dict:
    """Tier dla profili; prewencja i analityk domyślnie jak szczebel KP / najwyższy z KP i KW."""
    return {"kp": kp, "kw": kw, "kg": kg, "prewencja": prewencja if prewencja is not None else max(kp, 2),
            "analityk": analityk if analityk is not None else min(kp, kw)}


def _item(id_: str, kind: str, title: str, why: str, tier: dict, *, source: str, at=None, link=None, lat=None, lon=None,
          level: int | None = None) -> dict:
    return {"id": id_, "kind": kind, "title": title, "why": why, "tier": tier, "source": source,
            "at": at.isoformat() if hasattr(at, "isoformat") else at, "link": link, "lat": lat, "lon": lon, "level": level}


def _people(n: int | None) -> str:
    if not n:
        return ""
    return f"; ludność w strefie ~{n:,}".replace(",", " ")


def build(area_id: str, scenario: str | None = None, today: date | None = None) -> dict:
    from .api import area as A
    from . import sources as S
    today = today or date.today()
    d = A.area(area_id, scenario=scenario)
    d0 = date.fromisoformat(d["issued"])
    lv = d["area"]["level"]
    items: list[dict] = []
    link_map = {"view": "mapa", "area": area_id}

    # zagrożenia Delty (72 h) — jedno na rodzaj
    for h in d["hazards"]:
        if h["level"] < 2:
            continue
        soon = h["date"] is not None and date.fromisoformat(h["date"]) <= d0 + timedelta(days=1)
        if h["level"] >= 4 and soon:
            tier, rule = T(1, 1, 1), "poziom ≥ bardzo wysoki w ciągu 24 h"
        elif h["level"] >= 3:
            tier, rule = T(2, 2, 2 if h["level"] >= 4 else 3), "poziom ≥ wysoki w 72 h"
        else:
            tier, rule = T(3, 3, 3), "poziom umiarkowany"
        why = f"{rule}: {h['level_name']} {h['when']}".strip() + (f" — {', '.join(h['reasons'])}" if h["reasons"] else "") + \
            _people(h["people_3plus"] if h["level"] >= 3 else h["people_2plus"])
        items.append(_item(f"hz:{h['hazard']}", "zagrozenie", f"{h['name']}: {h['level_name']}", why, tier,
                           source="silnik Delta", at=d["issued"], link={**link_map, "params": {"hazard": h["hazard"]}},
                           level=h["level"]))
    # najbliższe godziny
    for n in d.get("nowcast") or []:
        if n["level"] >= 3:
            items.append(_item(f"nc:{n['hazard']}", "teraz", f"Najbliższe godziny — {n['name']}: {n['level_name']}",
                               f"nowcast 0–12 h, poziom ≥ wysoki" + (f" — {n['reason']}" if n.get("reason") else ""),
                               T(1, 2, 3), source="silnik Delta (nowcast)", at=n.get("first"), link=link_map, level=n["level"]))
    # rekomendacje otwarte
    for r in d["recommendations"]["top"]:
        lvl = int(r.get("level") or 0)
        items.append(_item(f"rec:{r['id']}", "rekomendacja", r["title"],
                           f"rekomendacja otwarta ({r.get('status', 'nowa')})" + (f", {r.get('hazard_name', '')} — poziom {lvl}" if lvl else ""),
                           T(1 if lvl >= 4 else 2, 1 if lvl >= 4 else 2, 2 if lvl >= 4 else 3), source="silnik Delta",
                           at=d["issued"], link={"view": "sztab", "area": area_id, "params": {"rec": r["id"]}},
                           lat=r.get("lat"), lon=r.get("lon"), level=lvl or None))
    rest = d["recommendations"]["open"] - len(d["recommendations"]["top"])
    if rest > 0:
        items.append(_item("rec:rest", "rekomendacja", f"Pozostałe otwarte rekomendacje: {rest}", "niższy priorytet",
                           T(3, 3, 3), source="silnik Delta", at=d["issued"], link={"view": "sztab", "area": area_id}))
    # ostrzeżenia IMGW
    for i, w in enumerate(d["warnings"]["items"]):
        lvl = w["level"]
        tier = T(1, 1, 1) if lvl >= 3 else T(2, 2, 3) if lvl == 2 else T(3, 3, 3)
        items.append(_item(f"warn:{i}:{w['event']}:{lvl}", "ostrzezenie",
                           f"Ostrzeżenie st. {lvl}: {w['event']}" if lvl else f"Informacja: {w['event']}",
                           (f"stopień {lvl}" if lvl else "komunikat bez stopnia") + (f", do {w['valid_to']}" if w.get("valid_to") else ", do odwołania") +
                           f", {w['n_areas']} pow./gmin w obszarze", tier, source=w.get("source") or "IMGW-PIB",
                           link={**link_map, "params": {"layers": "warn"}}, level=lvl + 1))
    # wodowskazy
    for r in d["hydro"]["items"]:
        lvl = r["level"]
        tier = T(1, 1, 2) if lvl >= 4 else T(2, 2, 3) if lvl == 3 else T(3, 3, 3)
        lab = "stan alarmowy" if lvl >= 4 else "stan ostrzegawczy" if lvl == 3 else "blisko ostrzegawczego i rośnie"
        items.append(_item(f"hydro:{r['id']}", "wodowskaz", f"{r['name']} ({r['river']}): {lab}", r.get("why") or lab, tier,
                           source="IMGW-PIB", link={**link_map, "params": {"layers": "hydro"}}, lat=r["lat"], lon=r["lon"],
                           level=lvl))
    # zagrożona infrastruktura — jedna pozycja zbiorcza
    inf = d["infra"]
    if inf["total"]:
        sect = ", ".join(f"{k} {v}" for k, v in list(inf["by_sector"].items())[:4])
        items.append(_item("infra:hot", "infrastruktura", f"Zagrożona infrastruktura: {inf['total']} obiektów",
                           f"obiekty krytyczne w strefach ≥ wysokie (72 h): {sect}" +
                           (f"; krytyczność 3: {inf['crit3']}" if inf["crit3"] else ""),
                           T(2 if inf["crit3"] else 3, 2 if inf["crit3"] else 3, 3, prewencja=2), source="OSM + silnik Delta",
                           at=d["issued"], link={**link_map, "params": {"panel": "hot"}}))
    # gotowość sił
    try:
        from . import readiness
        r = readiness.summary(area_id, today)
        tot = sum(u["n"] for u in r["units"] if u["kind"] == "PSP")
        rdy = sum(u["ready"] for u in r["units"] if u["kind"] == "PSP")
        smp = " (dane przykładowe)" if r["sample"] else ""
        if tot and rdy / tot < 0.5:
            items.append(_item("ready:low", "sily", f"Gotowe jednostki PSP: {rdy} z {tot}", f"mniej niż połowa gotowa{smp}",
                               T(1, 1, 2), source="rejestr sił" + smp, link={"view": "sluzba", "area": area_id}))
        nb = len(r["broken"])
        if nb:
            items.append(_item("ready:broken", "sily", f"Pojazdy niesprawne: {nb}",
                               "w naprawie / na przeglądzie — nie są dysponowane" + smp, T(2, 3, 3),
                               source="Służba — gotowość" + smp, link={"view": "sluzba", "area": area_id}))
        if r["overdue"]:
            items.append(_item("ready:overdue", "sluzba", f"Przeglądy po terminie: {len(r['overdue'])}",
                               "termin przeglądu pojazdu minął" + smp, T(2, 3, 3), source="Służba — gotowość" + smp,
                               link={"view": "sluzba", "area": area_id}))
    except Exception as e:  # noqa: BLE001
        log.warning("teraz/gotowość %s: %s", area_id, e)
    # prewencja: terminy
    try:
        from . import objects
        dl = objects.deadlines(None if area_id == "pl" else area_id, today)
        over = [f for f in dl["findings"] if f["overdue"]]
        if over:
            items.append(_item("prev:overdue", "sluzba", f"Nieprawidłowości po terminie usunięcia: {len(over)}",
                               "czynności kontrolno-rozpoznawcze — " + "; ".join(f"{f['name']}: {f['text']}" for f in over[:2]),
                               T(2, 3, 3, prewencja=1), source="Służba — prewencja",
                               link={"view": "sluzba", "area": area_id, "params": {"t": "obiekty"}}))
        soon = [x for x in dl["planned"] if not x["overdue"]] + [f for f in dl["findings"] if not f["overdue"]]
        if soon:
            items.append(_item("prev:soon", "sluzba", f"Terminy prewencji w {dl['days']} dni: {len(soon)}",
                               "zaplanowane czynności i terminy usunięcia nieprawidłowości", T(3, 3, 3, prewencja=2),
                               source="Służba — prewencja", link={"view": "sluzba", "area": area_id, "params": {"t": "obiekty"}}))
    except Exception as e:  # noqa: BLE001
        log.warning("teraz/prewencja %s: %s", area_id, e)
    # czynności wykonane samodzielnie przez AI, niepotwierdzone przez człowieka (autonomia „z oknem Cofnij”)
    try:
        from .ai import autonomy
        un = autonomy.unconfirmed(None)
        if area_id != "pl":
            un = [r for r in un if r["area_id"] == area_id or area_id in A.ancestors(r["area_id"] or "")]
        if un:
            over = [r for r in un if r["confirm_by"] < datetime.now(timezone.utc)]
            incs = sorted({r["incident_id"] for r in un if r["incident_id"]})
            items.append(_item("ai:unconfirmed", "ai", f"Niepotwierdzone czynności AI: {len(un)}",
                               (f"po oknie potwierdzenia: {len(over)}; " if over else "w oknie potwierdzenia; ") +
                               "AI wykonało je samo — potwierdź albo cofnij" +
                               (f" (zdarzenia: {', '.join('#' + str(i) for i in incs[:6])})" if incs else ""),
                               T(1 if over else 2, 2, 3, analityk=3), source="rój agentów AI", at=un[0]["at"],
                               link={"view": "mapa", "area": area_id, "params": {"panel": "ai"}}))
    except Exception as e:  # noqa: BLE001
        log.warning("teraz/AI %s: %s", area_id, e)
    # stan źródeł
    st = S.status()
    core = {"delta", "warn", "hydro"}
    for s in st["sources"]:
        if s["status"] in ("aktualne",):
            continue
        if s["status"] == "brak" and s["id"] not in core:
            continue
        hard = s["id"] in core and s["status"] in ("nieaktualne", "brak")
        age = f"ostatnie dane {_age(s['age_min'])} temu" if s["age_min"] is not None else "brak danych"
        items.append(_item(f"src:{s['id']}", "zrodlo", f"{s['name']}: {s['status']}",
                           f"{age}, oczekiwane co {_age(s['every_min'])} ({s['provider']})",
                           T(2 if hard else 3, 2 if hard else 3, 2 if hard else 3, analityk=1 if hard else 2),
                           source=s["provider"], at=s["at"], link={"view": "zrodla"}))
    # do zameldowania wyżej (zdarzenia z dziennika, stan rzeczywisty) — przeglądarka podnosi je na KW/KG
    report_up = []
    try:
        from . import daily
        report_up = [{"id": x["id"], "why": x["why"]} for x in daily.summary(None if area_id == "pl" else area_id,
                                                                            mode="real")["report_up"]]
    except Exception as e:  # noqa: BLE001
        log.warning("teraz/do zameldowania %s: %s", area_id, e)
    now = datetime.now(timezone.utc)
    for it in items:
        if it["at"]:
            try:
                t = datetime.fromisoformat(it["at"]) if "T" in it["at"] else datetime.fromisoformat(it["at"] + "T06:00:00+00:00")
                t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
                it["age_min"] = max(0, round((now - t).total_seconds() / 60))
            except ValueError:
                it["age_min"] = None
    items.sort(key=lambda x: (x["tier"]["kp"], -(x["level"] or 0)))
    return {"area_id": area_id, "level": lv, "issued": d["issued"], "checked_at": now.isoformat(timespec="seconds"),
            "rules_version": RULES_VERSION, "profiles": PROFILES, "items": items, "report_up": report_up,
            "sources": {"counts": st["counts"], "checked_at": st["checked_at"]}}


def _age(m: float | None) -> str:
    if m is None:
        return "—"
    if m < 90:
        return f"{int(m)} min"
    if m < 48 * 60:
        return f"{round(m / 60)} h"
    return f"{round(m / 1440)} dni"
