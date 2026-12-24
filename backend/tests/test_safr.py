from app.models.equipment import Excavator, Truck
from app.models.optimization import OptimizationParameters
from app.models.road_network import RoadEdge, RoadNode
from app.services.safr_engine import run_safr_reoptimization


def _get_params(db) -> OptimizationParameters:
    return db.query(OptimizationParameters).filter(OptimizationParameters.is_active == True).first()


def test_safr_preserves_unaffected_trucks_on_excavator_breakdown(db_session):
    """
    10 trucks across 3 excavators. 1 excavator breaks down affecting 2 trucks.
    SAFR must reallocate only the 2 affected trucks and preserve the other 8!
    """
    params = _get_params(db_session)
    e1 = Excavator(excavator_code="EX-1", name="E1", loading_capacity_tonnes=250, loading_rate_tonnes_per_min=50, latitude=-23.50, longitude=118.61, location_name="N", max_queue_capacity=6)
    e2 = Excavator(excavator_code="EX-2", name="E2", loading_capacity_tonnes=250, loading_rate_tonnes_per_min=50, latitude=-23.51, longitude=118.62, location_name="C", max_queue_capacity=6)
    e3 = Excavator(excavator_code="EX-3", name="E3", loading_capacity_tonnes=250, loading_rate_tonnes_per_min=50, latitude=-23.52, longitude=118.63, location_name="S", max_queue_capacity=6, status="Breakdown", is_available=False)
    db_session.add_all([e1, e2, e3])
    db_session.flush()

    trucks = []
    for i in range(4):
        trucks.append(Truck(truck_code=f"T-{i+1}", name=f"T{i+1}", payload_capacity_tonnes=150, max_speed_kmh=45, latitude=-23.50, longitude=118.61, assigned_excavator_id=e1.id, status="Assigned"))
    for i in range(4, 8):
        trucks.append(Truck(truck_code=f"T-{i+1}", name=f"T{i+1}", payload_capacity_tonnes=150, max_speed_kmh=45, latitude=-23.51, longitude=118.62, assigned_excavator_id=e2.id, status="Assigned"))
    for i in range(8, 10):
        trucks.append(Truck(truck_code=f"T-{i+1}", name=f"T{i+1}", payload_capacity_tonnes=150, max_speed_kmh=45, latitude=-23.52, longitude=118.63, assigned_excavator_id=e3.id, status="Assigned"))
    db_session.add_all(trucks)
    db_session.commit()

    run = run_safr_reoptimization(
        db=db_session,
        params=params,
        triggered_by_user="test",
        disrupted_excavator_ids=[e3.id],
    )
    assert run.status == "completed"
    assert run.expanded_to_full_fleet is False
    assert run.assignments_changed_count == 2
    assert len(run.preserved_truck_ids) == 8
    assert len(run.affected_truck_ids) == 2


def test_safr_expands_when_restricted_is_infeasible(db_session):
    """
    If preserving unaffected trucks makes remaining capacity infeasible or exceeds waiting threshold,
    SAFR expands to the wider fleet and records the explanation.
    """
    params = _get_params(db_session)
    params.max_acceptable_waiting_min = 5.0  # tight waiting threshold to trigger expansion
    db_session.commit()

    e1 = Excavator(excavator_code="EX-1", name="E1", loading_capacity_tonnes=250, loading_rate_tonnes_per_min=30, latitude=-23.50, longitude=118.61, location_name="N", max_queue_capacity=5)
    e2 = Excavator(excavator_code="EX-2", name="E2", loading_capacity_tonnes=250, loading_rate_tonnes_per_min=60, latitude=-23.51, longitude=118.62, location_name="S", max_queue_capacity=5)
    e3 = Excavator(excavator_code="EX-3", name="E3", loading_capacity_tonnes=250, loading_rate_tonnes_per_min=50, latitude=-23.52, longitude=118.63, location_name="W", max_queue_capacity=5, status="Breakdown", is_available=False)
    db_session.add_all([e1, e2, e3])
    db_session.flush()

    for i in range(3):
        db_session.add(Truck(truck_code=f"T-{i+1}", name=f"T{i+1}", payload_capacity_tonnes=180, max_speed_kmh=45, latitude=-23.50, longitude=118.61, assigned_excavator_id=e1.id, status="Assigned"))
    db_session.add(Truck(truck_code="T-4", name="T4", payload_capacity_tonnes=180, max_speed_kmh=45, latitude=-23.52, longitude=118.63, assigned_excavator_id=e3.id, status="Assigned"))
    db_session.commit()

    run = run_safr_reoptimization(
        db=db_session,
        params=params,
        triggered_by_user="test",
        disrupted_excavator_ids=[e3.id],
    )
    assert run.status == "completed"
    assert run.expanded_to_full_fleet is True
    assert run.expansion_reason is not None


def test_safr_road_blockage_detects_affected_truck(db_session):
    params = _get_params(db_session)
    n1 = RoadNode(node_code="N1", name="Yard", node_type="yard", latitude=-23.50, longitude=118.60)
    n2 = RoadNode(node_code="N2", name="Ex1", node_type="excavator", latitude=-23.51, longitude=118.61)
    n3 = RoadNode(node_code="N3", name="Ex2", node_type="excavator", latitude=-23.50, longitude=118.62)
    db_session.add_all([n1, n2, n3])
    db_session.flush()

    edge_blocked = RoadEdge(edge_code="E1", name="Blocked Road", from_node_id=n1.id, to_node_id=n2.id, distance_km=1.0, is_available=False, is_restricted=True)
    edge_open = RoadEdge(edge_code="E2", name="Open Road", from_node_id=n1.id, to_node_id=n3.id, distance_km=1.5, is_available=True)
    db_session.add_all([edge_blocked, edge_open])
    db_session.flush()

    e1 = Excavator(excavator_code="EX-1", name="E1", loading_capacity_tonnes=250, loading_rate_tonnes_per_min=50, latitude=-23.51, longitude=118.61, location_name="N2", node_id=n2.id, max_queue_capacity=4)
    e2 = Excavator(excavator_code="EX-2", name="E2", loading_capacity_tonnes=250, loading_rate_tonnes_per_min=50, latitude=-23.50, longitude=118.62, location_name="N3", node_id=n3.id, max_queue_capacity=4)
    db_session.add_all([e1, e2])
    db_session.flush()

    t1 = Truck(truck_code="T-1", name="T1", payload_capacity_tonnes=150, max_speed_kmh=45, latitude=-23.50, longitude=118.60, current_node_id=n1.id, assigned_excavator_id=e1.id, status="Assigned")
    t2 = Truck(truck_code="T-2", name="T2", payload_capacity_tonnes=150, max_speed_kmh=45, latitude=-23.50, longitude=118.60, current_node_id=n1.id, assigned_excavator_id=e2.id, status="Assigned")
    db_session.add_all([t1, t2])
    db_session.commit()

    run = run_safr_reoptimization(
        db=db_session,
        params=params,
        triggered_by_user="test",
        blocked_edge_ids=[edge_blocked.id],
    )
    assert run.status == "completed"
    assert t1.id in run.affected_truck_ids
    assert t2.id in run.preserved_truck_ids
