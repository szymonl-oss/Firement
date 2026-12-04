"""Zima na skutkach (etap W): kalibracja trzech mechanizmów zjawiska „cold” i ocena reguł przed/po na zimach 2021–2025.

Mechanizmy i skutki (meldunki KSRG, `psp_daily`, zob. ingest/psp_izz.py):
* **gołoledź** — MZ drogowe (`road`),
* **mróz** — pożary od urządzeń ogrzewczych i sadzy (`heating`) + wyjazdy do czadu/gazu w mieszkaniach (`co`),
* **śnieg** — MZ „opady śniegu” (`snow`).

Skala: **województwo × doba**. W obszarze jednej stacji zimowych zdarzeń jest kilka na dobę, więc sygnał pogody ginie
w szumie (CSI ~0,02–0,06); w województwie skutki są mierzalne. Drogowe i pożary zdarzają się cały rok, więc skutkiem
zimowym jest **nadwyżka ponad normę**: liczba zdarzeń w województwie tego dnia minus mediana dla województwa i miesiąca
(XI–III 2021–2025), na 100 tys. mieszkańców. Progi nadwyżki dobieramy tak, by zdarzenia „umiarkowane” i „wysokie” były
tak samo częste jak dla śniegu (≥ 2 i ≥ 10 MZ śniegowych / 100 tys. / dobę w województwie) — trzy mechanizmy mają wtedy
porównywalną skalę. Pogoda województwa z pomiarów stacji synoptycznych: średnia Tmin, udział stacji z gołoledzią
(opad marznący lub lód na gruncie), średni opad, największy przyrost śniegu.

Kalibracja:
* mróz — próg średniej Tmin województwa (poziom 2 i 3) o najwyższym CSI, przyjęty tylko przy poprawie CSI > 0,02;
  przeniesiony na skalę prognozy dopasowaniem kwantyli, gdy archiwum przebiegów ma dość mroźnych dni;
* gołoledź — czy sama gołoledź (≥ 1/4 stacji województwa) odróżnia dni ze skutkami, czy dopiero z opadem ≥ p mm;
  przy poprawie CSI > 0,02 kod „marznące” w prognozie daje „niskie”, a „umiarkowane” dopiero z opadem;
* śnieg — jak dotąd (calibrate.py).

Ocena (`delta_winter_eval`, `winter_eval.json`): POD / FAR / CSI dla poziomów ≥ 2 i ≥ 3 na mechanizm i łącznie, reguła
dawna (Tmin ≤ −10, kod „marznące” → 2) i nowa; na pomiarach (5 zim) i na archiwum prognoz (zima 2024/25, doba 1).
**Szerokość** = udział województwo-dni (w prognozie: węzłów) z poziomem ≥ umiarkowane wśród dni bez nadwyżki skutków
(POFD) — to, co dyżurny widzi jako „umiarkowane w całym kraju”. Ostrzeżeń IMGW nie da się ocenić wstecz (brak archiwum
ostrzeżeń), więc reguła potwierdzenia ostrzeżeń 1. stopnia jest oceniana tylko na bieżących wydaniach.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from .. import db
from . import engine
from .backtest import scores

log = logging.getLogger(__name__)

PATH = Path(__file__).with_name("winter_eval.json")    # wynik w repozytorium: API i codzienne demo czytają plik
MONTHS = (11, 12, 1, 2, 3)
MECH = {"golo": (["road"], "gołoledź", "MZ drogowe"),
        "mroz": (["heating", "co"], "mróz", "pożary od ogrzewania i sadzy + czad"),
        "snieg": (["snow"], "śnieg", "MZ opady śniegu")}
SNOW_RATE = {2: 2.0, 3: 10.0}       # jak calibrate.RATE — wzorzec częstości zdarzeń
GAIN = 0.02                         # minimalna poprawa CSI, by przyjąć próg
DDL = """
CREATE TABLE IF NOT EXISTS delta_winter_eval (
  source text, rule text, mech text, level smallint, n int, events int, hits int, misses int, false_alarms int,
  pod real, far real, csi real, pofd real, period text, PRIMARY KEY (source, rule, mech, level));
CREATE TABLE IF NOT EXISTS delta_winter_events (mech text, level smallint, excess real, freq real, impact text,
  PRIMARY KEY (mech, level));
"""


# ------------------------------------------------------------------ skutki (województwo × doba)
def region_map(reg: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """(stacja → województwo wg większości gmin, ludność województwa)."""
    r = reg.assign(woj=reg.teryt6.str[:2])
    st = r.groupby("station").woj.agg(lambda x: x.value_counts().index[0])
    pop = db.query_df("""SELECT substr(gmi_id, 5, 2) woj, sum(coalesce(population, 0)) pop FROM grid_cell
                         WHERE gmi_id IS NOT NULL GROUP BY 1""").set_index("woj")["pop"]
    return st, pop


def region_counts(kinds: list[str]) -> pd.DataFrame:
    p = db.query_df("""SELECT substr(teryt6, 1, 2) woj, date, sum(n) n FROM psp_daily WHERE kind = ANY(%s)
                       GROUP BY 1, 2""", (kinds,))
    p["date"] = pd.to_datetime(p.date)
    return p


def excess(days: pd.DataFrame, counts: pd.DataFrame, pop: pd.Series, key: str = "woj") -> pd.DataFrame:
    """days: key, date → + n, base (mediana region × miesiąc), ex (nadwyżka / 100 tys.), rate (/ 100 tys.)."""
    m = days.merge(counts, on=[key, "date"], how="left").fillna({"n": 0})
    m["base"] = m.groupby([key, m.date.dt.month]).n.transform("median")
    p = m[key].map(pop).clip(lower=1)
    m["ex"] = (m.n - m.base) / p * 1e5
    m["rate"] = m.n / p * 1e5
    return m


def event_thresholds(ex: pd.Series, snow_rate: pd.Series) -> dict[int, float]:
    """Próg nadwyżki dający tę samą częstość zdarzeń co śnieg ≥ 2 / ≥ 10 na 100 tys."""
    out = {}
    for lv, r in SNOW_RATE.items():
        f = max(float((snow_rate >= r).mean()), 1e-3)
        out[lv] = max(0.05, float(ex.quantile(1 - f)))
    return out


def regional_weather(syn: pd.DataFrame, st_woj: pd.Series) -> pd.DataFrame:
    """Pogoda województwa z pomiarów stacji: średnia Tmin, udział stacji z gołoledzią, średni opad, maks. świeży śnieg."""
    s = syn[syn.wmo.isin(st_woj.index)].assign(woj=lambda x: x.wmo.map(st_woj))
    return s.groupby(["woj", "date"]).agg(tmin=("tmin", "mean"), glaze_share=("glaze", "mean"), precip=("precip", "mean"),
                                          snow=("snow", "max"), stations=("wmo", "nunique")).reset_index()


def impacts(syn: pd.DataFrame, reg: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(województwo-dni XI–III z pogodą i flagami zdarzeń ev_{mech}_{lv}, tabela progów zdarzeń)."""
    syn = syn.assign(date=pd.to_datetime(syn.date))
    st_woj, pop = region_map(reg)
    days = regional_weather(syn[syn.date.dt.month.isin(MONTHS)], st_woj)
    end = pd.Timestamp(db.query_rows("SELECT max(date) d FROM psp_daily WHERE date < '2100-01-01'")[0]["d"])
    start = pd.Timestamp(db.query_rows("SELECT min(date) d FROM psp_daily WHERE date >= '2015-01-01'")[0]["d"])
    days = days[(days.date >= start) & (days.date <= end)].reset_index(drop=True)
    snow = excess(days[["woj", "date"]], region_counts(["snow"]), pop)
    rows = []
    for mech, (kinds, _, label) in MECH.items():
        e = snow if mech == "snieg" else excess(days[["woj", "date"]], region_counts(kinds), pop)
        if mech == "snieg":
            th = dict(SNOW_RATE)
            for lv, r in th.items():
                days[f"ev_{mech}_{lv}"] = (e.rate >= r).to_numpy()
        else:
            th = event_thresholds(e.ex, snow.rate)
            for lv, t in th.items():
                days[f"ev_{mech}_{lv}"] = (e.ex >= t).to_numpy()
        days[f"n_{mech}"] = e.n.to_numpy()
        for lv, t in th.items():
            rows.append({"mech": mech, "level": lv, "excess": round(t, 2), "freq": float(days[f"ev_{mech}_{lv}"].mean()),
                         "impact": (f"{label}: ≥ {t:g}/100 tys. mieszk. województwa na dobę" if mech == "snieg"
                                    else f"{label}: nadwyżka ≥ {t:.2f}/100 tys. mieszk. ponad medianę województwa i miesiąca"
                                    .replace(".", ",", 1))})
    for lv in SNOW_RATE:
        days[f"ev_any_{lv}"] = days[[f"ev_{m}_{lv}" for m in MECH]].any(axis=1)
    return days, pd.DataFrame(rows)


# ------------------------------------------------------------------ reguły poziomów
OLD = {"tmin": [-10.0, -15.0, -20.0, -25.0], "freezing": {"level": 2, "precip_hi": None, "level_hi": 2}}


def levels(df: pd.DataFrame, tmin_th: list[float], snow_th: list[float], fr: dict, glaze_col: str = "glaze") -> pd.DataFrame:
    """Poziom każdego mechanizmu z pogody (pomiar albo prognoza): kolumny lv_golo, lv_mroz, lv_snieg, lv_cold."""
    t = df.tmin.to_numpy(float)
    s = np.nan_to_num(df.snow.to_numpy(float))
    out = pd.DataFrame(index=df.index)
    out["lv_mroz"] = sum((np.nan_to_num(t, nan=99) <= x).astype(int) for x in tmin_th)
    out["lv_snieg"] = sum((s >= x).astype(int) for x in snow_th)
    g = df[glaze_col].fillna(False).to_numpy(bool)
    pr = np.nan_to_num(df.precip.to_numpy(float))
    hi = fr.get("precip_hi")
    out["lv_golo"] = np.where(g, np.where((hi is not None) & (pr >= (hi if hi is not None else 1e9)), fr["level_hi"], fr["level"]), 0)
    out["lv_cold"] = out[["lv_mroz", "lv_snieg", "lv_golo"]].max(axis=1)
    return out


def evaluate(days: pd.DataFrame, lv: pd.DataFrame, source: str, rule: str, period: str) -> list[dict]:
    rows = []
    for mech in [*MECH, "cold"]:
        evm = "any" if mech == "cold" else mech
        for L in (2, 3):
            ev = days[f"ev_{evm}_{L}"].to_numpy(bool)
            fc = (lv[f"lv_{mech}"] >= L).to_numpy()
            s = scores(fc, ev)
            quiet = ~days[f"ev_{evm}_2"].to_numpy(bool)
            rows.append({"source": source, "rule": rule, "mech": mech, "level": L, "n": len(days), "events": s["events"],
                         "hits": s["hits"], "misses": s["misses"], "false_alarms": s["false_alarms"],
                         "pod": s["pod"], "far": s["far"], "csi": s["csi"],
                         "pofd": float(fc[quiet].mean()) if quiet.any() else None, "period": period})
    return rows


# ------------------------------------------------------------------ kalibracja
GLAZE_SHARE = 0.25          # gołoledź „w regionie” z pomiarów: ≥ 1/4 stacji województwa z opadem marznącym / lodem na gruncie


def _node_woj() -> pd.Series:
    nw = db.query_df("""SELECT power_node node_id, substr(gmi_id, 5, 2) woj, count(*) n FROM grid_cell
                        WHERE gmi_id IS NOT NULL AND power_node IS NOT NULL GROUP BY 1, 2""")
    return nw.sort_values("n").drop_duplicates("node_id", keep="last").set_index("node_id").woj


def forecast_nodes(lead: int = 1) -> pd.DataFrame:
    """Archiwum prognoz (doba `lead`) w węzłach z przypisanym województwem."""
    fc = db.query_df("SELECT node_id, date, tmin, snow, precip, wcode FROM hazard_forecast_archive WHERE lead = %s", (lead,))
    if fc.empty:
        return fc
    fc["date"] = pd.to_datetime(fc.date)
    fc = fc[fc.date.dt.month.isin(MONTHS)]
    fc["woj"] = fc.node_id.map(_node_woj())
    fc["glaze"] = fc.wcode.isin(engine.FREEZING)
    return fc.dropna(subset=["woj"])


def tmin_to_forecast(t: float, days: pd.DataFrame, fn: pd.DataFrame) -> float:
    """Próg średniej Tmin województwa z pomiarów → skala prognozy w węźle (ten sam kwantyl; za mało mroźnych dni
    w archiwum przebiegów → próg z pomiarów)."""
    if fn.empty:
        return t
    f = fn.groupby(["woj", "date"]).tmin.mean().rename("tmin_fc").reset_index()
    d = days.merge(f, on=["woj", "date"]).dropna(subset=["tmin", "tmin_fc"])
    if len(d) < 500 or (d.tmin <= t + 3).sum() < 50:
        return t
    q = float((d.tmin <= t).mean())
    return float(np.quantile(fn.tmin.dropna(), q))


def calibrate(syn: pd.DataFrame, reg: pd.DataFrame) -> dict:
    """→ {"tmin": [...], "freezing": {...}, "rows": [wiersze delta_calibration], "days", "events", "fn", "period"}."""
    days, evt = impacts(syn, reg)
    days["glaze"] = days.glaze_share >= GLAZE_SHARE
    period = (f"XI–III {days.date.min():%Y-%m-%d} – {days.date.max():%Y-%m-%d}, {days.woj.nunique()} województw, "
              f"{len(days)} województwo-dni (pomiary IMGW, meldunki KSRG)")
    fn = forecast_nodes()
    rows = []
    # mróz: średnia Tmin województwa
    tmin = list(OLD["tmin"])
    x = -days.tmin.to_numpy(float)
    ok = ~np.isnan(x)
    grid = np.round(np.arange(0.0, 25.0, 0.5), 1)
    for L in (2, 3):
        ev = days[f"ev_mroz_{L}"].to_numpy(bool)[ok]
        cur = scores(x[ok] >= -OLD["tmin"][L - 1], ev)
        t, bs = _best(x[ok], ev, grid)
        enough = ev.sum() >= 15 and t is not None
        prop = round(tmin_to_forecast(-t, days, fn), 1) if enough else None
        adopt = enough and (cur["csi"] or 0) + GAIN < bs["csi"]
        if adopt:
            tmin[L - 1] = prop
        rows.append(_row("cold", "tmin", L, OLD["tmin"][L - 1], -t if enough else None, prop if adopt else None,
                         int(ok.sum()), int(ev.sum()), cur, bs if enough else None, evt, "mroz", period))
    tmin[2] = min(tmin[2], tmin[1] - 2.5)          # monotonicznie z odstępami
    tmin[0] = max(tmin[0], tmin[1] + 2.0)
    tmin[3] = min(tmin[3], tmin[2] - 3.0)
    # gołoledź: czy sama gołoledź odróżnia dni ze skutkami, czy dopiero z opadem (średnia województwa ≥ p mm)
    fr = dict(OLD["freezing"])
    ev2 = days.ev_golo_2.to_numpy(bool)
    g = days.glaze.to_numpy(bool)
    pr = np.nan_to_num(days.precip.to_numpy(float))
    base = scores(g, ev2)
    best_p, best_s = None, None
    for p in (0.5, 1, 2, 3, 5):
        sc = scores(g & (pr >= p), ev2)
        if sc["csi"] is not None and (best_s is None or sc["csi"] > best_s["csi"]):
            best_p, best_s = p, sc
    if best_s and (base["csi"] or 0) + GAIN < best_s["csi"]:
        fr = {"level": 1, "precip_hi": float(best_p), "level_hi": 2}
    rows.append(_row("cold", "freezing", 2, None, best_p, fr.get("precip_hi"), len(days), int(ev2.sum()), base, best_s,
                     evt, "golo", period))
    nfz = int(fn.glaze.sum()) if len(fn) else 0
    return {"tmin": [round(v, 1) for v in tmin], "freezing": fr, "rows": rows, "days": days, "events": evt, "fn": fn,
            "period": period, "freezing_fc_cases": nfz}


def _best(x, ev, grid):
    from .calibrate import best_threshold
    return best_threshold(x, ev, grid)


def _row(hz, var, L, cur_t, station, proposed, n, events, cur, bs, evt, mech, period) -> dict:
    imp = evt[(evt.mech == mech) & (evt.level == L)].impact
    return {"hazard": hz, "variable": var, "level": L, "current": cur_t, "station_best": station, "proposed": proposed,
            "n": n, "events": events, "csi_current": cur["csi"], "csi_best": bs["csi"] if bs else None,
            "pod_best": bs["pod"] if bs else None, "far_best": bs["far"] if bs else None,
            "pod_current": cur["pod"], "far_current": cur["far"], "impact": imp.iloc[0] if len(imp) else None, "period": period}


# ------------------------------------------------------------------ ocena przed/po
def run_eval(res: dict, snow_th: list[float], snow_old: list[float]) -> pd.DataFrame:
    db.execute(DDL)
    days, fn = res["days"], res["fn"]
    rows = []
    rows += evaluate(days, levels(days, OLD["tmin"], snow_old, OLD["freezing"]), "pomiary", "dawna", res["period"])
    rows += evaluate(days, levels(days, res["tmin"], snow_th, res["freezing"]), "pomiary", "nowa", res["period"])
    if len(fn):
        # prognoza: poziom w węzłach → województwo-doba ma poziom ≥ L, gdy ≥ 1 węzeł; szerokość = udział węzłów
        per = (f"prognoza na jutro, XI {fn.date.min():%Y} – II {fn.date.max():%Y}, {fn.node_id.nunique()} węzłów "
               f"(kod „marznące”: {res['freezing_fc_cases']} węzło-dni)")
        ev = days.drop(columns=[c for c in ("tmin", "snow", "precip", "glaze") if c in days])
        for rule, tm, sn, fr in (("dawna", OLD["tmin"], snow_old, OLD["freezing"]), ("nowa", res["tmin"], snow_th, res["freezing"])):
            lv = pd.concat([fn[["woj", "date"]], levels(fn, tm, sn, fr)], axis=1)
            byw = lv.groupby(["woj", "date"]).max().reset_index()
            m = ev.merge(byw, on=["woj", "date"])
            out = evaluate(m, m, "prognoza", rule, per)
            share = lv.merge(ev[["woj", "date", "ev_any_2"]], on=["woj", "date"])
            quiet = share[~share.ev_any_2.astype(bool)]
            for r in out:                       # szerokość w prognozie: udział węzłów ≥ umiarkowane w spokojne dni
                if r["level"] == 2:
                    col = f"lv_{r['mech']}"
                    r["pofd"] = float((quiet[col] >= 2).mean()) if len(quiet) else None
            rows += out
    out = pd.DataFrame(rows)
    db.execute("DELETE FROM delta_winter_eval")
    db.upsert_df(out, "delta_winter_eval", key=["source", "rule", "mech", "level"])
    db.execute("DELETE FROM delta_winter_events")
    db.upsert_df(res["events"], "delta_winter_events", key=["mech", "level"])
    clean = lambda df: json.loads(df.to_json(orient="records", double_precision=4))   # noqa: E731
    PATH.write_text(json.dumps({"eval": clean(out), "events": clean(res["events"]), "calibration": clean(pd.DataFrame(res["rows"])),
                                "freezing_fc_cases": res["freezing_fc_cases"], "glaze_share": GLAZE_SHARE},
                               ensure_ascii=False, indent=1))
    log.info("Zima — ocena przed/po:\n%s", out[["source", "rule", "mech", "level", "events", "pod", "far", "csi", "pofd"]]
             .round(3).to_string())
    return out


def load() -> dict | None:
    try:
        return json.loads(PATH.read_text())
    except (OSError, ValueError):
        return None
