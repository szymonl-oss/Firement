# Pożoga — najczęstsze operacje. Lokalnie: python z .venv; w kontenerach: `docker compose run worker ...`
PY ?= .venv/bin/python
RUN = cd backend && ../$(PY) -m

.PHONY: up down setup reference fires weather model incidents links report static backfill update api web test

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

incidents:     ## klasteryzacja incydentów (YEAR=2020 dla jednego roku)
	$(RUN) pozoga.analytics.incidents $(YEAR)

model:         ## trening i predykcja ryzyka
	$(RUN) pozoga.model.train
	$(RUN) pozoga.model.predict 2024-01-01

links:
	cd backend && ../$(PY) -c "from pozoga.analytics.incidents import enrich; from pozoga.ontology.links import build; enrich(); build()"

report:        ## raport analityczny reports/raport_polska.md + wykresy
	$(RUN) pozoga.report

static:        ## zrzut API do web/public/data (wersja demo bez bazy, np. Vercel)
	$(RUN) pozoga.export_static

backfill: reference fires weather incidents model links report   ## pełne zasilenie od zera

update:        ## jednorazowe odświeżenie operacyjne
	cd backend && ../$(PY) -c "from pozoga.scheduler import run_once; run_once()"

api:
	cd backend && ../$(PY) -m uvicorn pozoga.api.main:app --reload --port 8000

web:
	cd web && npm run dev

test:
	cd backend && ../$(PY) -m pytest -q tests
