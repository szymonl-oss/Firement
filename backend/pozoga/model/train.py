"""Trening i ocena modelu ryzyka v2 (LightGBM + kalibracja izotoniczna).

Podział czasowy (bez przecieku):
  trening 2012–2021 · kalibracja i wczesne zatrzymanie 2022–2023 · test 2024–2025 (dane niewidziane).
Model produkcyjny: trening 2012–2023, kalibracja izotoniczna na przewidywaniach 2024–2025 (poza próbą).

Ocena prognozy na 1–7 dni (zbiór testowy, sezony III–X):
  • pogoda obserwowana w dniu docelowym — górna granica (prognoza doskonała),
  • archiwalne prognozy Open-Meteo (przebiegi sprzed 1..L dni), kody FWI kontynuowane od stanu z dnia wydania,
  • persystencja: pogoda i FWI z dnia wydania — dolna granica.
Cechy wolnozmienne (gleba, NDVI, historia pożarów) mają opóźnienie ≥ 8 dni, więc są znane w dniu wydania.

Metryki ważone wagami próbkowania (odtwarzają rzeczywistą częstość zjawiska).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

from .. import db
from ..analytics import fwi as F
from ..config import DATA_DIR
from .features import FEATURES, FEATURES_V1, WEATHER_COLS, training_set

log = logging.getLogger(__name__)

MODEL_PATH = DATA_DIR / "models" / "risk_lgbm.txt"
CALIB_PATH = DATA_DIR / "models" / "risk_calibration.json"
TEST_MODEL_PATH = DATA_DIR / "models" / "risk_lgbm_eval.txt"  # model 2012–2021 do oceny wyprzedzenia
REPORT_DIR = Path(__file__).resolve().parents[3] / "reports"
TRAIN, CALIB, TEST = range(2012, 2022), range(2022, 2024), range(2024, 2026)

PARAMS = dict(objective="binary", metric="auc", learning_rate=0.05, num_leaves=31, min_data_in_leaf=300,
              feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=10.0, verbose=-1, seed=7)


def capture_at(y, score, w, top=0.1) -> float:
    """Jaki odsetek pożarów (ważonych) wpada w top X% komórko-dni wg wyniku."""
    order = np.argsort(-score, kind="stable")
    cw = np.cumsum(w[order])
    cutoff = np.searchsorted(cw, top * cw[-1], side="right")
    return float(y[order][:cutoff].sum() / y.sum())


def evaluate(name, y, score, w, prob=None) -> dict:
    m = {"model": name,
         "roc_auc": round(roc_auc_score(y, score, sample_weight=w), 4),
         "pr_auc": round(average_precision_score(y, score, sample_weight=w), 5),
         "capture_top5pct": round(capture_at(y, score, w, 0.05), 4),
         "capture_top10pct": round(capture_at(y, score, w, 0.10), 4)}
    if prob is not None:
        m["brier"] = round(brier_score_loss(y, prob, sample_weight=w), 7)
        m["mean_pred"] = round(float(np.average(prob, weights=w)), 7)
    return m


class Calibrator:
    """Izotoniczna mapa wynik → prawdopodobieństwo, zapisywana jako punkty węzłowe (JSON)."""

    def __init__(self, x=None, y=None):
        self.x, self.y = (np.asarray(x), np.asarray(y)) if x is not None else (None, None)

    @classmethod
    def fit(cls, p, y, w) -> "Calibrator":
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0, increasing=True).fit(p, y, sample_weight=w)
        return cls(iso.X_thresholds_, iso.y_thresholds_)

    def __call__(self, p):
        return np.interp(p, self.x, self.y)

    def save(self, path: Path):
        path.write_text(json.dumps({"x": self.x.tolist(), "y": self.y.tolist()}))

    @classmethod
    def load(cls, path: Path) -> "Calibrator | None":
        if not path.exists():
            return None
        d = json.loads(path.read_text())
        return cls(d["x"], d["y"])


def _fit(tr, va, feats):
    dtr = lgb.Dataset(tr[feats], tr.label, weight=tr.weight)
    dva = lgb.Dataset(va[feats], va.label, weight=va.weight, reference=dtr)
    return lgb.train(PARAMS, dtr, num_boost_round=2000, valid_sets=[dva],
                     callbacks=[lgb.early_stopping(100, verbose=False), lgb.log_evaluation(0)])


def _calib_table(p, y, w):
    cal = pd.DataFrame({"p": p, "y": y, "w": w})
    cal["bin"] = pd.qcut(cal.p.rank(method="first"), 10, labels=False)
    return [{"bin": int(b), "p_mean": round(float(np.average(g.p, weights=g.w)), 7),
             "y_rate": round(float(np.average(g.y, weights=g.w)), 7)} for b, g in cal.groupby("bin")]


# ------------------------------------------------------------------ prognoza na 1–7 dni
def _issue_weather(te: pd.DataFrame, lead: int, mode: str) -> pd.DataFrame | None:
    """Kolumny pogodowe dla dnia docelowego D przy prognozie wydanej w D-lead."""
    keys = te[["weather_point", "date"]].drop_duplicates()
    if mode == "persistence":
        w = db.query_df(f"""SELECT point_id weather_point, date, {', '.join(WEATHER_COLS)} FROM weather_daily
                            WHERE NOT is_forecast AND date BETWEEN %s AND %s""",
                        ((keys.date.min() - pd.Timedelta(days=lead)).date(), keys.date.max().date()))
        w["date"] = pd.to_datetime(w["date"]) + pd.Timedelta(days=lead)
        return keys.merge(w, on=["weather_point", "date"], how="left")
    # archiwalne prognozy: stan kodów w dniu wydania (obserwacje) + kroki z prognozą na D-lead+1 .. D
    fc = db.query_df("""SELECT point_id weather_point, date, lead, t_noon, rh_noon, wind_noon, precip
                        FROM forecast_archive WHERE lead <= %s""", (lead,))
    if fc.empty:
        return None
    fc["date"] = pd.to_datetime(fc["date"])
    obs = db.query_df("""SELECT point_id weather_point, date, ffmc, dmc, dc, dry_days FROM weather_daily
                         WHERE NOT is_forecast AND date BETWEEN %s AND %s""",
                      ((keys.date.min() - pd.Timedelta(days=lead)).date(), keys.date.max().date()))
    obs["date"] = pd.to_datetime(obs["date"])
    st = keys.assign(issue=keys.date - pd.Timedelta(days=lead)).merge(
        obs.rename(columns={"date": "issue"}), on=["weather_point", "issue"], how="left")
    ff, dm, dc, dry = (st[c].to_numpy(float) for c in ("ffmc", "dmc", "dc", "dry_days"))
    fcx = fc.set_index(["weather_point", "date", "lead"])
    t = rh = ws = rain = None
    for k in range(1, lead + 1):  # dzień D-lead+k z przebiegu sprzed k dni
        day = st.issue + pd.Timedelta(days=k)
        idx = pd.MultiIndex.from_arrays([st.weather_point, day, np.full(len(st), k)])
        f = fcx.reindex(idx)
        t, rh, ws = f.t_noon.to_numpy(float), f.rh_noon.to_numpy(float), f.wind_noon.to_numpy(float)
        rain = np.nan_to_num(f.precip.to_numpy(float))
        mon = day.dt.month.to_numpy()
        ff = F.ffmc_step(t, rh, ws, rain, ff)
        dm = F.dmc_step(t, rh, rain, dm, mon)
        dc = F.dc_step(t, rain, dc, mon)
        dry = np.where(rain >= 1.0, 0, dry + 1)
    isi = F.isi_calc(ff, ws)
    bui = F.bui_calc(dm, dc)
    out = st[["weather_point", "date"]].copy()
    out["ffmc"], out["dmc"], out["dc"], out["isi"], out["bui"] = ff, dm, dc, isi, bui
    out["fwi"] = F.fwi_calc(isi, bui)
    out["t_noon"], out["rh_noon"], out["wind_noon"], out["precip"], out["dry_days"] = t, rh, ws, rain, dry
    return out


def lead_skill(booster, te: pd.DataFrame) -> list[dict]:
    te = te[te.date.dt.month.between(3, 10)].reset_index(drop=True)
    y, w = te.label.to_numpy(), te.weight.to_numpy()
    p0 = booster.predict(te[FEATURES])
    base = evaluate("obs", y, p0, w)
    rows = [{"lead": 0, "source": "pogoda obserwowana (górna granica)", **{k: base[k] for k in ("roc_auc", "pr_auc", "capture_top10pct")}}]
    fwi_obs = evaluate("fwi", y, te.fwi.to_numpy(), w)
    rows.append({"lead": 0, "source": "sam FWI (obserwowany)", **{k: fwi_obs[k] for k in ("roc_auc", "pr_auc", "capture_top10pct")}})
    for lead in range(1, 8):
        for mode, label in (("archive", "prognoza Open-Meteo (archiwum przebiegów)"), ("persistence", "persystencja (pogoda z dnia wydania)")):
            wx = _issue_weather(te, lead, mode)
            if wx is None:
                continue
            x = te.drop(columns=WEATHER_COLS).merge(wx, on=["weather_point", "date"], how="left")
            ok = x[WEATHER_COLS[:6]].notna().all(axis=1).to_numpy()
            if ok.mean() < 0.8:
                log.warning("lead %d %s: tylko %.0f%% wierszy z pogodą", lead, mode, 100 * ok.mean())
            p = booster.predict(x[FEATURES])
            m = evaluate(mode, y[ok], p[ok], w[ok])
            ref = evaluate("obs", y[ok], p0[ok], w[ok])  # pogoda obserwowana na tym samym podzbiorze
            rows.append({"lead": lead, "source": label, "coverage": round(float(ok.mean()), 3), "n_fires": int(y[ok].sum()),
                         **{k: m[k] for k in ("roc_auc", "pr_auc", "capture_top10pct")},
                         "roc_auc_observed_same_rows": ref["roc_auc"], "capture_top10pct_observed_same_rows": ref["capture_top10pct"]})
            log.info("lead %d %s: AUC %.3f, top10 %.3f", lead, mode, m["roc_auc"], m["capture_top10pct"])
    return rows


def train(neg_rate: float = 0.01) -> dict:
    df = training_set(neg_rate=neg_rate)
    df.to_parquet(DATA_DIR / "derived" / "training_set.parquet")
    tr, ca, te = (df[df.year.isin(list(r))] for r in (TRAIN, CALIB, TEST))
    y, w = te.label.to_numpy(), te.weight.to_numpy()
    yc, wc = ca.label.to_numpy(), ca.weight.to_numpy()
    rate = float(np.average(y, weights=w))

    # --- v1 (cechy z pierwszej wersji) i v2 (+ las BDL, gleba, NDVI, czas od pożaru), oba z kalibracją
    results, boosters = {}, {}
    for name, feats in (("v1", FEATURES_V1), ("v2", FEATURES)):
        b = _fit(tr, ca, feats)
        cal = Calibrator.fit(b.predict(ca[feats], num_iteration=b.best_iteration), yc, wc)
        raw = b.predict(te[feats], num_iteration=b.best_iteration)
        results[name] = (b.best_iteration, raw, cal(raw))
        boosters[name] = b
    v2_iter, raw2, cal2 = results["v2"]
    metrics = [
        # ranking liczony na surowym wyniku (kalibracja izotoniczna tworzy remisy), Brier na prawdopodobieństwie
        evaluate("LightGBM v2 (+ las BDL, gleba MERRA-2, NDVI, czas od pożaru), skalibrowany", y, raw2, w, cal2),
        evaluate("LightGBM v2 bez kalibracji", y, raw2, w, raw2),
        evaluate("LightGBM v1 (pogoda + teren + historia), skalibrowany", y, results["v1"][1], w, results["v1"][2]),
        evaluate("LightGBM v1 bez kalibracji (poprzednia wersja)", y, results["v1"][1], w, results["v1"][1]),
        evaluate("Sam FWI", y, te.fwi.to_numpy(), w),
        evaluate("FWI × historia komórki", y, te.fwi.to_numpy() * (te.hist_rate_season.to_numpy() + 0.01), w),
        evaluate("Sama historia komórki (sezonowa)", y, te.hist_rate_season.to_numpy() + 1e-6 * te.fwi.to_numpy(), w),
    ]
    b2 = boosters["v2"]
    imp = pd.Series(b2.feature_importance("gain"), index=FEATURES).sort_values(ascending=False)
    imp = (imp / imp.sum()).round(4)

    # --- skuteczność prognozy wg wyprzedzenia (model testowy v2, przed kalibracją: ranking się nie zmienia)
    b2.save_model(str(TEST_MODEL_PATH), num_iteration=v2_iter)
    skill = lead_skill(lgb.Booster(model_file=str(TEST_MODEL_PATH)), te.copy())

    # --- model produkcyjny: 2012–2023, kalibracja na 2024–2025 (poza próbą)
    prod_tr = df[df.year.isin(list(TRAIN) + list(CALIB))]
    n_iter = max(100, int(v2_iter * 1.1))
    final = lgb.train(PARAMS, lgb.Dataset(prod_tr[FEATURES], prod_tr.label, weight=prod_tr.weight), num_boost_round=n_iter)
    prod_cal = Calibrator.fit(final.predict(te[FEATURES]), y, w)
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    final.save_model(str(MODEL_PATH))
    prod_cal.save(CALIB_PATH)

    report = {
        "version": 2,
        "train_years": [min(TRAIN), max(TRAIN)], "calib_years": [min(CALIB), max(CALIB)],
        "valid_years": [min(TEST), max(TEST)],
        "production": {"train_years": [2012, 2023], "calib_years": [2024, 2025], "iterations": n_iter},
        "n_train": int(len(tr)), "n_valid": int(len(te)), "positives_valid": int(te.label.sum()),
        "best_iteration": int(v2_iter), "observed_rate_valid": round(rate, 7),
        "mean_predicted_valid": round(float(np.average(cal2, weights=w)), 7),
        "mean_predicted_valid_uncalibrated": round(float(np.average(raw2, weights=w)), 7),
        "metrics": metrics,
        "lead_skill": skill,
        "feature_importance": imp.head(25).to_dict(),
        "calibration_deciles": _calib_table(cal2, y, w),
        "calibration_deciles_uncalibrated": _calib_table(raw2, y, w),
    }
    REPORT_DIR.mkdir(exist_ok=True)
    (REPORT_DIR / "model_metrics.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    for m in metrics:
        log.info("%s", m)
    return report


def skill_only() -> list[dict]:
    """Ponowna ocena wyprzedzenia (np. po dociągnięciu archiwum prognoz) bez ponownego treningu."""
    df = pd.read_parquet(DATA_DIR / "derived" / "training_set.parquet")
    te = df[df.year.isin(list(TEST))]
    skill = lead_skill(lgb.Booster(model_file=str(TEST_MODEL_PATH)), te.copy())
    path = REPORT_DIR / "model_metrics.json"
    rep = json.loads(path.read_text())
    rep["lead_skill"] = skill
    path.write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    return skill


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    skill_only() if sys.argv[1:] == ["skill"] else train()
