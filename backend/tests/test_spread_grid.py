"""Model pożaru na siatce (czas dojścia ognia): kształt, wiatr, stok, bariery."""
from __future__ import annotations

import math

import numpy as np

from pozoga.analytics import spread_grid as S
from pozoga.analytics.spread import length_to_breadth


def _dist_at(m, minutes, axis):
    """Zasięg [komórki] po czasie `minutes` od środka w kierunku (dy, dx)."""
    c = m.shape[0] // 2
    dy, dx = axis
    k = 0
    while 0 <= c + (k + 1) * dy < m.shape[0] and 0 <= c + (k + 1) * dx < m.shape[1] and m[c + (k + 1) * dy, c + (k + 1) * dx] <= minutes:
        k += 1
    return k


def test_direction_factor_head_back():
    lb = length_to_breadth(30)
    f = S.direction_factor(np.array([0.0, math.pi, math.pi / 2]), lb)
    assert abs(f[0] - 1.0) < 1e-9                    # czoło
    root = math.sqrt(lb * lb - 1)
    assert abs(f[1] - (lb - root) / (lb + root)) < 1e-9   # tył = 1 / HBR
    assert f[1] < f[2] < f[0]


def test_slope_factor_fbp():
    assert S.slope_factor(0) == 1.0
    assert abs(float(S.slope_factor(30)) - math.exp(3.533 * 0.3 ** 1.2)) < 1e-12
    assert float(S.slope_factor(100)) == float(S.slope_factor(60))       # ograniczenie 60%


def test_flat_no_wind_is_round():
    n = 81
    m = S.arrival_minutes(np.full((n, n), 10.0), None, 30.0, 0.0, 1.0, [(40, 40)])
    r_n, r_e = _dist_at(m, 60, (-1, 0)), _dist_at(m, 60, (0, 1))
    assert abs(r_n - r_e) <= 1 and abs(r_n - 600 / 30) <= 1     # 10 m/min × 60 min = 600 m = 20 komórek


def test_wind_elongates_downwind():
    n = 121
    lb = length_to_breadth(15)
    m = S.arrival_minutes(np.full((n, n), 10.0), None, 30.0, 270.0, lb, [(60, 60)])   # wiatr z zachodu
    east, west, north = _dist_at(m, 120, (0, 1)), _dist_at(m, 120, (0, -1)), _dist_at(m, 120, (-1, 0))
    assert abs(east - 40) <= 1 and east > north > west >= 1


def test_upslope_faster_than_flat():
    n = 81
    elev = np.tile(np.arange(n)[::-1, None] * 9.0, (1, n))     # na północ rośnie 9 m na 30 m (30%)
    m = S.arrival_minutes(np.full((n, n), 10.0), elev, 30.0, 0.0, 1.0, [(40, 40)])
    up, down = _dist_at(m, 30, (-1, 0)), _dist_at(m, 30, (1, 0))
    assert up > down * 1.5


def test_water_stops_fire():
    n = 61
    ros = np.full((n, n), 10.0)
    ros[:, 35:37] = 0.0                                        # rzeka na wschód od zapłonu
    m = S.arrival_minutes(ros, None, 30.0, 270.0, length_to_breadth(20), [(30, 30)])
    assert np.isinf(m[30, 40]) and np.isfinite(m[30, 33])


def test_grid_rc_roundtrip():
    g = S.Grid(54.1, 18.0, 1500)
    lon, lat = g.centers()
    assert g.rc(float(lon[g.c, g.c]), float(lat[g.c, g.c])) == (g.c, g.c)
    assert abs(float(lon[g.c, g.c]) - 18.0) < 1e-9 and abs(float(lat[g.c, g.c]) - 54.1) < 1e-9
