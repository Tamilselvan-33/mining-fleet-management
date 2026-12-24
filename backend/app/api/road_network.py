import json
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
from app.models.equipment import Truck
from app.models.road_network import IntersectionReservation, RoadEdge, RoadNode, RouteHistory
from app.models.user import User
from app.schemas.schemas import RoadEdgeCreate, RoadEdgeUpdate, RoadNodeCreate, RouteOptimizeRequest
from app.services.driver_awareness import refresh_truck_active_route
from app.services.intersection import INTERSECTION_SAFETY_DISCLAIMER, schedule_intersection_reservations
from app.services.routing_engine import RoadNetworkRouter

router = APIRouter(tags=["Traffic & Routing"])


@router.get("/api/road-network/nodes")
def list_nodes(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    return db.query(RoadNode).order_by(RoadNode.id).all()


@router.post("/api/road-network/nodes", status_code=status.HTTP_201_CREATED)
def create_node(
    payload: RoadNodeCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    if db.query(RoadNode).filter(RoadNode.node_code == payload.node_code).first():
        raise HTTPException(status_code=400, detail="Node code already exists.")
    node = RoadNode(**payload.model_dump(), data_origin="manual")
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


@router.get("/api/road-network/edges")
def list_edges(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    return db.query(RoadEdge).order_by(RoadEdge.id).all()


@router.post("/api/road-network/edges", status_code=status.HTTP_201_CREATED)
def create_edge(
    payload: RoadEdgeCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    if db.query(RoadEdge).filter(RoadEdge.edge_code == payload.edge_code).first():
        raise HTTPException(status_code=400, detail="Edge code already exists.")
    edge = RoadEdge(**payload.model_dump(), data_origin="manual")
    db.add(edge)
    db.commit()
    db.refresh(edge)
    return edge


@router.put("/api/road-network/edges/{edge_id}")
def update_edge(
    edge_id: int,
    payload: RoadEdgeUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    edge = db.query(RoadEdge).filter(RoadEdge.id == edge_id).first()
    if not edge:
        raise HTTPException(status_code=404, detail="Road edge not found.")
    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(edge, k, v)
    db.commit()
    db.refresh(edge)
    record_audit_log(
        db=db,
        action="road_edge_updated",
        resource_type="road_edge",
        resource_id=str(edge.id),
        user=current_user,
        details=updates,
        request=request,
    )
    from app.api.ws import ws_manager

    # Recalculate active routes for any trucks whose current route uses this road segment
    router_engine = RoadNetworkRouter(db)
    active_trucks = db.query(Truck).filter(Truck.is_active == True).all()
    affected_truck_updates = []
    for tr in active_trucks:
        uses_edge = False
        if tr.current_route_json:
            try:
                cdata = json.loads(tr.current_route_json)
                uses_edge = edge.id in (cdata.get("edge_path") or [])
            except Exception:
                uses_edge = False
        if uses_edge or (not edge.is_available or edge.is_restricted):
            if uses_edge:
                refreshed = refresh_truck_active_route(db, tr, router=router_engine)
                affected_truck_updates.append((tr, refreshed))
    if affected_truck_updates:
        db.commit()

    ws_manager.broadcast_sync(
        "road_status_updated",
        {
            "edge_id": edge.id,
            "edge_code": edge.edge_code,
            "name": edge.name,
            "is_available": edge.is_available,
            "is_restricted": edge.is_restricted,
            "congestion_level": edge.congestion_level,
            "current_speed_kmh": edge.current_speed_kmh,
            "road_condition": edge.road_condition,
        },
    )
    for tr, refreshed in affected_truck_updates:
        ws_manager.send_to_truck_sync(
            tr.id,
            "driver_dispatch_updated",
            {
                "truck_id": tr.id,
                "truck_code": tr.truck_code,
                "excavator_code": refreshed["dest_code"] if refreshed else None,
                "excavator_location": refreshed["dest_loc"] if refreshed else None,
                "route": refreshed["route"] if refreshed else None,
                "reason": f"Route updated due to road change on {edge.edge_code} ({edge.name}).",
            },
        )
    return edge


@router.post("/api/routes/optimize")
def optimize_route(
    payload: RouteOptimizeRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(OPERATOR_ROLES)),
):
    router_engine = RoadNetworkRouter(db)
    res = router_engine.find_shortest_path(payload.from_node_id, payload.to_node_id)

    reservations = []
    if res["reachable"] and payload.truck_id:
        truck = db.query(Truck).filter(Truck.id == payload.truck_id).first()
        if truck:
            truck.current_route_json = json.dumps(res)
            db.add(
                RouteHistory(
                    truck_id=truck.id,
                    from_node_id=payload.from_node_id,
                    to_node_id=payload.to_node_id,
                    node_path=res["node_path"],
                    edge_path=res["edge_path"],
                    total_distance_km=res["total_distance_km"],
                    estimated_travel_min=res["estimated_travel_min"],
                    congestion_penalty=res["congestion_penalty_min"],
                )
            )
            db.commit()

            if payload.reserve_intersections:
                seg_times = [
                    router_engine.graph[u][v]["weight"]
                    for u, v in zip(res["node_path"][:-1], res["node_path"][1:])
                ]
                reservations = schedule_intersection_reservations(
                    db=db,
                    truck_id=truck.id,
                    node_path=res["node_path"],
                    edge_path=res["edge_path"],
                    segment_travel_minutes=seg_times,
                )

    return {
        **res,
        "reservations": [
            {
                "id": r.id,
                "node_id": r.node_id,
                "truck_id": r.truck_id,
                "movement_direction": r.movement_direction,
                "estimated_arrival": r.estimated_arrival,
                "reserved_until": r.reserved_until,
                "waiting_delay_sec": r.waiting_delay_sec,
                "status": r.status,
            }
            for r in reservations
        ],
        "safety_disclaimer": INTERSECTION_SAFETY_DISCLAIMER,
    }


@router.get("/api/routes")
def list_route_history(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    return db.query(RouteHistory).order_by(RouteHistory.created_at.desc()).limit(50).all()


@router.get("/api/intersections")
def list_intersection_reservations(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    reservations = (
        db.query(IntersectionReservation)
        .order_by(IntersectionReservation.estimated_arrival.desc())
        .limit(100)
        .all()
    )
    return {
        "reservations": reservations,
        "safety_disclaimer": INTERSECTION_SAFETY_DISCLAIMER,
    }
