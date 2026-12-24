from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, status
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
from app.models.events import EventAffectedEquipment, OperationalEvent
from app.models.user import User
from app.schemas.schemas import EventCreateRequest
from app.services.event_manager import process_operational_event

router = APIRouter(tags=["Disruption & Event Management"])


@router.post("/api/events", status_code=status.HTTP_201_CREATED)
def create_event(
    payload: EventCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    try:
        result = process_operational_event(
            db=db,
            event_type=payload.event_type,
            title=payload.title,
            description=payload.description,
            severity=payload.severity,
            truck_ids=payload.truck_ids,
            excavator_ids=payload.excavator_ids,
            road_edge_ids=payload.road_edge_ids,
            reported_by=current_user.username,
            data_origin="manual",
            trigger_optimization=payload.trigger_optimization,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    record_audit_log(
        db=db,
        action="event_created",
        resource_type="operational_event",
        resource_id=str(result["event"].id),
        user=current_user,
        details={"event_type": payload.event_type, "deduplicated": result["deduplicated"]},
        request=request,
    )
    return {
        "event": result["event"],
        "deduplicated": result["deduplicated"],
        "optimization_run_id": result["optimization_run"].id if result["optimization_run"] else None,
        "message": result["message"],
    }


@router.get("/api/events")
def list_events(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    events = db.query(OperationalEvent).order_by(OperationalEvent.occurred_at.desc()).limit(100).all()
    return events


@router.get("/api/events/{event_id}")
def get_event(event_id: int, db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    ev = db.query(OperationalEvent).filter(OperationalEvent.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found.")
    affected = db.query(EventAffectedEquipment).filter(EventAffectedEquipment.event_id == event_id).all()
    return {"event": ev, "affected_equipment": affected}


@router.post("/api/events/{event_id}/resolve")
def resolve_event(
    event_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    ev = db.query(OperationalEvent).filter(OperationalEvent.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found.")
    ev.status = "Resolved"
    ev.resolved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(ev)
    record_audit_log(
        db=db,
        action="event_resolved",
        resource_type="operational_event",
        resource_id=str(ev.id),
        user=current_user,
        request=request,
    )
    return ev
