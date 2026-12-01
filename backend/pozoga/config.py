"""Konfiguracja i stałe projektu."""
from __future__ import annotations

import os
from pathlib import Path

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://pozoga:pozoga@localhost:5432/pozoga")
DATA_DIR = Path(os.environ.get("POZOGA_DATA", Path(__file__).resolve().parents[2] / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Rozdzielczości H3
H3_GRID = 6      # siatka analityczna (~36 km²)
H3_FINE = 8      # maska źródeł statycznych (~0,74 km²)
H3_WEATHER = 4   # punkty pogodowe (~1 770 km²)

# Zakres Polski (z buforem) – do filtrowania danych europejskich
PL_BBOX = (14.0, 48.9, 24.25, 55.0)  # minlon, minlat, maxlon, maxlat

# Lata historyczne
VIIRS_YEARS = range(2012, 2026)
MODIS_YEARS = range(2001, 2026)
NOAA20_YEARS = range(2018, 2026)
TRAIN_YEARS = range(2012, 2024)
VALID_YEARS = range(2024, 2026)

HTTP_HEADERS = {"User-Agent": "pozoga-fire-analytics/0.1 (open-data research)"}
