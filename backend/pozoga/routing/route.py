"""Trasowanie na grafie węzłowym: dociąganie punktu do drogi, najkrótsza trasa (Dijkstra, scipy), alternatywy.

Graf skierowany w CSR: jedna pozycja na parę (z, do) — najszybsza z równoległych krawędzi; `entry → krawędź, kierunek`
pozwala odtworzyć geometrię. Koszt = czas przejazdu [s] wg klasy drogi i profilu pojazdu; zamknięcia i kary
(`closures.Closures`) nakładane na kopię wag bez przebudowy grafu.

Punkt startu / celu nie musi leżeć na węźle: dociągamy go do najbliższego punktu geometrii drogi i liczymy częściowy
przejazd do obu końców krawędzi (z poszanowaniem jednokierunkowości).
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from . import graph as G
from .profiles import Profile, get as get_profile

log = logging.getLogger(__name__)

INF = np.inf
_KX = 111_320.0
_KY = 110_540.0


@dataclass
class Snap:
    lon: float
    lat: float
    edge: int
    pos: int           # odcinek geometrii [pos, pos+1], na który rzutowano punkt
    plon: float        # rzut punktu na drogę
    plat: float
    d_u: float         # metry od początku krawędzi (węzeł u) do punktu
    d_v: float         # metry do końca krawędzi (węzeł v)
    dist_m: float      # odległość punktu od drogi


class Router:
    def __init__(self, g: dict, name: str = "graf"):
        self.g, self.name = g, name
        self.n = len(g["node_lon"])
        self.names = json.loads(str(g["names"]))
        self.classes = json.loads(str(g["classes"]))
        self.speed = np.asarray(g["speed"], np.float64)
        eu, ev, ew = g["e_u"].astype(np.int64), g["e_v"].astype(np.int64), g["e_way"].astype(np.int64)
        ow = g["w_oneway"][ew]
        fwd, bwd = ow != -1, ow != 1
        src = np.concatenate([eu[fwd], ev[bwd]])
        dst = np.concatenate([ev[fwd], eu[bwd]])
        edge = np.concatenate([np.flatnonzero(fwd), np.flatnonzero(bwd)])
        dirn = np.concatenate([np.ones(fwd.sum(), np.int8), -np.ones(bwd.sum(), np.int8)])
        t = self._base_time(edge)
        order = np.lexsort((t, dst, src))
        src, dst, edge, dirn = src[order], dst[order], edge[order], dirn[order]
        first = np.ones(len(src), bool)
        first[1:] = (src[1:] != src[:-1]) | (dst[1:] != dst[:-1])
        self.src, self.dst = src[first], dst[first]
        self.edge, self.dirn = edge[first], dirn[first]
        self.indptr = np.concatenate([[0], np.cumsum(np.bincount(self.src, minlength=self.n))])
        self.bbox = (float(g["node_lon"].min()), float(g["node_lat"].min()),
                     float(g["node_lon"].max()), float(g["node_lat"].max())) if self.n else (0, 0, 0, 0)
        self._lat0 = math.radians((self.bbox[1] + self.bbox[3]) / 2)
        self._kd = None
        self._wcache: dict[str, np.ndarray] = {}

    # ------------------------------------------------------------------ wagi
    def _base_time(self, edge: np.ndarray, prof: Profile | None = None) -> np.ndarray:
        g = self.g
        w = g["e_way"][edge]
        v = self.speed[g["w_cls"][w]] / 3.6
        t = g["e_len"][edge] / v
        if prof is None:
            return t
        fl = g["w_flags"][w]
        t = t * prof.speed_mult
        t = np.where(fl & G.F_UNPAVED, t * prof.unpaved_mult, t)
        t = np.where(fl & G.F_ACCESS, t * 1.5 + 30, t)              # dostęp ograniczony: kara, nie zakaz
        mw, mh = g["w_mw"][w], g["w_mh"][w]
        bad = ((mw > 0) & (mw < prof.mass_t)) | ((mh > 0) & (mh < prof.height_m))
        if not prof.ford_ok:
            bad |= (fl & G.F_FORD) > 0
        return np.where(bad, INF, t)

    def weights(self, profile: str | None = None) -> np.ndarray:
        prof = get_profile(profile)
        w = self._wcache.get(prof.id)
        if w is None:
            w = self._wcache[prof.id] = self._base_time(self.edge, prof).astype(np.float64)
        return w

    def matrix(self, w: np.ndarray, reverse: bool = False):
        ok = np.isfinite(w)
        if ok.all():
            m = csr_matrix((w, self.dst, self.indptr), shape=(self.n, self.n))
        else:   # wycięcie krawędzi zakazanych (inf w scipy bywa traktowane jak brak krawędzi, ale wolimy jawnie)
            m = csr_matrix((w[ok], (self.src[ok], self.dst[ok])), shape=(self.n, self.n))
        return m.T.tocsr() if reverse else m

    # ------------------------------------------------------------------ dociąganie
    def _xy(self, lon, lat):
        return np.c_[np.asarray(lon, np.float64) * _KX * math.cos(self._lat0), np.asarray(lat, np.float64) * _KY]

    def snap(self, lon: float, lat: float, w: np.ndarray | None = None, k: int = 16) -> Snap | None:
        """Najbliższy punkt drogi (wierzchołek geometrii) — z pominięciem dróg całkiem zakazanych w `w`."""
        from scipy.spatial import cKDTree
        g = self.g
        if self._kd is None:
            self._kd = cKDTree(self._xy(g["g_lon"], g["g_lat"]))
        if not len(g["e_ga"]):
            return None
        d, idx = self._kd.query(self._xy([lon], [lat])[0], k=min(k, len(g["g_lon"])))
        d, idx = np.atleast_1d(d), np.atleast_1d(idx)
        usable = None
        if w is not None:
            usable = np.zeros(len(g["e_u"]), bool)
            usable[self.edge[np.isfinite(w)]] = True
        P = self._xy([lon], [lat])[0]
        best = None
        for p in idx:
            e = int(np.searchsorted(g["e_ga"], p, side="right") - 1)
            if e < 0 or p > g["e_gb"][e]:
                continue
            if usable is not None and not usable[e]:
                continue
            ga, gb = int(g["e_ga"][e]), int(g["e_gb"][e])
            # rzut na sąsiednie odcinki geometrii; p może być też początkiem kolejnej krawędzi (wspólny węzeł)
            for q in (p - 1, p):
                if q < ga or q + 1 > gb:
                    continue
                A, B = self._xy(g["g_lon"][q:q + 2], g["g_lat"][q:q + 2])
                ab = B - A
                L2 = float(ab @ ab)
                t = 0.0 if L2 == 0 else min(1.0, max(0.0, float((P - A) @ ab) / L2))
                X = A + t * ab
                dd = float(np.hypot(*(P - X)))
                if best is None or dd < best[0]:
                    seg = float(g["g_dist"][q + 1] - g["g_dist"][q])
                    du = float(g["g_dist"][q] - g["g_dist"][ga]) + t * seg
                    ln = float(g["g_dist"][gb] - g["g_dist"][ga])
                    plon = float(g["g_lon"][q] + t * (g["g_lon"][q + 1] - g["g_lon"][q]))
                    plat = float(g["g_lat"][q] + t * (g["g_lat"][q + 1] - g["g_lat"][q]))
                    best = (dd, Snap(lon, lat, e, q, plon, plat, max(du, 0.0), max(ln - du, 0.0), dd))
        return best[1] if best else None

    def _edge_speed(self, e: int, prof: Profile) -> float:
        g = self.g
        w = g["e_way"][e]
        v = self.speed[g["w_cls"][w]] / 3.6 / prof.speed_mult
        if g["w_flags"][w] & G.F_UNPAVED:
            v /= prof.unpaved_mult
        return v

    def _oneway(self, e: int) -> int:
        return int(self.g["w_oneway"][self.g["e_way"][e]])

    def _seeds_from(self, s: Snap, prof: Profile) -> list[tuple[int, float]]:
        v = self._edge_speed(s.edge, prof)
        ow = self._oneway(s.edge)
        out = []
        if ow != -1:
            out.append((int(self.g["e_v"][s.edge]), s.d_v / v))
        if ow != 1:
            out.append((int(self.g["e_u"][s.edge]), s.d_u / v))
        return out

    def _seeds_to(self, s: Snap, prof: Profile) -> list[tuple[int, float]]:
        v = self._edge_speed(s.edge, prof)
        ow = self._oneway(s.edge)
        out = []
        if ow != -1:      # wjazd od u w kierunku v
            out.append((int(self.g["e_u"][s.edge]), s.d_u / v))
        if ow != 1:
            out.append((int(self.g["e_v"][s.edge]), s.d_v / v))
        return out

    # ------------------------------------------------------------------ najkrótsze ścieżki
    def sssp(self, w: np.ndarray, seeds: list[tuple[int, float]], reverse: bool = False, limit: float = INF):
        """Dijkstra z kilku węzłów z kosztem początkowym. Zwraca (czas, poprzednik, numer ziarna) dla wszystkich węzłów."""
        m = self.matrix(w, reverse)
        nodes = [s for s, _ in seeds]
        dist, pred = dijkstra(m, directed=True, indices=nodes, return_predecessors=True, limit=limit)
        dist = np.atleast_2d(dist) + np.array([c for _, c in seeds])[:, None]
        best = np.argmin(dist, axis=0)
        d = dist[best, np.arange(self.n)]
        return d, np.atleast_2d(pred), best

    def sssp_min(self, w: np.ndarray, nodes: list[int], reverse: bool = False, limit: float = INF):
        """Dijkstra z wielu węzłów naraz (koszt początkowy 0): czas, poprzednik i węzeł-źródło dla każdego węzła."""
        m = self.matrix(w, reverse)
        nodes = sorted(set(int(x) for x in nodes))
        dist, pred, src = dijkstra(m, directed=True, indices=nodes, return_predecessors=True, min_only=True, limit=limit)
        return dist, pred, src

    def path_from(self, n0: int, pred: np.ndarray) -> list[int]:
        path = [int(n0)]
        while pred[path[-1]] >= 0:
            path.append(int(pred[path[-1]]))
        return path

    def _entry(self, a: int, b: int, w: np.ndarray) -> int:
        lo, hi = self.indptr[a], self.indptr[a + 1]
        cand = lo + np.flatnonzero(self.dst[lo:hi] == b)
        cand = cand[np.isfinite(w[cand])] if len(cand) > 1 else cand
        return int(cand[0])

    def _edge_coords(self, e: int, d: int, p0: int | None = None, p1: int | None = None) -> np.ndarray:
        g = self.g
        a, b = g["e_ga"][e], g["e_gb"][e]
        a = a if p0 is None else p0
        b = b if p1 is None else p1
        c = np.c_[g["g_lon"][a:b + 1], g["g_lat"][a:b + 1]].astype(np.float64)
        return c if d > 0 else c[::-1]

    def _partial(self, s: Snap, toward: str) -> np.ndarray:
        """Geometria od rzutu punktu do węzła (`toward`='u'/'v') albo od węzła do rzutu ('from_u'/'from_v')."""
        g = self.g
        e = s.edge
        ga, gb = int(g["e_ga"][e]), int(g["e_gb"][e])
        P = np.array([[s.plon, s.plat]])
        xy = lambda a, b: np.c_[g["g_lon"][a:b + 1], g["g_lat"][a:b + 1]].astype(np.float64)  # noqa: E731
        if toward == "v":
            return np.r_[P, xy(s.pos + 1, gb)]
        if toward == "u":
            return np.r_[P, xy(ga, s.pos)[::-1]]
        if toward == "from_u":
            return np.r_[xy(ga, s.pos), P]
        return np.r_[xy(s.pos + 1, gb)[::-1], P]

    def route(self, a: tuple[float, float], b: tuple[float, float], profile: str | None = None,
              w: np.ndarray | None = None, limit_s: float | None = None) -> dict | None:
        prof = get_profile(profile)
        w = self.weights(prof.id) if w is None else w
        sa, sb = self.snap(*a, w=w), self.snap(*b, w=w)
        if not sa or not sb:
            return None
        if sa.edge == sb.edge:      # na tej samej krawędzi — przejazd wprost, jeśli kierunek pozwala
            ow, fwd = self._oneway(sa.edge), sb.d_u >= sa.d_u
            if (fwd and ow != -1) or (not fwd and ow != 1):
                v = self._edge_speed(sa.edge, prof)
                lo, hi = (sa, sb) if fwd else (sb, sa)
                g = self.g
                mid = np.c_[g["g_lon"][lo.pos + 1:hi.pos + 1], g["g_lat"][lo.pos + 1:hi.pos + 1]].astype(np.float64)
                coords = np.r_[[[lo.plon, lo.plat]], mid, [[hi.plon, hi.plat]]]
                if not fwd:
                    coords = coords[::-1]
                ln = abs(sb.d_u - sa.d_u)
                return self._result([(sa.edge, 1 if fwd else -1, ln, -1)], [coords], ln / v, prof, sa, sb, w)
        seeds = self._seeds_from(sa, prof)
        if not seeds:
            return None
        straight = _hav_m(a, b)
        limit = limit_s or max(1800.0, straight / 6.0 * 2.0)
        dist, pred, best = self.sssp(w, seeds, limit=limit)
        ends = [(n, dist[n] + c) for n, c in self._seeds_to(sb, prof)]
        n_end, total = min(ends, key=lambda x: x[1])
        if not math.isfinite(total):
            return None
        # ścieżka węzłów od ziarna do n_end
        path = [n_end]
        pr = pred[best[n_end]]
        while pr[path[-1]] >= 0:
            path.append(int(pr[path[-1]]))
        path.reverse()
        return self._build(sa, sb, path, float(total), prof, w)

    def _build(self, sa: Snap, sb: Snap, path: list[int], total: float, prof: Profile, w: np.ndarray) -> dict:
        legs: list[tuple[int, int, float, int]] = []
        parts: list[np.ndarray] = []
        g = self.g
        if path[0] == g["e_v"][sa.edge]:          # odcinek startowy: od rzutu punktu do pierwszego węzła
            parts.append(self._partial(sa, "v")); legs.append((sa.edge, 1, sa.d_v, -1))
        else:
            parts.append(self._partial(sa, "u")); legs.append((sa.edge, -1, sa.d_u, -1))
        for x, y in zip(path[:-1], path[1:]):
            en = self._entry(x, y, w)
            e, d = int(self.edge[en]), int(self.dirn[en])
            parts.append(self._edge_coords(e, d)); legs.append((e, d, float(g["e_len"][e]), en))
        if path[-1] == g["e_u"][sb.edge]:
            parts.append(self._partial(sb, "from_u")); legs.append((sb.edge, 1, sb.d_u, -1))
        else:
            parts.append(self._partial(sb, "from_v")); legs.append((sb.edge, -1, sb.d_v, -1))
        res = self._result(legs, parts, total, prof, sa, sb, w)
        res["nodes"] = path
        return res

    def to_target(self, origins: list[tuple[float, float]], b: tuple[float, float], profile: str | None = None,
                  w: np.ndarray | None = None, limit_s: float | None = None) -> list[dict | None]:
        """Trasy z wielu punktów do jednego celu jednym przebiegiem Dijkstry na grafie odwróconym (dojazd sił)."""
        prof = get_profile(profile)
        w = self.weights(prof.id) if w is None else w
        sb = self.snap(*b, w=w)
        if not sb or not origins:
            return [None] * len(origins)
        far = max(_hav_m(o, b) for o in origins)
        limit = limit_s or max(1800.0, far / 6.0 * 2.0)
        dist, pred, best = self.sssp(w, self._seeds_to(sb, prof), reverse=True, limit=limit)
        out: list[dict | None] = []
        for o in origins:
            sa = self.snap(*o, w=w)
            if not sa:
                out.append(None)
                continue
            if sa.edge == sb.edge:
                out.append(self.route(o, b, prof.id, w))
                continue
            starts = [(n, c + dist[n]) for n, c in self._seeds_from(sa, prof)]
            if not starts:
                out.append(None)
                continue
            n0, total = min(starts, key=lambda x: x[1])
            if not math.isfinite(total):
                out.append(None)
                continue
            path = [n0]
            pr = pred[best[n0]]
            while pr[path[-1]] >= 0:
                path.append(int(pr[path[-1]]))
            out.append(self._build(sa, sb, path, float(total), prof, w))
        return out

    def _result(self, legs, parts, total, prof, sa, sb, w) -> dict:
        g = self.g
        coords = np.concatenate([p for p in parts if len(p)]) if parts else np.zeros((0, 2))
        keep = np.ones(len(coords), bool)
        keep[1:] = np.any(np.abs(np.diff(coords, axis=0)) > 1e-9, axis=1)
        coords = coords[keep]
        length = sum(l for _, _, l, _ in legs)
        streets: list[dict] = []
        warn: dict[str, dict] = {}
        for e, _, l, _ in legs:
            wy = g["e_way"][e]
            nm = self.names[g["w_name"][wy]] if g["w_name"][wy] >= 0 else _cls_pl(self.classes[g["w_cls"][wy]])
            if nm.isdigit():
                nm = f"droga nr {nm}"
            if streets and streets[-1]["name"] == nm:
                streets[-1]["m"] += l
            else:
                streets.append({"name": nm, "m": l, "named": bool(g["w_name"][wy] >= 0)})
            fl = int(g["w_flags"][wy])
            mw, mh = float(g["w_mw"][wy]), float(g["w_mh"][wy])
            if fl & G.F_FORD:
                warn.setdefault("bród", {"kind": "bród", "text": "bród na trasie — sprawdź stan wody"})
            if fl & G.F_BRIDGE and (mw or mh):
                k = f"most {mw:g} t" if mw else f"most {mh:g} m"
                warn.setdefault(k, {"kind": "most", "text": f"most z limitem {'%g t' % mw if mw else ''}"
                                    f"{' / ' if mw and mh else ''}{'%g m' % mh if mh else ''} (profil {prof.mass_t:g} t, {prof.height_m:g} m)"})
            if fl & G.F_UNPAVED and l > 300:
                warn.setdefault("gruntowa", {"kind": "gruntowa", "text": "odcinki drogi gruntowej / leśnej"})
            if fl & G.F_ACCESS and l > 50:
                warn.setdefault("dostęp", {"kind": "dostęp", "text": "droga z ograniczonym dostępem (brama, szlaban?)"})
        merged: list[dict] = []
        for s in streets:
            if s["m"] < 30 and len(streets) > 3:
                continue
            if merged and merged[-1]["name"] == s["name"]:
                merged[-1]["m"] += s["m"]
            else:
                merged.append(dict(s))
        streets = merged
        return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": np.round(coords, 6).tolist()},
                "properties": {"time_s": round(total, 1), "length_m": round(length, 1), "profile": prof.id,
                               "profile_label": prof.label,
                               "streets": [{"name": s["name"], "m": round(s["m"]), "named": s.get("named", True)} for s in streets],
                               "warnings": list(warn.values()), "snap_m": [round(sa.dist_m), round(sb.dist_m)]},
                "edges": [e for e, _, _, _ in legs], "_legs": legs}

    def alternatives(self, a, b, profile: str | None = None, w: np.ndarray | None = None, n: int = 2,
                     best: dict | None = None) -> list[dict]:
        """Trasy alternatywne: kara ×1,6 na krawędzie poprzednich tras; przyjęta, gdy wspólne < 80% długości i czas ≤ 1,6×."""
        prof = get_profile(profile)
        w0 = self.weights(prof.id) if w is None else w
        best = best or self.route(a, b, prof.id, w0)
        if not best:
            return []
        out, used = [best], set(best["edges"])
        wk = w0.copy()
        for _ in range(n * 2):
            if len(out) > n:
                break
            wk[np.isin(self.edge, list(used))] *= 1.6
            r = self.route(a, b, prof.id, wk)
            if not r:
                break
            # rzeczywisty czas wg niekaranych wag
            shared = sum(float(self.g["e_len"][e]) for e in r["edges"] if e in used)
            if shared / max(r["properties"]["length_m"], 1) < 0.8:
                real = self.time_of(r, w0, prof)
                if real <= best["properties"]["time_s"] * 1.6:
                    r["properties"]["time_s"] = round(float(real), 1)
                    out.append(r)
            used |= set(r["edges"])
        return out[1:]

    def time_of(self, r: dict, w: np.ndarray, prof: Profile | None = None) -> float:
        """Czas trasy wg wag `w` (np. bez kar alternatyw albo z nowymi zamknięciami); inf, gdy trasa przecina zakaz."""
        prof = prof or get_profile(r["properties"]["profile"])
        t = 0.0
        for e, _, l, en in r["_legs"]:
            t += float(w[en]) if en >= 0 else l / self._edge_speed(e, prof)
        return t

    # ------------------------------------------------------------------ pomocnicze dla zamknięć i analiz
    def nodes_in_bbox(self, x0, y0, x1, y1) -> np.ndarray:
        g = self.g
        return np.flatnonzero((g["node_lon"] >= x0) & (g["node_lon"] <= x1) & (g["node_lat"] >= y0) & (g["node_lat"] <= y1))

    def nodes_in_polygon(self, geom: dict) -> np.ndarray:
        import shapely
        from shapely.geometry import shape
        poly = shape(geom)
        x0, y0, x1, y1 = poly.bounds
        cand = self.nodes_in_bbox(x0, y0, x1, y1)
        if not len(cand):
            return cand
        ok = shapely.contains_xy(poly, self.g["node_lon"][cand].astype(np.float64), self.g["node_lat"][cand].astype(np.float64))
        return cand[ok]

    def entries_touching(self, nodes: np.ndarray) -> np.ndarray:
        if not len(nodes):
            return np.zeros(0, np.int64)
        m = np.zeros(self.n, bool)
        m[nodes] = True
        return np.flatnonzero(m[self.src] | m[self.dst])

    def entries_of_edges(self, edges) -> np.ndarray:
        return np.flatnonzero(np.isin(self.edge, np.asarray(list(edges), np.int64)))

    def node_xy(self, nodes) -> np.ndarray:
        return np.c_[self.g["node_lon"][nodes], self.g["node_lat"][nodes]].astype(np.float64)

    def contains(self, lon: float, lat: float, margin: float = 0.02) -> bool:
        x0, y0, x1, y1 = self.bbox
        return x0 + margin <= lon <= x1 - margin and y0 + margin <= lat <= y1 - margin


def _cls_pl(c: str) -> str:
    if c.endswith("_link"):
        return "łącznik / zjazd"
    return G.CLASS_PL.get(c, c.replace("_", " "))


def _hav_m(a, b) -> float:
    p = math.pi / 180
    s = math.sin((b[1] - a[1]) * p / 2) ** 2 + math.cos(a[1] * p) * math.cos(b[1] * p) * math.sin((b[0] - a[0]) * p / 2) ** 2
    return 2 * 6371008.8 * math.asin(min(1.0, math.sqrt(s)))


# ---------------------------------------------------------------------- wybór grafu
def _region_paths() -> list[Path]:
    paths = []
    for d in (G.ROADS_DIR / "regions",):
        if d.exists():
            paths += sorted(d.glob("*.npz"))
    return paths


@lru_cache(maxsize=1)
def _full() -> Router | None:
    if G.GRAPH_PATH.exists():
        log.info("trasowanie: wczytuję graf Polski %s", G.GRAPH_PATH)
        return Router(G.load(G.GRAPH_PATH), "Polska")
    return None


@lru_cache(maxsize=8)
def _region(path: str) -> Router:
    return Router(G.load(Path(path)), Path(path).stem)


def available() -> bool:
    return G.GRAPH_PATH.exists() or bool(_region_paths())


def router_for(*pts: tuple[float, float]) -> Router | None:
    """Graf obejmujący wszystkie punkty: najpierw wycinki regionalne (szybkie), potem graf Polski."""
    for p in _region_paths():
        try:
            bb = json.loads(p.with_suffix(".bbox.json").read_text()) if p.with_suffix(".bbox.json").exists() else None
        except ValueError:
            bb = None
        if bb is None:
            z = np.load(p, allow_pickle=False)
            bb = z["bbox"].tolist() if "bbox" in z.files else None
            if bb:
                p.with_suffix(".bbox.json").write_text(json.dumps(bb))
        if bb and all(bb[0] + 0.02 <= x <= bb[2] - 0.02 and bb[1] + 0.02 <= y <= bb[3] - 0.02 for x, y in pts):
            return _region(str(p))
    return _full()
