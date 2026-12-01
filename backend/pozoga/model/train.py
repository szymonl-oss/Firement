"""Trening i walidacja modelu ryzyka (LightGBM) z porównaniem do samego FWI.

Podział czasowy: trening 2012–2023, walidacja 2024–2025.
Metryki ważone wagami próbkowania (odtwarzają rzeczywistą częstość zjawiska).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

from ..config import DATA_DIR, TRAIN_YEARS, VALID_YEARS
from .features import FEATURES, training_set

log = logging.getLogger(__name__)

MODEL_PATH = DATA_DIR / "models" / "risk_lgbm.txt"
REPORT_DIR = Path(__file__).resolve().parents[3] / "reports"

PARAMS = dict(objective="binary", metric="auc", learning_rate=0.05, num_leaves=31, min_data_in_leaf=300,
              feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=10.0, verbose=-1, seed=7)


def capture_at(y, score, w, top=0.1) -> float:
    """Jaki odsetek pożarów (ważonych) wpada w top X% komórko-dni wg wyniku."""
    order = np.argsort(-score)
    cw = np.cumsum(w[order])
    cutoff = np.searchsorted(cw, top * cw[-1])
    return float(y[order][:cutoff].sum() / y.sum())


def evaluate(name, y, score, w, prob=None) -> dict:
    m = {"model": name,
         "roc_auc": round(roc_auc_score(y, score, sample_weight=w), 4),
         "pr_auc": round(average_precision_score(y, score, sample_weight=w), 5),
         "capture_top5pct": round(capture_at(y, score, w, 0.05), 4),
         "capture_top10pct": round(capture_at(y, score, w, 0.10), 4)}
    if prob is not None:
        m["brier"] = round(brier_score_loss(y, prob, sample_weight=w), 6)
    return m


def train(neg_rate: float = 0.01) -> dict:
    df = training_set(neg_rate=neg_rate)
    df.to_parquet(DATA_DIR / "derived" / "training_set.parquet")
    tr = df[df.year.isin(list(TRAIN_YEARS))]
    va = df[df.year.isin(list(VALID_YEARS))]
    dtr = lgb.Dataset(tr[FEATURES], tr.label, weight=tr.weight)
    dva = lgb.Dataset(va[FEATURES], va.label, weight=va.weight, reference=dtr)
    booster = lgb.train(PARAMS, dtr, num_boost_round=2000, valid_sets=[dva],
                        callbacks=[lgb.early_stopping(100, verbose=False), lgb.log_evaluation(200)])
    p = booster.predict(va[FEATURES], num_iteration=booster.best_iteration)
    y, w = va.label.to_numpy(), va.weight.to_numpy()

    metrics = [
        evaluate("LightGBM (pogoda + teren + historia)", y, p, w, p),
        evaluate("Sam FWI", y, va.fwi.to_numpy(), w),
        evaluate("FWI × historia komórki", y, va.fwi.to_numpy() * (va.hist_rate_season.to_numpy() + 0.01), w),
        evaluate("Sama historia komórki (sezonowa)", y, va.hist_rate_season.to_numpy() + 1e-6 * va.fwi.to_numpy(), w),
    ]
    imp = pd.Series(booster.feature_importance("gain"), index=FEATURES).sort_values(ascending=False)
    imp = (imp / imp.sum()).round(4)

    # Final: trening na wszystkich latach z liczbą iteracji z walidacji
    dall = lgb.Dataset(df[FEATURES], df.label, weight=df.weight)
    final = lgb.train(PARAMS, dall, num_boost_round=max(booster.best_iteration, 100))
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    final.save_model(str(MODEL_PATH))

    # Kalibracja: średnie prawdopodobieństwo vs częstość w decylach (walidacja)
    cal = pd.DataFrame({"p": p, "y": y, "w": w})
    cal["bin"] = pd.qcut(cal.p.rank(method="first"), 10, labels=False)
    calib = cal.groupby("bin").apply(lambda g: pd.Series({
        "p_mean": np.average(g.p, weights=g.w), "y_rate": np.average(g.y, weights=g.w)}), include_groups=False)

    mean_p = float(np.average(p, weights=w))
    rate = float(np.average(y, weights=w))
    report = {
        "mean_predicted_valid": round(mean_p, 7), "observed_rate_valid": round(rate, 7),
        "train_years": [min(TRAIN_YEARS), max(TRAIN_YEARS)], "valid_years": [min(VALID_YEARS), max(VALID_YEARS)],
        "n_train": int(len(tr)), "n_valid": int(len(va)), "positives_valid": int(va.label.sum()),
        "best_iteration": int(booster.best_iteration), "metrics": metrics,
        "feature_importance": imp.head(20).to_dict(),
        "calibration_deciles": calib.round(6).reset_index().to_dict(orient="records"),
    }
    REPORT_DIR.mkdir(exist_ok=True)
    (REPORT_DIR / "model_metrics.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    for m in metrics:
        log.info("%s", m)
    return report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    train()
