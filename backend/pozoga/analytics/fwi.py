"""Kanadyjski system wskaźników pogody pożarowej (FWI) — Van Wagner (1987), wersja wektorowa.

Wejście dzienne (pomiar południowy): temperatura [°C], wilgotność względna [%],
prędkość wiatru [km/h], opad 24 h [mm]. Kody wilgotności (FFMC, DMC, DC) są
kumulatywne, więc liczymy je sekwencyjnie dzień po dniu dla każdego punktu.

Implementacja zgodna z równaniami z Van Wagner & Pickett (1985) / Van Wagner (1987),
z poprawkami długości dnia dla szerokości ~50°N (tabele dla półkuli północnej).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# Efektywna długość dnia dla DMC (Lf) i współczynnik długości dnia dla DC (Le), miesiące 1..12
DMC_DAYLEN = np.array([6.5, 7.5, 9.0, 12.8, 13.9, 13.9, 12.4, 10.9, 9.4, 8.0, 7.0, 6.0])
DC_DAYLEN = np.array([-1.6, -1.6, -1.6, 0.9, 3.8, 5.8, 6.4, 5.0, 2.4, 0.4, -1.6, -1.6])

FFMC0, DMC0, DC0 = 85.0, 6.0, 15.0


def ffmc_step(t, rh, ws, rain, ffmc_prev):
    t, rh, ws, rain, ffmc_prev = map(np.asarray, (t, rh, ws, rain, ffmc_prev))
    rh = np.clip(rh, 0, 100)
    mo = 147.2 * (101.0 - ffmc_prev) / (59.5 + ffmc_prev)
    rf = np.where(rain > 0.5, rain - 0.5, 0.0)
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        mr = mo + 42.5 * rf * np.exp(-100.0 / (251.0 - mo)) * (1.0 - np.exp(-6.93 / np.where(rf > 0, rf, 1)))
        mr = np.where(mo > 150.0, mr + 0.0015 * (mo - 150.0) ** 2 * np.sqrt(rf), mr)
    mo = np.where(rain > 0.5, np.minimum(mr, 250.0), mo)

    ed = 0.942 * rh ** 0.679 + 11.0 * np.exp((rh - 100.0) / 10.0) + 0.18 * (21.1 - t) * (1.0 - np.exp(-0.115 * rh))
    ew = 0.618 * rh ** 0.753 + 10.0 * np.exp((rh - 100.0) / 10.0) + 0.18 * (21.1 - t) * (1.0 - np.exp(-0.115 * rh))

    ko = 0.424 * (1.0 - (rh / 100.0) ** 1.7) + 0.0694 * np.sqrt(ws) * (1.0 - (rh / 100.0) ** 8)
    kd = ko * 0.581 * np.exp(0.0365 * t)
    k1 = 0.424 * (1.0 - ((100.0 - rh) / 100.0) ** 1.7) + 0.0694 * np.sqrt(ws) * (1.0 - ((100.0 - rh) / 100.0) ** 8)
    kw = k1 * 0.581 * np.exp(0.0365 * t)

    m = np.where(mo > ed, ed + (mo - ed) * 10.0 ** (-kd),
                 np.where(mo < ew, ew - (ew - mo) * 10.0 ** (-kw), mo))
    ffmc = 59.5 * (250.0 - m) / (147.2 + m)
    return np.clip(ffmc, 0.0, 101.0)


def dmc_step(t, rh, rain, dmc_prev, month):
    t, rh, rain, dmc_prev = map(np.asarray, (t, rh, rain, dmc_prev))
    t = np.maximum(t, -1.1)
    le = DMC_DAYLEN[np.asarray(month) - 1]
    rk = 1.894 * (t + 1.1) * (100.0 - rh) * le * 1e-6

    re = 0.92 * rain - 1.27
    mo = 20.0 + np.exp(5.6348 - dmc_prev / 43.43)
    b = np.where(dmc_prev <= 33.0, 100.0 / (0.5 + 0.3 * dmc_prev),
                 np.where(dmc_prev <= 65.0, 14.0 - 1.3 * np.log(np.maximum(dmc_prev, 1e-6)),
                          6.2 * np.log(np.maximum(dmc_prev, 1e-6)) - 17.2))
    with np.errstate(divide="ignore", invalid="ignore"):
        mr = mo + 1000.0 * re / (48.77 + b * re)
        pr = 244.72 - 43.43 * np.log(np.maximum(mr - 20.0, 1e-6))
    pr = np.maximum(pr, 0.0)
    dmc_wet = np.where(rain > 1.5, pr, dmc_prev)
    return np.maximum(dmc_wet + 100.0 * rk, 0.0)


def dc_step(t, rain, dc_prev, month):
    t, rain, dc_prev = map(np.asarray, (t, rain, dc_prev))
    t = np.maximum(t, -2.8)
    fl = DC_DAYLEN[np.asarray(month) - 1]
    pe = np.maximum((0.36 * (t + 2.8) + fl) / 2.0, 0.0)

    rd = 0.83 * rain - 1.27
    qo = 800.0 * np.exp(-dc_prev / 400.0)
    qr = qo + 3.937 * rd
    with np.errstate(divide="ignore", invalid="ignore"):
        dr = 400.0 * np.log(800.0 / np.maximum(qr, 1e-6))
    dr = np.maximum(dr, 0.0)
    dc_wet = np.where(rain > 2.8, dr, dc_prev)
    return np.maximum(dc_wet + pe, 0.0)


def isi_calc(ffmc, ws):
    ffmc, ws = np.asarray(ffmc), np.asarray(ws)
    mo = 147.2 * (101.0 - ffmc) / (59.5 + ffmc)
    ff = 19.115 * np.exp(-0.1386 * mo) * (1.0 + mo ** 5.31 / 4.93e7)
    return ff * np.exp(0.05039 * ws)


def bui_calc(dmc, dc):
    dmc, dc = np.asarray(dmc), np.asarray(dc)
    with np.errstate(divide="ignore", invalid="ignore"):
        bui = np.where(dmc <= 0.4 * dc,
                       0.8 * dmc * dc / (dmc + 0.4 * dc),
                       dmc - (1.0 - 0.8 * dc / (dmc + 0.4 * dc)) * (0.92 + (0.0114 * dmc) ** 1.7))
    bui = np.where((dmc == 0) & (dc == 0), 0.0, bui)
    return np.maximum(np.nan_to_num(bui), 0.0)


def fwi_calc(isi, bui):
    isi, bui = np.asarray(isi), np.asarray(bui)
    fd = np.where(bui <= 80.0, 0.626 * bui ** 0.809 + 2.0, 1000.0 / (25.0 + 108.64 * np.exp(-0.023 * bui)))
    b = 0.1 * isi * fd
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(b > 1.0, np.exp(2.72 * (0.434 * np.log(np.maximum(b, 1e-9))) ** 0.647), b)
    return s


WINTER_MONTHS = (12, 1, 2)


def compute_series(df: pd.DataFrame, winter_reset: bool = True) -> pd.DataFrame:
    """Liczy FWI dla wielu punktów naraz.

    df: kolumny point_id, date, t_noon, rh_noon, wind_noon, precip (posortowane dowolnie).
    Zwraca df z dodanymi ffmc, dmc, dc, isi, bui, fwi, dry_days.
    Start sezonu: wartości domyślne (85/6/15) w pierwszym dniu serii każdego punktu.
    winter_reset: w miesiącach XII–II kody wilgotności są utrzymywane na wartościach startowych
    (poza sezonem pożarowym; odpowiada startowi sezonu 1 marca, jak w praktyce europejskiej
    bez danych o pokrywie śnieżnej).
    """
    df = df.sort_values(["date", "point_id"]).reset_index(drop=True)
    points = np.sort(df["point_id"].unique())
    idx = {p: i for i, p in enumerate(points)}
    n = len(points)
    ffmc = np.full(n, FFMC0)
    dmc = np.full(n, DMC0)
    dc = np.full(n, DC0)
    dry = np.zeros(n, dtype=int)
    out = {k: np.empty(len(df)) for k in ("ffmc", "dmc", "dc", "isi", "bui", "fwi", "dry_days")}

    for d, g in df.groupby("date", sort=True):
        i = g["point_id"].map(idx).to_numpy()
        rows = g.index.to_numpy()
        month = pd.Timestamp(d).month
        t = g["t_noon"].to_numpy(float)
        rh = g["rh_noon"].to_numpy(float)
        ws = g["wind_noon"].to_numpy(float)
        rain = np.nan_to_num(g["precip"].to_numpy(float))
        ok = ~(np.isnan(t) | np.isnan(rh) | np.isnan(ws))
        f_new = ffmc_step(t, rh, ws, rain, ffmc[i])
        d_new = dmc_step(t, rh, rain, dmc[i], month)
        c_new = dc_step(t, rain, dc[i], month)
        ffmc[i] = np.where(ok, f_new, ffmc[i])
        dmc[i] = np.where(ok, d_new, dmc[i])
        dc[i] = np.where(ok, c_new, dc[i])
        if winter_reset and month in WINTER_MONTHS:
            ffmc[i], dmc[i], dc[i] = FFMC0, DMC0, DC0
        dry[i] = np.where(rain >= 1.0, 0, dry[i] + 1)
        isi = isi_calc(ffmc[i], np.nan_to_num(ws))
        bui = bui_calc(dmc[i], dc[i])
        out["ffmc"][rows] = ffmc[i]
        out["dmc"][rows] = dmc[i]
        out["dc"][rows] = dc[i]
        out["isi"][rows] = isi
        out["bui"][rows] = bui
        out["fwi"][rows] = fwi_calc(isi, bui)
        out["dry_days"][rows] = dry[i]
    for k, v in out.items():
        df[k] = v
    df["dry_days"] = df["dry_days"].astype(int)
    return df


# Klasy zagrożenia wg EFFIS (FWI)
EFFIS_CLASSES = [(5.2, "bardzo niskie"), (11.2, "niskie"), (21.3, "umiarkowane"), (38.0, "wysokie"),
                 (50.0, "bardzo wysokie"), (np.inf, "ekstremalne")]


def effis_class(fwi: float) -> str:
    for thr, name in EFFIS_CLASSES:
        if fwi < thr:
            return name
    return EFFIS_CLASSES[-1][1]
