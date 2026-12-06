"""Stan źródeł danych: kiedy przyszła ostatnia porcja i czy to w normie (przejrzystość — „dane z …” przy warstwach).

Każde źródło: zapytanie o czas ostatnich danych (nie czas uruchomienia zadania — liczy się to, co widzi dyżurny)
i oczekiwany odstęp. Status: „aktualne” (wiek ≤ odstęp), „opóźnione” (≤ 3 × odstęp), „nieaktualne” (dłużej),
„brak” (tabela pusta albo nie istnieje). Rejestr jest jawny — ta sama lista w README.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import db
from .config import DATA_DIR

# id: (nazwa, dostawca, zapytanie zwracające kolumnę `t` (timestamptz albo date), oczekiwany odstęp [min], warstwy mapy)
SOURCES: dict[str, tuple[str, str, str, int, list[str]]] = {
    "hydro": ("Wodowskazy", "IMGW-PIB", "SELECT max(ts) t FROM hydro_obs", 180, ["hydro"]),
    "warn": ("Ostrzeżenia meteo i hydro", "IMGW-PIB", "SELECT max(fetched_at) t FROM hazard_warning", 360, ["warn"]),
    "synop": ("Obserwacje synoptyczne", "IMGW-PIB", "SELECT max(ts) t FROM imgw_obs", 180, []),
    "tele": ("Posterunki telemetryczne", "IMGW-PIB", "SELECT max(ts) t FROM tele_obs", 120, ["radar24"]),
    "dwd_obs": ("Stacje przy granicy (Niemcy)", "DWD Open Data",
                "SELECT max(ts) t FROM obs_value WHERE source = 'dwd'", 90, []),  # pliki „now” DWD: ~40–60 min opóźnienia
    "chmi_obs": ("Stacje przy granicy (Czechy)", "ČHMÚ Open Data",
                 "SELECT max(ts) t FROM obs_value WHERE source = 'chmi'", 90, []),
    "icon_d2": ("Prognoza punktowa ICON-D2 (2,2 km)", "DWD Open Data", "SELECT run t FROM icon_run WHERE model = 'icon-d2'",
                5 * 60, []),
    "icon_eu": ("Prognoza punktowa ICON-EU (6,5 km)", "DWD Open Data", "SELECT run t FROM icon_run WHERE model = 'icon-eu'",
                6 * 60, []),
    "radar": ("Radar (POLRAD)", "IMGW-PIB", "SELECT max(ts) t FROM radar_meta", 30, ["radar", "radar24"]),
    "nowcast": ("Najbliższe godziny (0–12 h)", "silnik Delta", "SELECT max(run_at) t FROM nowcast_cell", 90, []),
    "ens": ("Prognoza zespołowa", "ECMWF IFS ENS", "SELECT max(fetched_at) t FROM hazard_ensemble_meta", 36 * 60, ["prob"]),
    "delta": ("Wydanie Delty (72 h)", "silnik Delta", "SELECT max(issued_at) t FROM delta_issue", 30 * 60, ["hz", "recs"]),
    "firms": ("Wykrycia pożarów", "NASA FIRMS", "SELECT max(acq_ts) t FROM hotspot", 24 * 60, ["hotspots", "incidents"]),
    "gfm": ("Zalew z satelity", "Copernicus GFM", "SELECT max(fetched_at) t FROM gfm_meta", 48 * 60, ["observed"]),
    "forces": ("Rejestr sił i środków", "KW/KM PSP (w demo: przykładowe)", "SELECT max(updated_at) t FROM ops_unit", 30 * 24 * 60,
               ["psp", "osp"]),
    "vehicles": ("Pojazdy i przeglądy", "komendy (w demo: przykładowe)", "SELECT max(updated_at) t FROM ops_vehicle", 30 * 24 * 60, []),
}
STATUS = ("aktualne", "opóźnione", "nieaktualne", "brak")


def _osm() -> dict:
    p = DATA_DIR / "raw" / "osm" / "infra.osm.pbf"
    t = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc) if p.exists() else None
    if t is None:
        try:
            r = db.query_rows("SELECT 1 FROM infra LIMIT 1")
        except Exception:  # noqa: BLE001
            r = []
        return {"t": None, "known": bool(r)}
    return {"t": t, "known": True}


def _as_dt(t) -> datetime | None:
    if t is None:
        return None
    if isinstance(t, datetime):
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    return datetime(t.year, t.month, t.day, 12, tzinfo=timezone.utc)      # data dzienna → południe


def classify(age_min: float | None, every_min: int) -> str:
    if age_min is None:
        return "brak"
    if age_min <= every_min:
        return "aktualne"
    return "opóźnione" if age_min <= 3 * every_min else "nieaktualne"


def status(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    out = []
    for sid, (name, provider, sql, every, layers) in SOURCES.items():
        try:
            t = _as_dt(db.query_rows(sql)[0]["t"])
        except Exception:  # noqa: BLE001 — tabela nie istnieje (moduł nie uruchomiony)
            t = None
        age = round((now - t).total_seconds() / 60) if t else None
        out.append({"id": sid, "name": name, "provider": provider, "at": t.isoformat() if t else None, "age_min": age,
                    "every_min": every, "status": classify(age, every), "layers": layers})
    o = _osm()
    age = round((now - o["t"]).total_seconds() / 60) if o["t"] else None
    out.append({"id": "osm", "name": "Infrastruktura i obrysy obiektów", "provider": "OpenStreetMap",
                "at": o["t"].isoformat() if o["t"] else None, "age_min": age, "every_min": 90 * 24 * 60,
                "status": classify(age, 90 * 24 * 60) if o["t"] else ("aktualne" if o["known"] else "brak"),
                "layers": ["bigareas", "hotinfra"]})
    return {"checked_at": now.isoformat(timespec="seconds"), "sources": out,
            "counts": {s: sum(x["status"] == s for x in out) for s in STATUS}}
