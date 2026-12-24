from app.models.equipment import Truck
from app.models.road_network import RoadEdge, RoadNode
from app.services.intersection import schedule_intersection_reservations
from app.services.routing_engine import RoadNetworkRouter


def test_astar_avoids_closed_road_and_picks_alternative(db_session):
    n1 = RoadNode(node_code="N1", name="Start", node_type="yard", latitude=-23.50, longitude=118.60)
    n2 = RoadNode(node_code="N2", name="Int", node_type="intersection", latitude=-23.51, longitude=118.61, is_intersection=True)
    n3 = RoadNode(node_code="N3", name="End", node_type="dump_site", latitude=-23.52, longitude=118.62)
    db_session.add_all([n1, n2, n3])
    db_session.flush()

    e_direct_closed = RoadEdge(edge_code="E1", name="Direct Closed", from_node_id=n1.id, to_node_id=n3.id, distance_km=1.0, is_available=False)
    e_alt1 = RoadEdge(edge_code="E2", name="Alt 1", from_node_id=n1.id, to_node_id=n2.id, distance_km=1.2, is_available=True)
    e_alt2 = RoadEdge(edge_code="E3", name="Alt 2", from_node_id=n2.id, to_node_id=n3.id, distance_km=1.2, is_available=True)
    db_session.add_all([e_direct_closed, e_alt1, e_alt2])
    db_session.commit()

    router = RoadNetworkRouter(db_session)
    res = router.find_shortest_path(n1.id, n3.id)
    assert res["reachable"] is True
    assert res["node_path"] == [n1.id, n2.id, n3.id]


def test_astar_unreachable_destination(db_session):
    n1 = RoadNode(node_code="N1", name="Start", node_type="yard", latitude=-23.50, longitude=118.60)
    n2 = RoadNode(node_code="N2", name="Isolated", node_type="dump_site", latitude=-23.55, longitude=118.65)
    db_session.add_all([n1, n2])
    db_session.commit()

    router = RoadNetworkRouter(db_session)
    res = router.find_shortest_path(n1.id, n2.id)
    assert res["reachable"] is False


def test_intersection_conflict_detection_delays_second_truck(db_session):
    n1 = RoadNode(node_code="N1", name="Start", node_type="yard", latitude=-23.50, longitude=118.60)
    n2 = RoadNode(node_code="N2", name="Main Int", node_type="intersection", latitude=-23.51, longitude=118.61, is_intersection=True)
    n3 = RoadNode(node_code="N3", name="End", node_type="dump_site", latitude=-23.52, longitude=118.62)
    db_session.add_all([n1, n2, n3])
    db_session.flush()

    e1 = RoadEdge(edge_code="E1", name="Seg 1", from_node_id=n1.id, to_node_id=n2.id, distance_km=1.0)
    e2 = RoadEdge(edge_code="E2", name="Seg 2", from_node_id=n2.id, to_node_id=n3.id, distance_km=1.0)
    t1 = Truck(truck_code="T1", name="T1", payload_capacity_tonnes=150, max_speed_kmh=45, latitude=-23.50, longitude=118.60)
    t2 = Truck(truck_code="T2", name="T2", payload_capacity_tonnes=150, max_speed_kmh=45, latitude=-23.50, longitude=118.60)
    db_session.add_all([e1, e2, t1, t2])
    db_session.commit()

    r1 = schedule_intersection_reservations(db_session, t1.id, [n1.id, n2.id, n3.id], [e1.id, e2.id], [2.0, 2.0])
    r2 = schedule_intersection_reservations(db_session, t2.id, [n1.id, n2.id, n3.id], [e1.id, e2.id], [2.0, 2.0])
    assert len(r1) == 1
    assert r1[0].status == "Reserved"
    assert len(r2) == 1
    assert r2[0].status == "Conflict_Delayed"
    assert r2[0].waiting_delay_sec > 0
