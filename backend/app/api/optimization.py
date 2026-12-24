from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    OPERATOR_ROLES,
    ROLE_ADMINISTRATOR,
    ROLE_DISPATCHER,
    ROLE_FLEET_MANAGER,
    get_current_user,
    record_audit_log,
    require_roles,
)
from app.models.equipment import Excavator, Truck
from app.models.optimization import (
    AssignmentHistory,
    OptimizationParameters,
    OptimizationRecommendation,
    OptimizationRun,
    TruckAssignment,
)
from app.models.road_network import RoadNode
from app.models.user import User
from app.schemas.schemas import (
    AllocateRequest,
    ApprovalDecisionRequest,
    ReallocationTriggerRequest,
    ShiftAutoSetupRequest,
)
from app.services.optimizer import run_initial_allocation
from app.services.safr_engine import (
    apply_reallocation_decision,
    evaluate_and_auto_apply_reallocation,
    run_safr_reoptimization,
)

router = APIRouter(tags=["Optimization & Reallocation"])


def _get_active_params(db: Session) -> OptimizationParameters:
    params = (
        db.query(OptimizationParameters)
        .filter(OptimizationParameters.is_active == True)
        .order_by(OptimizationParameters.version.desc())
        .first()
    )
    if not params:
        raise HTTPException(status_code=500, detail="No active optimization parameters configured.")
    return params


def _serialize_run(db: Session, run: OptimizationRun) -> dict:
    recs = (
        db.query(OptimizationRecommendation)
        .filter(OptimizationRecommendation.optimization_run_id == run.id)
        .all()
    )
    trucks = {t.id: t for t in db.query(Truck).all()}
    excs = {e.id: e for e in db.query(Excavator).all()}

    return {
        "id": run.id,
        "run_type": run.run_type,
        "solver_used": run.solver_used,
        "status": run.status,
        "triggered_by_event_id": run.triggered_by_event_id,
        "triggered_by_user": run.triggered_by_user,
        "parameter_version": run.parameter_version,
        "affected_truck_ids": run.affected_truck_ids,
        "preserved_truck_ids": run.preserved_truck_ids,
        "expanded_to_full_fleet": run.expanded_to_full_fleet,
        "expansion_reason": run.expansion_reason,
        "assignments_changed_count": run.assignments_changed_count,
        "total_cost": run.total_cost,
        "expected_waiting_diff_min": run.expected_waiting_diff_min,
        "expected_travel_diff_min": run.expected_travel_diff_min,
        "estimated_fuel_impact_liters": run.estimated_fuel_impact_liters,
        "execution_duration_ms": run.execution_duration_ms,
        "infeasibility_explanation": run.infeasibility_explanation,
        "constraint_violations": run.constraint_violations or [],
        "approval_status": run.approval_status,
        "created_at": run.created_at,
        "recommendations": [
            {
                "id": r.id,
                "truck_id": r.truck_id,
                "truck_code": trucks[r.truck_id].truck_code if r.truck_id in trucks else None,
                "previous_excavator_id": r.previous_excavator_id,
                "previous_excavator_code": excs[r.previous_excavator_id].excavator_code if r.previous_excavator_id in excs else None,
                "recommended_excavator_id": r.recommended_excavator_id,
                "recommended_excavator_code": excs[r.recommended_excavator_id].excavator_code if r.recommended_excavator_id in excs else None,
                "is_affected": r.is_affected,
                "is_changed": r.is_changed,
                "distance_km": r.distance_km,
                "estimated_travel_min": r.estimated_travel_min,
                "estimated_queue_min": r.estimated_queue_min,
                "estimated_fuel_liters": r.estimated_fuel_liters,
                "assignment_cost": r.assignment_cost,
                "reason": r.reason,
            }
            for r in recs
        ],
    }


@router.post("/api/optimization/allocate")
def allocate_fleet(
    payload: AllocateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    params = _get_active_params(db)
    res = run_initial_allocation(db=db, params=params, use_cp_sat=payload.use_cp_sat)

    assignments = res.get("assignments", {})
    evaluations = res.get("evaluations", {})
    trucks = {t.id: t for t in res.get("trucks", [])}

    changed_count = sum(1 for tid, eid in assignments.items() if trucks[tid].assigned_excavator_id != eid)
    preserved_ids = [tid for tid, eid in assignments.items() if trucks[tid].assigned_excavator_id == eid]

    run = OptimizationRun(
        run_type="initial_allocation",
        solver_used=res["solver"],
        status=res["status"],
        triggered_by_user=current_user.username,
        parameter_version=params.version,
        affected_truck_ids=list(assignments.keys()),
        preserved_truck_ids=preserved_ids,
        assignments_changed_count=changed_count,
        total_cost=res.get("total_cost"),
        execution_duration_ms=res.get("duration_ms", 0.0),
        infeasibility_explanation=res.get("explanation") if res["status"] != "completed" else None,
        approval_status="Pending",
    )
    db.add(run)
    db.flush()

    for tid, eid in assignments.items():
        ev = evaluations[(tid, eid)]
        prev_eid = trucks[tid].assigned_excavator_id
        db.add(
            OptimizationRecommendation(
                optimization_run_id=run.id,
                truck_id=tid,
                previous_excavator_id=prev_eid,
                recommended_excavator_id=eid,
                is_affected=True,
                is_changed=(prev_eid != eid),
                distance_km=ev.distance_km,
                estimated_travel_min=ev.travel_time_min,
                estimated_queue_min=ev.waiting_time_min,
                estimated_fuel_liters=ev.fuel_liters,
                assignment_cost=ev.normalized_cost,
                reason="Initial fleet allocation optimization" if prev_eid is None else "Re-evaluated during fleet allocation",
            )
        )

    db.commit()
    db.refresh(run)

    if payload.apply_immediately and res["status"] == "completed":
        run = apply_reallocation_decision(
            db=db,
            run=run,
            decision="Approved",
            user=current_user,
            notes="Approved and applied upon allocation run.",
        )

    record_audit_log(
        db=db,
        action="optimization_allocate",
        resource_type="optimization_run",
        resource_id=str(run.id),
        user=current_user,
        details={"status": run.status, "solver": run.solver_used, "apply_immediately": payload.apply_immediately},
        request=request,
    )
    return _serialize_run(db, run)


@router.post("/api/optimization/shift-setup")
def shift_auto_setup_and_allocate(
    payload: ShiftAutoSetupRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    """
    Admin enters how many trucks are working today and today's starting location(s).
    The AI optimization engine automatically evaluates all parameters (distance, speed,
    queue, fuel, congestion, capacity) and assigns every active truck to its best excavator.
    """
    all_trucks = db.query(Truck).order_by(Truck.truck_code).all()
    if not all_trucks:
        raise HTTPException(status_code=400, detail="No trucks exist in the system. Import or seed trucks first.")

    default_node = None
    if payload.default_node_id:
        default_node = db.query(RoadNode).filter(RoadNode.id == payload.default_node_id).first()

    overrides = {o.truck_id: o for o in payload.truck_overrides}
    target_count = payload.active_truck_count or len(all_trucks)

    for idx, tr in enumerate(all_trucks):
        if idx < target_count:
            tr.is_active = True
            if tr.status in ("Offline", "Under maintenance", "Breakdown"):
                tr.status = "Available"
            if tr.id in overrides:
                ov = overrides[tr.id]
                if ov.node_id:
                    nd = db.query(RoadNode).filter(RoadNode.id == ov.node_id).first()
                    if nd:
                        tr.current_node_id = nd.id
                        tr.latitude = nd.latitude
                        tr.longitude = nd.longitude
                        tr.current_location = ov.current_location or nd.name
                if ov.latitude is not None and ov.longitude is not None:
                    tr.latitude = ov.latitude
                    tr.longitude = ov.longitude
                if ov.current_location:
                    tr.current_location = ov.current_location
            elif default_node:
                tr.current_node_id = default_node.id
                tr.latitude = default_node.latitude
                tr.longitude = default_node.longitude
                tr.current_location = payload.default_location_name or default_node.name
            elif payload.default_location_name:
                tr.current_location = payload.default_location_name
        else:
            tr.is_active = False
            tr.status = "Offline"
            tr.assigned_excavator_id = None
            tr.current_route_json = None
            db.query(TruckAssignment).filter(TruckAssignment.truck_id == tr.id).update({"is_active": False})

    db.commit()

    # Now automatically run optimization and apply best allocation
    return allocate_fleet(
        payload=AllocateRequest(use_cp_sat=False, apply_immediately=True),
        request=request,
        db=db,
        current_user=current_user,
    )


@router.get("/api/optimization/results/{run_id}")
def get_optimization_result(
    run_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(OPERATOR_ROLES)),
):
    run = db.query(OptimizationRun).filter(OptimizationRun.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found.")
    return _serialize_run(db, run)


@router.post("/api/reallocation/trigger")
def trigger_safr_reallocation(
    payload: ReallocationTriggerRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    params = _get_active_params(db)
    run = run_safr_reoptimization(
        db=db,
        params=params,
        triggered_by_user=current_user.username,
        disrupted_truck_ids=payload.disrupted_truck_ids,
        disrupted_excavator_ids=payload.disrupted_excavator_ids,
        blocked_edge_ids=payload.blocked_edge_ids,
        force_expand=payload.force_expand,
    )
    if payload.auto_apply:
        run = evaluate_and_auto_apply_reallocation(
            db=db,
            run=run,
            user=current_user,
            params=params,
            force_apply=payload.force_expand,
        )
    record_audit_log(
        db=db,
        action="safr_triggered",
        resource_type="optimization_run",
        resource_id=str(run.id),
        user=current_user,
        details={**payload.model_dump(), "approval_status": run.approval_status},
        request=request,
    )
    return _serialize_run(db, run)


@router.get("/api/reallocation/runs")
def list_reallocation_runs(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(OPERATOR_ROLES)),
):
    runs = db.query(OptimizationRun).order_by(OptimizationRun.created_at.desc()).limit(50).all()
    return [_serialize_run(db, r) for r in runs]


@router.get("/api/reallocation/{run_id}")
def get_reallocation_run(
    run_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(OPERATOR_ROLES)),
):
    run = db.query(OptimizationRun).filter(OptimizationRun.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Reallocation run not found.")
    return _serialize_run(db, run)


@router.post("/api/reallocation/{run_id}/approve")
def approve_reallocation(
    run_id: int,
    payload: ApprovalDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    run = db.query(OptimizationRun).filter(OptimizationRun.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found.")
    try:
        updated = apply_reallocation_decision(
            db=db,
            run=run,
            decision="Approved",
            user=current_user,
            notes=payload.notes,
            manual_overrides=payload.manual_overrides,
        )
        return _serialize_run(db, updated)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/reallocation/{run_id}/reject")
def reject_reallocation(
    run_id: int,
    payload: ApprovalDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    run = db.query(OptimizationRun).filter(OptimizationRun.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found.")
    try:
        updated = apply_reallocation_decision(
            db=db,
            run=run,
            decision="Rejected",
            user=current_user,
            notes=payload.notes,
        )
        return _serialize_run(db, updated)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
