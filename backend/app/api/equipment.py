from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    OPERATOR_ROLES,
    ROLE_ADMINISTRATOR,
    ROLE_DISPATCHER,
    ROLE_FLEET_MANAGER,
    record_audit_log,
    require_roles,
)
from app.models.equipment import (
    DumpSite,
    EXCAVATOR_STATUSES,
    EquipmentStatusHistory,
    Excavator,
    TRUCK_STATUSES,
    Truck,
    TruckPosition,
)
from app.models.optimization import AssignmentHistory, OptimizationParameters, TruckAssignment
from app.models.user import User
from app.schemas.schemas import (
    ExcavatorCreate,
    ExcavatorOut,
    ExcavatorUpdate,
    GpsSettingsUpdate,
    TruckCreate,
    TruckGpsUpdateRequest,
    TruckOut,
    TruckPositionOut,
    TruckUpdate,
)
from app.services.cost_engine import UNAVAILABLE_TRUCK_STATUSES
from app.services.driver_awareness import refresh_truck_active_route
from app.services.fuel_waiting import estimate_excavator_waiting_time_min
from app.services.gps_service import (
    InvalidGpsDataError,
    OutdatedGpsUpdateError,
    evaluate_gps_freshness,
    get_stale_gps_threshold_sec,
    record_truck_gps_update,
    resolve_road_position,
)

router = APIRouter(tags=["Equipment Management"])


def _serialize_truck_with_gps(db: Session, truck: Truck, threshold_sec: Optional[int] = None) -> TruckOut:
    threshold = threshold_sec if threshold_sec is not None else get_stale_gps_threshold_sec(db)
    freshness = evaluate_gps_freshness(truck, threshold)
    road_pos = resolve_road_position(db, truck.latitude, truck.longitude)
    out = TruckOut.model_validate(truck)
    out.position_age_sec = freshness["position_age_sec"]
    out.is_stale = freshness["is_stale"]
    out.is_live_gps = freshness["is_live_gps"]
    out.freshness_status = freshness["freshness_status"]
    out.gps_warning = freshness["gps_warning"]
    out.road_position = road_pos
    return out


@router.get("/api/trucks", response_model=List[TruckOut])
def list_trucks(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(OPERATOR_ROLES)),
):
    q = db.query(Truck)
    if not include_inactive:
        q = q.filter(Truck.is_active == True)
    if status_filter:
        q = q.filter(Truck.status == status_filter)
    trucks = q.order_by(Truck.truck_code).all()
    threshold = get_stale_gps_threshold_sec(db)
    return [_serialize_truck_with_gps(db, t, threshold) for t in trucks]


@router.post("/api/trucks", response_model=TruckOut, status_code=status.HTTP_201_CREATED)
def create_truck(
    payload: TruckCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    if payload.status not in TRUCK_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid truck status. Allowed: {TRUCK_STATUSES}")
    if db.query(Truck).filter(Truck.truck_code == payload.truck_code).first():
        raise HTTPException(status_code=400, detail=f"Truck code '{payload.truck_code}' already exists.")

    truck = Truck(**payload.model_dump())
    db.add(truck)
    db.flush()
    db.add(
        TruckPosition(
            truck_id=truck.id,
            latitude=truck.latitude,
            longitude=truck.longitude,
            speed_kmh=truck.current_speed_kmh,
            heading_deg=truck.heading_deg,
            source="manual_entry",
            data_origin=truck.data_origin,
        )
    )
    db.commit()
    db.refresh(truck)
    record_audit_log(
        db=db,
        action="truck_created",
        resource_type="truck",
        resource_id=str(truck.id),
        user=current_user,
        details={"truck_code": truck.truck_code},
        request=request,
    )
    return _serialize_truck_with_gps(db, truck)


@router.get("/api/trucks/{truck_id}", response_model=TruckOut)
def get_truck(truck_id: int, db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    truck = db.query(Truck).filter(Truck.id == truck_id).first()
    if not truck:
        raise HTTPException(status_code=404, detail="Truck not found.")
    return _serialize_truck_with_gps(db, truck)


@router.put("/api/trucks/{truck_id}", response_model=TruckOut)
def update_truck(
    truck_id: int,
    payload: TruckUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    truck = db.query(Truck).filter(Truck.id == truck_id).first()
    if not truck:
        raise HTTPException(status_code=404, detail="Truck not found.")

    if payload.status and payload.status not in TRUCK_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid truck status. Allowed: {TRUCK_STATUSES}")

    prev_status = truck.status
    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(truck, k, v)

    if payload.status and payload.status != prev_status:
        db.add(
            EquipmentStatusHistory(
                equipment_type="truck",
                equipment_id=truck.id,
                previous_status=prev_status,
                new_status=payload.status,
                reason="Manual status update",
                changed_by=current_user.username,
            )
        )
        if payload.status in UNAVAILABLE_TRUCK_STATUSES:
            prev_exc = truck.assigned_excavator_id
            truck.assigned_excavator_id = None
            truck.current_route_json = None
            db.query(TruckAssignment).filter(TruckAssignment.truck_id == truck.id).update({"is_active": False})
            if prev_exc is not None:
                db.add(
                    AssignmentHistory(
                        truck_id=truck.id,
                        previous_excavator_id=prev_exc,
                        new_excavator_id=None,
                        reason=f"Cleared due to manual status change to {payload.status}",
                        changed_by=current_user.username,
                        was_preserved=False,
                    )
                )
        elif payload.status in ("Traveling to dump site", "Dumping", "Traveling to excavator", "Assigned"):
            refresh_truck_active_route(db, truck)

    if payload.latitude is not None or payload.longitude is not None:
        now_utc = datetime.now(timezone.utc)
        truck.last_gps_at = now_utc
        db.add(
            TruckPosition(
                truck_id=truck.id,
                latitude=truck.latitude,
                longitude=truck.longitude,
                speed_kmh=truck.current_speed_kmh,
                heading_deg=truck.heading_deg,
                source="manual_update",
                data_origin=truck.data_origin,
                recorded_at=now_utc,
            )
        )

    db.commit()
    db.refresh(truck)
    record_audit_log(
        db=db,
        action="truck_updated",
        resource_type="truck",
        resource_id=str(truck.id),
        user=current_user,
        details=updates,
        request=request,
    )
    serialized = _serialize_truck_with_gps(db, truck)
    if payload.latitude is not None or payload.longitude is not None:
        from app.api.ws import ws_manager

        ws_manager.broadcast_sync(
            "gps_position_updated",
            {
                "truck_id": truck.id,
                "truck_code": truck.truck_code,
                "latitude": truck.latitude,
                "longitude": truck.longitude,
                "speed_kmh": truck.current_speed_kmh,
                "heading_deg": truck.heading_deg,
                "data_origin": truck.data_origin,
                "is_stale": serialized.is_stale,
                "last_gps_at": truck.last_gps_at,
            },
        )
    return serialized


@router.post("/api/trucks/{truck_id}/position")
def update_truck_gps_position(
    truck_id: int,
    payload: TruckGpsUpdateRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    truck = db.query(Truck).filter(Truck.id == truck_id).first()
    if not truck:
        raise HTTPException(status_code=404, detail="Truck not found.")
    try:
        res = record_truck_gps_update(
            db=db,
            truck=truck,
            latitude=payload.latitude,
            longitude=payload.longitude,
            speed_kmh=payload.speed_kmh,
            heading_deg=payload.heading_deg,
            recorded_at=payload.recorded_at,
            source=payload.source,
            data_origin=payload.data_origin,
        )
    except InvalidGpsDataError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except OutdatedGpsUpdateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    serialized_truck = _serialize_truck_with_gps(db, res["truck"])
    if res["accepted"]:
        from app.api.ws import ws_manager

        ws_manager.broadcast_sync(
            "gps_position_updated",
            {
                "truck_id": serialized_truck.id,
                "truck_code": serialized_truck.truck_code,
                "latitude": serialized_truck.latitude,
                "longitude": serialized_truck.longitude,
                "speed_kmh": serialized_truck.current_speed_kmh,
                "heading_deg": serialized_truck.heading_deg,
                "data_origin": serialized_truck.data_origin,
                "is_stale": serialized_truck.is_stale,
                "last_gps_at": serialized_truck.last_gps_at,
                "road_position": res["road_position"],
            },
        )

    return {
        "accepted": res["accepted"],
        "duplicate": res["duplicate"],
        "message": res["message"],
        "truck": serialized_truck,
        "position": TruckPositionOut.model_validate(res["position"]) if res["position"] else None,
        "road_position": res["road_position"],
        "freshness": res["freshness"],
    }


@router.get("/api/trucks/{truck_id}/positions", response_model=List[TruckPositionOut])
def list_truck_positions(
    truck_id: int,
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(OPERATOR_ROLES)),
):
    truck = db.query(Truck).filter(Truck.id == truck_id).first()
    if not truck:
        raise HTTPException(status_code=404, detail="Truck not found.")
    return (
        db.query(TruckPosition)
        .filter(TruckPosition.truck_id == truck_id)
        .order_by(TruckPosition.recorded_at.desc(), TruckPosition.id.desc())
        .limit(limit)
        .all()
    )


@router.get("/api/gps/settings")
def get_gps_settings(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    return {"stale_gps_threshold_sec": get_stale_gps_threshold_sec(db)}


@router.put("/api/gps/settings")
def update_gps_settings(
    payload: GpsSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    active = (
        db.query(OptimizationParameters)
        .filter(OptimizationParameters.is_active == True)
        .order_by(OptimizationParameters.version.desc())
        .first()
    )
    if not active:
        raise HTTPException(status_code=500, detail="No active parameter configuration found.")
    active.stale_gps_threshold_sec = payload.stale_gps_threshold_sec
    db.commit()
    db.refresh(active)
    record_audit_log(
        db=db,
        action="gps_settings_updated",
        resource_type="optimization_parameters",
        resource_id=str(active.id),
        user=current_user,
        details={"stale_gps_threshold_sec": payload.stale_gps_threshold_sec},
        request=request,
    )
    return {"stale_gps_threshold_sec": active.stale_gps_threshold_sec}


@router.delete("/api/trucks/{truck_id}")
def deactivate_truck(
    truck_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR])),
):
    truck = db.query(Truck).filter(Truck.id == truck_id).first()
    if not truck:
        raise HTTPException(status_code=404, detail="Truck not found.")
    truck.is_active = False
    truck.status = "Offline"
    truck.assigned_excavator_id = None
    truck.current_route_json = None
    db.query(TruckAssignment).filter(TruckAssignment.truck_id == truck.id).update({"is_active": False})
    db.commit()
    record_audit_log(
        db=db,
        action="truck_deactivated",
        resource_type="truck",
        resource_id=str(truck.id),
        user=current_user,
        request=request,
    )
    return {"message": f"Truck {truck.truck_code} deactivated."}


@router.get("/api/excavators", response_model=List[ExcavatorOut])
def list_excavators(
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(OPERATOR_ROLES)),
):
    q = db.query(Excavator)
    if not include_inactive:
        q = q.filter(Excavator.is_active == True)
    excs = q.order_by(Excavator.excavator_code).all()
    result = []
    for exc in excs:
        assigned_count = db.query(Truck).filter(Truck.assigned_excavator_id == exc.id, Truck.is_active == True).count()
        wait_info = estimate_excavator_waiting_time_min(exc, assigned_count)
        out = ExcavatorOut.model_validate(exc)
        out.assigned_truck_count = assigned_count
        out.estimated_waiting_min = wait_info["total_waiting_min"]
        result.append(out)
    return result


@router.post("/api/excavators", response_model=ExcavatorOut, status_code=status.HTTP_201_CREATED)
def create_excavator(
    payload: ExcavatorCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    if payload.status not in EXCAVATOR_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid excavator status. Allowed: {EXCAVATOR_STATUSES}")
    if db.query(Excavator).filter(Excavator.excavator_code == payload.excavator_code).first():
        raise HTTPException(status_code=400, detail=f"Excavator code '{payload.excavator_code}' already exists.")

    exc = Excavator(**payload.model_dump())
    db.add(exc)
    db.commit()
    db.refresh(exc)
    record_audit_log(
        db=db,
        action="excavator_created",
        resource_type="excavator",
        resource_id=str(exc.id),
        user=current_user,
        details={"excavator_code": exc.excavator_code},
        request=request,
    )
    return ExcavatorOut.model_validate(exc)


@router.put("/api/excavators/{excavator_id}", response_model=ExcavatorOut)
def update_excavator(
    excavator_id: int,
    payload: ExcavatorUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    exc = db.query(Excavator).filter(Excavator.id == excavator_id).first()
    if not exc:
        raise HTTPException(status_code=404, detail="Excavator not found.")
    if payload.status and payload.status not in EXCAVATOR_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid excavator status. Allowed: {EXCAVATOR_STATUSES}")

    prev_status = exc.status
    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(exc, k, v)
    if payload.status in ("Under maintenance", "Breakdown", "Offline"):
        exc.is_available = False
    elif payload.status == "Operational" and payload.is_available is None:
        exc.is_available = True

    if payload.status and payload.status != prev_status:
        db.add(
            EquipmentStatusHistory(
                equipment_type="excavator",
                equipment_id=exc.id,
                previous_status=prev_status,
                new_status=payload.status,
                reason="Manual status update",
                changed_by=current_user.username,
            )
        )

    db.commit()
    db.refresh(exc)
    record_audit_log(
        db=db,
        action="excavator_updated",
        resource_type="excavator",
        resource_id=str(exc.id),
        user=current_user,
        details=updates,
        request=request,
    )
    assigned_count = db.query(Truck).filter(Truck.assigned_excavator_id == exc.id, Truck.is_active == True).count()
    out = ExcavatorOut.model_validate(exc)
    out.assigned_truck_count = assigned_count
    return out


@router.get("/api/dump-sites")
def list_dump_sites(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    return db.query(DumpSite).filter(DumpSite.is_active == True).all()
