from datetime import datetime, timedelta, timezone
from typing import List, Optional
from sqlalchemy.orm import Session

from app.models.equipment import EquipmentStatusHistory, Excavator, Truck
from app.models.events import EventAffectedEquipment, OperationalEvent
from app.models.optimization import (
    AssignmentHistory,
    OptimizationParameters,
    OptimizationRun,
    TruckAssignment,
)
from app.models.road_network import RoadEdge
from app.models.user import User
from app.services.safr_engine import evaluate_and_auto_apply_reallocation, run_safr_reoptimization

VALID_EVENT_TYPES = {
    "truck_breakdown": ("High", 1),
    "excavator_breakdown": ("Critical", 1),
    "road_closure": ("Critical", 1),
    "major_congestion": ("Medium", 2),
    "equipment_available": ("Low", 4),
    "equipment_unavailable": ("High", 2),
    "queue_increase": ("Medium", 3),
    "production_change": ("Medium", 3),
}


def process_operational_event(
    db: Session,
    event_type: str,
    title: str,
    description: Optional[str] = None,
    severity: Optional[str] = None,
    truck_ids: Optional[List[int]] = None,
    excavator_ids: Optional[List[int]] = None,
    road_edge_ids: Optional[List[int]] = None,
    reported_by: Optional[str] = None,
    data_origin: str = "manual",
    trigger_optimization: bool = True,
) -> dict:
    """
    Validate, deduplicate, debounce (cooldown), classify, and process an operational event.
    Triggers SAFR minimum-disruption reoptimization and validated automatic approval when warranted.
    """
    from app.api.ws import ws_manager

    if event_type not in VALID_EVENT_TYPES:
        raise ValueError(f"Unsupported event_type '{event_type}'. Valid types: {sorted(VALID_EVENT_TYPES.keys())}")

    default_severity, default_priority = VALID_EVENT_TYPES[event_type]
    final_severity = severity or default_severity

    t_ids = sorted(set(truck_ids or []))
    e_ids = sorted(set(excavator_ids or []))
    r_ids = sorted(set(road_edge_ids or []))
    dedup_key = f"{event_type}:t={t_ids}:e={e_ids}:r={r_ids}"

    params = (
        db.query(OptimizationParameters)
        .filter(OptimizationParameters.is_active == True)
        .order_by(OptimizationParameters.version.desc())
        .first()
    )
    cooldown_sec = params.event_cooldown_sec if params else 30
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=cooldown_sec)

    recent_dup = (
        db.query(OperationalEvent)
        .filter(
            OperationalEvent.dedup_key == dedup_key,
            OperationalEvent.occurred_at >= cutoff,
            OperationalEvent.status.in_(["Active", "Acknowledged"]),
        )
        .first()
    )
    if recent_dup:
        return {
            "event": recent_dup,
            "deduplicated": True,
            "optimization_run": None,
            "message": f"Event deduplicated within {cooldown_sec}s cooldown window (existing Event ID {recent_dup.id}).",
        }

    # Update equipment / road states based on event type
    if event_type in ("truck_breakdown", "equipment_unavailable") and t_ids:
        new_status = "Breakdown" if event_type == "truck_breakdown" else "Under maintenance"
        for tid in t_ids:
            truck = db.query(Truck).filter(Truck.id == tid).first()
            if truck:
                prev = truck.status
                prev_exc = truck.assigned_excavator_id
                truck.status = new_status
                truck.current_route_json = None
                if prev_exc is not None:
                    truck.assigned_excavator_id = None
                    db.query(TruckAssignment).filter(TruckAssignment.truck_id == truck.id).update({"is_active": False})
                    db.add(
                        AssignmentHistory(
                            truck_id=truck.id,
                            previous_excavator_id=prev_exc,
                            new_excavator_id=None,
                            reason=f"Cleared due to {event_type}: {title}",
                            changed_by=reported_by or "event_manager",
                            was_preserved=False,
                        )
                    )
                db.add(
                    EquipmentStatusHistory(
                        equipment_type="truck",
                        equipment_id=truck.id,
                        previous_status=prev,
                        new_status=new_status,
                        reason=title,
                        changed_by=reported_by or "event_manager",
                    )
                )

    if event_type in ("excavator_breakdown", "equipment_unavailable") and e_ids:
        new_status = "Breakdown" if event_type == "excavator_breakdown" else "Under maintenance"
        for eid in e_ids:
            exc = db.query(Excavator).filter(Excavator.id == eid).first()
            if exc:
                prev = exc.status
                exc.status = new_status
                exc.is_available = False
                db.add(
                    EquipmentStatusHistory(
                        equipment_type="excavator",
                        equipment_id=exc.id,
                        previous_status=prev,
                        new_status=new_status,
                        reason=title,
                        changed_by=reported_by or "event_manager",
                    )
                )

    if event_type == "equipment_available":
        for tid in t_ids:
            truck = db.query(Truck).filter(Truck.id == tid).first()
            if truck:
                prev = truck.status
                truck.status = "Available"
                db.add(
                    EquipmentStatusHistory(
                        equipment_type="truck",
                        equipment_id=truck.id,
                        previous_status=prev,
                        new_status="Available",
                        reason=title,
                        changed_by=reported_by or "event_manager",
                    )
                )
        for eid in e_ids:
            exc = db.query(Excavator).filter(Excavator.id == eid).first()
            if exc:
                prev = exc.status
                exc.status = "Operational"
                exc.is_available = True
                db.add(
                    EquipmentStatusHistory(
                        equipment_type="excavator",
                        equipment_id=exc.id,
                        previous_status=prev,
                        new_status="Operational",
                        reason=title,
                        changed_by=reported_by or "event_manager",
                    )
                )

    affected_edges_info = []
    if event_type == "road_closure" and r_ids:
        for rid in r_ids:
            edge = db.query(RoadEdge).filter(RoadEdge.id == rid).first()
            if edge:
                edge.is_available = False
                edge.is_restricted = True
                affected_edges_info.append({"edge_id": edge.id, "edge_code": edge.edge_code, "name": edge.name, "is_available": False})

    if event_type == "major_congestion" and r_ids:
        for rid in r_ids:
            edge = db.query(RoadEdge).filter(RoadEdge.id == rid).first()
            if edge:
                edge.congestion_level = max(edge.congestion_level, 0.85)
                edge.current_speed_kmh = min(edge.current_speed_kmh, edge.max_speed_kmh * 0.4)
                affected_edges_info.append({
                    "edge_id": edge.id,
                    "edge_code": edge.edge_code,
                    "name": edge.name,
                    "congestion_level": edge.congestion_level,
                })

    event = OperationalEvent(
        event_type=event_type,
        severity=final_severity,
        priority=default_priority,
        title=title,
        description=description,
        dedup_key=dedup_key,
        status="Active",
        requires_optimization=trigger_optimization,
        reported_by=reported_by or "system",
        data_origin=data_origin,
        metadata_json={"truck_ids": t_ids, "excavator_ids": e_ids, "road_edge_ids": r_ids},
    )
    db.add(event)
    db.flush()

    for tid in t_ids:
        db.add(EventAffectedEquipment(event_id=event.id, equipment_type="truck", equipment_id=tid, impact_role="direct_source"))
    for eid in e_ids:
        db.add(EventAffectedEquipment(event_id=event.id, equipment_type="excavator", equipment_id=eid, impact_role="direct_source"))
    for rid in r_ids:
        db.add(EventAffectedEquipment(event_id=event.id, equipment_type="road_edge", equipment_id=rid, impact_role="route_blocked"))

    db.commit()
    db.refresh(event)

    # Notify operators of operational event & drivers of road/traffic disruptions
    ws_manager.send_to_roles_sync(
        ["administrator", "fleet_manager", "dispatcher", "viewer"],
        "operational_event",
        {
            "event_id": event.id,
            "event_type": event.event_type,
            "severity": event.severity,
            "title": event.title,
            "truck_ids": t_ids,
            "excavator_ids": e_ids,
            "road_edge_ids": r_ids,
        },
    )
    if event_type in ("road_closure", "major_congestion") or affected_edges_info:
        ws_manager.send_to_roles_sync(
            ["driver"],
            "road_traffic_alert",
            {
                "event_id": event.id,
                "event_type": event.event_type,
                "severity": event.severity,
                "title": event.title,
                "road_edges": affected_edges_info,
            },
        )
    elif event_type == "truck_breakdown":
        ws_manager.send_to_roles_sync(
            ["driver"],
            "fleet_disruption_notice",
            {
                "event_id": event.id,
                "event_type": event.event_type,
                "title": event.title,
                "truck_ids": t_ids,
            },
        )

    opt_run: Optional[OptimizationRun] = None
    if trigger_optimization and params:
        opt_run = run_safr_reoptimization(
            db=db,
            params=params,
            triggered_by_user=reported_by or "event_manager",
            triggered_by_event_id=event.id,
            disrupted_truck_ids=t_ids,
            disrupted_excavator_ids=e_ids,
            blocked_edge_ids=r_ids,
        )
        event.optimization_run_id = opt_run.id
        db.commit()

        system_user = (
            db.query(User).filter(User.username == (reported_by or "admin")).first()
            or db.query(User).order_by(User.id.asc()).first()
        )
        if system_user:
            opt_run = evaluate_and_auto_apply_reallocation(
                db=db,
                run=opt_run,
                user=system_user,
                params=params,
            )
        db.commit()
        db.refresh(event)

    return {
        "event": event,
        "deduplicated": False,
        "optimization_run": opt_run,
        "message": "Event recorded and processed.",
    }
