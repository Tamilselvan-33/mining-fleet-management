import time
from typing import Dict, List, Optional, Tuple
from ortools.graph.python import min_cost_flow
from ortools.sat.python import cp_model
from sqlalchemy.orm import Session

from app.models.equipment import Excavator, Truck
from app.models.optimization import OptimizationParameters
from app.services.cost_engine import (
    PairCostEvaluation,
    UNAVAILABLE_EXCAVATOR_STATUSES,
    UNAVAILABLE_TRUCK_STATUSES,
    compute_cost_matrix,
)

COST_SCALE = 10000


def solve_min_cost_flow_allocation(
    trucks: List[Truck],
    excavators: List[Excavator],
    evaluations: Dict[Tuple[int, int], PairCostEvaluation],
    excavator_capacity_overrides: Optional[Dict[int, int]] = None,
) -> dict:
    """
    Solve truck-to-excavator allocation using Google OR-Tools Min-Cost Flow.
    Supports multiple trucks assigned to one excavator up to max_queue_capacity.
    """
    start_ts = time.perf_counter()
    op_trucks = [t for t in trucks if t.is_active and t.status not in UNAVAILABLE_TRUCK_STATUSES]
    op_excavators = [
        e for e in excavators
        if e.is_active and e.is_available and e.status not in UNAVAILABLE_EXCAVATOR_STATUSES
    ]

    if not op_trucks:
        return {
            "status": "infeasible",
            "solver": "ortools_min_cost_flow",
            "assignments": {},
            "total_cost": 0.0,
            "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
            "explanation": "No operational trucks available for allocation.",
        }

    if not op_excavators:
        return {
            "status": "infeasible",
            "solver": "ortools_min_cost_flow",
            "assignments": {},
            "total_cost": 0.0,
            "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
            "explanation": "No operational excavators available to receive trucks.",
        }

    smcf = min_cost_flow.SimpleMinCostFlow()
    source = 0
    truck_offset = 1
    exc_offset = 1 + len(op_trucks)
    sink = exc_offset + len(op_excavators)

    # Source -> Trucks (cap 1, cost 0)
    for idx, _ in enumerate(op_trucks):
        smcf.add_arc_with_capacity_and_unit_cost(source, truck_offset + idx, 1, 0)

    # Trucks -> Excavators (cap 1, scaled cost)
    arc_lookup = []
    for t_idx, truck in enumerate(op_trucks):
        for e_idx, exc in enumerate(op_excavators):
            ev = evaluations.get((truck.id, exc.id))
            if ev and ev.feasible:
                arc_id = smcf.add_arc_with_capacity_and_unit_cost(
                    truck_offset + t_idx,
                    exc_offset + e_idx,
                    1,
                    int(round(ev.normalized_cost * COST_SCALE)),
                )
                arc_lookup.append((arc_id, truck.id, exc.id, ev))

    # Excavators -> Sink (cap max_queue_capacity, cost 0)
    total_exc_cap = 0
    for e_idx, exc in enumerate(op_excavators):
        cap = (
            excavator_capacity_overrides.get(exc.id, exc.max_queue_capacity)
            if excavator_capacity_overrides
            else exc.max_queue_capacity
        )
        cap = max(0, cap)
        total_exc_cap += cap
        smcf.add_arc_with_capacity_and_unit_cost(exc_offset + e_idx, sink, cap, 0)

    if total_exc_cap < len(op_trucks):
        return {
            "status": "infeasible",
            "solver": "ortools_min_cost_flow",
            "assignments": {},
            "total_cost": 0.0,
            "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
            "explanation": (
                f"Total excavator queue capacity ({total_exc_cap}) is less than "
                f"operational truck count ({len(op_trucks)})."
            ),
        }

    smcf.set_node_supply(source, len(op_trucks))
    smcf.set_node_supply(sink, -len(op_trucks))

    solve_status = smcf.solve()
    duration_ms = round((time.perf_counter() - start_ts) * 1000, 2)

    if solve_status != smcf.OPTIMAL:
        return {
            "status": "infeasible",
            "solver": "ortools_min_cost_flow",
            "assignments": {},
            "total_cost": 0.0,
            "duration_ms": duration_ms,
            "explanation": "Min-Cost Flow could not find a feasible allocation satisfying all equipment, capacity, and road constraints.",
        }

    assignments: Dict[int, int] = {}
    total_cost = 0.0
    for arc_id, truck_id, exc_id, ev in arc_lookup:
        if smcf.flow(arc_id) == 1:
            assignments[truck_id] = exc_id
            total_cost += ev.normalized_cost

    return {
        "status": "completed",
        "solver": "ortools_min_cost_flow",
        "assignments": assignments,
        "total_cost": round(total_cost, 6),
        "duration_ms": duration_ms,
        "explanation": "Optimal multi-truck allocation found via OR-Tools Min-Cost Flow.",
    }


def solve_cp_sat_allocation(
    trucks: List[Truck],
    excavators: List[Excavator],
    evaluations: Dict[Tuple[int, int], PairCostEvaluation],
    fixed_assignments: Optional[Dict[int, int]] = None,
    timeout_sec: int = 15,
) -> dict:
    """
    Solve constrained truck-to-excavator allocation using OR-Tools CP-SAT.
    Supports fixed/preserved assignments for SAFR and complex operational constraints.
    """
    start_ts = time.perf_counter()
    op_trucks = [t for t in trucks if t.is_active and t.status not in UNAVAILABLE_TRUCK_STATUSES]
    op_excavators = [
        e for e in excavators
        if e.is_active and e.is_available and e.status not in UNAVAILABLE_EXCAVATOR_STATUSES
    ]

    if not op_trucks or not op_excavators:
        return {
            "status": "infeasible",
            "solver": "ortools_cp_sat",
            "assignments": {},
            "total_cost": 0.0,
            "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
            "explanation": "Insufficient operational trucks or excavators for CP-SAT optimization.",
        }

    model = cp_model.CpModel()
    x: Dict[Tuple[int, int], cp_model.IntVar] = {}

    for truck in op_trucks:
        for exc in op_excavators:
            ev = evaluations.get((truck.id, exc.id))
            if ev and ev.feasible:
                x[(truck.id, exc.id)] = model.NewBoolVar(f"x_t{truck.id}_e{exc.id}")

    # Hard constraint 1: Each operational truck assigned to exactly 1 feasible excavator
    for truck in op_trucks:
        vars_for_truck = [x[(truck.id, exc.id)] for exc in op_excavators if (truck.id, exc.id) in x]
        if not vars_for_truck:
            return {
                "status": "infeasible",
                "solver": "ortools_cp_sat",
                "assignments": {},
                "total_cost": 0.0,
                "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
                "explanation": f"Truck {truck.truck_code} has no feasible excavator under current constraints.",
            }
        model.Add(sum(vars_for_truck) == 1)

    # Hard constraint 2: Excavator max queue capacity
    for exc in op_excavators:
        vars_for_exc = [x[(truck.id, exc.id)] for truck in op_trucks if (truck.id, exc.id) in x]
        if vars_for_exc:
            model.Add(sum(vars_for_exc) <= exc.max_queue_capacity)

    # Hard constraint 3: Preserve fixed/unaffected assignments when specified
    if fixed_assignments:
        for truck_id, exc_id in fixed_assignments.items():
            if (truck_id, exc_id) in x:
                model.Add(x[(truck_id, exc_id)] == 1)
            else:
                return {
                    "status": "infeasible",
                    "solver": "ortools_cp_sat",
                    "assignments": {},
                    "total_cost": 0.0,
                    "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
                    "explanation": f"Preserved assignment (Truck ID {truck_id} -> Excavator ID {exc_id}) is no longer feasible.",
                }

    # Objective: Minimize total normalized cost
    obj_terms = [
        var * int(round(evaluations[(t_id, e_id)].normalized_cost * COST_SCALE))
        for (t_id, e_id), var in x.items()
    ]
    model.Minimize(sum(obj_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(max(1, timeout_sec))
    status = solver.Solve(model)
    duration_ms = round((time.perf_counter() - start_ts) * 1000, 2)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {
            "status": "infeasible",
            "solver": "ortools_cp_sat",
            "assignments": {},
            "total_cost": 0.0,
            "duration_ms": duration_ms,
            "explanation": "CP-SAT could not find a feasible solution with the current fixed-assignment and capacity constraints.",
        }

    assignments: Dict[int, int] = {}
    total_cost = 0.0
    for (t_id, e_id), var in x.items():
        if solver.Value(var) == 1:
            assignments[t_id] = e_id
            total_cost += evaluations[(t_id, e_id)].normalized_cost

    return {
        "status": "completed",
        "solver": "ortools_cp_sat",
        "assignments": assignments,
        "total_cost": round(total_cost, 6),
        "duration_ms": duration_ms,
        "explanation": "Feasible constrained allocation found via OR-Tools CP-SAT.",
    }


def run_initial_allocation(
    db: Session,
    params: OptimizationParameters,
    use_cp_sat: bool = False,
) -> dict:
    """Compute cost matrix and run initial fleet-wide allocation."""
    trucks = db.query(Truck).filter(Truck.is_active == True).all()
    excavators = db.query(Excavator).filter(Excavator.is_active == True).all()

    evaluations, infeasibility_notes = compute_cost_matrix(trucks, excavators, params, db)
    if use_cp_sat:
        result = solve_cp_sat_allocation(
            trucks=trucks,
            excavators=excavators,
            evaluations=evaluations,
            timeout_sec=params.optimization_timeout_sec,
        )
    else:
        result = solve_min_cost_flow_allocation(
            trucks=trucks,
            excavators=excavators,
            evaluations=evaluations,
        )

    result["evaluations"] = evaluations
    result["infeasibility_notes"] = infeasibility_notes
    result["trucks"] = trucks
    result["excavators"] = excavators
    return result
