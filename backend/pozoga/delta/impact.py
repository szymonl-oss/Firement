"""Model skutków: spodziewana liczba interwencji PSP (miejscowe zagrożenia) w gminie i dobie.

Zamiast stałego progu porywu / opadu / śniegu na stacji model (LightGBM, rozkład Poissona) łączy pogodę z ekspozycją
gminy — ludność, zabudowa, budynki w strefie ISOK Q 1%, las, linie WN, zakłady Seveso — i porę roku:

* uczenie: gmina × doba 2021–2023, pogoda ze stacji synoptycznej IMGW przypisanej gminie (jak w `calibrate.py`:
  poryw maks., opad doby i suma 3 dni, świeży śnieg), cel = liczba meldunków KSRG danej kategorii (`psp_daily`);
* strojenie: liczba iteracji — wczesne zatrzymanie na 2024; próg spodziewanych interwencji na 100 tys. mieszkańców
  regionu stacji o największym CSI — na prognozach „poza próbą” 2021–2024 (każdy rok z modelu uczonego na pozostałych),
  osobno dla poziomu umiarkowanego i wysokiego;
* test: 2025 — CSI modelu a CSI progu stacyjnego dobranego na 2021–2024 (to samo zdarzenie: ≥ 2 / ≥ 10 interwencji
  na 100 tys. mieszkańców regionu stacji i dobę, jak w kalibracji progów).

Model jest przyjmowany dla zagrożenia tylko wtedy, gdy na 2025 wygrywa na obu poziomach (`impact.json`, `adopted`).
Wersja produkcyjna uczona jest na 2021–2025 z liczbą iteracji z walidacji.

W prognozie: wartości prognozy z węzła przenoszone są na skalę pomiaru stacji (dopasowanie kwantyli, `fc_to_station`),
model liczy spodziewane interwencje dla każdej gminy i — gdy jest prognoza zespołowa — dla każdego członka zespołu;
poziom komendy PSP wynika z udziału członków, w których spodziewana liczba interwencji na 100 tys. mieszkańców
przekracza próg (P ≥ `P_LEVEL`).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from .. import db
from ..config import DATA_DIR
from . import calibrate
from .backtest import scores

log = logging.getLogger(__name__)

PATH = Path(__file__).with_name("impact.json")
MODEL_DIR = DATA_DIR / "models"
HAZARDS = {  # zagrożenie Delty → (kategorie psp_daily, etykieta)
    "wind": (["wind"], "silne wiatry"),
    "flood": (["rain"], "opady deszczu (podtopienia; wezbrania rzek — wodowskazy i GloFAS)"),
    "cold": (["snow"], "opady śniegu"),
}
WEATHER = ["gust_max", "precip", "precip3", "snow", "snow3", "gust_nb", "precip_nb"]
NB_KM = 100                        # sąsiedztwo: stacje (węzły prognozy) w promieniu 100 km
STATIC = ["log_pop", "log_bld", "q1_share", "forest", "urban", "wet", "road_km", "hv_km", "seveso", "area_km2"]
FEATURES = WEATHER + STATIC + ["doy_sin", "doy_cos"]
# podtopienia: gęsta sieć opadowa IMGW (posterunki → gmina) i hydrologia miejska z OSM (ingest/opad.py)
GAUGE = ["g_idw", "g_max", "g_n20", "g_idw3", "g_max3"]
URBAN = ["stream_dens", "culvert_dens", "drain_dens"]
G_RADIUS, G_IDW_KM, G_N20_KM = 15.0, 50.0, 25.0
TRAIN, VALID, TEST = (2021, 2023), 2024, 2025
PARAMS = {"objective": "poisson", "learning_rate": 0.05, "num_leaves": 31, "min_data_in_leaf": 200,
          "feature_fraction": 0.9, "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 1.0, "verbose": -1, "seed": 7}
DDL = """
CREATE TABLE IF NOT EXISTS delta_impact_eval (
  hazard text, level smallint, events int, csi_model real, pod_model real, far_model real, thr_model real,
  csi_base real, pod_base real, far_base real, thr_base real, variable text, period text, PRIMARY KEY (hazard, level));
"""


# ------------------------------------------------------------------ dane
def gmina_static() -> pd.DataFrame:
    """Ekspozycja gminy (teryt6) z siatki i rejestru infrastruktury + stacja synoptyczna i komenda PSP."""
    g = db.query_df("""
        SELECT substr(gmi_id, 5, 6) teryt6, count(*) n_cells, sum(coalesce(population, 0)) pop, sum(coalesce(buildings, 0)) bld,
               sum(coalesce(bld_q1, 0)) bld_q1, avg(coalesce(lc_forest, 0)) forest, avg(coalesce(lc_urban, 0)) urban,
               avg(coalesce(lc_wetland, 0) + coalesce(lc_water, 0)) wet, sum(coalesce(road_km, 0)) road_km
        FROM grid_cell WHERE gmi_id IS NOT NULL GROUP BY 1""")
    inf = db.query_df("""
        SELECT substr(c.gmi_id, 5, 6) teryt6, sum(CASE WHEN i.kind = 'linia_wn' THEN coalesce(i.length_km, 0) ELSE 0 END) hv_km,
               count(*) FILTER (WHERE i.kind LIKE 'seveso%%') seveso
        FROM infra i JOIN grid_cell c ON c.h3 = i.h3 WHERE c.gmi_id IS NOT NULL GROUP BY 1""")
    kp = db.query_df("""SELECT substr(gmi_id, 5, 6) teryt6, kppsp_id, count(*) n FROM grid_cell
                        WHERE gmi_id IS NOT NULL AND kppsp_id IS NOT NULL GROUP BY 1, 2""")
    kp = kp.sort_values("n").drop_duplicates("teryt6", keep="last")[["teryt6", "kppsp_id"]]
    reg = calibrate.regions()
    g = g.merge(inf, on="teryt6", how="left").merge(kp, on="teryt6", how="left").merge(reg, on="teryt6", how="inner")
    g = g.rename(columns={"pop_x": "pop", "pop_y": "region_pop"}) if "pop_x" in g else g
    g[["hv_km", "seveso"]] = g[["hv_km", "seveso"]].fillna(0)
    return add_static(g)


def add_static(g: pd.DataFrame) -> pd.DataFrame:
    return g.assign(log_pop=np.log1p(g["pop"]), log_bld=np.log1p(g.bld), q1_share=(g.bld_q1 / g.bld.where(g.bld > 0)).fillna(0),
                    area_km2=g.n_cells * 36.0)


def neighbors(pts: pd.DataFrame, km: float = NB_KM) -> dict:
    """id punktu → lista id sąsiadów w promieniu `km` (bez siebie). pts: id, lat, lon."""
    la, lo = np.radians(pts.lat.to_numpy(float)), np.radians(pts.lon.to_numpy(float))
    dl, dn = la[:, None] - la[None, :], lo[:, None] - lo[None, :]
    a = np.sin(dl / 2) ** 2 + np.cos(la[:, None]) * np.cos(la[None, :]) * np.sin(dn / 2) ** 2
    dist = 2 * 6371 * np.arcsin(np.sqrt(a))
    ids = pts.id.tolist()
    return {ids[i]: [ids[j] for j in np.where((dist[i] <= km) & (dist[i] > 0))[0]] for i in range(len(ids))}


def add_neighbors(w: pd.DataFrame, nb: dict, key: str = "station") -> pd.DataFrame:
    """Maksimum porywu i opadu u sąsiadów tego samego dnia (burze i ulewy są lokalne — jedna stacja ich nie łapie).
    Działa i dla stacji (uczenie), i dla węzłów prognozy / członków zespołu (kolumna `member`, jeśli jest)."""
    grp = [c for c in ("date", "member") if c in w]
    out = []
    for var, name in (("gust_max", "gust_nb"), ("precip", "precip_nb")):
        wide = w.pivot_table(index=grp, columns=key, values=var, aggfunc="first")
        res = pd.DataFrame({k: wide[[c for c in v if c in wide]].max(axis=1) if any(c in wide for c in v) else np.nan
                            for k, v in nb.items() if k in wide}, index=wide.index)
        out.append(res.stack(future_stack=True).rename(name))
    nbdf = pd.concat(out, axis=1).reset_index().rename(columns={"level_%d" % len(grp): key})
    nbdf.columns = grp + [key, "gust_nb", "precip_nb"]
    return w.merge(nbdf, on=grp + [key], how="left")


def station_weather(obs: pd.DataFrame) -> pd.DataFrame:
    """Dobowa pogoda stacji + sumy 3-dniowe (opad, śnieg) i maksima u stacji sąsiednich (≤ 100 km)."""
    w = obs.rename(columns={"wmo": "station"}).sort_values(["station", "date"]).copy()
    w["date"] = pd.to_datetime(w.date)
    full = []
    for st, s in w.groupby("station"):
        s = s.set_index("date").asfreq("D")
        s["station"] = st
        s["precip3"] = s.precip.rolling(3, min_periods=1).sum()
        s["snow3"] = s.snow.rolling(3, min_periods=1).sum()
        full.append(s.reset_index())
    w = pd.concat(full, ignore_index=True)
    pts = db.query_df("SELECT id, lat, lon FROM weather_point")
    return add_neighbors(w, neighbors(pts[pts.id.isin(set(w.station))]))


def season(dates: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    doy = pd.to_datetime(dates).dt.day_of_year.to_numpy()
    return np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)


def dataset(g: pd.DataFrame, w: pd.DataFrame, kinds: list[str], extra: pd.DataFrame | None = None,
            feats: list[str] | None = None) -> pd.DataFrame:
    """gmina × doba: pogoda stacji, ekspozycja, liczba interwencji (0, gdy brak meldunku); `extra` — dodatkowe cechy
    gmina × doba (posterunki opadowe) lub gmina (hydrologia miejska)."""
    p = db.query_df("SELECT teryt6, date, sum(n) n FROM psp_daily WHERE kind = ANY(%s) AND date BETWEEN %s AND %s GROUP BY 1, 2",
                    (kinds, f"{TRAIN[0]}-01-01", f"{TEST}-12-31"))
    p["date"] = pd.to_datetime(p.date)
    w = w[(w.date >= f"{TRAIN[0]}-01-01") & (w.date <= f"{TEST}-12-31")]
    d = g[["teryt6", "station"] + STATIC + ["pop", "region_pop"]].merge(w, on="station")
    d = d.merge(p, on=["teryt6", "date"], how="left")
    d["n"] = d.n.fillna(0).astype("float32")
    d["doy_sin"], d["doy_cos"] = season(d.date)
    if extra is not None:
        for e in extra if isinstance(extra, list) else [extra]:
            d = d.merge(e, on=[c for c in ("teryt6", "date") if c in e], how="left")
    for c in feats or FEATURES:
        d[c] = d[c].astype("float32")
    return d


def features(hz: str, meta_: dict | None = None) -> list[str]:
    """Cechy modelu zagrożenia: zapisane w meta (model wyuczony) albo domyślne."""
    m = (meta_ or {}).get("hazards", {}).get(hz, {})
    return m.get("features") or FEATURES


def gmina_geo() -> pd.DataFrame:
    """Środek gminy (średnia środków komórek r6) i promień równoważny (pole = 36 km² × liczba komórek)."""
    import h3
    c = db.query_df("SELECT h3, substr(gmi_id, 5, 6) teryt6 FROM grid_cell WHERE gmi_id IS NOT NULL")
    ll = np.array([h3.cell_to_latlng(x) for x in c.h3])
    c["lat"], c["lon"] = ll[:, 0], ll[:, 1]
    g = c.groupby("teryt6").agg(lat=("lat", "mean"), lon=("lon", "mean"), n=("h3", "size")).reset_index()
    g["r_km"] = np.sqrt(g.n * 36.0 / np.pi)
    return g


def urban_static() -> pd.DataFrame:
    """Gęstość cieków, przepustów i wpustów deszczowych (OSM) w gminie, na km²."""
    from ..ingest import opad
    hy = opad.load_hydro()
    c = db.query_df("SELECT h3, substr(gmi_id, 5, 6) teryt6 FROM grid_cell WHERE gmi_id IS NOT NULL")
    d = c.merge(hy, on="h3", how="left").fillna({"stream_km": 0, "culverts": 0, "drains": 0})
    g = d.groupby("teryt6").agg(stream=("stream_km", "sum"), culv=("culverts", "sum"), drains=("drains", "sum"),
                                n=("h3", "size")).reset_index()
    a = g.n * 36.0
    return pd.DataFrame({"teryt6": g.teryt6, "stream_dens": g.stream / a, "culvert_dens": g.culv / a, "drain_dens": g.drains / a})


def gauge_features(geo: pd.DataFrame, obs: pd.DataFrame) -> pd.DataFrame:
    """gmina × doba z posterunków opadowych: g_idw (IDW², ≤ 50 km, do 6 najbliższych), g_max (maks. posterunku
    w gminie + 15 km), g_n20 (posterunki ≥ 20 mm w promieniu 25 km + promień gminy), sumy 3-dniowe g_idw3 / g_max3.
    obs: station, date, precip, lat, lon."""
    st = obs.drop_duplicates("station")[["station", "lat", "lon"]].reset_index(drop=True)
    sidx = {s: i for i, s in enumerate(st.station)}
    P = obs.pivot_table(index="date", columns="station", values="precip", aggfunc="first")
    P = P.reindex(columns=st.station)
    dates = pd.to_datetime(P.index)
    M = P.to_numpy(float)                                                   # [doba, posterunek], NaN = brak pomiaru
    la1, lo1 = np.radians(geo.lat.to_numpy())[:, None], np.radians(geo.lon.to_numpy())[:, None]
    la2, lo2 = np.radians(st.lat.to_numpy())[None], np.radians(st.lon.to_numpy())[None]
    h = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    D = 2 * 6371 * np.arcsin(np.sqrt(h))                                    # [gmina, posterunek] km
    r = geo.r_km.to_numpy()[:, None]
    out = []
    ok = np.isfinite(M)
    Mz = np.where(ok, M, 0.0)
    for gi in range(len(geo)):
        d = D[gi]
        near = np.where(d <= G_IDW_KM)[0]
        near = near[np.argsort(d[near])]
        w = 1.0 / np.maximum(d[near], 1.0) ** 2
        okn = ok[:, near]
        # IDW z dostępnych (do 6 najbliższych z pomiarem w danej dobie)
        rank = np.cumsum(okn, axis=1)
        use = okn & (rank <= 6)
        ws = (use * w).sum(axis=1)
        idw = np.where(ws > 0, (Mz[:, near] * use * w).sum(axis=1) / np.where(ws > 0, ws, 1), np.nan)
        inm = np.where(d <= r[gi, 0] + G_RADIUS)[0]
        gmax = np.where(ok[:, inm].any(axis=1), np.where(ok[:, inm], Mz[:, inm], -1).max(axis=1), np.nan) if len(inm) else np.full(len(dates), np.nan)
        in20 = np.where(d <= r[gi, 0] + G_N20_KM)[0]
        n20 = ((Mz[:, in20] >= 20) & ok[:, in20]).sum(axis=1) if len(in20) else np.zeros(len(dates))
        out.append(pd.DataFrame({"teryt6": geo.teryt6.iloc[gi], "date": dates, "g_idw": idw, "g_max": gmax, "g_n20": n20}))
    f = pd.concat(out, ignore_index=True).sort_values(["teryt6", "date"])
    f["g_idw3"] = f.groupby("teryt6").g_idw.transform(lambda s: s.rolling(3, min_periods=1).sum())
    f["g_max3"] = f.groupby("teryt6").g_max.transform(lambda s: s.rolling(3, min_periods=1).sum())
    del sidx
    return f


# ------------------------------------------------------------------ ocena (region stacji, jak kalibracja progów)
def region_rate(d: pd.DataFrame, col: str) -> pd.DataFrame:
    r = d.groupby(["station", "date"]).agg(v=(col, "sum"), pop=("region_pop", "first")).reset_index()
    r["rate"] = r.v / r["pop"].clip(lower=1) * 1e5
    return r


def evaluate(dev: pd.DataFrame, test: pd.DataFrame, var: str) -> list[dict]:
    """CSI modelu (próg na spodziewanych interwencjach / 100 tys., strojony na `dev`) i progu stacyjnego
    (strojony na `dev` = 2021–2024) na roku testowym. Zdarzenie: ≥ 2 / ≥ 10 interwencji / 100 tys. w regionie stacji."""
    out = []
    rd, rt = region_rate(dev, "pred"), region_rate(test, "pred")
    ad, at = region_rate(dev, "n"), region_rate(test, "n")
    wd = dev.groupby(["station", "date"])[var].first().reindex(pd.MultiIndex.from_frame(ad[["station", "date"]])).to_numpy()
    wt = test.groupby(["station", "date"])[var].first().reindex(pd.MultiIndex.from_frame(at[["station", "date"]])).to_numpy()
    for lv, rate in calibrate.RATE.items():
        ev_d, ev_t = (ad.rate >= rate).to_numpy(), (at.rate >= rate).to_numpy()
        xd, xt = rd.rate.to_numpy(), rt.rate.to_numpy()
        grid = np.unique(np.quantile(xd, np.linspace(0.5, 0.9999, 400)))
        tm, _ = calibrate.best_threshold(xd, ev_d, grid)
        ok_w = ~np.isnan(wd)
        gw = np.unique(np.nanquantile(wd, np.linspace(0.5, 0.9995, 300)))
        tb, _ = calibrate.best_threshold(wd[ok_w], ev_d[ok_w], gw)
        sm = scores(xt >= tm, ev_t)
        okt = ~np.isnan(wt)
        sb = scores(wt[okt] >= tb, ev_t[okt])
        out.append({"level": lv, "events": int(ev_t.sum()), "csi_model": sm["csi"], "pod_model": sm["pod"], "far_model": sm["far"],
                    "thr_model": float(tm), "csi_base": sb["csi"], "pod_base": sb["pod"], "far_base": sb["far"], "thr_base": float(tb)})
    return out


def calibration_deciles(test: pd.DataFrame) -> list[dict]:
    r, a = region_rate(test, "pred"), region_rate(test, "n")
    r["obs"] = a.rate.to_numpy()
    r["dec"] = pd.qcut(r.rate.rank(method="first"), 10, labels=False)
    c = r.groupby("dec").agg(pred=("rate", "mean"), obs=("obs", "mean")).reset_index()
    return [{"decile": int(x.dec) + 1, "pred": round(float(x.pred), 3), "obs": round(float(x.obs), 3)} for x in c.itertuples()]


# ------------------------------------------------------------------ uczenie
def adopt(res: list[dict]) -> bool:
    """Reguła przyjęcia: model zastępuje progi tylko, gdy na 2025 ma wyższe CSI na każdym ocenianym poziomie."""
    return bool(res) and all(r.get("csi_model") is not None and r.get("csi_base") is not None
                             and r["csi_model"] > r["csi_base"] for r in res)


def flood_inputs() -> tuple[list[str], list | None, dict | None]:
    """Cechy podtopień: posterunki opadowe + hydrologia miejska, gdy sieć opadowa jest użyteczna (≥ 60% posterunków
    zlokalizowanych); inaczej — jak dawniej (stacje synoptyczne)."""
    from ..ingest import opad
    try:
        st = db.query_rows("SELECT count(*) n, count(lat) located FROM opad_station")[0]
    except Exception:  # noqa: BLE001
        return FEATURES, None, None
    if not st["n"] or st["located"] / st["n"] < opad.MIN_SHARE:
        log.warning("Podtopienia: sieć opadowa nieużyteczna (%s) — cechy stacyjne", st)
        return FEATURES, None, None
    obs = opad.daily(f"{TRAIN[0] - 1}-12-29", f"{TEST}-12-31")
    obs["date"] = pd.to_datetime(obs.date)
    gf = gauge_features(gmina_geo(), obs)
    info = {"stations": int(st["n"]), "located": int(st["located"]), "station_days": int(len(obs)),
            "per_day": round(float(obs.groupby("date").size().median()), 0)}
    log.info("Podtopienia: posterunki %s", info)
    return FEATURES + GAUGE + URBAN, [gf, urban_static()], info


def train(hazards: list[str] | None = None) -> dict:
    import lightgbm as lgb
    db.execute(DDL)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    g = gmina_static()
    w = station_weather(calibrate.synop_daily(range(TRAIN[0] - 1, TEST + 1)))
    meta = json.loads(PATH.read_text()) if PATH.exists() else {}
    meta.setdefault("hazards", {})
    for hz in hazards or list(HAZARDS):
        kinds, label = HAZARDS[hz]
        var = {"wind": "gust_max", "flood": "precip", "cold": "snow"}[hz]
        feats, extra, gauge = FEATURES, None, None
        if hz == "flood":
            feats, extra, gauge = flood_inputs()
        d = dataset(g, w, kinds, extra, feats)
        y = d.date.dt.year
        tr, va, te = d[(y >= TRAIN[0]) & (y <= TRAIN[1])], d[y == VALID], d[y == TEST]
        dtr = lgb.Dataset(tr[feats], tr.n)
        dva = lgb.Dataset(va[feats], va.n, reference=dtr)
        m = lgb.train(PARAMS, dtr, num_boost_round=1500, valid_sets=[dva],
                      callbacks=[lgb.early_stopping(50, verbose=False), lgb.log_evaluation(0)])
        n_iter = max(50, m.best_iteration)
        dev = d[y < TEST]
        fit = lambda x: lgb.train(PARAMS, lgb.Dataset(x[feats], x.n), num_boost_round=n_iter)
        # prognozy „poza próbą” dla 2021–2024 (każdy rok z modelu uczonego na pozostałych) — na nich strojony jest próg
        # modelu, a na tych samych latach próg stacyjny; obu używamy potem bez zmian na 2025
        oof = []
        for yr in sorted(dev.date.dt.year.unique()):
            mm = fit(dev[dev.date.dt.year != yr])
            part = dev[dev.date.dt.year == yr]
            oof.append(part.assign(pred=mm.predict(part[feats])))
        dev = pd.concat(oof)
        mt = fit(d[y < TEST])
        te = te.assign(pred=mt.predict(te[feats]))
        res = evaluate(dev, te, var)
        adopted = adopt(res)
        imp = dict(zip(feats, mt.feature_importance("gain")))
        tot = sum(imp.values()) or 1
        # model produkcyjny: wszystkie lata, ta sama liczba iteracji
        fit(d).save_model(str(MODEL_DIR / f"impact_{hz}.txt"))
        period = f"strojenie {TRAIN[0]}–{VALID} (prognozy poza próbą, rok po roku), test {TEST}; {d.teryt6.nunique()} gmin"
        prev = meta["hazards"].get(hz, {})
        meta["hazards"][hz] = {"adopted": adopted, "label": label, "variable": var, "n_iter": n_iter, "features": feats,
                               **({"gauge": gauge, "eval_synop": prev.get("eval_synop") or prev.get("eval")}
                                  if gauge else {}),
                               "thr": {str(r["level"]): r["thr_model"] for r in res}, "eval": res, "period": period,
                               "importance": {k: round(v / tot, 4) for k, v in sorted(imp.items(), key=lambda x: -x[1])},
                               "deciles": calibration_deciles(te)}
        db.execute("DELETE FROM delta_impact_eval WHERE hazard = %s", (hz,))
        db.upsert_df(pd.DataFrame([{**r, "hazard": hz, "variable": var, "period": period} for r in res]), "delta_impact_eval",
                     key=["hazard", "level"])
        log.info("Model skutków %s (%d iter.): %s → %s", hz, n_iter,
                 [(r["level"], round(r["csi_base"] or 0, 3), round(r["csi_model"] or 0, 3)) for r in res],
                 "PRZYJĘTY" if adopted else "odrzucony (zostają progi)")
        del d, tr, va, te, dev, oof
    meta.setdefault("p_level", 0.4)
    PATH.write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=float))
    return meta


# ------------------------------------------------------------------ prognoza
_CACHE: dict = {}


def meta() -> dict:
    try:
        return json.loads(PATH.read_text())
    except (OSError, ValueError):
        return {}


def adopted() -> list[str]:
    m = meta().get("hazards", {})
    return [h for h, v in m.items() if v.get("adopted") and (MODEL_DIR / f"impact_{h}.txt").exists()]


def quantile_maps() -> dict:
    """Zmienna → (kwantyle prognozy węzła, kwantyle pomiaru stacji) z tych samych dni (archiwum przebiegów, wyprzedzenie
    1 doby, węzeł najbliższy stacji). Brak próby → zmienna pominięta (wartość prognozy bez zmian)."""
    if "qmap" in _CACHE:
        return _CACHE["qmap"]
    out = {}
    try:
        near = db.query_df("""SELECT weather_point::int station, power_node node_id, count(*) n FROM grid_cell
                              WHERE weather_point IS NOT NULL AND power_node IS NOT NULL GROUP BY 1, 2""")
        near = near.sort_values("n").drop_duplicates("station", keep="last")[["station", "node_id"]]
        fc = db.query_df("SELECT node_id, date, gust_max, precip, snow FROM hazard_forecast_archive WHERE lead = 1")
        fc["date"] = pd.to_datetime(fc.date).dt.date
        lo, hi = fc.date.min(), fc.date.max()
        obs = calibrate.synop_daily(range(lo.year, hi.year + 1)).rename(columns={"wmo": "station"})
        df = obs.merge(near, on="station").merge(fc, on=["node_id", "date"], suffixes=("_st", "_fc"))
        qs = np.linspace(0, 1, 201)
        for v in ("gust_max", "precip", "snow"):
            m = df[[f"{v}_st", f"{v}_fc"]].dropna()
            if len(m) >= 500 and (m[f"{v}_st"] > 0).sum() >= 200:
                out[v] = (np.quantile(m[f"{v}_fc"], qs), np.quantile(m[f"{v}_st"], qs))
    except Exception as e:  # noqa: BLE001 — bez surowych paczek SYNOP (np. szczupła instancja demo): zapisane mapy
        log.info("Model skutków: dopasowanie kwantyli z archiwum niedostępne (%s) — próba zapisanych map", e)
    qf = MODEL_DIR / "impact_qmap.json"
    if out:
        try:
            qf.write_text(json.dumps({v: [a.round(4).tolist(), b.round(4).tolist()] for v, (a, b) in out.items()}))
        except OSError:
            pass
    elif qf.exists():
        out = {v: (np.array(a), np.array(b)) for v, (a, b) in json.loads(qf.read_text()).items()}
    else:
        log.warning("Model skutków: dopasowanie kwantyli niedostępne — wartości prognozy bez przeniesienia skali")
    _CACHE["qmap"] = out
    return out


def fc_to_station(var: str, x: np.ndarray) -> np.ndarray:
    """Wartość prognozy węzła → równoważny pomiar stacji (dopasowanie kwantyli; poza zakresem — przesunięcie liniowe)."""
    qm = quantile_maps().get(var)
    x = np.asarray(x, float)
    if qm is None:
        return x
    fq, sq = qm
    fq = np.maximum.accumulate(fq + np.arange(len(fq)) * 1e-9)
    y = np.interp(x, fq, sq)
    over = x > fq[-1]
    y[over] = sq[-1] + (x[over] - fq[-1])
    return y


def node_static() -> tuple[pd.DataFrame, dict]:
    """Gmina → węzeł prognozy (najczęstszy w jej komórkach) i ekspozycja; sąsiedztwo węzłów."""
    if "nodes" in _CACHE:
        return _CACHE["nodes"]
    g = gmina_static()
    gn = db.query_df("""SELECT substr(gmi_id, 5, 6) teryt6, power_node node_id, count(*) n FROM grid_cell
                        WHERE gmi_id IS NOT NULL AND power_node IS NOT NULL GROUP BY 1, 2""")
    gn = gn.sort_values("n").drop_duplicates("teryt6", keep="last")[["teryt6", "node_id"]]
    g = g.merge(gn, on="teryt6")
    pts = db.query_df("SELECT id, lat, lon FROM power_node")
    n_st = db.query_rows("SELECT count(DISTINCT weather_point) n FROM grid_cell")[0]["n"] or 56
    # węzłów jest ~3× więcej niż stacji: promień tak, by liczba sąsiadów była podobna jak przy uczeniu
    nb = neighbors(pts, NB_KM * float(np.sqrt(n_st / max(len(pts), 1))))
    _CACHE["nodes"] = (g, nb)
    return g, nb


def predict(fc: pd.DataFrame, hazard: str) -> pd.DataFrame:
    """Spodziewane interwencje w gminach. fc: node_id, date, [member], gust_max, precip, snow (prognoza węzłów).
    Zwraca teryt6, station, kppsp_id, date, [member], n, pop, region_pop."""
    import lightgbm as lgb
    key = f"model_{hazard}"
    if key not in _CACHE:
        _CACHE[key] = lgb.Booster(model_file=str(MODEL_DIR / f"impact_{hazard}.txt"))
    model = _CACHE[key]
    if meta().get("hazards", {}).get(hazard, {}).get("features", FEATURES) != FEATURES:
        # model z cechami posterunków / cech miejskich wymaga ich odpowiedników w prognozie (radar doby 0,
        # mapowanie kwantylowe prognozy) — bez nich zostają progi
        raise ValueError(f"model {hazard}: cechy spoza prognozy węzłów")
    g, nb = node_static()
    w = fc.copy()
    w["date"] = pd.to_datetime(w.date)
    for v in ("gust_max", "precip", "snow"):
        w[v] = fc_to_station(v, w[v].to_numpy(float))
    grp = ["node_id"] + (["member"] if "member" in w else [])
    w = w.sort_values(grp + ["date"])
    w["precip3"] = w.groupby(grp).precip.transform(lambda s: s.rolling(3, min_periods=1).sum())
    w["snow3"] = w.groupby(grp).snow.transform(lambda s: s.rolling(3, min_periods=1).sum())
    w = add_neighbors(w, nb, key="node_id")
    d = g[["teryt6", "station", "node_id", "kppsp_id", "pop", "region_pop"] + STATIC].merge(w, on="node_id")
    d["doy_sin"], d["doy_cos"] = season(d.date)
    d["n"] = model.predict(d[FEATURES].astype("float32"))
    d["date"] = d.date.dt.date
    return d[["teryt6", "station", "kppsp_id", "date"] + (["member"] if "member" in d else []) + ["n", "pop", "region_pop"]]


def levels(pred: pd.DataFrame, hazard: str, p_level: float | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Poziom w regionie stacji (tak jak w ocenie na 2025: spodziewane interwencje na 100 tys. mieszkańców regionu ≥ próg;
    z zespołem — udział członków ≥ p_level) oraz spodziewane interwencje komend PSP (mediana i zakres 10–90%).
    Zwraca (region: station, date, level, p2, p3, rate; komendy: kppsp_id, date, n, n_lo, n_hi)."""
    m = meta()
    thr = {int(k): v for k, v in m["hazards"][hazard]["thr"].items()}
    p_level = p_level if p_level is not None else m.get("p_level", 0.4)
    mem = ["member"] if "member" in pred else []
    r = pred.groupby(["station", "date"] + mem).agg(n=("n", "sum"), pop=("region_pop", "first")).reset_index()
    r["rate"] = r.n / r["pop"].clip(lower=1) * 1e5
    reg = r.groupby(["station", "date"]).agg(rate=("rate", "median"), p2=("rate", lambda s: float((s >= thr[2]).mean())),
                                             p3=("rate", lambda s: float((s >= thr[3]).mean()))).reset_index()
    reg["level"] = np.where(reg.p3 >= p_level, 3, np.where(reg.p2 >= p_level, 2, 0))
    k = pred.groupby(["kppsp_id", "date"] + mem).n.sum().reset_index()
    kp = k.groupby(["kppsp_id", "date"]).n.agg(n="median", n_lo=lambda s: s.quantile(0.1), n_hi=lambda s: s.quantile(0.9)).reset_index()
    return reg, kp


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    train(sys.argv[1:] or None)
