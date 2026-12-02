"""Harmonogram odświeżania danych operacyjnych.

* co 30 min  — FIRMS NRT (7 dni), maska statyczna dla nowych wykryć, incydenty bieżącego roku
* co 3 h     — pogoda: obserwacje IMGW + prognoza met.no, FWI, predykcja ryzyka (30 dni wstecz + prognoza)
* 2× dziennie — stopnie zagrożenia pożarowego lasów (IBL)
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from apscheduler.schedulers.blocking import BlockingScheduler

from . import db
from .analytics import incidents, static_mask
from .ingest import danger_ibl, firms, landcover, ndvi, power, weather
from .ops import alerts
from .model import predict
from .ontology import links

log = logging.getLogger("pozoga.scheduler")


def _safe(job: str, fn, *args):
    try:
        fn(*args)
    except Exception as e:  # noqa: BLE001 — zadanie nie może zatrzymać harmonogramu
        log.exception("%s: %s", job, e)
        db.log_job(job, None, "error", str(e)[:500])


def fires_job():
    _safe("firms_nrt", firms.update_nrt)
    _safe("static_new", static_mask.apply_to_new)
    _safe("landcover_new", landcover.sample_hotspots)
    year = date.today().year
    _safe("incidents", incidents.build, [year])
    _safe("links", links.build, year)
    _safe("alerts", alerts.run)


def weather_job():
    _safe("weather_forecast", weather.update_forecast)
    _safe("power", power.update)
    _safe("predict", predict.predict, date.today() - timedelta(days=30), None)
    _safe("enrich", incidents.enrich, date.today().year)


def run_once():
    fires_job()
    weather_job()
    _safe("ibl_danger", danger_ibl.update)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    run_once()
    s = BlockingScheduler(timezone="UTC")
    s.add_job(fires_job, "interval", minutes=30, id="fires")
    s.add_job(weather_job, "interval", hours=3, id="weather")
    s.add_job(lambda: _safe("ibl_danger", danger_ibl.update), "cron", hour="8,13", minute=15, id="ibl")
    # nowe kompozyty NDVI (MODIS, co 16 dni) — cecha modelu v2
    s.add_job(lambda: _safe("ndvi", lambda: ndvi.update((date.today() - timedelta(days=60)).isoformat())),
              "cron", day_of_week="mon", hour=4, id="ndvi")
    log.info("Harmonogram uruchomiony")
    s.start()


if __name__ == "__main__":
    main()
