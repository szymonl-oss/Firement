"""Scenariusze ćwiczebne (table-top) dla silnika Delta.

Scenariusz nakłada syntetyczne warunki na dane wejściowe silnika WYŁĄCZNIE w pamięci
(prognoza pogody, stany wodowskazów, ostrzeżenia). Tabele źródłowe nie są zmieniane;
wyniki trafiają do hazard_cell / delta_reco z kolumną `scenario` i w UI są oznaczone jako ĆWICZENIE.
Horyzont scenariusza to zawsze bieżące 72 h (dzień 0 = dzień wydania).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable

import numpy as np
import pandas as pd

TAG = "[ĆWICZENIE] "


@dataclass
class Scenario:
    """Ćwiczenie (kind='exercise'): transformacje nakładane na bieżące dane.
    Odtworzenie (kind='replay'): źródła `*_src` ZASTĘPUJĄ dane bieżące danymi archiwalnymi z dnia wydania."""
    id: str
    name: str
    description: str
    forecast: Callable[[pd.DataFrame, date], pd.DataFrame] = lambda fc, d0: fc
    hydro: Callable[[pd.DataFrame], pd.DataFrame] = lambda hs: hs
    warnings: Callable[[date], list[dict]] = lambda d0: []
    focus: dict = field(default_factory=dict)
    kind: str = "exercise"
    forecast_src: Callable[[date], pd.DataFrame] | None = None
    hydro_src: Callable[[date], pd.DataFrame] | None = None
    warnings_src: Callable[[date], pd.DataFrame] | None = None
    days: list[str] = field(default_factory=list)      # dni wydania (odtworzenie)

    def as_meta(self) -> dict:
        m = {"id": self.id, "name": self.name, "description": self.description, "focus": self.focus, "kind": self.kind}
        if self.days:
            m["days"] = self.days
        return m


def _warn(d0: date, k0: int, k1: int, event: str, level: int, areas: list[str], source: str = "meteo") -> dict:
    vf = datetime.combine(d0 + timedelta(days=k0), time(6), tzinfo=timezone.utc)
    vt = datetime.combine(d0 + timedelta(days=k1), time(22), tzinfo=timezone.utc)
    return {"id": f"x:{event}:{k0}", "source": source, "event": TAG + event, "level": level, "probability": 90,
            "valid_from": pd.Timestamp(vf), "valid_to": pd.Timestamp(vt), "areas": areas,
            "text": "Ostrzeżenie syntetyczne na potrzeby ćwiczenia."}


# ------------------------------------------------------------------ Orkan: pas północny
def _orkan_fc(fc: pd.DataFrame, d0: date) -> pd.DataFrame:
    fc = fc.copy()
    k = np.array([(d - d0).days for d in fc.date])
    lat, lon = fc.lat.to_numpy(), fc.lon.to_numpy()
    north = np.clip((lat - 52.6) / 1.6, 0, 1)            # 0 na 52,6°N → 1 na 54,2°N
    peak = 75 + 50 * north + 6 * np.sin(lon)              # 75–125 km/h
    gust = np.select([k == 0, k == 1, k == 2], [peak * 0.55, peak, peak * 0.7], peak * 0.45)
    fc["gust_max"] = np.maximum(fc.gust_max.fillna(0).to_numpy(), gust)
    storm = (k == 1) & (lat > 53.2)
    fc.loc[storm, "wcode"] = np.where(lon[storm] > 18, 96, 95)
    fc.loc[k == 1, "precip"] = fc.loc[k == 1, "precip"].fillna(0) + 12 * north[k == 1]
    return fc


ORKAN = Scenario(
    id="orkan", name="Orkan — pas północny",
    description="Głęboki niż nad Bałtykiem: jutro porywy 100–125 km/h na Pomorzu i Warmii, burze, "
                "wiatrołomy w kompleksach leśnych, przerwy w zasilaniu.",
    forecast=_orkan_fc,
    warnings=lambda d0: [_warn(d0, 1, 2, "Silny wiatr", 3, ["woj:22", "woj:32", "woj:28"]),
                         _warn(d0, 1, 1, "Burze z gradem", 2, ["woj:22", "woj:28", "woj:04"])],
    focus={"lat": 54.0, "lon": 18.0, "zoom": 6.6},
)


# ------------------------------------------------------------------ Wezbranie: dorzecze Odry
ODRA_RIVERS = {"Odra", "Nysa Kłodzka", "Bóbr", "Kwisa", "Bystrzyca", "Kaczawa", "Biała Lądecka", "Ścinawka",
               "Nysa Łużycka", "Opawa", "Mała Panew", "Kamienna", "Widawa"}


def _odra_fc(fc: pd.DataFrame, d0: date) -> pd.DataFrame:
    fc = fc.copy()
    k = np.array([(d - d0).days for d in fc.date])
    lat, lon = fc.lat.to_numpy(), fc.lon.to_numpy()
    basin = (lat > 49.9) & (lat < 51.6) & (lon > 15.0) & (lon < 18.6)
    mountains = basin & (lat < 50.8)
    rain = np.select([k == 0, k == 1, k == 2], [55, 85, 35], 10) * np.where(mountains, 1.0, 0.6)
    fc.loc[basin, "precip"] = np.maximum(fc.loc[basin, "precip"].fillna(0).to_numpy(), rain[basin])
    fc.loc[basin, "precip_prob"] = 100
    return fc


def _odra_hydro(hs: pd.DataFrame) -> pd.DataFrame:
    hs = hs.copy()
    on = hs.river.isin(ODRA_RIVERS) & (hs.lat < 51.8) & (hs.lon < 18.7) & hs.alarm_cm.notna()
    # górne biegi (południe): stany alarmowe; niżej: ostrzegawcze i szybki wzrost
    upper = on & (hs.lat < 50.9)
    hs.loc[upper, "level_cm"] = hs.loc[upper, "alarm_cm"] + 35
    lower = on & ~upper
    hs.loc[lower, "level_cm"] = hs.loc[lower, "warn_cm"].fillna(hs.loc[lower, "alarm_cm"] - 20) + 5
    hs.loc[on, "prev_cm"] = hs.loc[on, "level_cm"] - 90
    return hs


ODRA = Scenario(
    id="wezbranie_odra", name="Wezbranie — dorzecze Odry",
    description="Stacjonarny niż genueński: 55–85 mm/dobę w Sudetach i na Przedgórzu, stany alarmowe "
                "na Nysie Kłodzkiej, Bobrze i górnej Odrze, fala wezbraniowa schodząca w dół Odry.",
    forecast=_odra_fc, hydro=_odra_hydro,
    warnings=lambda d0: [_warn(d0, 0, 3, "Wezbranie z przekroczeniem stanów alarmowych", 3, ["woj:02", "woj:16"], "hydro"),
                         _warn(d0, 0, 2, "Intensywne opady deszczu", 3, ["woj:02", "woj:16", "woj:24"])],
    focus={"lat": 50.7, "lon": 16.9, "zoom": 7.2},
)

SCENARIOS: dict[str, Scenario] = {s.id: s for s in (ORKAN, ODRA)}


# ------------------------------------------------------------------ Odtworzenie: powódź IX 2024 (dane archiwalne)
def _archive_forecast(d0: date) -> pd.DataFrame:
    """Prognoza „jaką znano rano w dniu d0”: dzień d0+k z przebiegu modelu sprzed k dni."""
    from .. import db
    fc = db.query_df("""SELECT a.node_id, a.date, a.gust_max, a.precip, a.snow, a.tmax, a.tmin, a.wcode,
                               NULL::int precip_prob, n.lat, n.lon
                        FROM hazard_forecast_archive a JOIN power_node n ON n.id = a.node_id
                        WHERE a.date BETWEEN %s AND %s AND a.lead = a.date - %s""", (d0, d0 + timedelta(days=3), d0))
    return fc


def _archive_hydro(d0: date) -> pd.DataFrame:
    """Stan „znany rano w dniu d0”: średnia dobowa z dnia poprzedniego (d0-1), wzrost względem d0-2.
    Średnie dobowe wygładzają kulminacje — wariant zachowawczy."""
    from .. import db
    return db.query_df("""
        SELECT s.id, s.name, s.river, s.warn_cm, s.alarm_cm, ST_Y(s.geom) lat, ST_X(s.geom) lon,
               o.level_cm, o.date::timestamptz ts, NULL::int ice, p.level_cm prev_cm
        FROM hydro_station s
        JOIN hydro_obs_daily o ON o.station_id = s.id AND o.date = %s
        LEFT JOIN hydro_obs_daily p ON p.station_id = s.id AND p.date = %s""",
                       (d0 - timedelta(days=1), d0 - timedelta(days=2)))


def _no_warnings(d0: date) -> pd.DataFrame:
    return pd.DataFrame(columns=["id", "source", "event", "level", "probability", "valid_from", "valid_to", "areas", "text"])


POWODZ2024 = Scenario(
    id="powodz2024", kind="replay", name="Odtworzenie — powódź IX 2024",
    description="Niż Boris, 12–16 IX 2024: ulewy w Sudetach i na Przedgórzu, kulminacje na Nysie Kłodzkiej, Białej "
                "Głuchołaskiej i Odrze. Silnik liczony tak, jak działałby rano w każdym dniu: prognozy z archiwum "
                "przebiegów modeli, stany wód z dnia poprzedniego (IMGW, średnie dobowe), bez ostrzeżeń IMGW.",
    forecast_src=_archive_forecast, hydro_src=_archive_hydro, warnings_src=_no_warnings,
    days=[(date(2024, 9, 9) + timedelta(days=i)).isoformat() for i in range(12)],
    focus={"lat": 50.7, "lon": 17.0, "zoom": 7.0},
)
REPLAYS: dict[str, Scenario] = {POWODZ2024.id: POWODZ2024}
SEP = "@"   # identyfikator wydania odtworzenia: "powodz2024@2024-09-12"


def replay_id(sid: str, d0: date | str) -> str:
    return f"{sid}{SEP}{d0 if isinstance(d0, str) else d0.isoformat()}"


def get(sid: str | None) -> Scenario | None:
    if not sid:
        return None
    base, _, day = sid.partition(SEP)
    if base in REPLAYS and (not day or day in REPLAYS[base].days):
        return REPLAYS[base]
    if sid not in SCENARIOS:
        raise KeyError(f"nieznany scenariusz: {sid}")
    return SCENARIOS[sid]
