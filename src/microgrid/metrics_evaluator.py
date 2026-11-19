"""Wskaźniki KPI i walidacja bilansowa."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .simulation import Results
from .aging import AgingParams, aging_kpis
from .tariff import DEFAULT_TARIFF, cost_breakdown


def kpis(r: Results) -> dict[str, float]:
    ts, ses, dt_h = r.ts, r.sessions, r.cfg.dt_h
    p_max = r.site.p_max_kw
    demand = ts["load"] + ts["p_ev_ch"]
    gen = ts["pv"] + ts["wind"]

    over = ts["p_grid"].abs() > p_max + 1e-9
    # UDR liczony dla pojazdów, które zostały podłączone i odjechały w horyzoncie T;
    # pojazdy odrzucone (kolejka pełna / czas minął w kolejce) raportowane osobno.
    done = ses[ses["status"] == "served"]
    unmet = (done["soc_final"] < done["soc_target"] - 1e-3)
    served = ses[ses["status"].isin(["served", "end_of_sim"])]
    # UDR wykonalne: tylko pojazdy, które fizycznie dało się naładować do celu w czasie postoju
    park_h = (done["t_dep"] - done["t_arr"]).dt.total_seconds() / 3600 - done["wait_min"].fillna(0) / 60
    feasible = done["p_max_kw"] * park_h >= (done["soc_target"] - done["soc_init"]) * done["cap_kwh"] - 1e-6

    costs = cost_breakdown(ts, r.cfg.dt_min, r.cfg.days, r.site.p_contract, r.site.bess_kwh, DEFAULT_TARIFF)
    efc = (ts["p_bess"].abs().sum() * dt_h) / (2 * r.site.bess_kwh) if r.site.bess_kwh else 0.0
    t = DEFAULT_TARIFF
    aging = aging_kpis(ts["soc_bess"].to_numpy(), ts["t_amb"].to_numpy(), dt_h, r.site.bess_kwh,
                       t.bess_capex_pln_kwh, AgingParams(cycle_life_ref=t.bess_cycle_life, dod_ref=t.bess_dod))
    # koszt zużycia BESS z modelu starzenia (zamiast liniowego przybliżenia na kWh przepływu)
    costs["Koszt całk. [PLN]"] += aging["Zużycie BESS [PLN]"] - costs["Zużycie BESS [PLN]"]
    costs["Zużycie BESS [PLN]"] = aging["Zużycie BESS [PLN]"]
    return {
        "SSR [%]": 100 * np.minimum(demand, gen).sum() / demand.sum(),
        "SSR_import [%]": 100 * (1 - ts["p_grid"].clip(lower=0).sum() / demand.sum()),
        "T_over [min/doba]": over.sum() * r.cfg.dt_min / r.cfg.days,
        "dP_over_max [kW]": float(max(0.0, (ts["p_grid"].abs() - p_max).max())),
        "P_grid_peak [kW]": float(ts["p_grid"].max()),
        "UDR [%]": 100 * unmet.mean() if len(done) else 0.0,
        "UDR wykonalne [%]": 100 * unmet[feasible].mean() if feasible.any() else 0.0,
        "EFC [-]": efc,
        "Starzenie cykl. [%]": aging["Starzenie cykl. [%]"],
        "Starzenie kal. [%]": aging["Starzenie kal. [%]"],
        "Utrata SoH BESS [%]": aging["Utrata SoH BESS [%]"],
        "Koszt [PLN]": float((ts["p_grid"] * ts["price"] / 1000.0).sum() * dt_h),
        **costs,
        "E_EV [kWh]": float(ts["p_ev_ch"].sum() * dt_h),
        "E_V2G [kWh]": float(ts["p_ev_dis"].sum() * dt_h),
        "EV łącznie": float(len(ses)),
        "EV odrzucone": float(ses["status"].isin(["balked", "reneged"]).sum()),
        "Śr. oczekiwanie [min]": float(served["wait_min"].mean()) if len(served) else 0.0,
        **outage_kpis(r),
        **farm_kpis(r),
        **network_kpis(r),
    }


def network_kpis(r: Results) -> dict[str, float]:
    """KPI sieciowe węzła (napięcie, obciążenia, ograniczenie PV); NaN, gdy symulacja bez rozpływu."""
    ts, dt_h = r.ts, r.cfg.dt_h
    names = ["U min [p.u.]", "U max [p.u.]", "Obc. linii SN max [%]", "Obc. transf. max [%]",
             "Ograniczenie PV przez sieć [kWh]", "Naruszenia sieci [kroki]"]
    if "v_node" not in ts:
        return {n: float("nan") for n in names}
    return {
        names[0]: float(ts["v_node"].min(skipna=True)),
        names[1]: float(ts["v_node"].max(skipna=True)),
        names[2]: float(ts["feeder_loading"].max(skipna=True)),
        names[3]: float(ts["trafo_loading"].max(skipna=True)),
        names[4]: float(ts["p_curt_net"].sum() * dt_h),
        names[5]: float(ts["net_violation"].astype(bool).sum()),
    }


def network_summary(nr, dt_h: float) -> dict[str, float]:
    """KPI całej sieci z ``NetworkResults`` (agregacje pomijają kroki bez rozpływu – NaN)."""
    hv = nr.hv_loading
    hv_max = float(np.nanmax(hv)) if hv.size and np.isfinite(hv).any() else float("nan")
    island = nr.island if getattr(nr, "island", None) is not None else pd.Series(False, index=nr.chp_kw.index)
    # w wyspie EC daje tyle, ile pobiera wyspa (źródło bilansujące), poza wyspą – według zapotrzebowania na ciepło
    chp = nr.chp_kw.where(~island, nr.island_gen_kw if getattr(nr, "island_gen_kw", None) is not None else 0.0)
    unserved = getattr(nr, "city_unserved_kw", None)
    unserved = unserved if unserved is not None else pd.Series(0.0, index=nr.chp_kw.index)
    return {
        "Obc. linii 110 kV max [%]": hv_max,
        "Straty sieci [MWh]": float(nr.losses_kw.sum(skipna=True) * dt_h / 1000.0),
        "Wymiana wewnętrzna [kWh]": float(nr.internal_exchange_kw.sum(skipna=True) * dt_h),
        "Pobór z PSE max [MW]": float(nr.pse_import_kw.max(skipna=True) / 1000.0),
        "Produkcja EC Łęg [MWh]": float(chp.sum(skipna=True) * dt_h / 1000.0),
        "Wyspa EC Łęg [h]": float(island.sum() * dt_h),
        "Odłączone odbiory miasta maks. [MW]": float(unserved.max() / 1000.0),
        "Energia niedostarczona miastu [MWh]": float(unserved.sum() * dt_h / 1000.0),
    }


def farm_kpis(r: Results) -> dict[str, float]:
    """Udział we wspólnej farmie wiatrowej: energia i część poboru z sieci pokryta produkcją farmy."""
    ts, dt_h = r.ts, r.cfg.dt_h
    farm = ts["p_farm"] if "p_farm" in ts else pd.Series(0.0, index=ts.index)
    imp = ts["p_grid"].clip(lower=0)
    matched = np.minimum(imp, farm)
    return {
        "Farma: energia [kWh]": float(farm.sum() * dt_h),
        "Farma: pokrycie poboru [%]": 100 * float(matched.sum() / imp.sum()) if imp.sum() > 0 else 0.0,
    }


def outage_kpis(r: Results) -> dict[str, float]:
    """Wskaźniki pracy wyspowej (awaria GPZ): czas, energia niedostarczona, ograniczenie OZE."""
    ts, dt_h = r.ts, r.cfg.dt_h
    if "grid_ok" not in ts:
        return {"Awaria GPZ [h]": 0.0, "ENS [kWh]": 0.0, "ENS [%]": 0.0, "Ograniczenie OZE [kWh]": 0.0}
    out = ~ts["grid_ok"].astype(bool)
    dem = float(ts.loc[out, "load_dem"].sum() * dt_h)
    ens = float(ts["p_shed"].sum() * dt_h)
    return {
        "Awaria GPZ [h]": float(out.sum() * dt_h),
        "ENS [kWh]": ens,                                    # energia niedostarczona odbiorcom
        "ENS [%]": 100 * ens / dem if dem > 0 else 0.0,      # względem zapotrzebowania w czasie awarii
        "Ograniczenie OZE [kWh]": float(ts["p_curt"].sum() * dt_h),
    }


def energy_balance_residuals(r: Results) -> dict[str, float]:
    """Walidacja bilansowa (prawo zachowania energii) w horyzoncie T [kWh].

    - ``pcc``:  ∫(P_grid + P_PV + P_Wind − P_load − ΣP_EV) dt − ∫P_BESS dt
    - ``bess``: ∫P_BESS dt − (ΔE_BESS + straty)
    - ``ev``:   ∫ΣP_EV dt − Σ_i (E_in,i − E_out,i)
    """
    ts, dt_h = r.ts, r.cfg.dt_h
    lhs = ((ts["p_grid"] + ts["pv"] + ts["wind"] - ts["load"] - ts["p_ev"]).sum()) * dt_h
    e_bess_grid = ts["p_bess"].sum() * dt_h
    return {
        "pcc": float(lhs - e_bess_grid),
        "bess": float(e_bess_grid - ((r.bess_e_final - r.bess_e_init) + r.bess_losses_kwh)),
        "ev": float(ts["p_ev"].sum() * dt_h - (r.sessions["energy_in_kwh"] - r.sessions["energy_out_kwh"]).sum()),
    }


def kpi_table(results: dict) -> pd.DataFrame:
    rows = []
    for (site, strategy), r in results.items():
        rows.append({"Lokalizacja": site, "Scenariusz": strategy, **kpis(r)})
    return pd.DataFrame(rows).set_index(["Lokalizacja", "Scenariusz"])
