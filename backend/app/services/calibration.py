import time
from typing import Dict, List
from sqlalchemy.orm import Session

from app.models.equipment import Excavator, Truck
from app.models.optimization import OptimizationParameters
from app.services.cost_engine import UNAVAILABLE_TRUCK_STATUSES, compute_cost_matrix
from app.services.optimizer import solve_cp_sat_allocation, solve_min_cost_flow_allocation
from app.services.safr_engine import identify_affected_fleet


def run_baseline_vs_safr_benchmark(
    db: Session,
    params: OptimizationParameters,
    disrupted_excavator_ids: List[int],
) -> dict:
    """
    Fairly compare:
    A) Baseline full-fleet re-allocation (no stability preservation, lambda=0)
    B) Stability-Aware Affected-Fleet Reoptimization (SAFR)
    using the exact same fleet, road network, and disruption scenario.
    Does NOT mutate live database assignments.
    """
    trucks = db.query(Truck).filter(Truck.is_active == True).all()
    excavators = db.query(Excavator).filter(Excavator.is_active == True).all()
    truck_map = {t.id: t for t in trucks}

    # Temporarily evaluate with disrupted excavators excluded
    disrupted_set = set(disrupted_excavator_ids)
    sim_excavators = []
    for e in excavators:
        # Clone-like check without mutating DB session
        if e.id in disrupted_set:
            continue
        sim_excavators.append(e)

    # A) Baseline: lambda = 0, full fleet unconstrained
    baseline_params = OptimizationParameters(
        version=params.version,
        name="baseline_eval",
        alpha_travel_time=params.alpha_travel_time,
        beta_waiting_time=params.beta_waiting_time,
        gamma_fuel=params.gamma_fuel,
        lambda_reassignment=0.0,
        mu_congestion=params.mu_congestion,
        max_acceptable_waiting_min=params.max_acceptable_waiting_min,
        optimization_timeout_sec=params.optimization_timeout_sec,
    )
    t0 = time.perf_counter()
    base_evals, _ = compute_cost_matrix(trucks, sim_excavators, baseline_params, db)
    base_res = solve_min_cost_flow_allocation(trucks, sim_excavators, base_evals)
    base_ms = round((time.perf_counter() - t0) * 1000, 2)

    # B) SAFR: preserve unaffected assignments, apply lambda_reassignment
    t1 = time.perf_counter()
    safr_evals, _ = compute_cost_matrix(trucks, sim_excavators, params, db)
    affected_ids, unaffected_ids, _ = identify_affected_fleet(
        trucks=trucks,
        excavators=excavators,
        evaluations=safr_evals,
        disrupted_excavator_ids=disrupted_excavator_ids,
    )
    fixed = {
        tid: truck_map[tid].assigned_excavator_id
        for tid in unaffected_ids
        if truck_map[tid].assigned_excavator_id is not None and truck_map[tid].assigned_excavator_id not in disrupted_set
    }
    safr_res = solve_cp_sat_allocation(
        trucks=trucks,
        excavators=sim_excavators,
        evaluations=safr_evals,
        fixed_assignments=fixed,
        timeout_sec=params.optimization_timeout_sec,
    )
    expanded = False
    if safr_res["status"] != "completed":
        safr_res = solve_cp_sat_allocation(
            trucks=trucks,
            excavators=sim_excavators,
            evaluations=safr_evals,
            fixed_assignments=None,
            timeout_sec=params.optimization_timeout_sec,
        )
        expanded = True
    safr_ms = round((time.perf_counter() - t1) * 1000, 2)

    def summarize(res: dict, evals: dict, exec_ms: float) -> dict:
        if res["status"] != "completed":
            return {
                "feasible": False,
                "total_travel_min": 0.0,
                "total_waiting_min": 0.0,
                "total_fuel_liters": 0.0,
                "assignment_changes": 0,
                "execution_ms": exec_ms,
                "explanation": res.get("explanation"),
            }
        assigns: Dict[int, int] = res["assignments"]
        travel = sum(evals[(tid, eid)].travel_time_min for tid, eid in assigns.items())
        waiting = sum(evals[(tid, eid)].waiting_time_min for tid, eid in assigns.items())
        fuel = sum(evals[(tid, eid)].fuel_liters for tid, eid in assigns.items())
        changes = sum(1 for tid, eid in assigns.items() if truck_map[tid].assigned_excavator_id != eid)
        return {
            "feasible": True,
            "trucks_assigned": len(assigns),
            "total_travel_min": round(travel, 2),
            "total_waiting_min": round(waiting, 2),
            "total_fuel_liters": round(fuel, 2),
            "assignment_changes": changes,
            "execution_ms": exec_ms,
        }

    return {
        "scenario": {
            "disrupted_excavator_ids": disrupted_excavator_ids,
            "operational_trucks": len([t for t in trucks if t.is_active and t.status not in UNAVAILABLE_TRUCK_STATUSES]),
            "safr_expanded_to_full_fleet": expanded,
        },
        "baseline_method": summarize(base_res, base_evals, base_ms),
        "safr_method": summarize(safr_res, safr_evals, safr_ms),
    }


def calibrate_weights_offline(
    db: Session,
    candidate_weights: List[dict],
) -> List[dict]:
    """
    Evaluate candidate weight combinations against the current fleet & road network
    without altering live operational weights.
    """
    trucks = db.query(Truck).filter(Truck.is_active == True).all()
    excavators = db.query(Excavator).filter(Excavator.is_active == True).all()
    results = []

    for idx, w in enumerate(candidate_weights):
        temp_params = OptimizationParameters(
            version=0,
            name=w.get("name", f"Candidate-{idx + 1}"),
            alpha_travel_time=float(w.get("alpha_travel_time", 0.25)),
            beta_waiting_time=float(w.get("beta_waiting_time", 0.25)),
            gamma_fuel=float(w.get("gamma_fuel", 0.15)),
            lambda_reassignment=float(w.get("lambda_reassignment", 0.20)),
            mu_congestion=float(w.get("mu_congestion", 0.15)),
            max_acceptable_waiting_min=15.0,
            optimization_timeout_sec=10,
        )
        evals, _ = compute_cost_matrix(trucks, excavators, temp_params, db)
        res = solve_min_cost_flow_allocation(trucks, excavators, evals)
        assigns = res.get("assignments", {})
        total_travel = sum(evals[(t, e)].travel_time_min for t, e in assigns.items()) if assigns else 0.0
        total_wait = sum(evals[(t, e)].waiting_time_min for t, e in assigns.items()) if assigns else 0.0
        total_fuel = sum(evals[(t, e)].fuel_liters for t, e in assigns.items()) if assigns else 0.0
        changes = sum(1 for t, e in assigns.items() if next((tr.assigned_excavator_id for tr in trucks if tr.id == t), None) != e)

        results.append({
            "candidate_name": temp_params.name,
            "weights": {
                "alpha_travel_time": temp_params.alpha_travel_time,
                "beta_waiting_time": temp_params.beta_waiting_time,
                "gamma_fuel": temp_params.gamma_fuel,
                "lambda_reassignment": temp_params.lambda_reassignment,
                "mu_congestion": temp_params.mu_congestion,
            },
            "status": res["status"],
            "total_cost": res.get("total_cost", 0.0),
            "total_travel_min": round(total_travel, 2),
            "total_waiting_min": round(total_wait, 2),
            "total_fuel_liters": round(total_fuel, 2),
            "assignment_changes": changes,
            "duration_ms": res.get("duration_ms", 0.0),
        })

    return results
