"""Silnik Delta: indeksy zagrożeń na 0–72 h na siatce H3 r6 i rekomendacje wyprzedzające.

Zagrożenia (poziom 0–4: brak / niskie / umiarkowane / wysokie / bardzo wysokie):
* wildfire — pożary przyrodnicze: klasa ryzyka z modelu (risk_daily, skalibrowane prawdopodobieństwo);
* flood    — powodzie i podtopienia: wodowskazy IMGW (stan vs ostrzegawczy/alarmowy, trend 24 h),
             ostrzeżenia hydrologiczne, prognoza opadu dobowego;
* wind     — wichury i burze: porywy wiatru z prognozy, kody burz (95/96/99), ostrzeżenia meteo;
* heat     — upał i susza: Tmax, ostrzeżenia o upale i susza hydrologiczna;
* cold     — mróz, śnieg, oblodzenie: Tmin, opad śniegu, opady marznące, ostrzeżenia meteo.

Każdy poziom ma listę powodów (skąd się wziął) — rekomendacje pokazują pełny łańcuch dowodów.
Rekomendacje (per komenda powiatowa/miejska PSP, horyzont 72 h):
1. podnieś gotowość — wysoki poziom zagrożenia i znacząca ekspozycja;
2. braki sprzętu — w zasięgu 30 min brakuje gotowego sprzętu kluczowego dla zagrożenia;
   propozycja przesunięcia z najbliższych jednostek spoza strefy zagrożenia;
3. luka pokrycia — komórki zagrożone poza 20 min dojazdu PSP i 15 min OSP;
4. zaopatrzenie wodne — lasy z wysokim ryzykiem pożaru bez hydrantów i punktów czerpania wody.
Progi są jawne i opisane w kodzie (do kalibracji z doświadczeniem PSP; obecnie heurystyki eksperckie).
"""
from __future__ import annotations

import json
import logging
import math
from datetime import date, datetime, timedelta, timezone

import h3
import numpy as np
import pandas as pd

from .. import db
from ..config import H3_GRID
from . import flood, infra_exposure, optimize
from . import scenarios as sc
from .resources import EQUIPMENT, NEEDS

log = logging.getLogger(__name__)

HAZARDS = {"wildfire": "Pożary przyrodnicze", "flood": "Powodzie i podtopienia", "wind": "Wichury i burze",
           "heat": "Upał i susza", "cold": "Mróz, śnieg i oblodzenie"}
LEVELS = ["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"]
HORIZON = 4  # dni: 0, 24, 48, 72 h

# słowa kluczowe w nazwach ostrzeżeń IMGW → zagrożenie
WARN_KEYS = [("wiatr", "wind"), ("burz", "wind"), ("trąb", "wind"), ("upał", "heat"), ("wysoka temperatura", "heat"),
             ("susza", "heat"), ("mróz", "cold"), ("śnieg", "cold"), ("oblodzenie", "cold"), ("gołoledź", "cold"),
             ("marznąc", "cold"), ("zawiej", "cold"), ("zamieci", "cold"), ("deszcz", "flood"), ("roztop", "flood"),
             ("stanów wody", "flood"), ("wezbra", "flood"), ("powód", "flood"), ("przekroczenie stan", "flood")]

# progi z prognozy pogody (poziomy 1..4)
GUST_DEFAULT = [55, 70, 90, 110]  # km/h — progi eksperckie (punkt wyjścia kalibracji)
TMAX = [30, 33, 35, 37]           # °C
TMIN_DEFAULT = [-10, -15, -20, -25]  # °C (≤) — eksperckie; skalibrowane w thresholds.json („cold”)
SNOW_DEFAULT = [5, 10, 20, 30]    # cm/dobę
PRECIP_DEFAULT = [20, 30, 50, 80]  # mm/dobę (podtopienia lokalne)


def _thresholds_json() -> dict:
    import pathlib
    try:
        js = json.loads(pathlib.Path(__file__).with_name("thresholds.json").read_text())
        return js if js.get("apply") else {}
    except (OSError, ValueError):
        return {}


def _calibrated() -> tuple[list[float], list[float], list[float], bool]:
    """Progi skalibrowane na interwencjach PSP (delta/calibrate.py → thresholds.json, gdy apply = true)."""
    try:
        lv = _thresholds_json()["levels"]
        return lv["gust_max"], lv["precip"], lv["snow"], True
    except KeyError:
        return GUST_DEFAULT, PRECIP_DEFAULT, SNOW_DEFAULT, False


def _cold() -> tuple[list[float], dict]:
    """Zima (etap W): progi Tmin i reguła opadów marznących skalibrowane na skutkach (calibrate.py, sekcja „cold”)."""
    c = _thresholds_json().get("cold", {})
    fr = {**FREEZING_DEFAULT, **c.get("freezing", {})}
    return c.get("tmin", TMIN_DEFAULT), fr


GUST, PRECIP, SNOW, CALIBRATED = _calibrated()
FREEZING = {56, 57, 66, 67}       # mżawka/deszcz marznący
# opady marznące z kodu pogody: poziom bazowy i podwyższony przy opadzie ≥ precip_hi mm/dobę (domyślnie jak dotąd: 2)
FREEZING_DEFAULT = {"level": 2, "precip_hi": None, "level_hi": 2}
TMIN, FREEZING_RULE = _cold()
# mechanizmy zjawiska „cold” — z treści powodu (prognoza, ostrzeżenie); kolejność ma znaczenie
COLD_MECH = {"golo": "gołoledź", "snieg": "śnieg", "mroz": "mróz"}
_MECH_KEYS = [("marzn", "golo"), ("gołoledź", "golo"), ("oblodzen", "golo"), ("śnieg", "snieg"), ("zawiej", "snieg"),
              ("zamie", "snieg"), ("tmin", "mroz"), ("mróz", "mroz"), ("mroź", "mroz")]


def cold_mech(text: str) -> str | None:
    t = (text or "").lower()
    return next((m for k, m in _MECH_KEYS if k in t), None)


def freezing_level(precip: float | None) -> int:
    r = FREEZING_RULE
    if r.get("precip_hi") is not None and precip is not None and precip == precip and precip >= r["precip_hi"]:
        return int(r["level_hi"])
    return int(r["level"])


ICE_TMIN, ICE_DAYS = -5.0, 3      # ≥ 3 doby z Tmin ≤ −5 °C → lód na zbiornikach (cienki, nienośny): ratownictwo lodowe
REACH_MIN = 30                    # zasięg dla bilansu sprzętu
RESERVE_MIN = 90                  # zasięg odwodów (przesunięcia prewencyjne)
ISOK_RING = 3                     # pierścienie r6 wokół wodowskazu przeszukiwane po strefy ISOK (~20 km)
ZONE_MIN_KM2 = 0.05               # min. pow. strefy Q 1% w komórce, by uznać ją za dolinę zalewową


def _lvl(x: float | None, th: list[float], reverse: bool = False) -> int:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return 0
    return sum((x <= t) if reverse else (x >= t) for t in th)


def warning_hazard(event: str) -> str | None:
    e = event.lower()
    if "przymroz" in e or "mgł" in e:     # przymrozki (rolnictwo) i mgła — bez zjawiska w silniku, tylko na liście
        return None
    for k, hz in WARN_KEYS:
        if k in e:
            return hz
    return None


def confirm_warning(hz: str, lvl: int, mech: str | None, fc_level: int, label: str) -> tuple[int, str]:
    """Zimowe ostrzeżenie 1. stopnia (poziom Delty 2) → „umiarkowane” tylko, gdy prognoza w komórce pokazuje ten sam
    mechanizm na poziomie ≥ 1 (szansa ≥ 10% albo wartość ponad próg „niskie”); inaczej „niskie” z adnotacją.
    Stopnie 2–3 i pozostałe zjawiska bez zmian."""
    if hz == "cold" and lvl == 2 and mech and fc_level < 1:
        return 1, label + " — bez potwierdzenia w prognozie"
    return lvl, label


def warning_level(source: str, level: int, event: str) -> int:
    if "susza" in event.lower():
        return 1
    return min(4, max(1, level) + 1)  # stopień 1 → umiarkowane, 2 → wysokie, 3 → bardzo wysokie


# ------------------------------------------------------------------ dane wejściowe
def _cells() -> pd.DataFrame:
    return db.query_df("""SELECT h3, woj_id, pow_id, gmi_id, kppsp_id, power_node, coalesce(lc_forest, 0) lc_forest,
                                 coalesce(lc_water, 0) + coalesce(lc_wetland, 0) lc_wet, coalesce(lc_urban, 0) lc_urban,
                                 coalesce(buildings, 0) buildings, coalesce(buildings_wui, 0) buildings_wui,
                                 t_psp, t_osp, coalesce(hydrants, 0) hydrants,
                                 coalesce(bld_q10, 0) bld_q10, coalesce(bld_q1, 0) bld_q1, coalesce(flood_q1_km2, 0) flood_q1_km2,
                                 coalesce(population, 0) population
                          FROM grid_cell""")


def _hydro_status(scenario: "sc.Scenario | None" = None, d0: date | None = None) -> pd.DataFrame:
    if scenario and scenario.hydro_src:
        return scenario.hydro_src(d0 or date.today())
    hs = db.query_df("""
        SELECT s.id, s.name, s.river, s.warn_cm, s.alarm_cm, ST_Y(s.geom) lat, ST_X(s.geom) lon,
               o.level_cm, o.ts, o.ice, p.level_cm prev_cm
        FROM hydro_station s
        JOIN LATERAL (SELECT level_cm, ts, ice FROM hydro_obs WHERE station_id = s.id ORDER BY ts DESC LIMIT 1) o ON true
        LEFT JOIN LATERAL (SELECT level_cm FROM hydro_obs WHERE station_id = s.id AND ts <= o.ts - interval '20 hours'
                           ORDER BY ts DESC LIMIT 1) p ON true""")
    return scenario.hydro(hs) if scenario else hs


def hydro_level(r) -> tuple[int, str | None]:
    lvl, why = 0, None
    rise = (r.level_cm - r.prev_cm) if pd.notna(r.prev_cm) else None
    if pd.notna(r.alarm_cm) and r.level_cm >= r.alarm_cm:
        lvl, why = 4, f"stan alarmowy przekroczony ({r.level_cm:.0f} ≥ {r.alarm_cm:.0f} cm)"
    elif pd.notna(r.warn_cm) and r.level_cm >= r.warn_cm:
        lvl, why = 3, f"stan ostrzegawczy przekroczony ({r.level_cm:.0f} ≥ {r.warn_cm:.0f} cm)"
    elif pd.notna(r.warn_cm) and r.level_cm >= 0.9 * r.warn_cm and (rise or 0) > 10:
        lvl, why = 2, f"{r.level_cm:.0f} cm, blisko ostrzegawczego i rośnie (+{rise:.0f} cm/24 h)"
    elif rise is not None and rise > 30:
        lvl, why = 2, f"gwałtowny wzrost +{rise:.0f} cm/24 h"
    elif pd.notna(r.warn_cm) and r.level_cm >= 0.8 * r.warn_cm:
        lvl, why = 1, f"{r.level_cm:.0f} cm (80% stanu ostrzegawczego)"
    return lvl, why


def _active_warnings(d0: date, scenario: "sc.Scenario | None" = None) -> pd.DataFrame:
    if scenario and scenario.warnings_src:
        return scenario.warnings_src(d0)
    w = db.query_df("""SELECT id, source, event, level, probability, valid_from, valid_to, areas, text FROM hazard_warning
                       WHERE valid_to >= %s AND valid_from < %s""", (d0, d0 + timedelta(days=HORIZON)))
    if scenario:
        x = pd.DataFrame(scenario.warnings(d0))
        w = pd.concat([x, w], ignore_index=True) if not x.empty else w
    return w


def _cells_lose(n: int) -> str:
    if n == 1:
        return "1 komórka traci"
    few = n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14)
    return f"{n} komórki tracą" if few else f"{n} komórek traci"


def people(ex: pd.DataFrame, hazard: str) -> int:
    """Szacunek ludności narażonej (Kontur → GUS): powódź — tylko część komórki w strefie ISOK Q 1% (udział budynków
    w strefie), pozostałe zagrożenia — cała ludność komórek strefy. Zaokrąglone do setek / tysięcy w UI."""
    if "population" not in ex or ex.empty:
        return 0
    if hazard == "flood":
        share = (ex.bld_q1 / ex.buildings.where(ex.buildings > 0)).fillna(0).clip(0, 1)
        return int((ex.population * share).sum())
    return int(ex.population.sum())


def flood_exposure(ex: pd.DataFrame) -> pd.Series:
    """Ekspozycja powodziowa komórki: budynki w strefie Q 1% (ISOK), a poza mapami — 20% zabudowy
    (podtopienia opadowe i małe cieki dotyczą części zabudowy)."""
    return np.maximum(ex.bld_q1, 0.2 * ex.buildings)


# ------------------------------------------------------------------ prognoza zespołowa
def _p_level() -> float:
    import pathlib
    try:
        return float(json.loads(pathlib.Path(__file__).with_name("impact.json").read_text()).get("p_level", 0.4))
    except (OSError, ValueError):
        return 0.4


P_LEVEL = _p_level()                           # P przekroczenia progu, od którego poziom wchodzi do obrazu sytuacji
P_LOW = 0.1                                    # szansa ≥ umiarkowane poniżej P_LEVEL → poziom „niskie” z adnotacją
OBS_BLD_4 = 50                                 # budynki w zalewie obserwowanym → poziom bardzo wysoki
ENS_VARS = {"gust_max": (lambda: GUST, False), "precip": (lambda: PRECIP, False), "snow": (lambda: SNOW, False),
            "tmax": (lambda: TMAX, False), "tmin": (lambda: TMIN, True)}


def ens_probs(ens: pd.DataFrame) -> dict:
    """(węzeł, dzień) → {zmienna: [P(≥ poziom 1), …, P(≥ poziom 4)]} — udział członków zespołu ponad progiem."""
    out = {}
    if ens is None or ens.empty:
        return out
    for (nid, d), g in ens.groupby(["node_id", "date"]):
        dct = {}
        for v, (th, rev) in ENS_VARS.items():
            x = g[v].dropna().to_numpy(float)
            if len(x) >= 10:
                dct[v] = [float(((x <= t) if rev else (x >= t)).mean()) for t in th()]
        out[(str(nid), d)] = dct
    return out


def level_of(var: str, x, th: list[float], ep: dict | None, det: str, ens_fmt: str, reverse: bool = False):
    """(poziom, uzasadnienie, P ≥ umiarkowane). Z zespołem: najwyższy poziom z P ≥ P_LEVEL; szansa na ≥ umiarkowane
    10–40% → „niskie” z adnotacją. Bez zespołu: próg na wartości prognozy deterministycznej."""
    if ep and var in ep:
        P = ep[var]
        lvl = max([i + 1 for i, p in enumerate(P) if p >= P_LEVEL], default=0)
        if lvl >= 2 or (lvl == 1 and P[1] < P_LOW):
            return lvl, ens_fmt.format(t=th[lvl - 1]) + f": P = {P[lvl - 1]:.0%} (ECMWF ENS)", P[1]
        if P[1] >= P_LOW:
            return 1, ens_fmt.format(t=th[1]) + f": szansa {P[1]:.0%} (ECMWF ENS)", P[1]
        return 0, None, P[1]
    lvl = _lvl(x, th, reverse)
    return lvl, (det.format(x=x) if lvl else None), None


_VALID: dict = {}


def valid_cells(cells: pd.DataFrame) -> set:
    key = id(cells)
    if key not in _VALID:
        _VALID.clear()
        _VALID[key] = set(cells.h3)
    return _VALID[key]


# ------------------------------------------------------------------ indeksy zagrożeń
def hazard_grid(d0: date | None = None, scenario: "sc.Scenario | None" = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Zwraca (cells, hz): hz = h3, day (0..3), hazard, level, score, reasons."""
    d0 = d0 or date.today()
    cells = _cells()
    days = [d0 + timedelta(days=k) for k in range(HORIZON)]
    rec: dict[tuple[str, int, str], tuple[int, list[str]]] = {}
    prob: dict[tuple[str, int, str], float] = {}      # P(≥ umiarkowane) z prognozy zespołowej / modelu skutków
    cold_fc: dict[tuple[str, int, str], int] = {}     # (h3, dzień, mechanizm) → poziom zimowy z prognozy (potwierdzenia)
    frost_days: dict[str, int] = {}                   # h3 → liczba dób z Tmin ≤ ICE_TMIN w horyzoncie (lód na zbiornikach)

    def add(h, k, hz, lvl, why, p=None):
        if lvl <= 0:
            return
        cur = rec.get((h, k, hz))
        if cur is None:
            rec[(h, k, hz)] = (lvl, [why])
        else:
            rec[(h, k, hz)] = (max(cur[0], lvl), cur[1] + [why] if why not in cur[1] else cur[1])
        if p is not None:
            prob[(h, k, hz)] = max(prob.get((h, k, hz), 0.0), float(p))

    # pożary — model
    rk = db.query_df("SELECT h3, date, p_fire, risk_class FROM risk_daily WHERE date BETWEEN %s AND %s AND risk_class >= 1",
                     (days[0], days[-1]))
    for r in rk.itertuples():
        k = (r.date - d0).days
        add(r.h3, k, "wildfire", int(r.risk_class),
            f"model ryzyka: {LEVELS[int(r.risk_class)]} (P wykrycia {r.p_fire * 1e4:.0f}/10 tys. komórko-dni)")

    # prognoza pogody (węzły ~0,5°) → komórki
    if scenario and scenario.forecast_src:
        fc = scenario.forecast_src(d0)
    else:
        fc = db.query_df("""SELECT f.*, n.lat, n.lon FROM hazard_forecast f JOIN power_node n ON n.id = f.node_id
                            WHERE f.date BETWEEN %s AND %s""", (days[0], days[-1]))
    if scenario and not fc.empty:
        fc = scenario.forecast(fc, d0)
    # prognoza zespołowa (ECMWF ENS) — tylko stan rzeczywisty; ćwiczenia i odtworzenia działają deterministycznie
    from ..ingest import ensemble
    from . import impact
    ens = ensemble.load(days[0], days[-1]) if scenario is None else pd.DataFrame()
    eprob = ens_probs(ens)
    # gęsta siatka 0,25° (ECMWF Open Data): prawdopodobieństwo z najbliższego punktu zamiast węzła ~0,5°
    gprob = ens_probs(ensemble.load_grid(days[0], days[-1])) if scenario is None and eprob else {}
    cpt = ensemble.cell_points(cells.h3) if gprob else {}
    model_hz = set(impact.adopted())
    if not fc.empty:
        fc["k"] = [(d - d0).days for d in fc.date]
        cz = cells.assign(zone_km2=cells.flood_q1_km2.fillna(0) if "flood_q1_km2" in cells else 0.0)
        m = cz[["h3", "power_node", "lc_wet", "lc_urban", "lc_forest", "zone_km2"]].merge(fc, left_on="power_node", right_on="node_id")
        for r in m.itertuples():
            ep = gprob.get((cpt.get(r.h3), r.date)) or eprob.get((str(r.node_id), r.date))
            if "wind" in model_hz:   # wiatr z modelu skutków (niżej); tu tylko poziom ekstremalny z progu eksperckiego
                g, why, pg = level_of("gust_max", r.gust_max, GUST, ep, "porywy wiatru do {x:.0f} km/h", "poryw ≥ {t:.0f} km/h")
                if g >= 4:
                    add(r.h3, r.k, "wind", 4, why, pg)
            else:
                g, why, pg = level_of("gust_max", r.gust_max, GUST, ep, "porywy wiatru do {x:.0f} km/h", "poryw ≥ {t:.0f} km/h")
                add(r.h3, r.k, "wind", g, why, pg)
            if r.wcode in (95, 96, 99):
                add(r.h3, r.k, "wind", 3 if r.wcode != 95 else 2, "burze" + (" z gradem" if r.wcode != 95 else ""))
            t, why, pt = level_of("tmax", r.tmax, TMAX, ep, "Tmax {x:.0f} °C", "Tmax ≥ {t:.0f} °C")
            add(r.h3, r.k, "heat", t, why, pt)
            c, why, pc = level_of("tmin", r.tmin, TMIN, ep, "Tmin {x:.0f} °C", "Tmin ≤ {t:.0f} °C", reverse=True)
            add(r.h3, r.k, "cold", c, why, pc)
            cold_fc[(r.h3, r.k, "mroz")] = max(c, cold_fc.get((r.h3, r.k, "mroz"), 0))
            if r.tmin is not None and r.tmin == r.tmin and r.tmin <= ICE_TMIN:
                frost_days[r.h3] = frost_days.get(r.h3, 0) + 1
            s, why, ps = level_of("snow", r.snow, SNOW, ep, "opad śniegu {x:.0f} cm", "śnieg ≥ {t:.0f} cm")
            add(r.h3, r.k, "cold", s, why, ps)
            cold_fc[(r.h3, r.k, "snieg")] = max(s, cold_fc.get((r.h3, r.k, "snieg"), 0))
            if r.wcode in FREEZING:
                fl = freezing_level(r.precip)
                cold_fc[(r.h3, r.k, "golo")] = max(fl, cold_fc.get((r.h3, r.k, "golo"), 0))
                add(r.h3, r.k, "cold", fl, "opady marznące (gołoledź)" + (
                    f", opad {r.precip:.0f} mm" if fl > FREEZING_RULE["level"] else ""))
            p, why, pp = level_of("precip", r.precip, PRECIP, ep, "opad {x:.0f} mm/dobę", "opad ≥ {t:.0f} mm/dobę")
            if p and r.zone_km2 >= ZONE_MIN_KM2:
                add(r.h3, r.k, "flood", p, why + " w komórce ze strefą zalewową ISOK", pp)
            elif p and (r.lc_wet > 0.02 or r.lc_urban > 0.1):
                add(r.h3, r.k, "flood", p, why + " (podtopienia lokalne)", pp)

    # doba 0 z obserwacji (radar skalibrowany do posterunków, porywy zmierzone) — tylko stan rzeczywisty, wydanie na dziś
    if scenario is None and d0 == date.today():
        from . import observed
        for h, hzd, lv, why in observed.signals(cells, GUST):
            add(h, 0, hzd, lv, why)

    # model skutków (interwencje PSP): poziom regionu stacji z rozkładu spodziewanych interwencji (zespół lub prognoza)
    imp_rows = []
    for hzd in sorted(model_hz):
        src = ens if len(ens) else fc
        if src is None or src.empty:
            continue
        try:
            pred = impact.predict(src[[c for c in ("node_id", "date", "member", "gust_max", "precip", "snow") if c in src]], hzd)
            reg, kp = impact.levels(pred, hzd)
        except Exception as e:  # noqa: BLE001 — model niedostępny: zostają progi
            log.warning("Model skutków %s: %s", hzd, e)
            continue
        st_of = dict(zip(pred.teryt6, pred.station))
        cell_st = {h: st_of.get(g[4:10]) for h, g in zip(cells.h3, cells.gmi_id) if isinstance(g, str)}
        by_st: dict = {}
        for h, st in cell_st.items():
            by_st.setdefault(st, []).append(h)
        kpd = {(r.kppsp_id, r.date): r for r in kp.itertuples()}
        kp_of_cell = dict(zip(cells.h3, cells.kppsp_id))
        lab = impact.HAZARDS[hzd][1].split(" (")[0]
        for r in kp.itertuples():
            k = (r.date - d0).days
            if 0 <= k < HORIZON:
                imp_rows.append({"kppsp_id": r.kppsp_id, "day": k, "hazard": hzd, "n": float(r.n), "n_lo": float(r.n_lo),
                                 "n_hi": float(r.n_hi), "p2": 0.0, "p3": 0.0, "ens": bool(len(ens))})
        pk = {}
        for r in reg.itertuples():
            k = (r.date - d0).days
            if not 0 <= k < HORIZON or (r.level == 0 and r.p2 < P_LOW):
                continue
            lvl = int(r.level) or 1
            for h in by_st.get(r.station, []):
                kr = kpd.get((kp_of_cell.get(h), r.date))
                nk = f"~{kr.n:.0f} interwencji ({lab}) w komendzie" + (
                    f" (zakres {kr.n_lo:.0f}–{kr.n_hi:.0f})" if kr is not None and len(ens) and kr.n_hi > kr.n_lo + 0.5 else "") \
                    if kr is not None else f"{lab}"
                if len(ens):    # zespół: rozkład interwencji → prawdopodobieństwo
                    why = f"model skutków: {nk}; P ≥ umiarkowane {r.p2:.0%}" + (f", ≥ wysokie {r.p3:.0%}" if r.p3 >= 0.05 else "")
                else:           # prognoza deterministyczna: jedna wartość — bez prawdopodobieństwa
                    why = f"model skutków: {nk}; {r.rate:.1f} na 100 tys. mieszkańców w obszarze stacji".replace(".", ",", 1)
                add(h, k, hzd, lvl, why, r.p2 if len(ens) else None)
                key = (kp_of_cell.get(h), k)
                pk[key] = (max(pk.get(key, (0, 0))[0], r.p2), max(pk.get(key, (0, 0))[1], r.p3))
        for row in imp_rows:
            if row["hazard"] == hzd and (row["kppsp_id"], row["day"]) in pk:
                row["p2"], row["p3"] = pk[(row["kppsp_id"], row["day"])]

    # wodowskazy → komórki wokół wodowskazu. Poziom dnia k: stan bieżący skorygowany prognozą przepływu GloFAS
    # (trend i progi Q5/Q20 — delta/flood.py); bez GloFAS (ćwiczenia, odtworzenia, awaria API) — stan utrzymany w horyzoncie.
    # Ze strefami ISOK: pełny poziom tam, gdzie mapa zagrożenia powodziowego pokazuje strefę (do ~20 km);
    # bez strefy — tylko najbliższe sąsiedztwo z obniżonym poziomem. Bez danych ISOK: komórka + sąsiedzi (~10 km).
    hs = _hydro_status(scenario, d0)
    valid = set(cells.h3)
    fz = cells.set_index("h3")[["flood_q1_km2", "bld_q10", "bld_q1"]]
    has_isok = bool(fz.flood_q1_km2.sum() > 0)
    glofas = flood.load(hs) if scenario is None and len(hs) else {}
    for r in hs.itertuples():
        lvl0, why0 = hydro_level(r)
        per_day = flood.combine(lvl0, why0, glofas.get(str(r.id)), HORIZON)
        if not any(lv for lv, _ in per_day):
            continue
        c0 = h3.latlng_to_cell(r.lat, r.lon, H3_GRID)
        pre = f"wodowskaz {r.name} ({r.river}): "
        for c in h3.grid_disk(c0, ISOK_RING if has_isok else 1):
            if c not in valid:
                continue
            d = h3.grid_distance(c0, c)
            for k, (lvl, whys) in enumerate(per_day):
                if not lvl:
                    continue
                base = [pre + w for w in whys] or [pre + "prognoza przepływu"]
                if not has_isok:
                    cl, ws = (lvl if d == 0 else max(1, lvl - 1)), base
                elif fz.at[c, "flood_q1_km2"] >= ZONE_MIN_KM2:
                    cl = lvl if d <= 1 else max(1, lvl - 1)
                    q = fz.at[c, "bld_q10"] if lvl <= 3 else fz.at[c, "bld_q1"]
                    ws = base + [f"strefa zalewowa ISOK {'Q 10%' if lvl <= 3 else 'Q 1%'}: ~{q:.0f} bud."]
                elif d <= 1:
                    cl, ws = max(1, lvl - 2), [base[0] + " (poza strefą ISOK)"] + base[1:]
                else:
                    continue
                for w_ in ws:
                    add(c, k, "flood", cl, w_)

    # ostrzeżenia IMGW (powiaty / województwa)
    w = _active_warnings(d0, scenario)
    by_pow = cells.groupby("pow_id").h3.apply(list).to_dict()
    by_woj = cells.groupby("woj_id").h3.apply(list).to_dict()
    near_river = set()
    for r in hs.itertuples():
        near_river.update(h3.grid_disk(h3.latlng_to_cell(r.lat, r.lon, H3_GRID), 2))
    for r in w.itertuples():
        hz = warning_hazard(r.event)
        if hz is None:
            continue
        lvl = warning_level(r.source, r.level, r.event)
        vf = pd.Timestamp(r.valid_from).tz_convert("Europe/Warsaw").date()
        vt = pd.Timestamp(r.valid_to).tz_convert("Europe/Warsaw").date()
        ks = [k for k, d in enumerate(days) if vf <= d <= vt]
        src = "ostrzeżenie syntetyczne" if str(r.id).startswith("x:") else "ostrzeżenie IMGW"
        ev = r.event.removeprefix(sc.TAG)
        lab = f"{src}: {ev}" + (f" (st. {r.level})" if r.level and r.level > 0 else "")
        mech = cold_mech(r.event) if hz == "cold" and lvl == 2 else None
        for a in r.areas or []:
            hs_cells = by_pow.get(a) or by_woj.get(a) or []
            if (hz == "flood" or "susza" in r.event.lower()) and a.startswith("woj:"):
                hs_cells = [c for c in hs_cells if c in near_river]  # wezbrania: doliny rzek
            for c in hs_cells:
                for k in ks:
                    add(c, k, hz, *confirm_warning(hz, lvl, mech, cold_fc.get((c, k, mech), 0) if mech else 0, lab))

    # zalew obserwowany z satelity (GFM / Sentinel-1) — stan rzeczywisty: dziś i jutro. Radar daje też fałszywe sygnały
    # (mokry śnieg, zamarznięta lub świeżo zaorana gleba), więc pełny poziom tylko z potwierdzeniem hydrologicznym:
    # wodowskaz / GloFAS / ostrzeżenie (poziom ≥ 2) w promieniu ~10 km; bez niego — sygnał do weryfikacji (poziom 1–2).
    obs_conf: set[str] = set()
    oday = None
    if scenario is None:
        from ..ingest import gfm
        obs, oday = gfm.observed(d0)
        hydro = {h for (h, k, z), (lv, _) in rec.items() if z == "flood" and k <= 1 and lv >= 2}   # przed dodaniem GFM
        for r in obs.itertuples():
            if r.h3 not in valid or (r.bld_obs < 1 and r.obs_km2 < 0.5):
                continue
            conf = not hydro.isdisjoint(h3.grid_disk(r.h3, 2))
            base = (f"zalew zaobserwowany z satelity Sentinel-1 (GFM, okno do {oday:%d.%m}): {r.obs_km2:.1f} km²"
                    + (f", ~{r.bld_obs:.0f} bud." if r.bld_obs >= 1 else ""))
            if conf:
                obs_conf.add(r.h3)
                lvl, why = (4 if r.bld_obs >= OBS_BLD_4 else 3 if r.bld_obs >= 1 else 2), base
            else:
                lvl = 2 if r.bld_obs >= OBS_BLD_4 else 1
                why = base + " — bez potwierdzenia wodowskazem ani ostrzeżeniem (do weryfikacji)"
            for k in (0, 1):
                add(r.h3, k, "flood", lvl, why)

    hz = pd.DataFrame([(h, k, z, l, rs, prob.get((h, k, z))) for (h, k, z), (l, rs) in rec.items()],
                      columns=["h3", "day", "hazard", "level", "reasons", "prob"])
    hz.attrs["impact"] = pd.DataFrame(imp_rows)
    hz.attrs["observed"] = (oday, obs_conf)
    hz.attrs["ice_cells"] = {h for h, n in frost_days.items() if n >= ICE_DAYS}
    if hz.empty:
        hz["score"] = []
        return cells, hz
    # wynik do rankingu: poziom + ekspozycja (budynki; dla pożarów — budynki na styku z lasem)
    ex = cells.set_index("h3")
    b = np.select([hz.hazard == "wildfire", hz.hazard == "flood"],
                  [ex.buildings_wui.reindex(hz.h3).to_numpy(), flood_exposure(ex).reindex(hz.h3).to_numpy()],
                  ex.buildings.reindex(hz.h3).to_numpy())
    hz["score"] = hz.level + np.clip(np.log10(1 + np.nan_to_num(b)) / 5, 0, 0.99)
    hz["date"] = [d0 + timedelta(days=int(k)) for k in hz.day]
    return cells, hz


# ------------------------------------------------------------------ rekomendacje
ACTIONS = {
    "wildfire": ["Podwyższona gotowość JRG i OSP KSRG w rejonie; wydłużony dyżur stanowiska kierowania",
                 "Uzgodnienie z nadleśnictwem: punkty obserwacyjne, patrole, samoloty LP w gotowości",
                 "Sprawdzenie punktów czerpania wody i dojazdów pożarowych w kompleksach leśnych"],
    "flood": ["Monitoring wodowskazów co godzinę; kontakt z CZK powiatu i IMGW",
              "Przygotowanie pomp dużej wydajności, łodzi, agregatów i worków przeciwpowodziowych",
              "Rozpoznanie wałów i miejsc podtopień z poprzednich lat"],
    "wind": ["Przygotowanie zestawów do usuwania powalonych drzew (piły), SLRt, podnośników i agregatów",
             "Wzmocnienie obsady stanowiska kierowania (fala zgłoszeń)",
             "Uprzedzenie OSP KSRG o możliwym masowym dysponowaniu"],
    "heat": ["Gotowość do pożarów traw i upraw (żniwa); zapas wody w zbiornikach",
             "Kontrola dostępności hydrantów i punktów czerpania (susza)"],
    "cold": ["Gotowość SLRt do zdarzeń drogowych (gołoledź); agregaty prądotwórcze na awarie zasilania",
             "Wsparcie służb gminnych w pomocy osobom narażonym na wychłodzenie"],
}
# zima: działania i bilans sprzętu według dominującego mechanizmu (gołoledź / śnieg / mróz)
COLD_ACTIONS = {
    "golo": ["Gotowość SLRt i zestawów do zdarzeń drogowych; wzmocniona obsada stanowiska kierowania w godzinach szczytu",
             "Uzgodnij z zarządcami dróg (GDDKiA, ZDW, ZDP) posypywanie odcinków o dużym ruchu, podjazdów i mostów",
             "Komunikat dla kierowców i pieszych o gołoledzi (gminy, media lokalne, RCB)"],
    "snieg": ["Z nadzorem budowlanym i właścicielami: kontrola obciążenia dachów hal i obiektów wielkopowierzchniowych",
              "Piły i zestawy do usuwania drzew łamanych pod śniegiem; uzgodnienie z OSD awarii linii nN/SN",
              "Odśnieżenie dojazdów do remiz, szpitali i DPS; łańcuchy i pojazdy terenowe w gotowości"],
    "mroz": ["Z gminą i OPS: noclegownie, ogrzewalnie, patrole do osób w pustostanach i altanach",
             "Komunikat o czadzie i pożarach sadzy: przeglądy przewodów kominowych, czujniki tlenku węgla",
             "Agregaty i nagrzewnice na awarie ogrzewania w obiektach wrażliwych (DPS, szpitale)"],
}
COLD_REQUIRE = {"golo": {"SLRt": 1}, "snieg": {"PIL": 2, "AGR": 1}, "mroz": {"AGR": 1}}


def dominant_mech(reasons) -> str | None:
    """Najczęstszy mechanizm zimowy w powodach (remis: gołoledź > śnieg > mróz)."""
    n: dict[str, int] = {}
    for x in reasons:
        m = cold_mech(x)
        if m:
            n[m] = n.get(m, 0) + 1
    return max(COLD_MECH, key=lambda m: (n.get(m, 0), -list(COLD_MECH).index(m))) if n else None


def _fast_roads_km(cells_h3: list[str]) -> float:
    try:
        r = db.query_rows("""SELECT coalesce(sum(c.km), 0) km FROM infra_line_cell c JOIN infra i USING (id)
                             WHERE c.h3 = ANY(%s) AND i.kind IN ('autostrada', 'droga_ekspresowa')""", (cells_h3,))
        return float(r[0]["km"])
    except Exception:  # noqa: BLE001 — brak tabel infra
        return 0.0


# minimalny bilans sprzętu w zasięgu 30 min dla obszaru z poziomem 3+ (2: połowa, w górę)
REQUIRE = {"wildfire": {"GCBA": 2, "GBA": 4}, "flood": {"PNP": 2, "SRw": 1}, "wind": {"PIL": 4, "SLRt": 1, "AGR": 1},
           "heat": {"GBA": 3}, "cold": {"SLRt": 1, "AGR": 1}}


def _equipment_reach(cells_h3: list[str]) -> pd.DataFrame:
    """Gotowy sprzęt PSP z czasem dojazdu do najbliższej z komórek (≤ REACH_MIN)."""
    if not cells_h3:
        return pd.DataFrame(columns=["unit_id", "name", "type", "count", "minutes", "home"])
    df = db.query_df("""
        WITH near AS (SELECT station_id, min(minutes) minutes FROM station_reach
                      WHERE h3 = ANY(%s) AND minutes <= %s GROUP BY station_id)
        SELECT u.id unit_id, u.name, e.type, e.count, n.minutes, ST_Y(u.geom) lat, ST_X(u.geom) lon
        FROM near n JOIN ops_unit u ON u.station_id = n.station_id AND u.status = 'gotowa'
        JOIN ops_equipment e ON e.unit_id = u.id""", (cells_h3, RESERVE_MIN))
    df["home"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(df.lat, df.lon)]
    return df.drop(columns=["lat", "lon"])


def _flood_access(scenario: str = "") -> dict[str, tuple[float | None, float, float]]:
    """h3 → (dojazd PSP przy zalanych drogach | None = brak dojazdu, dojazd bazowy, km dróg zalanych wg satelity)."""
    try:
        return {r["h3"]: (r["t_psp"], r["t_base"], r["obs_km"] or 0.0) for r in
                db.query_rows("SELECT h3, t_psp, t_base, obs_km FROM flood_access WHERE scenario = %s", (scenario,))}
    except Exception:  # noqa: BLE001
        return {}


def recommend(cells: pd.DataFrame, hz: pd.DataFrame, d0: date, scenario: str = "") -> list[dict]:
    if hz.empty:
        return []
    obs_cells = hz.attrs.get("observed", (None, set()))[1]     # komórki z zalewem z satelity potwierdzonym hydrologicznie
    imp = hz.attrs.get("impact")
    imp = {(r.kppsp_id, r.hazard): imp[(imp.kppsp_id == r.kppsp_id) & (imp.hazard == r.hazard)]
           for r in imp.drop_duplicates(["kppsp_id", "hazard"]).itertuples()} if imp is not None and len(imp) else {}
    names = {r["id"]: r["name"] for r in db.query_rows("SELECT id, name FROM admin_unit WHERE level IN ('kppsp', 'pow', 'woj', 'gmi')")}
    gmi = cells.set_index("h3").gmi_id.to_dict()

    def place(h: str) -> str:
        return "gm. " + names.get(gmi.get(h), h).removeprefix("gmina ")
    ex = cells.set_index("h3")
    hz = hz.join(ex[["kppsp_id", "woj_id", "buildings", "buildings_wui", "lc_forest", "t_psp", "t_osp", "hydrants"]], on="h3")
    fexp = flood_exposure(ex)
    water = _water_cells()
    fa = _flood_access(scenario)
    out = []
    deficits, cand_all, equip_recs = [], [], {}      # braki sprzętu → jedna optymalizacja przesunięć dla całego kraju
    # strefy zagrożenia ≥ 2 w dowolnym dniu horyzontu
    top = hz[hz.level >= 2]
    lvl_map = hz.groupby(["h3", "hazard"])["level"].max()
    for (area, hazard), g in top.groupby(["kppsp_id", "hazard"]):
        if area is None:
            continue
        mx = int(g.level.max())
        worst = g[g.level == mx]
        first = int(worst.day.min())
        cells_hz = sorted(set(g.h3))
        bcol = "buildings_wui" if hazard == "wildfire" else "buildings"
        cell_b = ex.loc[cells_hz, bcol]
        build = int(cell_b.sum())
        # ekspozycja do priorytetu: powódź — budynki w strefie zalewowej (ISOK), nie cała zabudowa
        expo = int(fexp.loc[cells_hz].sum()) if hazard == "flood" else build
        reasons = pd.Series([x for rs in worst.reasons for x in rs]).value_counts().head(4).index.tolist()
        cent = h3.cell_to_latlng(cell_b.idxmax() if build else cells_hz[0])
        base = {"area_id": area, "area_name": names.get(area, area), "woj": names.get(g.woj_id.iloc[0]), "woj_id": g.woj_id.iloc[0], "hazard": hazard,
                "hazard_name": HAZARDS[hazard], "level": mx, "level_name": LEVELS[mx], "day": first,
                "date": (d0 + timedelta(days=first)).isoformat(), "lat": round(cent[0], 4), "lon": round(cent[1], 4),
                "cells": cells_hz[:200]}
        n3 = int((g.groupby("h3")["level"].max() >= 3).sum())
        evidence = {"komórki_zagrożone": len(cells_hz), "komórki_poziom_3+": n3,
                    ("budynki_na_styku_z_lasem" if hazard == "wildfire" else "budynki_w_strefie"): build,
                    "pierwszy_dzień_szczytu": base["date"]}
        base["people"] = people(ex.loc[cells_hz], hazard)
        evidence["ludność_w_strefie"] = int(ex.loc[cells_hz, "population"].sum())
        if hazard == "flood":
            evidence["budynki_w_strefie_ISOK_Q10"] = int(ex.loc[cells_hz, "bld_q10"].sum())
            evidence["budynki_w_strefie_ISOK_Q1"] = int(ex.loc[cells_hz, "bld_q1"].sum())
            evidence["ludność_w_strefie_ISOK_Q1"] = base["people"]
        pr = g.prob.dropna() if "prob" in g else pd.Series(dtype=float)
        if len(pr):
            base["prob"] = round(float(pr.max()), 2)
        im = imp.get((area, hazard))
        if im is not None and len(im):
            pk = im.loc[im.n.idxmax()]
            base["impact"] = {"n": round(float(pk.n), 1), "lo": round(float(pk.n_lo), 1), "hi": round(float(pk.n_hi), 1),
                              "p2": round(float(pk.p2), 2) if pk.ens else None, "p3": round(float(pk.p3), 2) if pk.ens else None,
                              "day": int(pk.day), "ens": bool(pk.ens)}
            evidence["spodziewane_interwencje"] = int(round(float(pk.n)))
        # zima: mechanizm dominujący w najwyższym poziomie → tytuł, działania, sprzęt
        mech = dominant_mech(x for rs in worst.reasons for x in rs) if hazard == "cold" else None
        what = COLD_MECH[mech] if mech else HAZARDS[hazard].lower()
        actions = list(COLD_ACTIONS[mech]) if mech else ACTIONS[hazard]
        if mech:
            base["mech"], base["mech_name"] = mech, COLD_MECH[mech]
            if mech == "golo":
                km = _fast_roads_km(cells_hz)
                if km >= 1:
                    evidence["km_autostrad_i_ekspresowych"] = round(km)
                    actions.append(f"W strefie ~{km:.0f} km autostrad i dróg ekspresowych: uzgodnij z GDDKiA / koncesjonariuszem "
                                   "gotowość pługopiaskarek i miejsca postoju dla zatrzymanych pojazdów")
        ice_here = hazard == "cold" and bool(hz.attrs.get("ice_cells", set()) & set(cells_hz))
        if ice_here:
            actions = actions + ["Ratownictwo lodowe: ≥ 3 doby z Tmin ≤ −5 °C — lód na zbiornikach cienki i nienośny; "
                                 "sanie lodowe i kombinezony w gotowości, komunikat dla szkół i gmin"]
        # poziom dominuje; ekspozycja (budynki) i zasięg strefy różnicują w obrębie poziomu
        prio = mx * 10 + min(5.9, 1.2 * math.log10(1 + expo)) + min(3.9, 0.45 * math.sqrt(len(cells_hz)))

        # 1. gotowość
        if mx >= 3 or (mx == 2 and expo >= (1000 if hazard == "flood" else 3000)):
            out.append({**base, "kind": "gotowość", "priority": round(prio, 1),
                        "title": f"Podnieś gotowość: {what} — {LEVELS[mx]} ({_when(first)})",
                        "actions": actions, "reasons": reasons, "evidence": evidence, "units": []})

        # 2. bilans sprzętu i propozycja przesunięcia
        # wymagania rosną z wielkością strefy: +100% na każde 8 komórek ≥ wysokie (maks. ×3)
        mult = min(3, 1 + n3 // 8)
        if base.get("impact"):          # model skutków: +1 zestaw na każde ~20 spodziewanych interwencji
            mult = min(3, max(mult, 1 + int(base["impact"]["n"] // 20)))
        req = {t: (n * mult if mx >= 3 else max(1, n // 2)) for t, n in (COLD_REQUIRE[mech] if mech else REQUIRE[hazard]).items()}
        eq = _equipment_reach(cells_hz[:60])
        near = eq[eq.minutes <= REACH_MIN]
        have = near.groupby("type")["count"].sum().to_dict() if not near.empty else {}
        missing = {t: n - int(have.get(t, 0)) for t, n in req.items() if have.get(t, 0) < n}
        if missing and mx >= 2:
            # kandydaci: jednostki 30–90 min, których remiza nie leży w strefie tego samego zagrożenia (poziom < 2)
            cand = eq[(eq.minutes > REACH_MIN) & eq.type.isin(missing.keys())].copy()
            cand["home_level"] = [int(lvl_map.get((h, hazard), 0)) if isinstance(h, str) else 0 for h in cand.home]
            cand = cand[cand.home_level < 2]
            did = f"{area}:{hazard}"
            deficits.append({"id": did, "missing": missing})
            cand_all.append(cand.assign(deficit=did, home_kp=cand.home.map(ex.kppsp_id)))
            title_eq = ", ".join(f"{t} ×{n}" for t, n in missing.items())
            equip_recs[did] = {**base, "kind": "sprzęt", "priority": round(prio - 2 + len(missing), 1),
                               "title": f"Brak w zasięgu {REACH_MIN} min: {title_eq} — {what}",
                               "reasons": reasons + [f"gotowe w {REACH_MIN} min: " + (", ".join(f"{t} {have.get(t, 0)}" for t in req) or "brak")],
                               "evidence": {**evidence, "wymagane": req, "dostępne_30_min": {t: int(have.get(t, 0)) for t in req}}}

        # 2b. dojazd przy zalanych drogach (stan alarmowy, strefa Q 1%)
        if hazard == "flood" and fa:
            cut = [(c, *fa[c][:2]) for c in sorted(set(g.h3) | {n for c0 in cells_hz for n in h3.grid_disk(c0, 2)}) if c in fa]
            cut = [x for x in cut if ex.kppsp_id.get(x[0]) == area and (x[1] is None or x[1] > 20) and x[2] <= 20]
            if cut:
                cb = int(ex.loc[[x[0] for x in cut], "buildings"].sum())
                worst_t = max((x[1] for x in cut if x[1] is not None), default=None)
                q1 = bool((g.level >= 4).any())
                obs_here = any(ex.kppsp_id.get(c) == area for c in obs_cells)
                src = " i ".join((["strefa Q 1% przy stanie alarmowym"] if q1 else []) +
                                 (["obserwacja satelitarna"] if obs_here else [])) or "strefa Q 1%"
                out.append({**base, "kind": "dojazd", "priority": round(prio - 1 + min(2, len(cut) / 4), 1),
                            "title": f"Zalane drogi: {_cells_lose(len(cut))} dojazd PSP ≤ 20 min ({src})",
                            "actions": ["Prewencyjnie rozmieść zastęp po stronie odciętej (poza strefą Q 1%) przed kulminacją",
                                        "Uzgodnij z zarządcą drogi i policją objazdy; łodzie / pojazdy wysokiego zawieszenia do odciętych miejscowości"],
                            "reasons": reasons + [f"po zamknięciu zalanych dróg ({src}) dojazd PSP do {'> 120' if worst_t is None else f'{worst_t:.0f}'} min"],
                            "evidence": {**evidence, "komórki_odcięte": len(cut), "budynki_w_komórkach_odciętych": cb,
                                         "źródło_zamknięć": src},
                            "units": [], "cells": [x[0] for x in cut]})

        # 3. luka pokrycia
        gap = g.drop_duplicates("h3")
        if hazard == "flood" and fa:   # przy zalanych drogach — dojazd z korektą
            gap = gap.assign(t_psp=[fa[c][0] if c in fa else t for c, t in zip(gap.h3, gap.t_psp)])
        gap = gap[((gap.t_psp.isna()) | (gap.t_psp > 20)) & ((gap.t_osp.isna()) | (gap.t_osp > 15))]
        # zima przy poziomie umiarkowanym: długi dojazd nie wymaga decyzji (mróz, gołoledź są rozległe) — tylko ≥ wysokie
        if len(gap) and mx >= (3 if hazard == "cold" else 2):
            gb = int(gap[bcol].sum())
            out.append({**base, "kind": "luka pokrycia", "priority": round(prio - 3 + min(2, len(gap) / 5), 1),
                        "title": f"Luka pokrycia ({what}): {len(gap)} kom. poza 20 min PSP i 15 min OSP",
                        "actions": [f"Prewencyjne przesunięcie zastępu bliżej strefy: {place(gap.sort_values(bcol).h3.iloc[-1])}",
                                    "Zadysponowanie OSP KSRG z gotowością w remizie (skrócenie czasu wyjazdu)"],
                        "reasons": reasons + [f"mediana dojazdu PSP {gap.t_psp.median():.0f} min" if gap.t_psp.notna().any()
                                              else "brak dojazdu drogowego PSP"],
                        "evidence": {**evidence, "komórki_w_luce": len(gap), "budynki_w_luce": gb},
                        "units": [], "cells": gap.h3.tolist()})

        # 4. zaopatrzenie wodne (pożary)
        if hazard == "wildfire" and mx >= 2:
            dry = g.drop_duplicates("h3")
            dry = dry[(dry.lc_forest > 0.3) & (dry.hydrants == 0) & ~dry.h3.isin(water)]
            if len(dry):
                out.append({**base, "kind": "woda", "priority": round(prio - 4, 1),
                            "title": f"Zaopatrzenie wodne: {len(dry)} kom. leśnych bez hydrantów i punktów czerpania",
                            "actions": ["Zaplanuj beczki/zbiorniki (ZBW) i miejsca czerpania z cieków",
                                        "Zweryfikuj w terenie punkty czerpania wody nieujęte w OSM"],
                            "reasons": reasons, "evidence": {**evidence, "komórki_bez_wody": len(dry)},
                            "units": [], "cells": dry.h3.tolist()})
    out += _equipment_moves(deficits, cand_all, equip_recs, ex)
    out += infra_exposure.recommendations(hz, d0, names, ex)
    out = merge_regional(out, names)
    out.sort(key=lambda r: -r["priority"])
    for i, r in enumerate(out):
        r["id"] = f"{scenario + '/' if scenario else ''}{d0.isoformat()}:{r['area_id']}:{r['hazard']}:{r['kind']}"
        r["rank"] = i + 1
        r["scenario"] = scenario
    return out


def _ready_psp_per_kp(ex: pd.DataFrame) -> dict[str, int]:
    u = db.query_df("SELECT ST_Y(geom) lat, ST_X(geom) lon FROM ops_unit WHERE kind = 'PSP' AND status = 'gotowa'")
    kp = [ex.kppsp_id.get(h3.latlng_to_cell(a, b, H3_GRID)) for a, b in zip(u.lat, u.lon)]
    return pd.Series(kp).dropna().value_counts().to_dict()


def _equipment_moves(deficits: list[dict], cand_all: list[pd.DataFrame], recs: dict[str, dict], ex: pd.DataFrame) -> list[dict]:
    """Jedno zadanie optymalizacyjne dla wszystkich braków sprzętu (bez podwójnego przydziału jednostek)."""
    if not deficits:
        return []
    cand = pd.concat(cand_all, ignore_index=True) if cand_all else pd.DataFrame()
    moves = optimize.assign(deficits, cand, _ready_psp_per_kp(ex))
    out = []
    for did, r in recs.items():
        ms = [{**m, "type_name": EQUIPMENT[m["type"]]} for m in moves.get(did, [])]
        r["units"] = ms
        r["actions"] = ([f"Przesuń prewencyjnie: {m['unit']} ({m['type']}{' ×' + str(m['count']) if m['count'] > 1 else ''}, "
                         f"dojazd {m['minutes']:.0f} min)" for m in ms]
                        or [f"Brak wolnego sprzętu w promieniu {RESERVE_MIN} min — zadysponowanie z odwodów centralnych (KG PSP)"])
        short = {t: n - sum(m["count"] for m in ms if m["type"] == t) for t, n in
                 next(d["missing"] for d in deficits if d["id"] == did).items()}
        if any(v > 0 for v in short.values()):
            r["actions"].append("Pozostały brak (" + ", ".join(f"{t} ×{v}" for t, v in short.items() if v > 0)
                                + ") — odwody wojewódzkie/centralne")
        r["evidence"]["przydział"] = "optymalizacja globalna (MILP): jednostka raz, ≥ 1 gotowa PSP w komendzie macierzystej"
        out.append(r)
    return out


MERGE_MIN = {2: 3, 3: 6}  # poziom → min. liczba komend w województwie do scalenia (poziom 4: nigdy)


def merge_regional(recs: list[dict], names: dict) -> list[dict]:
    """Zagrożenie obejmujące wiele komend jednego województwa → jedna rekomendacja dla KW PSP
    (ostrzeżenia regionalne inaczej zalewają listę powtórzeniami). Poziom bardzo wysoki zostaje per komenda."""
    keep, groups = [], {}
    for r in recs:
        lv = max(2, r["level"])
        if lv in MERGE_MIN and r["kind"] in ("gotowość", "luka pokrycia"):
            groups.setdefault((r["woj_id"], r["hazard"], r["kind"], lv, r.get("mech")), []).append(r)
        else:
            keep.append(r)
    for (woj, hazard, kind, lv, mech), g in groups.items():
        if len(g) < MERGE_MIN[lv]:
            keep += g
            continue
        g.sort(key=lambda r: -r["priority"])
        top = g[0]
        ev = {}
        for r in g:
            for k, v in r["evidence"].items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    ev[k] = ev.get(k, 0) + v
        ev["komendy_powiatowe"] = len(g)
        ev["pierwszy_dzień_szczytu"] = min(r["date"] for r in g)
        areas = [r["area_name"].replace("Komenda Powiatowa Państwowej Straży Pożarnej w ", "KP ")
                 .replace("Komenda Miejska Państwowej Straży Pożarnej w ", "KM ") for r in g]
        what = "Podnieś gotowość" if kind == "gotowość" else "Luki pokrycia"
        keep.append({**top, "area_id": woj, "area_name": f"KW PSP — {names.get(woj, woj)}", "regional": True,
                     # szerszy zasięg = wyżej w rankingu (różnicuje województwa o tym samym poziomie)
                     "priority": round(top["priority"] + 1 + min(3.0, math.log10(len(g)) * 2)
                                       + min(1.0, math.log10(1 + sum(_bld(r) for r in g)) / 6), 1),
                     "title": f"{what}: {COLD_MECH[mech] if mech else HAZARDS[hazard].lower()} — {LEVELS[top['level']]} w {len(g)} powiatach ({_when(min(r['day'] for r in g))})",
                     "actions": top["actions"] + ([f"Komendy: {', '.join(areas[:8])}" + (" …" if len(areas) > 8 else "")]),
                     "evidence": ev, "cells": sorted({c for r in g for c in r["cells"]})[:400],
                     "people": sum(r.get("people") or 0 for r in g),
                     "sub_areas": [r["area_id"] for r in g]})
    return keep


def _bld(r: dict) -> int:
    ev = r["evidence"]
    return int(ev.get("budynki_w_strefie", ev.get("budynki_na_styku_z_lasem", 0)) or 0)


def _water_cells() -> set[str]:
    try:
        pts = db.query_df("SELECT ST_Y(geom) lat, ST_X(geom) lon FROM ops_point WHERE kind = 'woda'")
    except Exception:  # noqa: BLE001 — brak tabeli przed pierwszym przebiegiem OSM
        return set()
    out = set()
    for a, b in zip(pts.lat, pts.lon):
        out.update(h3.grid_disk(h3.latlng_to_cell(a, b, H3_GRID), 0))
    return out


def _when(k: int) -> str:
    return ["dziś", "jutro", "za 2 dni", "za 3 dni"][k] if k < 4 else f"za {k} dni"


# ------------------------------------------------------------------ zapis
DDL = """
CREATE TABLE IF NOT EXISTS hazard_cell (h3 text, date date, hazard text, level smallint, score real, reasons text[],
  scenario text NOT NULL DEFAULT '', PRIMARY KEY (h3, date, hazard, scenario));
ALTER TABLE hazard_cell ADD COLUMN IF NOT EXISTS prob real;
CREATE TABLE IF NOT EXISTS delta_impact (scenario text NOT NULL DEFAULT '', kppsp_id text, date date, hazard text, n real,
  n_lo real, n_hi real, p2 real, p3 real, ens boolean, PRIMARY KEY (scenario, kppsp_id, date, hazard));
CREATE TABLE IF NOT EXISTS delta_reco (id text PRIMARY KEY, issued date, created_at timestamptz DEFAULT now(),
  rank int, priority real, kind text, hazard text, level smallint, area_id text, payload jsonb,
  scenario text NOT NULL DEFAULT '');
-- aktualizacja instalacji sprzed scenariuszy ćwiczebnych
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'hazard_cell' AND column_name = 'scenario') THEN
    ALTER TABLE hazard_cell ADD COLUMN scenario text NOT NULL DEFAULT '';
    ALTER TABLE hazard_cell DROP CONSTRAINT IF EXISTS hazard_cell_pkey;
    ALTER TABLE hazard_cell ADD PRIMARY KEY (h3, date, hazard, scenario);
    DROP INDEX IF EXISTS hazard_cell_date;
  END IF;
  ALTER TABLE delta_reco ADD COLUMN IF NOT EXISTS scenario text NOT NULL DEFAULT '';
END $$;
CREATE INDEX IF NOT EXISTS hazard_cell_date ON hazard_cell (date, scenario);
"""


def run(d0: date | None = None, scenario: str = "") -> dict:
    """Przelicza obraz sytuacji i rekomendacje; scenario = '' (stan rzeczywisty) lub id scenariusza ćwiczebnego."""
    d0 = d0 or date.today()
    scn = sc.get(scenario)
    db.execute(DDL)
    cells, hz = hazard_grid(d0, scn)
    # stan alarmowy → drogi w strefie Q 1% wyłączone z grafu, czasy dojazdu PSP liczone ponownie
    if True:
        try:
            oday, obs_cells = hz.attrs.get("observed", (None, set()))
            obs_nodes = set()
            if oday is not None and obs_cells:
                from ..ingest import gfm
                obs_nodes = {n for n in gfm.observed_nodes(oday) if h3.cell_to_parent(n, H3_GRID) in obs_cells}
            flood.closures(set(hz[(hz.hazard == "flood") & (hz.level >= 4)].h3), d0, scenario, obs_nodes)
        except Exception as e:  # noqa: BLE001 — brak grafu drogowego: rekomendacje bez korekty dojazdu
            log.warning("Zalane drogi: %s", e)
    db.execute("DELETE FROM hazard_cell WHERE scenario = %s AND (date >= %s OR date < %s)",
               (scenario, d0, d0 - timedelta(days=14)))
    if scenario:  # ćwiczenie trzyma tylko ostatnie wydanie
        db.execute("DELETE FROM hazard_cell WHERE scenario = %s", (scenario,))
    if not hz.empty:
        db.copy_df(hz.assign(reasons=["{" + ",".join(json.dumps(x, ensure_ascii=False) for x in rs) + "}" for rs in hz.reasons],
                             score=hz.score.round(3), scenario=scenario, prob=hz.prob.astype(float).round(3)),
                   "hazard_cell", ["h3", "date", "hazard", "level", "score", "reasons", "scenario", "prob"])
    imp = hz.attrs.get("impact")
    db.execute("DELETE FROM delta_impact WHERE scenario = %s", (scenario,))
    if imp is not None and len(imp):
        db.copy_df(imp.assign(scenario=scenario, date=[d0 + timedelta(days=int(k)) for k in imp.day]),
                   "delta_impact", ["scenario", "kppsp_id", "date", "hazard", "n", "n_lo", "n_hi", "p2", "p3", "ens"])
    recs = recommend(cells, hz, d0, scenario)
    db.execute("DELETE FROM delta_reco WHERE scenario = %s AND (issued = %s OR %s <> '')", (scenario, d0, scenario))
    for r in recs:
        db.execute("""INSERT INTO delta_reco (id, issued, rank, priority, kind, hazard, level, area_id, payload, scenario)
                      VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING""",
                   (r["id"], d0, r["rank"], r["priority"], r["kind"], r["hazard"], r["level"], r["area_id"],
                    json.dumps(r, ensure_ascii=False), scenario))
    summ = hz.groupby(["day", "hazard"])["level"].agg(lambda s: f"max {s.max()}, ≥2: {(s >= 2).sum()}").to_dict() if len(hz) else {}
    log.info("Delta %s%s: %d komórko-zagrożeń, %d rekomendacji; %s", d0, f" [{scenario}]" if scenario else "",
             len(hz), len(recs), summ)
    if not scenario:
        db.log_job("delta", len(recs))
        try:  # archiwum wydań (stan rzeczywisty)
            from . import archive
            hs = _hydro_status()
            hs = hs.assign(level=[hydro_level(r)[0] for r in hs.itertuples()], station_id=hs.id,
                           h3=[h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(hs.lat, hs.lon)])
            archive.save(d0, cells, hz, recs, hs)
        except Exception as e:  # noqa: BLE001 — archiwum nie może zatrzymać wydania
            log.warning("Archiwum wydań: %s", e, exc_info=True)
        try:  # zdarzenie dla zespołu (dzwonek, Sztab); obszary z rekomendacją ≥ 3 osobno
            from .. import team
            hi = sum(1 for r in recs if (r.get("level") or 0) >= 3)
            team.emit("issue", f"Nowe wydanie Delty {d0:%d.%m}: {len(recs)} rekomendacji"
                      + (f", {hi} na poziomie ≥ 3" if hi else ""), None, "issue", d0.isoformat())
        except Exception as e:  # noqa: BLE001
            log.warning("team.emit: %s", e)
    return {"cells": len(hz), "recommendations": len(recs), "issued": d0.isoformat(), "scenario": scenario,
            "generated_at": datetime.now(timezone.utc).isoformat()}


def run_all(d0: date | None = None) -> dict:
    """Stan rzeczywisty + wszystkie scenariusze ćwiczebne (na ten sam dzień wydania)."""
    out = {"": run(d0)}
    for sid in sc.SCENARIOS:
        out[sid] = run(d0, sid)
    return out


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(run_all() if "all" in sys.argv[1:] else run())
