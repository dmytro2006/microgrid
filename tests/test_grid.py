"""Testy danych sieci WN z OpenStreetMap."""

from __future__ import annotations

import math

from microgrid.config import ALL_SITES
from microgrid.grid_osm import HVLine, PowerData, Substation, load_power_data, parse_power
from microgrid.grid_topology import hv_branches, km, site_gpz


def _sub(i, name, voltage, lat=50.0, lon=20.0):
    return {"type": "way", "id": i, "center": {"lat": lat, "lon": lon},
            "tags": {"name": name, "voltage": voltage, "operator": "Tauron", "ref": f"R{i}", "power": "substation"}}


def test_parse_power_fixture():
    js = {
        "substations": [
            _sub(1, "Stacja elektroenergetyczna 400/220/110 kV „SE Test”", "400000;220000;110000"),
            _sub(2, "Stacja elektroenergetyczna 110/15 kV „GPZ Test”", "110000;15000"),
            _sub(3, "Rozdzielnia", "110000"),
        _sub(4, 'Stacja elektroenergetyczna 110/15 kV „GPZ Prosty"', "110000;15000"),
        ],
        "lines": [{"type": "way", "id": 10, "tags": {"voltage": "110000;0", "circuits": "2", "power": "line"},
                   "geometry": [{"lat": 50.0, "lon": 20.0}, {"lat": 50.01, "lon": 20.0}, {"lat": 50.02, "lon": 20.01}]}],
    }
    d = parse_power(js)
    assert tuple(s.kind for s in d.substations) == ("pse", "gpz", "hv_only", "gpz")
    assert d.substations[1].name == "GPZ Test"
    assert d.substations[0].voltages_kv == (110, 220, 400)
    assert d.substations[2].name == "Rozdzielnia"
    assert d.substations[3].name == "GPZ Prosty"  # cudzysłów zamykający ASCII
    ln = d.lines[0]
    assert ln.circuits == 2 and len(ln.coords) == 3 and ln.voltage_kv == 110 and not ln.cable


def _len_km(coords):
    return sum(math.hypot((b[0] - a[0]) * 111.2, (b[1] - a[1]) * 111.2 * math.cos(math.radians(a[0])))
               for a, b in zip(coords, coords[1:]))


def test_cache_has_krakow_grid():
    d = load_power_data()
    assert d is not None and len(d.substations) >= 40
    assert sorted(s.name for s in d.substations if s.kind == "pse") == ["SE Lubocza", "SE Skawina", "SE Wanda"]
    names = {s.name for s in d.substations}
    assert {"GPZ AGH", "GPZ Łęg", "GPZ ZTPO"} <= names
    assert sum(_len_km(l.coords) for l in d.lines if l.voltage_kv == 110) > 400


def _fx_sub(name, lat, lon, kind="gpz"):
    return Substation(osm_id=name, name=name, lat=lat, lon=lon, voltages_kv=(110, 15), kind=kind, operator="", ref="")


def test_branches_fixture():
    a, b = _fx_sub("A", 50.0, 20.0), _fx_sub("B", 50.0, 20.07)
    mid = (50.01, 20.035)
    l1 = HVLine("way/1", 110, False, 2, ((50.0, 20.0), mid), "")
    l2 = HVLine("way/2", 110, False, 2, (mid, (50.0, 20.07)), "")
    data = PowerData((a, b), (l1, l2))
    br = hv_branches(data)
    assert len(br) == 1
    exp = km(l1.coords[0], l1.coords[1]) + km(l2.coords[0], l2.coords[1])
    assert abs(br[0].length_km - exp) / exp < 0.01
    assert {br[0].a, br[0].b} == {"A", "B"}


def _components(data):
    parent = {s.name: s.name for s in data.substations}

    def find(x):
        parent.setdefault(x, x)  # rozgałęzienia linii też są węzłami
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for b in hv_branches(data):
        parent[find(b.a)] = find(b.b)
    return find


def test_all_site_gpz_connected_to_pse():
    data = load_power_data()
    find = _components(data)
    pse = {find(s.name) for s in data.substations if s.kind == "pse"}
    for site in ALL_SITES:
        assert find(site_gpz(site, data).name) in pse, site.name


def test_site_gpz_mapping():
    data = load_power_data()
    assert {s.name: site_gpz(s, data).name for s in ALL_SITES} == {
        "AGH / Czarna Wieś": "GPZ AGH", "Nowa Huta – os. Centrum": "GPZ Czyżyny", "Kazimierz": "GPZ Dajwór",
        "Bonarka / Podgórze": "GPZ Bonarka", "Ruczaj / Kampus UJ": "GPZ Kampus",
        "Dworzec Główny": "GPZ Centrum Komunikacyjne", "Czyżyny": "GPZ Wieczysta",
        "Bieżanów-Prokocim": "GPZ Bieżanów", "Prądnik Biały": "GPZ Górka"}


def test_t_junction_becomes_node():
    """Kabel rozgałęziający się poza stacją: trzy gałęzie przez węzeł-rozgałęzienie, żadna nie przepada."""
    from microgrid.grid_topology import is_junction
    a, b, c = _fx_sub("A", 50.0, 20.0), _fx_sub("B", 50.0, 20.10), _fx_sub("C", 50.05, 20.05)
    j = (50.0, 20.05)
    lines = (HVLine("way/1", 110, True, 1, ((50.0, 20.0), j), ""),
             HVLine("way/2", 110, True, 1, (j, (50.0, 20.10)), ""),
             HVLine("way/3", 110, True, 1, (j, (50.025, 20.05), (50.05, 20.05)), ""),
             HVLine("way/4", 110, False, 1, ((50.05, 20.05), (50.08, 20.2)), ""))  # ślepy koniec
    br = hv_branches(PowerData((a, b, c), lines))
    assert len(br) == 3
    ends = [{x.a, x.b} for x in br]
    assert all(len(e & {"A", "B", "C"}) == 1 for e in ends)
    assert all(any(is_junction(n) for n in e) for e in ends)
    for x in br:  # współrzędne biegną od a do b
        start = {"A": (50.0, 20.0), "B": (50.0, 20.10), "C": (50.05, 20.05)}.get(x.a, j)
        assert km(x.coords[0], start) < 1e-6


def test_real_branches_only_and_all_gpz_connected():
    """Bez połączeń zastępczych: każdy GPZ dzielnicowy łączy się z PSE prawdziwymi liniami OSM."""
    data = load_power_data()
    br = hv_branches(data)
    assert all(len(b.coords) > 2 or b.length_km < 2 for b in br)  # brak prostych „łączników” stacja–stacja
    parent: dict = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            x = parent[x]
        return x

    for b in br:
        parent[find(b.a)] = find(b.b)
    pse = {find(s.name) for s in data.substations if s.kind == "pse"}
    for s in data.substations:
        if s.name.startswith("GPZ "):
            assert find(s.name) in pse, s.name
    # kabel Salwator–AGH: oba GPZ połączone przez to samo rozgałęzienie
    nb = lambda n: {x.b if x.a == n else x.a for x in br if n in (x.a, x.b)}
    assert nb("GPZ Salwator") & nb("GPZ AGH")


# ---------------------------------------------------------------- profile tła i źródeł lokalnych
def _cfg(source, start="2026-06-15"):
    from microgrid.config import SimConfig
    return SimConfig(data_source=source, start=start)


def test_background_shape_normalised():
    import numpy as np
    from microgrid.grid_profiles import background_shape
    for src, start in (("synthetic", "2026-06-15"), ("real", "2026-01-12")):
        cfg = _cfg(src, start)
        s = background_shape(cfg)
        assert s.shape == (cfg.n_steps,)
        assert np.isclose(s.max(), 1.0) and s.min() > 0


def test_chp_profile_synthetic_is_min():
    import numpy as np
    from microgrid.config import CHP_P_MIN_KW
    from microgrid.grid_profiles import chp_profile
    cfg = _cfg("synthetic")
    assert np.allclose(chp_profile(cfg), CHP_P_MIN_KW)


def test_chp_profile_real_winter_above_summer():
    from microgrid.config import CHP_P_MAX_KW, CHP_P_MIN_KW
    from microgrid.grid_profiles import chp_profile
    jan, jun = chp_profile(_cfg("real", "2026-01-12")), chp_profile(_cfg("real", "2026-06-15"))
    print("CHP mean Jan/Jun:", jan.mean(), jun.mean())
    assert jan.mean() > jun.mean()
    assert jan.max() <= CHP_P_MAX_KW and jun.min() >= CHP_P_MIN_KW


def test_ztpo_profile_constant():
    import numpy as np
    from microgrid.config import ZTPO_KW
    from microgrid.grid_profiles import ztpo_profile
    cfg = _cfg("synthetic")
    p = ztpo_profile(cfg)
    assert p.shape == (cfg.n_steps,) and np.allclose(p, ZTPO_KW)


def test_deenergized_stations():
    from microgrid.grid_topology import deenergized_stations
    data = load_power_data()
    se = frozenset({"SE Skawina", "SE Wanda", "SE Lubocza"})
    gpz = {s.name for s in data.substations if s.name.startswith("GPZ ")}
    assert gpz <= deenergized_stations(data, se)                       # utrata sieci krajowej
    wanda = deenergized_stations(data, frozenset({"SE Wanda"}))
    assert {"SE Wanda", "GPZ HS-5", "GPZ ZTPO"} <= wanda                # GPZ zasilane promieniowo z Wandy
    assert "GPZ AGH" not in wanda and "SE Skawina" not in wanda
    assert "GPZ AGH" in deenergized_stations(data, frozenset({"GPZ AGH"}))


def test_island_around_chp():
    from microgrid.grid_topology import island_stations
    data = load_power_data()
    se = frozenset({"SE Skawina", "SE Wanda", "SE Lubocza"})
    isl = island_stations(data, se, "GPZ Łęg")
    assert "GPZ Łęg" in isl and "GPZ AGH" in isl and not (isl & se)
    assert island_stations(data, frozenset({"SE Wanda"}), "GPZ Łęg") == frozenset()   # Łęg nadal z KSE
    assert island_stations(data, se | {"GPZ Łęg"}, "GPZ Łęg") == frozenset()          # źródło w awarii
