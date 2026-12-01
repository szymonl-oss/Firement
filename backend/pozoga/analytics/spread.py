"""Poglądowy scenariusz rozprzestrzeniania — model eliptyczny (Van Wagner 1969 / Alexander 1985)
z prędkością czoła pożaru z kanadyjskiego systemu FBP (ROS = a·(1 − e^(−b·ISI))^c).

To NIE jest model operacyjny: zakłada jednorodne paliwo, stały wiatr i brak działań gaśniczych.
"""
from __future__ import annotations

import math

# Typy paliwa FBP najbliższe polskim warunkom: (a, b, c) w m/min
FUEL = {
    "trawy": (250.0, 0.035, 1.7),        # O-1b — stojąca sucha trawa (wiosna, nieużytki)
    "las": (110.0, 0.0444, 3.0),          # C-3 — dojrzały drzewostan sosnowy
    "mieszane": (120.0, 0.0572, 1.4),     # M-1 (50% iglastych) w uproszczeniu
}


def fuel_for(landcover: str | None) -> str:
    lc = (landcover or "").lower()
    if lc.startswith("las"):
        return "las" if lc == "las" else "mieszane"
    return "trawy"


def head_ros(isi: float, fuel: str, curing: float = 90.0) -> float:
    a, b, c = FUEL[fuel]
    ros = a * (1.0 - math.exp(-b * isi)) ** c
    if fuel == "trawy":
        cf = 0.005 * (math.exp(0.061 * curing) - 1.0) if curing < 58.8 else 0.176 + 0.02 * (curing - 58.8)
        ros *= cf
    return ros  # m/min


def length_to_breadth(wind_kmh: float) -> float:
    return 1.0 + 8.729 * (1.0 - math.exp(-0.030 * wind_kmh)) ** 2.155


def ellipse(lat: float, lon: float, isi: float, wind_kmh: float, wind_from_deg: float, hours: float,
            landcover: str | None = None, n: int = 48) -> dict:
    fuel = fuel_for(landcover)
    ros = head_ros(isi, fuel)
    lb = length_to_breadth(wind_kmh)
    root = math.sqrt(max(lb * lb - 1.0, 0.0))
    hbr = (lb + root) / (lb - root) if lb > 1.0001 else 1.0
    d_head = ros * 60.0 * hours  # m
    d_back = d_head / hbr
    a = (d_head + d_back) / 2.0
    b = a / lb
    offset = a - d_back
    heading = math.radians((wind_from_deg + 180.0) % 360.0)  # kierunek, w którym wieje wiatr
    coords = []
    m_per_deg_lat = 111_320.0
    m_per_deg_lon = 111_320.0 * math.cos(math.radians(lat))
    for k in range(n + 1):
        th = 2 * math.pi * k / n
        x_along = offset + a * math.cos(th)
        y_cross = b * math.sin(th)
        # oś "along" w kierunku heading (0 = północ, zgodnie z ruchem wskazówek zegara)
        east = x_along * math.sin(heading) + y_cross * math.cos(heading)
        north = x_along * math.cos(heading) - y_cross * math.sin(heading)
        coords.append([lon + east / m_per_deg_lon, lat + north / m_per_deg_lat])
    area_ha = math.pi * a * b / 10_000.0
    return {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [coords]},
        "properties": {"hours": hours, "fuel": fuel, "ros_m_min": round(ros, 2), "lb": round(lb, 2),
                       "head_m": round(d_head), "back_m": round(d_back), "area_ha": round(area_ha, 1)},
    }
