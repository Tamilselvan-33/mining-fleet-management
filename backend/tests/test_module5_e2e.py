from datetime import datetime, timedelta, timezone
import json

from app.models.equipment import Excavator, Truck
from app.models.road_network import IntersectionReservation, RoadEdge, RoadNode
from app.services.driver_awareness import build_driver_awareness_package


def _login(client, username, password):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_non_overlapping_intersection_reservations_do_not_false_alert(db_session):
    now = datetime.now(timezone.utc)
    n1 = RoadNode(node_code="N1", name="Yard", node_type="yard", latitude=-23.51, longitude=118.61)
    n_int = RoadNode(node_code="N-INT", name="Center Int", node_type="intersection", latitude=-23.51, longitude=118.615, is_intersection=True)
    n2 = RoadNode(node_code="N2", name="Pit", node_type="excavator", latitude=-23.51, longitude=118.62)
    db_session.add_all([n1, n_int, n2])
    db_session.flush()

    e1 = RoadEdge(edge_code="E1", name="Seg1", from_node_id=n1.id, to_node_id=n_int.id, distance_km=0.5)
    e2 = RoadEdge(edge_code="E2", name="Seg2", from_node_id=n_int.id, to_node_id=n2.id, distance_km=0.5)
    db_session.add_all([e1, e2])
    db_session.flush()

    exc = Excavator(
        excavator_code="EX-1", name="Exc 1", loading_capacity_tonnes=240, loading_rate_tonnes_per_min=50,
        latitude=n2.latitude, longitude=n2.longitude, location_name="Pit", node_id=n2.id,
    )
    db_session.add(exc)
    db_session.flush()

    t1 = Truck(
        truck_code="TRK-1", name="T1", payload_capacity_tonnes=150, max_speed_kmh=45,
        current_speed_kmh=30, heading_deg=90, latitude=n1.latitude, longitude=n1.longitude,
        current_node_id=n1.id, assigned_excavator_id=exc.id, status="Traveling to excavator",
        last_gps_at=now, data_origin="live",
        current_route_json=json.dumps({"node_path": [n1.id, n_int.id, n2.id], "edge_path": [e1.id, e2.id]}),
    )
    t2 = Truck(
        truck_code="TRK-2", name="T2", payload_capacity_tonnes=150, max_speed_kmh=45,
        current_speed_kmh=30, heading_deg=90, latitude=-23.52, longitude=118.60,
        assigned_excavator_id=exc.id, status="Assigned", last_gps_at=now, data_origin="live",
    )
    db_session.add_all([t1, t2])
    db_session.flush()

    # T1 arrives at N-INT in 30s; T2 arrives 15 minutes later -> must NOT trigger intersection_approach alert
    db_session.add(
        IntersectionReservation(
            node_id=n_int.id, truck_id=t1.id, movement_direction="e1->e2",
            estimated_arrival=now + timedelta(seconds=30),
            reserved_until=now + timedelta(seconds=50),
            waiting_delay_sec=0.0, status="Reserved",
        )
    )
    db_session.add(
        IntersectionReservation(
            node_id=n_int.id, truck_id=t2.id, movement_direction="e1->e2",
            estimated_arrival=now + timedelta(minutes=15),
            reserved_until=now + timedelta(minutes=15, seconds=20),
            waiting_delay_sec=0.0, status="Reserved",
        )
    )
    db_session.commit()

    pkg = build_driver_awareness_package(db_session, t1, nearby_radius_km=5.0, now=now)
    assert not any(a["alert_type"] == "intersection_approach" for a in pkg["traffic_alerts"])


def test_combined_e2e_seed_gps_allocate_disruption_safr_ws_and_driver_awareness(client):
    admin_token = _login(client, "admin", "Admin@12345")
    mgr_token = _login(client, "manager", "Manager@12345")
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}
    mgr_hdr = {"Authorization": f"Bearer {mgr_token}"}

    # 1. Seed demo fleet & road network
    assert client.post("/api/demo/seed", headers=admin_hdr).status_code == 200

    trucks = client.get("/api/trucks", headers=mgr_hdr).json()
    t101 = next(t for t in trucks if t["truck_code"] == "TRK-101")
    t102 = next(t for t in trucks if t["truck_code"] == "TRK-102")
    edges = client.get("/api/road-network/edges", headers=mgr_hdr).json()

    # 2. Push fresh live GPS positions for TRK-101 and nearby TRK-102
    assert client.post(
        f"/api/trucks/{t101['id']}/position",
        headers=mgr_hdr,
        json={"latitude": -23.5100, "longitude": 118.6160, "speed_kmh": 35.0, "heading_deg": 45.0, "data_origin": "live"},
    ).status_code == 200
    assert client.post(
        f"/api/trucks/{t102['id']}/position",
        headers=mgr_hdr,
        json={"latitude": -23.5080, "longitude": 118.6185, "speed_kmh": 30.0, "heading_deg": 225.0, "data_origin": "live"},
    ).status_code == 200

    # 3. Run initial allocation
    alloc = client.post("/api/optimization/allocate", headers=mgr_hdr, json={"use_cp_sat": False, "apply_immediately": True})
    assert alloc.status_code == 200
    assert alloc.json()["approval_status"] == "Approved"

    driver101_token = _login(client, "driver101", "Driver@12345")
    drv_hdr = {"Authorization": f"Bearer {driver101_token}"}

    before = client.get("/api/driver/my-assignment", headers=drv_hdr).json()
    assert before["my_truck"]["is_stale"] is False
    assert before["my_truck"]["is_live_gps"] is True
    assert before["destination"] is not None
    orig_exc_id = before["destination"]["id"]

    with client.websocket_connect(f"/ws/fleet?token={driver101_token}") as ws_d101:
        assert json.loads(ws_d101.receive_text())["type"] == "connected"

        # 4. Trigger excavator breakdown on TRK-101's assigned excavator -> auto-SAFR + WS push
        ev_res = client.post(
            "/api/events",
            headers=mgr_hdr,
            json={
                "event_type": "excavator_breakdown",
                "title": "Shovel breakdown on assigned excavator",
                "excavator_ids": [orig_exc_id],
                "trigger_optimization": True,
            },
        )
        assert ev_res.status_code == 201
        ws_msg = json.loads(ws_d101.receive_text())
        assert ws_msg["type"] == "driver_dispatch_updated"
        new_exc_id = ws_msg["payload"]["excavator_id"]
        assert new_exc_id != orig_exc_id

        # 5. Close a road edge -> driver receives road_status_updated and updated A* awareness
        closed_edge = edges[2]
        assert client.put(
            f"/api/road-network/edges/{closed_edge['id']}",
            headers=mgr_hdr,
            json={"is_available": False, "is_restricted": True},
        ).status_code == 200
        road_msg = json.loads(ws_d101.receive_text())
        assert road_msg["type"] == "road_status_updated"

    # 6. Verify Driver Awareness API reflects new destination, valid A* route avoiding closed edge, nearby truck, and map context
    after = client.get("/api/driver/my-assignment?nearby_radius_km=2.0", headers=drv_hdr).json()
    assert after["destination"]["id"] == new_exc_id
    assert after["route"]["reachable"] is True
    assert closed_edge["id"] not in (after["route"]["edge_path"] or [])
    assert len(after["navigation"]["turn_by_turn"]) >= 2
    assert any(p["truck_code"] == "TRK-102" for p in after["nearby_trucks"])
    assert len(after["map_context"]["edges"]) == 10

    # 7. Deactivate a truck via shift-setup -> verify cached route and active assignment cleared
    shift = client.post(
        "/api/optimization/shift-setup",
        headers=mgr_hdr,
        json={"active_truck_count": 5},
    )
    assert shift.status_code == 200
    trucks_after = client.get("/api/trucks?include_inactive=true", headers=mgr_hdr).json()
    inactive = [t for t in trucks_after if not t["is_active"]]
    assert len(inactive) == 5
    for tr in inactive:
        assert tr["assigned_excavator_id"] is None
