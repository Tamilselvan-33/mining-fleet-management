from datetime import datetime, timedelta, timezone
import json

from app.core.security import ROLE_DRIVER, hash_password
from app.models.equipment import DumpSite, Excavator, Truck
from app.models.road_network import RoadEdge, RoadNode
from app.models.user import Role, User
from app.services.driver_awareness import build_driver_awareness_package
from app.services.intersection import schedule_intersection_reservations


def _login(client, username, password):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_navigation_turn_by_turn_alternative_route_and_dump_leg(client, db_session):
    # Create diamond/detour road network: Yard(N1) -> Direct(N3) or Yard(N1) -> Int(N2) -> Ex1(N3) -> Dump(N4)
    n1 = RoadNode(node_code="N1", name="Main Yard", node_type="yard", latitude=-23.5100, longitude=118.6100, is_intersection=False)
    n2 = RoadNode(node_code="N2", name="North Junction", node_type="intersection", latitude=-23.5050, longitude=118.6100, is_intersection=True)
    n3 = RoadNode(node_code="N3", name="Bench EX-1", node_type="excavator", latitude=-23.5050, longitude=118.6200, is_intersection=False)
    n4 = RoadNode(node_code="N4", name="Crusher Dump", node_type="dump_site", latitude=-23.5150, longitude=118.6200, is_intersection=False)
    db_session.add_all([n1, n2, n3, n4])
    db_session.flush()

    e_direct = RoadEdge(edge_code="E-DIR", name="Direct Pit Haul", from_node_id=n1.id, to_node_id=n3.id, distance_km=1.1, max_speed_kmh=45, current_speed_kmh=42)
    e_leg1 = RoadEdge(edge_code="E-N", name="North Spine Road", from_node_id=n1.id, to_node_id=n2.id, distance_km=0.6, max_speed_kmh=45, current_speed_kmh=40)
    e_leg2 = RoadEdge(edge_code="E-E", name="East Bench Spur", from_node_id=n2.id, to_node_id=n3.id, distance_km=1.0, max_speed_kmh=45, current_speed_kmh=40)
    e_dump = RoadEdge(edge_code="E-DMP", name="Crusher Haul", from_node_id=n3.id, to_node_id=n4.id, distance_km=1.1, max_speed_kmh=45, current_speed_kmh=38)
    db_session.add_all([e_direct, e_leg1, e_leg2, e_dump])
    db_session.flush()

    exc = Excavator(
        excavator_code="EX-1", name="Exc 1", loading_capacity_tonnes=240, loading_rate_tonnes_per_min=50,
        latitude=n3.latitude, longitude=n3.longitude, location_name="Bench 1", node_id=n3.id,
    )
    dump = DumpSite(
        site_code="DMP-1", name="Primary Crusher", material_type="Ore",
        latitude=n4.latitude, longitude=n4.longitude, node_id=n4.id,
    )
    db_session.add_all([exc, dump])
    db_session.flush()

    truck = Truck(
        truck_code="TRK-A1", name="Truck A1", payload_capacity_tonnes=150, max_speed_kmh=45,
        current_speed_kmh=35, heading_deg=45.0, latitude=n1.latitude, longitude=n1.longitude,
        current_node_id=n1.id, assigned_excavator_id=exc.id, assigned_dump_site_id=dump.id,
        status="Assigned", last_gps_at=datetime.now(timezone.utc), data_origin="live",
        current_route_json=json.dumps({"node_path": [n1.id, n3.id], "edge_path": [e_direct.id]}),
    )
    db_session.add(truck)
    db_session.flush()

    drv_role = db_session.query(Role).filter(Role.name == ROLE_DRIVER).first()
    db_session.add(
        User(
            username="drivera1", email="drivera1@mining-fleet.local", full_name="Driver A1",
            hashed_password=hash_password("Driver@12345"), role_id=drv_role.id, assigned_truck_id=truck.id,
        )
    )
    db_session.commit()

    drv_token = _login(client, "drivera1", "Driver@12345")
    mgr_token = _login(client, "manager", "Manager@12345")
    drv_hdr = {"Authorization": f"Bearer {drv_token}"}
    mgr_hdr = {"Authorization": f"Bearer {mgr_token}"}

    # 1. Normal direct route to excavator + full map_context
    res1 = client.get("/api/driver/my-assignment", headers=drv_hdr).json()
    assert res1["destination"]["type"] == "excavator"
    assert res1["destination"]["code"] == "EX-1"
    assert res1["navigation"]["is_alternative_route"] is False
    assert res1["route"]["node_path"] == [n1.id, n3.id]
    assert len(res1["navigation"]["turn_by_turn"]) == 2
    assert len(res1["map_context"]["nodes"]) == 4
    assert len(res1["map_context"]["edges"]) == 4
    assert len(res1["map_context"]["dump_sites"]) == 1

    # 2. Close direct edge via Traffic Management API -> route automatically updates to detour via N2
    assert client.put(
        f"/api/road-network/edges/{e_direct.id}",
        headers=mgr_hdr,
        json={"is_available": False, "is_restricted": True},
    ).status_code == 200

    res2 = client.get("/api/driver/my-assignment", headers=drv_hdr).json()
    assert res2["route"]["node_path"] == [n1.id, n2.id, n3.id]
    assert res2["navigation"]["is_alternative_route"] is True
    assert "E-DIR" in (res2["navigation"]["alternative_reason"] or "")
    assert res2["navigation"]["next_turn"]["action"] == "Turn right"
    assert res2["navigation"]["next_turn"]["junction_name"] == "North Junction"
    assert any(a["alert_type"] == "alternative_route" for a in res2["traffic_alerts"])

    # 3. Close detour leg too -> route is blocked and NOT serving outdated route
    assert client.put(
        f"/api/road-network/edges/{e_leg2.id}",
        headers=mgr_hdr,
        json={"is_available": False, "is_restricted": True},
    ).status_code == 200
    res3 = client.get("/api/driver/my-assignment", headers=drv_hdr).json()
    assert res3["navigation"]["route_status"] == "blocked_unreachable"
    assert res3["navigation"]["turn_by_turn"] == []
    assert any(a["alert_type"] == "route_blocked" for a in res3["traffic_alerts"])

    # 4. Switch truck at N3 to "Traveling to dump site" -> navigates to DMP-1
    assert client.put(
        f"/api/trucks/{truck.id}",
        headers=mgr_hdr,
        json={"status": "Traveling to dump site", "latitude": n3.latitude, "longitude": n3.longitude, "current_node_id": n3.id},
    ).status_code == 200
    res4 = client.get("/api/driver/my-assignment", headers=drv_hdr).json()
    assert res4["destination"]["type"] == "dump_site"
    assert res4["destination"]["code"] == "DMP-1"
    assert res4["route"]["node_path"] == [n3.id, n4.id]


def test_nearby_trucks_movement_and_traffic_conflicts(db_session):
    now = datetime.now(timezone.utc)
    n1 = RoadNode(node_code="N1", name="West", node_type="yard", latitude=-23.5100, longitude=118.6100)
    n_int = RoadNode(node_code="N-INT", name="Center Int", node_type="intersection", latitude=-23.5100, longitude=118.6150, is_intersection=True)
    n2 = RoadNode(node_code="N2", name="East", node_type="excavator", latitude=-23.5100, longitude=118.6200)
    db_session.add_all([n1, n_int, n2])
    db_session.flush()

    e1 = RoadEdge(edge_code="E1", name="Main Corridor", from_node_id=n1.id, to_node_id=n_int.id, distance_km=0.51, congestion_level=0.85, is_bidirectional=False)
    e2 = RoadEdge(edge_code="E2", name="East Approach", from_node_id=n_int.id, to_node_id=n2.id, distance_km=0.51, congestion_level=0.2, is_bidirectional=True)
    db_session.add_all([e1, e2])
    db_session.flush()

    exc = Excavator(
        excavator_code="EX-1", name="Exc 1", loading_capacity_tonnes=240, loading_rate_tonnes_per_min=50,
        latitude=n2.latitude, longitude=n2.longitude, location_name="East", node_id=n2.id,
    )
    db_session.add(exc)
    db_session.flush()

    # My truck heading East (90 deg) along E1
    my_truck = Truck(
        truck_code="TRK-ME", name="My Truck", payload_capacity_tonnes=150, max_speed_kmh=45,
        current_speed_kmh=35.0, heading_deg=90.0, latitude=-23.5100, longitude=118.6120,
        current_node_id=n1.id, assigned_excavator_id=exc.id, status="Traveling to excavator",
        last_gps_at=now, data_origin="live",
        current_route_json=json.dumps({"node_path": [n1.id, n_int.id, n2.id], "edge_path": [e1.id, e2.id]}),
    )
    # Peer 1: Ahead in same direction (90 deg), very close (100m east) -> following_too_closely
    peer_ahead = Truck(
        truck_code="TRK-AHEAD", name="Ahead", payload_capacity_tonnes=150, max_speed_kmh=45,
        current_speed_kmh=20.0, heading_deg=90.0, latitude=-23.5100, longitude=118.6130,
        current_node_id=n1.id, assigned_excavator_id=exc.id, status="Traveling to excavator",
        last_gps_at=now, data_origin="live",
    )
    # Peer 2: Coming West (270 deg) on same constrained E1 -> opposite_direction_traffic + approaching
    peer_oncoming = Truck(
        truck_code="TRK-ONC", name="Oncoming", payload_capacity_tonnes=150, max_speed_kmh=45,
        current_speed_kmh=30.0, heading_deg=270.0, latitude=-23.5100, longitude=118.6145,
        current_node_id=n_int.id, assigned_excavator_id=exc.id, status="Traveling to excavator",
        last_gps_at=now, data_origin="live",
        current_route_json=json.dumps({"node_path": [n_int.id, n1.id], "edge_path": [e1.id]}),
    )
    # Peer 3: Crossing North (0 deg) toward Center Int
    peer_cross = Truck(
        truck_code="TRK-CRS", name="Crossing", payload_capacity_tonnes=150, max_speed_kmh=45,
        current_speed_kmh=25.0, heading_deg=0.0, latitude=-23.5120, longitude=118.6150,
        assigned_excavator_id=exc.id, status="Assigned",
        last_gps_at=now, data_origin="live",
        current_route_json=json.dumps({"node_path": [n_int.id, n2.id], "edge_path": [e2.id]}),
    )
    # Peer 4: Far away (~15 km) -> excluded from nearby_trucks when radius=2 km
    peer_far = Truck(
        truck_code="TRK-FAR", name="Far", payload_capacity_tonnes=150, max_speed_kmh=45,
        current_speed_kmh=0.0, heading_deg=0.0, latitude=-23.6500, longitude=118.7500,
        status="Available", last_gps_at=now, data_origin="live",
    )
    db_session.add_all([my_truck, peer_ahead, peer_oncoming, peer_cross, peer_far])
    db_session.commit()

    # Schedule intersection reservations creating a conflict delay for my_truck at n_int
    schedule_intersection_reservations(db_session, peer_cross.id, [n1.id, n_int.id, n2.id], [e1.id, e2.id], [1.0, 1.0], departure_time=now)
    schedule_intersection_reservations(db_session, my_truck.id, [n1.id, n_int.id, n2.id], [e1.id, e2.id], [1.0, 1.0], departure_time=now)

    pkg = build_driver_awareness_package(db_session, my_truck, nearby_radius_km=2.0, now=now)

    # Check my_truck enriched fields
    assert pkg["my_truck"]["heading_deg"] == 90.0
    assert pkg["my_truck"]["direction_cardinal"] == "E"
    assert pkg["my_truck"]["is_stale"] is False
    assert pkg["my_truck"]["is_live_gps"] is True
    assert pkg["my_truck"]["current_road_condition"]["edge_code"] == "E1"

    # Nearby trucks filtered & sorted by distance
    nearby_codes = [t["truck_code"] for t in pkg["nearby_trucks"]]
    assert "TRK-FAR" not in nearby_codes
    assert set(nearby_codes) == {"TRK-AHEAD", "TRK-ONC", "TRK-CRS"}
    by_code = {t["truck_code"]: t for t in pkg["nearby_trucks"]}
    assert by_code["TRK-ONC"]["movement_status"] == "approaching"
    assert by_code["TRK-CRS"]["movement_status"] == "crossing"
    assert by_code["TRK-AHEAD"]["direction_cardinal"] == "E"

    # Expected traffic conflict alerts
    alert_types = {a["alert_type"] for a in pkg["traffic_alerts"]}
    assert "following_too_closely" in alert_types
    assert "opposite_direction_traffic" in alert_types
    assert "intersection_conflict" in alert_types
    assert "congested_road" in alert_types
    assert "destination_queue" in alert_types
    assert "decision-support" in pkg["safety_disclaimer"].lower()

    # Stale GPS must suppress close-following alert (requires reliable position & speed)
    stale_pkg = build_driver_awareness_package(
        db_session, my_truck, nearby_radius_km=2.0, now=now + timedelta(minutes=10)
    )
    stale_alert_types = {a["alert_type"] for a in stale_pkg["traffic_alerts"]}
    assert "following_too_closely" not in stale_alert_types
    assert stale_pkg["my_truck"]["is_stale"] is True
