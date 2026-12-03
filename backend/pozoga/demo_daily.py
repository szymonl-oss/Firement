"""Jeden przebieg codziennego potoku demo (wołany z .github/workflows/demo-daily.yml po odtworzeniu bazy):
źródła stanu rzeczywistego → silnik Delty → przykładowa aktywność kont demo. Eksport i publikacja — osobne kroki.

Zakres (uczciwie): odświeżane są ostrzeżenia i wodowskazy IMGW, prognoza punktowa Open-Meteo, GloFAS, prognoza zespołowa
ECMWF, nowcasting, radar (ostatnie 24 h), migawka telemetrii IMGW i zalew z satelity (GFM). Ryzyko pożarowe z modelu,
wykrycia FIRMS i incydenty zostają ze zrzutu referencyjnego (model i FIRMS wymagają pełnej instancji z kluczem).
Telemetria to migawka — bez sum godzinowych radar zostaje niekalibrowany (kalibracja działa w instalacji z workerem).

    python -m pozoga.demo_daily
"""
from __future__ import annotations

import json
import logging
import sys
import time

log = logging.getLogger(__name__)


def _step(name: str, fn, results: dict, required: bool = False) -> None:
    t = time.monotonic()
    try:
        out = fn()
        results[name] = {"ok": True, "s": round(time.monotonic() - t), "out": str(out)[:300]}
    except Exception as e:  # noqa: BLE001 — źródło niedostępne nie zatrzymuje potoku (silnik działa na tym, co jest)
        log.exception("%s: %s", name, e)
        results[name] = {"ok": False, "s": round(time.monotonic() - t), "error": str(e)[:300]}
        if required:
            raise


def run() -> dict:
    from . import demo_activity
    from .delta import engine
    from .ingest import ecmwf_ens, gfm, hazards, nowcast, radar, telemetry
    r: dict = {}
    _step("hazards", hazards.update, r)            # IMGW: wodowskazy, ostrzeżenia; Open-Meteo: prognoza punktowa
    _step("ensemble", ecmwf_ens.refresh, r)        # ECMWF Open Data (50 członków)
    _step("nowcast", nowcast.update, r)
    _step("radar", lambda: radar.backfill(24), r)  # klatki CMAX z ostatnich 24 h
    _step("radar_now", radar.update, r)
    _step("telemetry", telemetry.update, r)        # migawka posterunków (bez historii)
    _step("gfm", gfm.update, r)
    _step("engine", engine.run_all, r, required=True)
    _step("activity", lambda: demo_activity.run(do_reset=True), r)
    log.info("Przebieg demo: %s", json.dumps(r, ensure_ascii=False))
    return r


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        res = run()
    except Exception:  # noqa: BLE001
        sys.exit(1)
    print(json.dumps(res, ensure_ascii=False, indent=1))
