"""Prognoza powodziowa przy wodowskazach z GloFAS (Copernicus EMS, przez Open-Meteo Flood API) i drogi zalane
przy stanie alarmowym.

1. **Progi przepływu** (raz, cache na dysku): z reanalizy GloFAS 2004–2023 w punkcie wodowskazu roczne maksima
   przepływu dobowego → rozkład Gumbela → przepływy o okresie powtarzalności 2, 5 i 20 lat (jak progi EFAS).
2. **Prognoza** (raz na dobę, cache): przepływ dobowy GloFAS na dziś + 3 dni dla wodowskazów z progami
   ostrzegawczymi IMGW (zapytania paczkami współrzędnych, z przerwami — darmowe API ma limity).
3. **Poziom dnia k** (`combine`): zamiast utrzymywać bieżący stan wodowskazu przez 72 h —
   * trend: przepływ GloFAS w dniu k względem dziś; spadek ≥ 10% obniża poziom z obserwacji o 1, ≥ 30% o 2;
     wzrost ≥ 30% przy stanie ≥ umiarkowane podnosi o 1 (maks. wysokie — „bardzo wysokie” tylko z obserwacji);
   * progi: prognoza ≥ Q20 → wysokie, ≥ Q5 → umiarkowane (GloFAS bywa obciążony — sam model nie daje „bardzo wysokie”).
   Rzeki z przepływem średnim < 5 m³/s pomijamy (siatka GloFAS ~5 km nie rozróżnia małych cieków).
4. **Drogi** (`closures`): przy stanie alarmowym (poziom 4) odcinki grafu drogowego w komórkach r8 ze strefą
   ISOK Q 1% w komórkach zagrożonych są wyłączane; czasy dojazdu PSP liczone ponownie → `flood_access`.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date

import h3
import httpx
import numpy as np
import pandas as pd

from .. import db
from ..config import DATA_DIR, H3_GRID, HTTP_HEADERS

log = logging.getLogger(__name__)

URL = "https://flood-api.open-meteo.com/v1/flood"
DIR = DATA_DIR / "glofas"
THR_PATH = DIR / "thresholds.parquet"
CHUNK, PAUSE = 3, 2.0
MIN_MEAN = 5.0          # m³/s
HIST = ("2004-01-01", "2023-12-31")


def _get(client: httpx.Client, params: dict) -> list[dict]:
    for i in range(5):
        try:
            r = client.get(URL, params=params, timeout=120)
        except httpx.TransportError:
            time.sleep(5 * (i + 1))
            continue
        if r.status_code == 429:
            time.sleep(30 * (i + 1))
            continue
        r.raise_for_status()
        js = r.json()
        return js if isinstance(js, list) else [js]
    raise RuntimeError("Open-Meteo Flood: limit zapytań")


def gumbel(annual_max: np.ndarray, T: float) -> float:
    """Przepływ o okresie powtarzalności T lat (Gumbel, metoda momentów)."""
    x = annual_max[np.isfinite(annual_max)]
    beta = np.sqrt(6) * x.std(ddof=1) / np.pi
    mu = x.mean() - 0.5772 * beta
    return float(mu - beta * np.log(-np.log(1 - 1 / T)))


def thresholds(stations: pd.DataFrame, limit: int | None = None) -> pd.DataFrame:
    """Q2/Q5/Q20 i średni przepływ dla wodowskazów (dopisuje brakujące do cache)."""
    DIR.mkdir(parents=True, exist_ok=True)
    have = pd.read_parquet(THR_PATH) if THR_PATH.exists() else pd.DataFrame(columns=["station_id", "qmean", "q2", "q5", "q20"])
    todo = stations[~stations.id.astype(str).isin(set(have.station_id))]
    if limit:
        todo = todo.head(limit)
    rows = []
    with httpx.Client(headers=HTTP_HEADERS) as client:
        for i in range(0, len(todo), CHUNK):
            ch = todo.iloc[i:i + CHUNK]
            try:
                js = _get(client, {"latitude": ",".join(f"{x:.4f}" for x in ch.lat), "longitude": ",".join(f"{x:.4f}" for x in ch.lon),
                                   "daily": "river_discharge", "start_date": HIST[0], "end_date": HIST[1]})
            except Exception as e:  # noqa: BLE001 — limit/awaria: reszta przy następnym uruchomieniu
                log.warning("GloFAS progi: przerwane (%s) po %d wodowskazach", e, len(rows))
                break
            for sid, d in zip(ch.id, js):
                s = pd.Series(d["daily"]["river_discharge"], index=pd.to_datetime(d["daily"]["time"]), dtype=float)
                am = s.groupby(s.index.year).max().to_numpy()
                ok = np.isfinite(s).sum() > 3650 and np.isfinite(am).sum() >= 10
                rows.append({"station_id": str(sid), "qmean": float(s.mean()) if ok else np.nan,
                             "q2": gumbel(am, 2) if ok else np.nan, "q5": gumbel(am, 5) if ok else np.nan,
                             "q20": gumbel(am, 20) if ok else np.nan})
            log.info("GloFAS progi: %d/%d", i + len(ch), len(todo))
            time.sleep(PAUSE)
    if rows:
        have = pd.concat([have, pd.DataFrame(rows)], ignore_index=True)
        have.to_parquet(THR_PATH)
    return have


def forecast(stations: pd.DataFrame, day: date | None = None) -> pd.DataFrame:
    """Przepływ dobowy GloFAS dziś…+3 dni (cache dzienny). Kolumny: station_id, k, q."""
    day = day or date.today()
    path = DIR / f"forecast_{day.isoformat()}.parquet"
    if path.exists():
        return pd.read_parquet(path)
    DIR.mkdir(parents=True, exist_ok=True)
    out = []
    with httpx.Client(headers=HTTP_HEADERS) as client:
        for i in range(0, len(stations), 50):
            ch = stations.iloc[i:i + 50]
            js = _get(client, {"latitude": ",".join(f"{x:.4f}" for x in ch.lat), "longitude": ",".join(f"{x:.4f}" for x in ch.lon),
                               "daily": "river_discharge", "forecast_days": 4})
            for sid, d in zip(ch.id, js):
                q = d["daily"]["river_discharge"][:4]
                out += [{"station_id": str(sid), "k": k, "q": v} for k, v in enumerate(q) if v is not None]
            time.sleep(1.0)
    df = pd.DataFrame(out)
    df.to_parquet(path)
    for old in DIR.glob("forecast_*.parquet"):
        if old != path and old.stat().st_mtime < time.time() - 7 * 86400:
            old.unlink()
    return df


def load(hs: pd.DataFrame) -> dict[str, dict]:
    """station_id → {"q": [q0..q3], "q2", "q5", "q20", "qmean"} dla wodowskazów z progami IMGW (stan rzeczywisty)."""
    st = hs[hs.warn_cm.notna()][["id", "lat", "lon"]].drop_duplicates("id")
    try:
        fc = forecast(st)
        # progi (ciężkie zapytania o 20 lat historii) tylko dla cieków z przepływem ≥ MIN_MEAN — małe rzeki i tak pomijamy
        big = set(fc[(fc.k == 0) & (fc.q >= MIN_MEAN)].station_id)
        thr = thresholds(st[st.id.astype(str).isin(big)]).set_index("station_id")
    except Exception as e:  # noqa: BLE001 — GloFAS niedostępny: silnik działa jak dawniej (utrzymanie stanu)
        log.warning("GloFAS niedostępny: %s", e)
        return {}
    out = {}
    for sid, g in fc.groupby("station_id"):
        if sid not in thr.index or len(g) < 2:
            continue
        t = thr.loc[sid]
        if not np.isfinite(t.qmean) or t.qmean < MIN_MEAN:
            continue
        out[sid] = {"q": g.sort_values("k").q.tolist(), "q2": float(t.q2), "q5": float(t.q5), "q20": float(t.q20),
                    "qmean": float(t.qmean)}
    return out


def combine(lvl0: int, why0: str | None, g: dict | None, horizon: int = 4) -> list[tuple[int, list[str]]]:
    """Poziom i uzasadnienia na dni 0..horizon-1 z obserwacji wodowskazu i prognozy GloFAS."""
    out = []
    q = (g or {}).get("q") or []
    for k in range(horizon):
        ws = [why0] if why0 and lvl0 else []
        lvl = lvl0
        if g and k < len(q) and q[0]:
            ratio = q[k] / q[0]
            if k > 0 and lvl0:
                if ratio <= 0.7:
                    lvl = max(0, lvl0 - 2)
                elif ratio <= 0.9:
                    lvl = max(0, lvl0 - 1)
                elif ratio >= 1.3 and 2 <= lvl0 < 3:
                    lvl = lvl0 + 1
                if lvl != lvl0:
                    ws.append(f"GloFAS: przepływ {'spada' if ratio < 1 else 'rośnie'} ({(ratio - 1) * 100:+.0f}% do dnia +{k})")
            gl = 3 if q[k] >= g["q20"] else 2 if q[k] >= g["q5"] else 0
            if gl > lvl:
                lvl = gl
                ws.append(f"GloFAS: prognoza {q[k]:.0f} m³/s ≥ Q{'20' if gl == 3 else '5'} ({g['q20' if gl == 3 else 'q5']:.0f} m³/s)")
        out.append((int(lvl), ws))
    return out


# ------------------------------------------------------------------ drogi zalane przy stanie alarmowym
DDL = """
CREATE TABLE IF NOT EXISTS flood_access (scenario text NOT NULL DEFAULT '', h3 text, t_psp real, t_base real,
  closed_km real, issued date, PRIMARY KEY (scenario, h3));
ALTER TABLE flood_access ADD COLUMN IF NOT EXISTS obs_km real;
"""
Q1_R8 = DATA_DIR / "derived" / "road_q1_r8.parquet"


def q1_nodes(g) -> np.ndarray:
    """Maska węzłów grafu (r8) leżących w strefie ISOK Q 1% (klasa ≥ 2) — liczona raz, z kafli ISOK w cache."""
    if Q1_R8.exists():
        s = pd.read_parquet(Q1_R8)
        return g.cells.isin(set(s.h3))
    from ..ingest.infra import _isok_classes
    zones = set(db.query_df("SELECT h3 FROM grid_cell WHERE flood_q1_km2 > 0").h3)
    cand = np.flatnonzero(np.isin(g.r6[g.r6_codes], list(zones)))
    ll = np.array([h3.cell_to_latlng(g.cells[i]) for i in cand])
    cls = _isok_classes(ll[:, 0], ll[:, 1]) if len(cand) else np.array([])
    hit = g.cells[cand[cls >= 2]]
    Q1_R8.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"h3": hit}).to_parquet(Q1_R8)
    log.info("ISOK Q 1%% na grafie drogowym: %d z %d węzłów r8", len(hit), len(g.cells))
    return g.cells.isin(set(hit))


_GRAPH = None


def _graph():
    global _GRAPH
    from .coverage import Graph
    if _GRAPH is None:
        _GRAPH = Graph()
    return _GRAPH


def closures(alarm_r6: set[str], d0: date, scenario: str = "", observed: set[str] | frozenset = frozenset()) -> pd.DataFrame:
    """Czasy dojazdu PSP z wyłączonymi węzłami grafu: strefa Q 1% komórek r6 z poziomem 4 (stan alarmowy) oraz węzły r8
    zalane według obserwacji satelitarnej (`observed`, GFM — niezależnie od strefy ISOK)."""
    import copy

    from scipy.sparse import diags

    from .coverage import TURNOUT, _stations, nearest
    db.execute(DDL)
    db.execute("DELETE FROM flood_access WHERE scenario = %s", (scenario,))
    if not alarm_r6 and not observed:
        return pd.DataFrame()
    g = copy.copy(_graph())
    q1 = q1_nodes(g) if alarm_r6 else np.zeros(len(g.cells), bool)
    obs = np.asarray(g.cells.isin(set(observed)))
    closed = (q1 & np.isin(g.r6[g.r6_codes], list(alarm_r6))) | obs
    if not closed.any():
        return pd.DataFrame()
    keep = diags((~closed).astype(float))
    m = (keep @ g.m @ keep).tocsr()      # usuń krawędzie do i z zalanych węzłów
    m.eliminate_zeros()
    st = _stations(g)
    psp = st.loc[st.kind == "PSP", "node"].to_numpy()
    base = g.r6_median(nearest(g, psp)) + TURNOUT["PSP"]
    g.m = m
    d = nearest(g, psp)
    d[closed] = np.inf
    new = g.r6_median(d) + TURNOUT["PSP"]
    df = pd.DataFrame({"t_base": base}).join(pd.DataFrame({"t_psp": new}), how="left")
    df["closed_km"] = pd.Series(closed).groupby(g.r6_codes).sum().set_axis(g.r6).reindex(df.index).fillna(0) * 0.53
    df["obs_km"] = pd.Series(obs).groupby(g.r6_codes).sum().set_axis(g.r6).reindex(df.index).fillna(0) * 0.53
    df = df[(df.t_psp.isna()) | (df.t_psp - df.t_base > 2)]
    df = df.reset_index().rename(columns={"index": "h3"}).assign(issued=d0, scenario=scenario)
    db.copy_df(df[["scenario", "h3", "t_psp", "t_base", "closed_km", "issued", "obs_km"]], "flood_access")
    log.info("Zalane drogi: %d węzłów r8 wyłączonych (%d z obserwacji satelitarnej), %d komórek r6 z dłuższym dojazdem",
             int(closed.sum()), int(obs.sum()), len(df))
    return df
