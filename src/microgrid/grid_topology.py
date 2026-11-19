"""Topologia sieci 110 kV: gałęzie zbudowane z odcinków linii OpenStreetMap.

Odcinki OSM (``way``) rzadko łączą dwie stacje bezpośrednio – zwykle jedna linia składa się z wielu
odcinków o wspólnych końcach, a kable wielotorowe rozgałęziają się poza stacjami. Punkty, w których
spotykają się co najmniej trzy odcinki, stają się węzłami sieci („rozgałęzienie 110 kV nr …”), a łańcuchy
odcinków między stacjami i rozgałęzieniami – gałęziami. Ślepe końce (np. linie wychodzące poza obszar)
są pomijane. Brak połączeń zastępczych: stacja bez linii w danych OSM zostaje poza siecią.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from .config import SiteConfig
from .grid_osm import PowerData, Substation

_LAT0 = 50.05  # szerokość odniesienia rzutu równoodległościowego
JUNCTION_PREFIX = "rozgałęzienie 110 kV nr "


@dataclass(frozen=True)
class Branch:
    a: str                                # stacja albo rozgałęzienie początkowe
    b: str                                # stacja albo rozgałęzienie końcowe
    length_km: float
    cable: bool
    circuits: int
    coords: tuple[tuple[float, float], ...]  # (lat, lon), w kierunku a → b


def is_junction(name: str) -> bool:
    """Czy węzeł gałęzi jest rozgałęzieniem linii (a nie stacją)."""
    return name.startswith(JUNCTION_PREFIX)


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Odległość [km] między punktami (lat, lon) – rzut równoodległościowy przy 50,05° N."""
    dy = (b[0] - a[0]) * 111.195
    dx = (b[1] - a[1]) * 111.195 * math.cos(math.radians(_LAT0))
    return math.hypot(dx, dy)


def _path_km(coords) -> float:
    return sum(km(p, q) for p, q in zip(coords, coords[1:]))


def _key(p: tuple[float, float]) -> tuple[float, float]:
    return (round(p[0], 5), round(p[1], 5))


def hv_branches(data: PowerData, snap_km: float = 0.4) -> list[Branch]:
    """Lista gałęzi (kopia z pamięci podręcznej – dane OSM są niezmienne)."""
    return list(_hv_branches(data, snap_km))


@lru_cache(maxsize=8)
def _hv_branches(data: PowerData, snap_km: float) -> tuple[Branch, ...]:
    """Gałęzie 110 kV między stacjami i rozgałęzieniami (linie 220/400 kV pomijane).

    Końce odcinków w promieniu ``snap_km`` od stacji należą do stacji. Punkt niebędący stacją, w którym
    spotykają się ≥ 3 odcinki, jest rozgałęzieniem; łańcuchy przez punkty o stopniu 2 są sklejane w jedną
    gałąź. Rozgałęzienia prowadzące tylko do ślepych końców są usuwane (iteracyjnie).
    """
    subs = list(data.substations)

    def station_at(p) -> str | None:
        best, best_d = None, snap_km
        for s in subs:
            d = km(p, (s.lat, s.lon))
            if d <= best_d:
                best, best_d = s.name, d
        return best

    # graf: wierzchołek = nazwa stacji (str) lub punkt (tuple); krawędź = odcinek linii
    edges = []  # (u, v, line)
    adj: dict = defaultdict(list)
    cache: dict = {}
    for ln in data.lines:
        if ln.voltage_kv != 110:
            continue
        ends = []
        for p in (ln.coords[0], ln.coords[-1]):
            k = _key(p)
            if k not in cache:
                cache[k] = station_at(k) or k
            ends.append(cache[k])
        u, v = ends
        if u == v:
            continue
        i = len(edges)
        edges.append((u, v, ln))
        adj[u].append((i, v))
        adj[v].append((i, u))

    def anchor(n) -> bool:
        return isinstance(n, str) or len(adj[n]) >= 3

    def oriented(i: int, frm) -> list:
        u, _, ln = edges[i]
        return list(ln.coords) if u == frm else list(reversed(ln.coords))

    used: set[int] = set()
    raw = []  # (a, b, [indeksy odcinków], współrzędne a → b)
    for n in sorted(adj, key=lambda x: (not isinstance(x, str), str(x))):
        if not anchor(n):
            continue
        for i, nxt in adj[n]:
            if i in used:
                continue
            chain, coords, cur, prev = [i], oriented(i, n), nxt, i
            while not anchor(cur) and len(adj[cur]) == 2:
                j, nn = next(t for t in adj[cur] if t[0] != prev)
                chain.append(j)
                coords.extend(oriented(j, cur)[1:])
                prev, cur = j, nn
            used.update(chain)
            if anchor(cur) and cur != n:
                raw.append((n, cur, chain, coords))

    # usuwanie ślepych rozgałęzień (rozgałęzienie z jedną gałęzią nie prowadzi do żadnej stacji)
    while True:
        deg: dict = defaultdict(int)
        for a, b, *_ in raw:
            deg[a] += 1
            deg[b] += 1
        dead = {x for x, d in deg.items() if not isinstance(x, str) and d <= 1}
        if not dead:
            break
        raw = [t for t in raw if t[0] not in dead and t[1] not in dead]

    points = sorted({x for a, b, *_ in raw for x in (a, b) if not isinstance(x, str)})
    name = {p: f"{JUNCTION_PREFIX}{i + 1}" for i, p in enumerate(points)}
    branches = []
    for a, b, chain, coords in raw:
        lines = [edges[j][2] for j in chain]
        branches.append(Branch(
            a=name.get(a, a), b=name.get(b, b), length_km=_path_km(coords),
            cable=all(ln.cable for ln in lines), circuits=max(1, min(ln.circuits for ln in lines)),
            coords=tuple(coords)))
    return tuple(branches)


def deenergized_stations(data: PowerData, out: frozenset[str]) -> frozenset[str]:
    """Stacje bez zasilania przy awarii stacji ``out`` (GPZ lub SE): same wyłączone stacje oraz te, które
    straciły drogę liniami 110 kV do każdej działającej stacji PSE. Wyłączona stacja nie przenosi przepływu
    (cała szyna 110 kV bez napięcia); rozgałęzienia linii są węzłami przelotowymi."""
    return _deenergized(data, frozenset(out))


@lru_cache(maxsize=64)
def _deenergized(data: PowerData, out: frozenset[str]) -> frozenset[str]:
    adj: dict = defaultdict(set)
    for b in hv_branches(data):
        if b.a in out or b.b in out:
            continue
        adj[b.a].add(b.b)
        adj[b.b].add(b.a)
    live = {s.name for s in data.substations if s.kind == "pse" and s.name not in out}
    stack = list(live)
    while stack:
        for n in adj[stack.pop()]:
            if n not in live:
                live.add(n)
                stack.append(n)
    return frozenset(s.name for s in data.substations if s.name not in live)


def island_stations(data: PowerData, out: frozenset[str], root: str) -> frozenset[str]:
    """Stacje wyspy zasilanej ze źródła w stacji ``root`` (np. EC Łęg), gdy po awarii stacji ``out`` część sieci
    110 kV ze źródłem nie ma połączenia z żadną działającą stacją PSE. Pusty zbiór, gdy wyspa nie powstaje
    (źródło w awarii albo nadal połączone z siecią krajową)."""
    out = frozenset(out)
    if root in out or root not in _deenergized(data, out):
        return frozenset()
    adj: dict = defaultdict(set)
    for b in hv_branches(data):
        if b.a in out or b.b in out:
            continue
        adj[b.a].add(b.b)
        adj[b.b].add(b.a)
    seen, stack = {root}, [root]
    while stack:
        for n in adj[stack.pop()]:
            if n not in seen:
                seen.add(n)
                stack.append(n)
    names = {s.name for s in data.substations}
    return frozenset(seen & names)


def site_gpz(site: SiteConfig, data: PowerData) -> Substation:
    """GPZ węzła: ``site.gpz`` po nazwie, inaczej najbliższa stacja ``kind == "gpz"`` o nazwie „GPZ …”
    (stacje trakcyjne, np. Płaszów, Podłęże, nie są GPZ dzielnicowymi)."""
    cands = [s for s in data.substations if s.kind == "gpz" and s.name.startswith("GPZ ")]
    if site.gpz is not None:
        for s in data.substations:
            if s.name == site.gpz:
                return s
        raise KeyError(f"brak stacji {site.gpz!r} w danych OSM")
    return min(cands, key=lambda s: km((site.lat, site.lon), (s.lat, s.lon)))


def nearest_district_gpz(lat: float, lon: float, data: PowerData) -> Substation:
    """Najbliższy GPZ dzielnicowy (kind „gpz”, nazwa „GPZ …”) – np. dla przyłączenia farmy wiatrowej."""
    cands = [s for s in data.substations if s.kind == "gpz" and s.name.startswith("GPZ ")]
    return min(cands, key=lambda s: km((lat, lon), (s.lat, s.lon)))
