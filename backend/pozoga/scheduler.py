"""Harmonogram odświeżania danych operacyjnych.

* co 30 min  — FIRMS NRT (7 dni), maska statyczna dla nowych wykryć, incydenty bieżącego roku
* co 3 h     — pogoda: obserwacje IMGW + prognoza met.no, FWI, predykcja ryzyka (30 dni wstecz + prognoza)
* 2× dziennie — stopnie zagrożenia pożarowego lasów (IBL)
* co godzinę  — Delta: wodowskazy i ostrzeżenia IMGW, prognoza 72 h, indeksy zagrożeń, rekomendacje (+ ćwiczenia)
* co tydzień  — czasy dojazdu (graf drogowy OSM)
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from apscheduler.schedulers.blocking import BlockingScheduler

from . import db
from .analytics import incidents, static_mask
from .delta import coverage, engine, verify
from .ingest import danger_ibl, ecmwf_ens, firms, gfm, hazards, landcover, ndvi, nowcast, opad, power, radar, telemetry, weather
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


def delta_job():
    _safe("hazards", hazards.update)
    _safe("delta", engine.run_all)
    _safe("alerts_delta", alerts.run_delta)


def run_once():
    fires_job()
    weather_job()
    _safe("ibl_danger", danger_ibl.update)
    delta_job()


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
    # Delta: po odświeżeniu ryzyka pożarowego (weather_job) i co godzinę dla wodowskazów/ostrzeżeń
    s.add_job(delta_job, "interval", hours=1, id="delta")
    # nowcast 0–12 h (ICON-D2 co 3 h; przebiegi dostępne ok. 1,5 h po terminie)
    s.add_job(lambda: _safe("nowcast", nowcast.update), "cron", hour="1,4,7,10,13,16,19,22", minute=40, id="nowcast")
    s.add_job(lambda: _safe("coverage", coverage.compute), "cron", day_of_week="sun", hour=3, id="coverage")
    # burze z radaru IMGW (skan co 5 min; komórki i ekstrapolacja 0–2 h → nowcast)
    s.add_job(lambda: _safe("radar", radar.update), "interval", minutes=10, id="radar")
    # posterunki telemetryczne IMGW: API podaje tylko bieżący pomiar 10-min — szereg buduje się z odpytywania co 10 min
    s.add_job(lambda: _safe("telemetry", telemetry.update), "interval", minutes=10, id="telemetry")
    # pogoda w punkcie (etap K): synop co godzinę, stacje DWD i ČHMÚ przy granicy co 10 min, ICON-D2/EU z DWD co 3 h
    # (bieg dostępny ok. 1,5 h po terminie), weryfikacja prognozy na stacjach raz na dobę
    from .ingest import chmi_obs, dwd_icon, dwd_obs
    from .weather import verify_point
    s.add_job(lambda: _safe("synop", weather.fetch_imgw_now), "cron", minute=20, id="synop")
    # jakość powietrza GIOŚ (etap Y3): indeks liczony ok. 20 min po pełnej godzinie
    from .ingest import airq
    s.add_job(lambda: _safe("airq", airq.update), "cron", minute=25, id="airq")
    # wyłączenia prądu OSD (etap Y5): PGE i Tauron, źródła nieoficjalne
    from .ingest import outages
    s.add_job(lambda: _safe("outages", outages.update), "interval", minutes=15, id="outages")
    # obciążenie śniegiem (etap Y5): ECMWF IFS sd, krok 72 h biegu 00/12 UTC dostępny ok. 7 h po terminie
    from .ingest import snow_load
    s.add_job(lambda: _safe("snow", snow_load.update), "cron", hour="8,20", minute=15, id="snow")
    s.add_job(lambda: _safe("dwd_obs", dwd_obs.update), "interval", minutes=10, id="dwd_obs")
    s.add_job(lambda: _safe("chmi_obs", chmi_obs.update), "interval", minutes=10, id="chmi_obs")
    s.add_job(lambda: _safe("icon", dwd_icon.update), "cron", hour="2,5,8,11,14,17,20,23", minute=10, id="icon")
    s.add_job(lambda: _safe("wx_verify", verify_point.verify_recent, 2), "cron", hour=3, minute=40, id="wx_verify")
    # prognoza zespołowa ECMWF ENS (przebiegi 00/12 UTC dostępne ~7 h później) i zalew z satelity GFM (raz dziennie,
    # po porannych przelotach Sentinel-1); silnik Delty bierze je przy najbliższym przeliczeniu
    # ENS z ECMWF Open Data (bieg 00 UTC publikowany ~8:00 UTC); przy awarii — Open-Meteo Ensemble
    s.add_job(lambda: _safe("ensemble", ecmwf_ens.refresh), "cron", hour=8, minute=40, id="ensemble")
    s.add_job(lambda: _safe("gfm", gfm.update), "cron", hour="11,19", minute=5, id="gfm")
    # posterunki opadowe IMGW (paczki miesięczne, ~2–3 mies. opóźnienia) — trening podtopień i kalibracja radaru
    s.add_job(lambda: _safe("opad", lambda: opad.update(range(2020, date.today().year + 1))), "cron", day=12, hour=4, id="opad")
    # ocena trafności wydań z archiwum za poprzedni miesiąc (ERA5 ma ~5 dni opóźnienia)
    s.add_job(lambda: _safe("verify", verify.run), "cron", day=6, hour=5, id="verify")
    # obserwator akcji na żywo: reguły → propozycje AI do decyzji dyżurnego
    from .ai import observer as ai_observer
    s.add_job(lambda: _safe("ai_observer", ai_observer.run), "interval", seconds=60, id="ai_observer", max_instances=1)
    log.info("Harmonogram uruchomiony")
    s.start()


if __name__ == "__main__":
    main()
