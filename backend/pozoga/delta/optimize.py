"""Optymalizacja prewencyjnych przesunięć sprzętu (MILP, scipy/HiGHS) — wszystkie braki naraz.

Wcześniejsza wersja dobierała dla każdej strefy osobno „najbliższą wolną jednostkę”, więc ta sama jednostka
mogła być proponowana do kilku stref, a rejon macierzysty mógł zostać bez sił. Tu jedno zadanie dla całego kraju:

zmienne:  x[d,u,t] ∈ ℤ≥0 — ile sztuk sprzętu typu t jednostka u wysyła do braku d;
          y[d,u] ∈ {0,1} — jednostka u jedzie do braku d;
cel:      najpierw pokryć jak najwięcej braków (waga BIG), potem minimalny łączny czas dojazdu
          i kara KEEP za każdą wysłaną jednostkę (osłabienie rejonu macierzystego);
warunki:  Σ_u x[d,u,t] ≤ brak[d,t];  x[d,u,t] ≤ sprzęt[u,t]·y[d,u];  Σ_d y[d,u] ≤ 1 (jednostka raz);
          w każdej komendzie macierzystej zostaje ≥ 1 gotowa jednostka PSP: Σ_{u∈KP} Σ_d y[d,u] ≤ gotowe[KP] − 1.
Kandydaci (zasięg 30–90 min, remiza poza strefą tego zagrożenia) — jak dotąd, w `engine.recommend`.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

log = logging.getLogger(__name__)
BIG = 1000.0     # waga pokrycia braku (≫ czasy dojazdu)
KEEP = 5.0       # kara [min] za wysłanie jednostki z rejonu


def greedy(deficits: list[dict], cand: pd.DataFrame) -> dict[str, list[dict]]:
    """Dotychczasowa heurystyka: każdy brak osobno, najbliższe jednostki (bez blokowania między strefami)."""
    out = {}
    for d in deficits:
        c = cand[cand.deficit == d["id"]].sort_values("minutes")
        moves = []
        for t, n in d["missing"].items():
            for r in c[c.type == t].head(n).itertuples():
                moves.append({"unit_id": r.unit_id, "unit": r.name, "type": t, "count": 1, "minutes": float(r.minutes)})
        out[d["id"]] = moves
    return out


def assign(deficits: list[dict], cand: pd.DataFrame, ready_per_kp: dict[str, int] | None = None,
           time_limit: float = 20.0) -> dict[str, list[dict]]:
    """cand: kolumny deficit, unit_id, name, type, count, minutes, home_kp. Zwraca {deficit: [przesunięcia]}."""
    out: dict[str, list[dict]] = {d["id"]: [] for d in deficits}
    need = {(d["id"], t): int(n) for d in deficits for t, n in d["missing"].items() if n > 0}
    c = cand[[(r.deficit, r.type) in need for r in cand.itertuples()]].copy() if len(cand) else cand
    if c is None or c.empty:
        return out
    c = c.groupby(["deficit", "unit_id", "type"], as_index=False).agg(
        name=("name", "first"), count=("count", "sum"), minutes=("minutes", "min"), home_kp=("home_kp", "first"))
    pairs = c[["deficit", "unit_id"]].drop_duplicates().reset_index(drop=True)
    pid = {(r.deficit, r.unit_id): i for i, r in enumerate(pairs.itertuples())}
    nx, ny = len(c), len(pairs)
    n = nx + ny
    cost = np.concatenate([c.minutes.to_numpy() - BIG, np.full(ny, KEEP)])
    integ = np.ones(n)
    ub = np.concatenate([c["count"].to_numpy(dtype=float), np.ones(ny)])

    rows, lo, hi = [], [], []
    A = lil_matrix((len(need) + nx + pairs.unit_id.nunique() + len(ready_per_kp or {}), n))
    r = 0
    # brak d,t pokrywany co najwyżej w całości
    for (d, t), k in need.items():
        idx = np.nonzero((c.deficit == d).to_numpy() & (c.type == t).to_numpy())[0]
        if len(idx):
            A[r, idx] = 1
            lo.append(0), hi.append(k)
            r += 1
    # x ≤ count·y
    for i, row in enumerate(c.itertuples()):
        A[r, i] = 1
        A[r, nx + pid[(row.deficit, row.unit_id)]] = -row.count
        lo.append(-np.inf), hi.append(0)
        r += 1
    # jednostka do jednego braku
    for u, g in pairs.groupby("unit_id"):
        A[r, nx + g.index.to_numpy()] = 1
        lo.append(0), hi.append(1)
        r += 1
    # rezerwa w komendzie macierzystej
    home = c.drop_duplicates("unit_id").set_index("unit_id").home_kp
    for kp, ready in (ready_per_kp or {}).items():
        units = home[home == kp].index
        idx = pairs.index[pairs.unit_id.isin(units)].to_numpy()
        if len(idx):
            A[r, nx + idx] = 1
            lo.append(0), hi.append(max(0, ready - 1))
            r += 1
    A = A[:r].tocsr()
    res = milp(cost, constraints=LinearConstraint(A, lo, hi), integrality=integ, bounds=Bounds(np.zeros(n), ub),
               options={"time_limit": time_limit, "disp": False})
    if res.x is None:
        log.warning("MILP bez rozwiązania (%s) — heurystyka zachłanna", res.message)
        return greedy(deficits, cand)
    x = np.round(res.x[:nx]).astype(int)
    for i, row in enumerate(c.itertuples()):
        if x[i] > 0:
            out[row.deficit].append({"unit_id": row.unit_id, "unit": row.name, "type": row.type, "count": int(x[i]),
                                     "minutes": float(row.minutes)})
    for d in out:
        out[d].sort(key=lambda m: (m["type"], m["minutes"]))
    return out


def covered(moves: dict[str, list[dict]]) -> int:
    return sum(m.get("count", 1) for ms in moves.values() for m in ms)


def double_booked(moves: dict[str, list[dict]]) -> int:
    """Liczba jednostek proponowanych do więcej niż jednej strefy."""
    s = pd.Series([m["unit_id"] for d, ms in moves.items() for m in {x["unit_id"]: x for x in ms}.values()])
    return int((s.value_counts() > 1).sum()) if len(s) else 0
