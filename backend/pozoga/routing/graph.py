"""Graf drogowy węzłowy z OpenStreetMap (cała Polska) — do tras z geometrią, a nie tylko czasów dojazdu.

Jeden przebieg pyosmium po `poland-latest.osm.pbf`:
* drogi przejezdne (`highway` jak w `ingest.osm_ops.SPEED`, bez dojazdów do posesji i alejek parkingowych);
* węzły grafu = skrzyżowania i końce dróg (punkt OSM wspólny dla ≥ 2 dróg); punkty pośrednie zostają jako geometria;
* atrybuty krawędzi z drogi: klasa, jednokierunkowość, `maxweight`, `maxheight`, most, bród, dostęp, nawierzchnia,
  nazwa / numer drogi;
* przy okazji: parkingi i place (miejsca postoju dla SD / PPS) oraz budynki publiczne na miejsca zbiórki ewakuacji.

Zapis `data/derived/roads/graph.npz` (+ `poi.parquet`). `export_region(bbox)` wycina mały graf w tym samym formacie
(np. obszary ćwiczeń demo — trafiają do gałęzi `demo-ref` i do eksportu statycznego dla przeglądarki).

Uruchomienie: `python -m pozoga.routing.graph build` (ok. 10–20 min), `… region NAZWA lon0 lat0 lon1 lat1`.
"""
from __future__ import annotations

import json
import logging
import math
import re
import sys
from array import array
from pathlib import Path

import numpy as np

from ..config import DATA_DIR
from ..ingest.osm_ops import SPEED

log = logging.getLogger(__name__)

ROADS_DIR = DATA_DIR / "derived" / "roads"
GRAPH_PATH = ROADS_DIR / "graph.npz"
POI_PATH = ROADS_DIR / "poi.parquet"

CLASSES = list(SPEED)                              # kod klasy = indeks na tej liście
CLASS_PL = {"motorway": "autostrada", "trunk": "droga ekspresowa", "primary": "droga główna", "secondary": "droga drugorzędna",
            "tertiary": "droga lokalna", "unclassified": "droga bez nazwy", "residential": "ulica", "living_street": "strefa zamieszkania",
            "service": "droga dojazdowa", "track": "droga leśna / polna"}
CLS = {c: i for i, c in enumerate(CLASSES)}
MAIN = {"motorway", "trunk", "primary", "secondary", "motorway_link", "trunk_link", "primary_link", "secondary_link"}

# bity flag drogi
F_BRIDGE, F_TUNNEL, F_FORD, F_ACCESS, F_UNPAVED = 1, 2, 4, 8, 16
UNPAVED = {"unpaved", "gravel", "dirt", "ground", "grass", "sand", "earth", "mud", "fine_gravel", "compacted", "pebblestone"}
SKIP_SERVICE = {"parking_aisle", "drive-through", "driveway"}
SHELTER = {("amenity", "school"): "szkoła", ("amenity", "kindergarten"): "przedszkole",
           ("amenity", "community_centre"): "dom kultury / świetlica", ("amenity", "townhall"): "urząd",
           ("amenity", "fire_station"): "remiza", ("leisure", "sports_hall"): "hala sportowa",
           ("leisure", "sports_centre"): "ośrodek sportowy", ("building", "sports_hall"): "hala sportowa",
           ("amenity", "place_of_worship"): "kościół / świątynia"}
EARTH_R = 6371008.8

_num = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def parse_weight(v: str | None) -> float:
    """`maxweight` → tony (0 = brak limitu / nieczytelny)."""
    if not v:
        return 0.0
    m = _num.search(v)
    if not m:
        return 0.0
    x = float(m.group().replace(",", "."))
    s = v.lower()
    if "kg" in s:
        x /= 1000.0
    elif "lbs" in s or "lb" in s:
        x *= 0.000453592
    return x if 0.5 <= x <= 100 else 0.0


def parse_height(v: str | None) -> float:
    """`maxheight` → metry (0 = brak limitu / „default” / nieczytelny)."""
    if not v or v in ("default", "none", "below_default"):
        return 0.0
    s = v.strip()
    ft = re.match(r"(\d+)\s*'\s*(?:(\d+)\s*\")?", s)
    if ft:
        return round(int(ft.group(1)) * 0.3048 + int(ft.group(2) or 0) * 0.0254, 2)
    m = _num.search(s)
    if not m:
        return 0.0
    x = float(m.group().replace(",", "."))
    return x if 1.0 <= x <= 10 else 0.0


def _ring_area_m2(lons: list[float], lats: list[float]) -> float:
    if len(lons) < 4:
        return 0.0
    lat0 = math.radians(sum(lats) / len(lats))
    kx, ky = 111_320.0 * math.cos(lat0), 110_540.0
    s = 0.0
    for i in range(len(lons) - 1):
        s += (lons[i] * kx) * (lats[i + 1] * ky) - (lons[i + 1] * kx) * (lats[i] * ky)
    return abs(s) / 2.0


def _collect(pbf: Path):
    import osmium

    class H(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.ids, self.lon, self.lat = array("q"), array("f"), array("f")
            self.start = array("q", [0])
            self.cls, self.oneway, self.flags = array("B"), array("b"), array("B")
            self.mw, self.mh, self.name = array("f"), array("f"), array("i")
            self.names: dict[str, int] = {}
            self.poi: list[dict] = []

        def _name(self, t) -> int:
            nm, ref = t.get("name"), t.get("ref")
            s = f"{nm} ({ref})" if nm and ref else (nm or ref or "")
            if not s:
                return -1
            k = self.names.get(s)
            if k is None:
                k = self.names[s] = len(self.names)
            return k

        def _poi_way(self, w, t):
            kind = None
            if t.get("amenity") == "parking" and t.get("parking") not in ("underground", "multi-storey", "rooftop"):
                kind, label = "parking", "parking"
            else:
                for (k, v), lab in SHELTER.items():
                    if t.get(k) == v:
                        kind, label = "zbiorka", lab
                        break
            if not kind or len(w.nodes) < 4 or w.nodes[0].ref != w.nodes[-1].ref:
                return
            try:
                lons = [n.location.lon for n in w.nodes]
                lats = [n.location.lat for n in w.nodes]
            except osmium.InvalidLocationError:
                return
            self.poi.append({"id": w.id, "kind": kind, "label": label, "name": t.get("name"),
                             "lon": sum(lons[:-1]) / (len(lons) - 1), "lat": sum(lats[:-1]) / (len(lats) - 1),
                             "area_m2": round(_ring_area_m2(lons, lats), 1)})

        def node(self, n):
            t = n.tags
            if not t:
                return
            for (k, v), lab in SHELTER.items():
                if t.get(k) == v:
                    self.poi.append({"id": -n.id, "kind": "zbiorka", "label": lab, "name": t.get("name"),
                                     "lon": n.location.lon, "lat": n.location.lat, "area_m2": 0.0})
                    return

        def way(self, w):
            t = w.tags
            hw = t.get("highway")
            if hw not in SPEED:
                if "amenity" in t or "leisure" in t or "building" in t:
                    self._poi_way(w, t)
                return
            if hw == "service" and t.get("service") in SKIP_SERVICE:
                return
            if t.get("area") == "yes" or t.get("access") == "no" and hw in ("track", "service") or len(w.nodes) < 2:
                return
            try:
                pts = [(n.ref, n.location.lon, n.location.lat) for n in w.nodes]
            except osmium.InvalidLocationError:
                return
            ow = t.get("oneway")
            oneway = (1 if ow in ("yes", "1", "true") or hw in ("motorway", "motorway_link")
                      or t.get("junction") in ("roundabout", "circular") else -1 if ow == "-1" else 0)
            f = 0
            if t.get("bridge") not in (None, "no"):
                f |= F_BRIDGE
            if t.get("tunnel") not in (None, "no"):
                f |= F_TUNNEL
            if t.get("ford") not in (None, "no"):
                f |= F_FORD
            if t.get("access") in ("no", "private") or t.get("motor_vehicle") in ("no", "private") \
                    or t.get("motorcar") in ("no", "private"):
                f |= F_ACCESS
            if t.get("surface") in UNPAVED or hw == "track" and t.get("tracktype") not in ("grade1",):
                f |= F_UNPAVED
            for r, x, y in pts:
                self.ids.append(r)
                self.lon.append(x)
                self.lat.append(y)
            self.start.append(len(self.ids))
            self.cls.append(CLS[hw])
            self.oneway.append(oneway)
            self.flags.append(f)
            self.mw.append(parse_weight(t.get("maxweight") or t.get("maxweight:hgv")))
            self.mh.append(parse_height(t.get("maxheight") or t.get("maxheight:physical")))
            self.name.append(self._name(t))

    h = H()
    log.info("graf: przebieg po %s", pbf)
    h.apply_file(str(pbf), locations=True, idx="flex_mem")
    return h


def _hav(lon1, lat1, lon2, lat2):
    p = np.pi / 180
    a = np.sin((lat2 - lat1) * p / 2) ** 2 + np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2
    return 2 * EARTH_R * np.arcsin(np.sqrt(np.minimum(a, 1.0)))


def assemble(ids, lon, lat, start, way: dict, names: list[str]) -> dict:
    """Z ciągłych tablic punktów dróg (`start` = offsety dróg) buduje graf: węzły, krawędzie, geometria.

    Funkcja czysta (numpy) — używana przy budowie z PBF i w testach na grafach syntetycznych."""
    ids = np.asarray(ids, np.int64)
    lon = np.asarray(lon, np.float32)
    lat = np.asarray(lat, np.float32)
    start = np.asarray(start, np.int64)
    nw = len(start) - 1
    lens = np.diff(start)
    uniq, inv, cnt = np.unique(ids, return_inverse=True, return_counts=True)
    split = cnt[inv] >= 2
    split[start[:-1]] = True
    split[start[1:] - 1] = True
    way_of = np.repeat(np.arange(nw, dtype=np.int32), lens)
    # odległość od początku drogi w każdym punkcie (float32 wystarcza w obrębie jednej drogi)
    seg = _hav(lon[:-1].astype(np.float64), lat[:-1].astype(np.float64), lon[1:].astype(np.float64), lat[1:].astype(np.float64))
    seg[start[1:-1] - 1] = 0.0           # przejście między drogami nie jest odcinkiem
    cs = np.concatenate([[0.0], np.cumsum(seg)])
    vdist = (cs - cs[start[:-1]][way_of]).astype(np.float32)
    sp = np.flatnonzero(split)
    same = way_of[sp[:-1]] == way_of[sp[1:]]
    ga, gb = sp[:-1][same], sp[1:][same]
    # numeracja węzłów grafu: unikalne punkty OSM na pozycjach podziału
    node_of_u = np.full(len(uniq), -1, np.int64)
    jn = np.unique(inv[sp])
    node_of_u[jn] = np.arange(len(jn))
    first_pos = np.zeros(len(uniq), np.int64)
    first_pos[inv[::-1]] = np.arange(len(ids))[::-1]
    nodes_lon, nodes_lat = lon[first_pos[jn]], lat[first_pos[jn]]
    eu, ev = node_of_u[inv[ga]], node_of_u[inv[gb]]
    ew = way_of[ga]
    elen = (vdist[gb] - vdist[ga]).astype(np.float32)
    keep = eu != ev
    ga, gb, eu, ev, ew, elen = ga[keep], gb[keep], eu[keep], ev[keep], ew[keep], elen[keep]
    return {
        "node_lon": nodes_lon, "node_lat": nodes_lat, "node_osm": uniq[jn],
        "e_u": eu.astype(np.int32), "e_v": ev.astype(np.int32), "e_way": ew.astype(np.int32),
        "e_len": np.maximum(elen, 0.5), "e_ga": ga.astype(np.int64), "e_gb": gb.astype(np.int64),
        "g_lon": lon, "g_lat": lat, "g_dist": vdist,
        "w_cls": np.asarray(way["cls"], np.uint8), "w_oneway": np.asarray(way["oneway"], np.int8),
        "w_flags": np.asarray(way["flags"], np.uint8), "w_mw": np.asarray(way["mw"], np.float32),
        "w_mh": np.asarray(way["mh"], np.float32), "w_name": np.asarray(way["name"], np.int32),
        "names": np.asarray(json.dumps(names, ensure_ascii=False)),
        "classes": np.asarray(json.dumps(CLASSES)), "speed": np.asarray([SPEED[c] for c in CLASSES], np.float32),
    }


def save(g: dict, path: Path, compress: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    (np.savez_compressed if compress else np.savez)(path, **g)


def build(pbf: Path | None = None) -> dict:
    import pandas as pd
    pbf = pbf or DATA_DIR / "raw" / "osm" / "poland-latest.osm.pbf"
    h = _collect(pbf)
    names = [None] * len(h.names)
    for s, k in h.names.items():
        names[k] = s
    log.info("graf: %d dróg, %d punktów — składanie", len(h.cls), len(h.ids))
    g = assemble(np.frombuffer(h.ids, np.int64), np.frombuffer(h.lon, np.float32), np.frombuffer(h.lat, np.float32),
                 np.frombuffer(h.start, np.int64),
                 {"cls": h.cls, "oneway": h.oneway, "flags": h.flags, "mw": h.mw, "mh": h.mh, "name": h.name}, names)
    save(g, GRAPH_PATH)
    poi = pd.DataFrame(h.poi).drop_duplicates("id") if h.poi else pd.DataFrame(
        columns=["id", "kind", "label", "name", "lon", "lat", "area_m2"])
    poi.to_parquet(POI_PATH)
    out = {"nodes": int(len(g["node_lon"])), "edges": int(len(g["e_u"])), "points": int(len(g["g_lon"])),
           "ways": int(len(g["w_cls"])), "poi": int(len(poi)), "MB": round(GRAPH_PATH.stat().st_size / 1e6)}
    log.info("graf: %s", out)
    return out


def load(path: Path = GRAPH_PATH) -> dict:
    z = np.load(path, allow_pickle=False)
    return {k: z[k] for k in z.files}


def subgraph(g: dict, bbox: tuple[float, float, float, float] | None, node_mask: np.ndarray | None = None,
             drop_classes: tuple[str, ...] = ()) -> dict:
    """Wycinek grafu w prostokącie (lon0, lat0, lon1, lat1) albo wg maski węzłów (np. województwo z buforem):
    krawędzie z oboma końcami w środku, bez klas `drop_classes`, geometria przepisana. Przy masce / pominiętych klasach
    zostają tylko węzły użyte przez krawędzie."""
    if node_mask is not None:
        nin = np.asarray(node_mask, bool)
        bbox = (float(g["node_lon"][nin].min()), float(g["node_lat"][nin].min()),
                float(g["node_lon"][nin].max()), float(g["node_lat"][nin].max())) if nin.any() else (0.0, 0.0, 0.0, 0.0)
    else:
        x0, y0, x1, y1 = bbox
        nin = (g["node_lon"] >= x0) & (g["node_lon"] <= x1) & (g["node_lat"] >= y0) & (g["node_lat"] <= y1)
    ek = nin[g["e_u"]] & nin[g["e_v"]]
    if drop_classes:
        cls = g["classes"] if isinstance(g["classes"], list) else json.loads(str(g["classes"]))
        bad = np.isin(np.arange(len(cls)), [i for i, c in enumerate(cls) if c in drop_classes])
        ek &= ~bad[g["w_cls"][g["e_way"]]]
    if node_mask is not None or drop_classes:
        nin = np.zeros(len(nin), bool)
        nin[g["e_u"][ek]] = True
        nin[g["e_v"][ek]] = True
    nodes = np.flatnonzero(nin)
    remap = np.full(len(nin), -1, np.int64)
    remap[nodes] = np.arange(len(nodes))
    ga, gb = g["e_ga"][ek], g["e_gb"][ek]
    seg_len = gb - ga + 1
    new_ga = np.concatenate([[0], np.cumsum(seg_len)[:-1]]) if len(seg_len) else np.zeros(0, np.int64)
    idx = np.concatenate([np.arange(a, b + 1) for a, b in zip(ga, gb)]) if len(ga) else np.zeros(0, np.int64)
    ways = np.unique(g["e_way"][ek])
    wmap = np.full(len(g["w_cls"]), -1, np.int64)
    wmap[ways] = np.arange(len(ways))
    names_all = json.loads(str(g["names"]))
    wn = g["w_name"][ways]
    used = np.unique(wn[wn >= 0])
    nmap = {int(o): i for i, o in enumerate(used)}
    return {
        "node_lon": g["node_lon"][nodes], "node_lat": g["node_lat"][nodes], "node_osm": g["node_osm"][nodes],
        "e_u": remap[g["e_u"][ek]].astype(np.int32), "e_v": remap[g["e_v"][ek]].astype(np.int32),
        "e_way": wmap[g["e_way"][ek]].astype(np.int32), "e_len": g["e_len"][ek],
        "e_ga": new_ga.astype(np.int64), "e_gb": (new_ga + seg_len - 1).astype(np.int64),
        "g_lon": g["g_lon"][idx], "g_lat": g["g_lat"][idx], "g_dist": g["g_dist"][idx],
        "w_cls": g["w_cls"][ways], "w_oneway": g["w_oneway"][ways], "w_flags": g["w_flags"][ways],
        "w_mw": g["w_mw"][ways], "w_mh": g["w_mh"][ways],
        "w_name": np.array([nmap.get(int(x), -1) for x in wn], np.int32),
        "names": np.asarray(json.dumps([names_all[i] for i in used], ensure_ascii=False)),
        "classes": g["classes"], "speed": g["speed"], "bbox": np.asarray(bbox, np.float64),
    }


def export_region(name: str, bbox: tuple[float, float, float, float], g: dict | None = None,
                  out_dir: Path | None = None) -> Path:
    import pandas as pd
    g = g or load()
    sub = subgraph(g, bbox)
    out_dir = out_dir or ROADS_DIR / "regions"
    path = out_dir / f"{name}.npz"
    save(sub, path, compress=True)
    if POI_PATH.exists():
        p = pd.read_parquet(POI_PATH)
        x0, y0, x1, y1 = bbox
        p[(p.lon >= x0) & (p.lon <= x1) & (p.lat >= y0) & (p.lat <= y1)].to_parquet(out_dir / f"{name}.poi.parquet")
    log.info("wycinek %s: %d węzłów, %d krawędzi, %.1f MB", name, len(sub["node_lon"]), len(sub["e_u"]),
             path.stat().st_size / 1e6)
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "build":
        print(build())
    elif cmd == "region":
        nm, *bb = sys.argv[2:]
        print(export_region(nm, tuple(float(x) for x in bb)))
