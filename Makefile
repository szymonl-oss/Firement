# Pożoga — najczęstsze operacje. Lokalnie: python z .venv; w kontenerach: `docker compose run worker ...`
PY ?= .venv/bin/python
RUN = cd backend && ../$(PY) -m

.PHONY: up down setup reference fires weather enrich burned model skill incidents links infra delta delta-eval delta-calibrate delta-impact report static backfill update api web test

up:            ## baza + API + worker + frontend w kontenerach
	docker compose up -d --build

down:
	docker compose down

setup:         ## środowisko lokalne
	uv venv .venv --python 3.12 && uv pip install --python $(PY) -e "backend[dev]"
	cd web && npm install

reference:     ## granice PRG, siatka H3, pokrycie terenu, OSM, ekspozycja
	$(RUN) pozoga.ingest.prg
	$(RUN) pozoga.ingest.grid
	$(RUN) pozoga.ingest.landcover
	$(RUN) pozoga.ingest.osm
	$(RUN) pozoga.analytics.exposure

fires:         ## archiwum FIRMS + NRT, maska statyczna, pokrycie terenu wykryć
	$(RUN) pozoga.ingest.firms backfill $(YEAR)
	$(RUN) pozoga.ingest.firms nrt
	cd backend && ../$(PY) -c "from pozoga.analytics import static_mask; from pozoga.ingest import landcover; static_mask.build(); landcover.sample_hotspots()"

weather:       ## archiwum IMGW -> FWI, prognoza met.no, zagrożenie IBL
	$(RUN) pozoga.ingest.weather backfill
	$(RUN) pozoga.ingest.weather forecast
	$(RUN) pozoga.ingest.danger_ibl

enrich:        ## GUS (walidacja), BDL (drzewostany), NASA POWER (gleba), MODIS NDVI — dane do modelu v2
	$(RUN) pozoga.ingest.gus
	$(RUN) pozoga.ingest.bdl
	$(RUN) pozoga.ingest.power
	$(RUN) pozoga.ingest.ndvi

burned:        ## spalona powierzchnia z Sentinel-2 (dNBR) dla incydentów >= 100 ha od 2017 r.
	$(RUN) pozoga.analytics.burned_area 100

incidents:     ## klasteryzacja incydentów (YEAR=2020 dla jednego roku)
	$(RUN) pozoga.analytics.incidents $(YEAR)

model:         ## trening (v1 vs v2, kalibracja), ocena wyprzedzenia, predykcja ryzyka
	$(RUN) pozoga.model.train
	$(RUN) pozoga.model.predict 2024-01-01

skill:         ## archiwalne prognozy Open-Meteo (wiosna 2024–2025) i ocena prognozy na 1–7 dni
	$(RUN) pozoga.ingest.forecast_archive
	$(RUN) pozoga.model.train skill

links:
	cd backend && ../$(PY) -c "from pozoga.analytics.incidents import enrich; from pozoga.ontology.links import build; enrich(); build()"

delta:         ## Delta: graf drogowy, hydranty i punkty wody (OSM), strefy zalewowe ISOK, czasy dojazdu, rejestr przykładowy, zagrożenia 72 h, rekomendacje
	$(RUN) pozoga.ingest.osm_ops
	$(RUN) pozoga.ingest.isok
	$(RUN) pozoga.ingest.infra
	$(RUN) pozoga.delta.coverage
	$(RUN) pozoga.delta.resources
	$(RUN) pozoga.ingest.population
	$(RUN) pozoga.ingest.hazards
	$(RUN) pozoga.ingest.nowcast
	-$(RUN) pozoga.ingest.ecmwf_ens
	$(RUN) pozoga.ingest.gfm
	$(RUN) pozoga.delta.engine all

infra:         ## infrastruktura techniczna z OSM (energetyka, gaz, woda, drogi, kolej, szpitale…) + ISOK i dojazdy (~8 min)
	$(RUN) pozoga.ingest.infra

delta-eval:    ## Delta: archiwum (IMGW hydro, prognozy, ERA5), odtworzenie powodzi IX 2024 i backtest progów (~15 min)
	$(RUN) pozoga.ingest.hazards_archive all
	$(RUN) pozoga.delta.replay
	$(RUN) pozoga.delta.backtest

delta-calibrate: ## Delta: interwencje PSP 2021–2025 (dane.gov.pl) → progi porywów, opadu i śniegu (CSI) → delta/thresholds.json (~20 min)
	$(RUN) pozoga.ingest.psp_izz 2021 2022 2023 2024 2025
	$(RUN) pozoga.delta.calibrate apply
	$(RUN) pozoga.delta.engine all

delta-impact:  ## Delta: model skutków (LightGBM, interwencje PSP 2021–2024 → ocena na 2025, wymaga delta-calibrate) + walidacja zalewu GFM na IX 2024
	$(RUN) pozoga.delta.impact
	$(RUN) pozoga.ingest.gfm 2024-09-14 2024-09-16 2024-09-18 2024-09-19 2024-09-20
	$(RUN) pozoga.ingest.gfm validate
	$(RUN) pozoga.delta.engine all

report:        ## raport analityczny reports/raport_polska.md + wykresy
	$(RUN) pozoga.report

static:        ## zrzut API do web/public/data (wersja demo bez bazy, np. Vercel)
	$(RUN) pozoga.export_static

backfill: reference fires weather enrich incidents model links burned delta report   ## pełne zasilenie od zera

update:        ## jednorazowe odświeżenie operacyjne
	cd backend && ../$(PY) -c "from pozoga.scheduler import run_once; run_once()"

api:
	cd backend && ../$(PY) -m uvicorn pozoga.api.main:app --reload --port 8000

web:
	cd web && npm run dev

test:
	cd backend && ../$(PY) -m pytest -q tests
