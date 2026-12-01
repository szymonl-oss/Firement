"""Predykcja ryzyka dla wszystkich komórek i dni z dostępną pogodą (obserwacje + prognoza)."""
from __future__ import annotations

import logging
from datetime import date, timedelta

import lightgbm as lgb
import numpy as np
import pandas as pd

from .. import db
from .features import FEATURES, assemble, history_table, static_table, weather_table
from .train import MODEL_PATH

log = logging.getLogger(__name__)

# progi klas ryzyka (prawdopodobieństwo wykrycia pożaru w komórce ~36 km² w danym dniu)
THRESHOLDS = [0.0005, 0.002, 0.008, 0.03]
CLASS_NAMES = ["niskie", "umiarkowane", "podwyższone", "wysokie", "bardzo wysokie"]


def risk_class(p: np.ndarray) -> np.ndarray:
    return np.digitize(p, THRESHOLDS)


def predict(start: date, end: date | None = None, skip_winter_before: date | None = None) -> int:
    """skip_winter_before: dla dat wcześniejszych pomijamy XII–II (poza sezonem), by ograniczyć objętość."""
    booster = lgb.Booster(model_file=str(MODEL_PATH))
    static = static_table()
    hist, hist_s = history_table()
    weather = weather_table(start, end)
    if weather.empty:
        log.warning("Brak pogody dla %s – %s", start, end)
        return 0
    total = 0
    for d, wd in weather.groupby("date"):
        if skip_winter_before and d.date() < skip_winter_before and d.month in (12, 1, 2):
            continue
        cd = pd.DataFrame({"h3": static.h3, "date": d})
        df = assemble(cd, static, wd.drop(columns="is_forecast"), hist, hist_s)
        if df.empty:
            continue
        df["p_fire"] = booster.predict(df[FEATURES]).round(6)
        df["risk_class"] = risk_class(df.p_fire.to_numpy())
        df["exposure"] = (df.p_fire * np.expm1(df.buildings_wui)).round(4)
        df["date"] = df.date.dt.strftime("%Y-%m-%d")
        total += db.upsert_df(df, "risk_daily", key=["h3", "date"],
                              columns=["h3", "date", "p_fire", "risk_class", "fwi", "exposure"])
    log.info("risk_daily: %d wierszy (%s – %s)", total, start, end)
    db.log_job("predict", total)
    return total


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today() - timedelta(days=30)
    e = date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else None
    predict(s, e, skip_winter_before=date(2024, 1, 1))
