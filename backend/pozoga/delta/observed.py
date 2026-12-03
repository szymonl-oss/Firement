"""Doba 0 z obserwacji: opad zmierzony (radar skalibrowany do posterunków telemetrycznych IMGW, przy posterunkach
skorygowany ich pomiarem) i poryw zmierzony na posterunkach telemetrycznych.

Progi opadu (eksperckie):
* 12 h i 24 h — kryteria ostrzeżeń IMGW „intensywne opady deszczu”: 1° → umiarkowane, 2° → wysokie, 3° → bardzo wysokie
  (24 h: 30 / 50 / 90 mm; 12 h: 25 / 40 / 70 mm);
* 1 h i 3 h — opady nawalne (rząd skali Chomicza): 1 h 15 / 25 / 40 mm, 3 h 20 / 30 / 45 mm.
Sygnał opadu trafia tylko do komórek, w których opad daje podtopienia (strefa ISOK, zabudowa > 10%, wody i mokradła) —
jak przy prognozie. Poryw: te same progi co prognoza (skalibrowane na interwencjach PSP), komórka posterunku i sąsiedzi.

Obserwacja dotyczy tylko doby 0 i tylko stanu rzeczywistego. Skuteczności nie da się dziś sprawdzić na interwencjach
PSP 2021–2025 (brak publicznego archiwum telemetrii i radaru) — ocena od XII 2026 (delta/verify.py).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import h3

log = logging.getLogger(__name__)

RAIN = {1: [15, 25, 40], 3: [20, 30, 45], 12: [25, 40, 70], 24: [30, 50, 90]}     # mm → poziomy 2, 3, 4
MAX_AGE_MIN = 90          # dane starsze (radar lub telemetria) nie zasilają doby 0


def rain_level(mm: float, hours: int) -> int:
    th = RAIN[hours]
    return 1 + sum(mm >= t for t in th) if mm >= th[0] else 0


def _fresh(ts) -> bool:
    return ts is not None and (datetime.now(timezone.utc) - ts).total_seconds() <= MAX_AGE_MIN * 60


def rain_signals(fields: dict[int, dict], cal: dict, ok_cells: set) -> list[tuple[str, int, str]]:
    """fields: {godziny: {h3: mm}} → [(h3, poziom, uzasadnienie)] — najwyższy poziom spośród okien w komórce."""
    best: dict[str, tuple[int, str]] = {}
    note = (f"radar skalibrowany do {cal.get('stations', 0)} posterunków" if cal.get("calibrated")
            else "radar niekalibrowany")
    for hrs, f in fields.items():
        for c, mm in f.items():
            if c not in ok_cells:
                continue
            lv = rain_level(mm, hrs)
            if lv >= 2 and lv > best.get(c, (0, ""))[0]:
                best[c] = (lv, f"obserwacja: {mm:.0f} mm / {hrs} h ({note})")
    return [(c, lv, why) for c, (lv, why) in best.items()]


def gust_signals(gusts, thresholds: list[float], valid: set) -> list[tuple[str, int, str]]:
    """Poryw zmierzony w ostatnich 3 h ≥ progu → komórka posterunku i pierścień sąsiadów."""
    out = []
    for g in gusts.itertuples():
        lv = sum(g.gust_kmh >= t for t in thresholds)
        if lv < 2:
            continue
        t = g.ts.tz_convert("Europe/Warsaw").strftime("%H:%M") if hasattr(g.ts, "tz_convert") else ""
        why = f"poryw zmierzony {g.gust_kmh:.0f} km/h ({g.name}, {t})"
        for c in [g.h3, *h3.grid_ring(g.h3, 1)]:
            if c in valid:
                out.append((c, min(lv, 4), why))
    return out


def signals(cells, gust_thresholds: list[float]) -> list[tuple[str, str, int, str]]:
    """[(h3, zagrożenie, poziom, uzasadnienie)] dla doby 0. Bez świeżych danych — pusta lista."""
    from .. import db
    from ..ingest import radar, telemetry
    out: list[tuple[str, str, int, str]] = []
    valid = set(cells.h3)
    try:
        last_radar = db.query_rows("SELECT acc_ts FROM radar_meta WHERE id = 1")
        radar_ok = bool(last_radar) and _fresh(last_radar[0]["acc_ts"])
        tele_ok = _fresh(telemetry.latest())
    except Exception:  # noqa: BLE001 — brak tabel
        return out
    if radar_ok:
        zone = cells.flood_q1_km2.fillna(0) if "flood_q1_km2" in cells else 0
        from .engine import ZONE_MIN_KM2
        ok = set(cells.h3[(zone >= ZONE_MIN_KM2) | (cells.lc_wet > 0.02) | (cells.lc_urban > 0.1)])
        fields, cal = {}, {}
        for hrs in RAIN:
            df = radar.sums(hrs, merge=tele_ok)
            cal = df.attrs.get("calibration", {})
            fields[hrs] = {} if df.empty else dict(zip(df.h3, df.mm.astype(float)))
        out += [(c, "flood", lv, why) for c, lv, why in rain_signals(fields, cal, ok)]
    if tele_ok:
        out += [(c, "wind", lv, why) for c, lv, why in gust_signals(telemetry.recent_gusts(3), gust_thresholds, valid)]
    log.info("Doba 0 z obserwacji: %d sygnałów (radar %s, telemetria %s)", len(out), radar_ok, tele_ok)
    return out
