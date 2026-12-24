from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    OPERATOR_ROLES,
    ROLE_ADMINISTRATOR,
    ROLE_FLEET_MANAGER,
    record_audit_log,
    require_roles,
)
from app.models.equipment import Excavator, Truck
from app.models.events import OperationalEvent
from app.models.optimization import AssignmentHistory, OptimizationParameters, OptimizationRun, TruckAssignment
from app.models.telemetry import FuelRecord, ProductionRecord
from app.models.user import User
from app.schemas.schemas import BenchmarkRequest, CalibrationEvaluateRequest, OptimizationSettingsUpdate
from app.services.calibration import calibrate_weights_offline, run_baseline_vs_safr_benchmark
from app.services.reports import generate_fleet_performance_csv, generate_fleet_performance_pdf

router = APIRouter(tags=["Analytics, Reports & Calibration"])


@router.get("/api/analytics/overview")
def analytics_overview(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    trucks = db.query(Truck).filter(Truck.is_active == True).all()
    excavators = db.query(Excavator).filter(Excavator.is_active == True).all()
    active_events = db.query(OperationalEvent).filter(OperationalEvent.status == "Active").count()
    runs = db.query(OptimizationRun).order_by(OptimizationRun.created_at.desc()).limit(10).all()
    assignments = db.query(TruckAssignment).all()

    total_trucks = len(trucks)
    available_trucks = sum(1 for t in trucks if t.status == "Available")
    assigned_trucks = sum(1 for t in trucks if t.assigned_excavator_id is not None)
    in_transit = sum(1 for t in trucks if t.status in ("Traveling to excavator", "Traveling to dump site"))
    loading_trucks = sum(1 for t in trucks if t.status == "Loading")
    idle_trucks = sum(1 for t in trucks if t.status == "Idle")
    maintenance_trucks = sum(1 for t in trucks if t.status == "Under maintenance")
    breakdown_trucks = sum(1 for t in trucks if t.status == "Breakdown")

    total_excs = len(excavators)
    op_excs = sum(1 for e in excavators if e.is_available and e.status in ("Operational", "Busy", "Idle"))
    unavail_excs = total_excs - op_excs

    avg_wait = round(sum(a.estimated_waiting_min for a in assignments) / len(assignments), 2) if assignments else 0.0
    fuel_records = db.query(FuelRecord).all()
    prod_records = db.query(ProductionRecord).all()
    total_fuel = round(sum(f.fuel_liters for f in fuel_records), 2)
    total_tonnes = round(sum(p.tonnes_hauled for p in prod_records), 2)
    utilization_pct = round((assigned_trucks / total_trucks) * 100.0, 1) if total_trucks else 0.0

    data_origins = sorted(list({t.data_origin for t in trucks}))

    return {
        "fleet_counts": {
            "total_trucks": total_trucks,
            "available_trucks": available_trucks,
            "assigned_trucks": assigned_trucks,
            "in_transit_trucks": in_transit,
            "loading_trucks": loading_trucks,
            "idle_trucks": idle_trucks,
            "maintenance_trucks": maintenance_trucks,
            "breakdown_trucks": breakdown_trucks,
            "total_excavators": total_excs,
            "operational_excavators": op_excs,
            "unavailable_excavators": unavail_excs,
        },
        "kpis": {
            "fleet_utilization_pct": utilization_pct,
            "avg_truck_waiting_min": avg_wait,
            "estimated_fuel_liters": total_fuel,
            "fuel_is_estimated": True,
            "material_transported_tonnes": total_tonnes,
            "active_disruptions": active_events,
        },
        "data_origins_present": data_origins,
        "recent_optimization_runs": [
            {
                "id": r.id,
                "run_type": r.run_type,
                "status": r.status,
                "assignments_changed_count": r.assignments_changed_count,
                "preserved_count": len(r.preserved_truck_ids or []),
                "approval_status": r.approval_status,
                "execution_duration_ms": r.execution_duration_ms,
                "created_at": r.created_at,
            }
            for r in runs
        ],
    }


@router.get("/api/analytics/fuel")
def analytics_fuel(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    records = db.query(FuelRecord).order_by(FuelRecord.recorded_at.desc()).limit(200).all()
    trucks = {t.id: t.truck_code for t in db.query(Truck).all()}
    return [
        {
            "id": r.id,
            "truck_id": r.truck_id,
            "truck_code": trucks.get(r.truck_id, f"TRK-{r.truck_id}"),
            "activity_type": r.activity_type,
            "duration_min": r.duration_min,
            "fuel_liters": r.fuel_liters,
            "is_estimated": r.is_estimated,
            "data_origin": r.data_origin,
            "recorded_at": r.recorded_at,
        }
        for r in records
    ]


@router.get("/api/analytics/waiting-time")
def analytics_waiting_time(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    runs = db.query(OptimizationRun).order_by(OptimizationRun.created_at.asc()).limit(30).all()
    return [
        {
            "run_id": r.id,
            "run_type": r.run_type,
            "expected_waiting_diff_min": r.expected_waiting_diff_min,
            "expected_travel_diff_min": r.expected_travel_diff_min,
            "assignments_changed_count": r.assignments_changed_count,
            "execution_duration_ms": r.execution_duration_ms,
            "created_at": r.created_at,
        }
        for r in runs
    ]


@router.get("/api/analytics/utilization")
def analytics_utilization(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    excs = db.query(Excavator).filter(Excavator.is_active == True).all()
    trucks = db.query(Truck).filter(Truck.is_active == True).all()
    return {
        "excavators": [
            {
                "excavator_code": e.excavator_code,
                "name": e.name,
                "status": e.status,
                "assigned_trucks": sum(1 for t in trucks if t.assigned_excavator_id == e.id),
                "max_queue_capacity": e.max_queue_capacity,
            }
            for e in excs
        ],
        "assignment_changes_total": db.query(AssignmentHistory).filter(AssignmentHistory.was_preserved == False).count(),
        "assignments_preserved_total": db.query(AssignmentHistory).filter(AssignmentHistory.was_preserved == True).count(),
    }


@router.get("/api/reports/export/csv")
def export_csv_report(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    csv_data = generate_fleet_performance_csv(db)
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=fleet_performance_report.csv"},
    )


@router.get("/api/reports/export/pdf")
def export_pdf_report(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    pdf_bytes = generate_fleet_performance_pdf(db)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=fleet_performance_report.pdf"},
    )


@router.get("/api/settings/optimization")
def get_optimization_settings(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    active = (
        db.query(OptimizationParameters)
        .filter(OptimizationParameters.is_active == True)
        .order_by(OptimizationParameters.version.desc())
        .first()
    )
    history = db.query(OptimizationParameters).order_by(OptimizationParameters.version.desc()).all()
    return {"active": active, "versions": history}


@router.put("/api/settings/optimization")
def update_optimization_settings(
    payload: OptimizationSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    latest = db.query(OptimizationParameters).order_by(OptimizationParameters.version.desc()).first()
    next_version = (latest.version + 1) if latest else 1

    db.query(OptimizationParameters).update({"is_active": False})
    new_params = OptimizationParameters(
        version=next_version,
        name=payload.name,
        alpha_travel_time=payload.alpha_travel_time,
        beta_waiting_time=payload.beta_waiting_time,
        gamma_fuel=payload.gamma_fuel,
        lambda_reassignment=payload.lambda_reassignment,
        mu_congestion=payload.mu_congestion,
        max_acceptable_waiting_min=payload.max_acceptable_waiting_min,
        optimization_timeout_sec=payload.optimization_timeout_sec,
        reallocation_expansion_limit=payload.reallocation_expansion_limit,
        congestion_threshold=payload.congestion_threshold,
        event_cooldown_sec=payload.event_cooldown_sec,
        stale_gps_threshold_sec=(
            payload.stale_gps_threshold_sec
            if payload.stale_gps_threshold_sec is not None
            else (latest.stale_gps_threshold_sec if latest else 120)
        ),
        is_active=True,
        is_default_baseline=False,
        approved_by=current_user.username,
        notes=payload.notes,
    )
    db.add(new_params)
    db.commit()
    db.refresh(new_params)
    record_audit_log(
        db=db,
        action="optimization_settings_updated",
        resource_type="optimization_parameters",
        resource_id=str(new_params.id),
        user=current_user,
        details={"version": next_version, "name": payload.name},
        request=request,
    )
    return new_params


@router.post("/api/calibration/evaluate")
def evaluate_calibration(
    payload: CalibrationEvaluateRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    return {"results": calibrate_weights_offline(db, payload.candidates)}


@router.post("/api/calibration/benchmark")
def run_benchmark(
    payload: BenchmarkRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(OPERATOR_ROLES)),
):
    params = (
        db.query(OptimizationParameters)
        .filter(OptimizationParameters.is_active == True)
        .order_by(OptimizationParameters.version.desc())
        .first()
    )
    if not params:
        raise HTTPException(status_code=500, detail="No active optimization parameters.")
    return run_baseline_vs_safr_benchmark(db, params, payload.disrupted_excavator_ids)
