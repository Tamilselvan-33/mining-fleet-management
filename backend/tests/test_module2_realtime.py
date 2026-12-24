import json
import pytest
from starlette.websockets import WebSocketDisconnect

from app.models.equipment import Excavator, Truck
from app.models.optimization import OptimizationParameters, OptimizationRecommendation, OptimizationRun
from app.models.road_network import RoadEdge, RoadNode, RouteHistory
from app.models.user import AuditLog, User
from app.services.safr_engine import (
    apply_reallocation_decision,
    evaluate_and_auto_apply_reallocation,
    run_safr_reoptimization,
)


def _login(client, username, password):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_auto_approval_rejects_non_improving_churn_and_respects_reassignment_penalty(db_session):
    params = db_session.query(OptimizationParameters).filter(OptimizationParameters.is_active == True).first()
    params.lambda_reassignment = 0.80
    db_session.commit()

    e1 = Excavator(
        excavator_code="EX-1", name="Exc 1", loading_capacity_tonnes=200,
        loading_rate_tonnes_per_min=50, latitude=-23.50, longitude=118.61,
        location_name="North", max_queue_capacity=4,
    )
    e2 = Excavator(
        excavator_code="EX-2", name="Exc 2", loading_capacity_tonnes=200,
        loading_rate_tonnes_per_min=50, latitude=-23.505, longitude=118.615,
        location_name="South", max_queue_capacity=4,
    )
    db_session.add_all([e1, e2])
    db_session.flush()

    t1 = Truck(
        truck_code="T-1", name="Truck 1", payload_capacity_tonnes=150,
        max_speed_kmh=45, latitude=-23.50, longitude=118.61,
        assigned_excavator_id=e1.id, status="Assigned",
    )
    db_session.add(t1)
    db_session.commit()

    # Craft a run proposing to switch T-1 from e1 to farther e2 when e1 is feasible and penalty makes switch worse
    run = OptimizationRun(
        run_type="safr_reallocation",
        solver_used="ortools_cp_sat",
        status="completed",
        triggered_by_user="system",
        parameter_version=params.version,
        affected_truck_ids=[t1.id],
        preserved_truck_ids=[],
        assignments_changed_count=1,
        approval_status="Pending",
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        OptimizationRecommendation(
            optimization_run_id=run.id,
            truck_id=t1.id,
            previous_excavator_id=e1.id,
            recommended_excavator_id=e2.id,
            is_affected=True,
            is_changed=True,
            assignment_cost=1.2,
            reason="Test non-improving switch",
        )
    )
    db_session.commit()

    admin_user = db_session.query(User).filter(User.username == "admin").first()
    res_run = evaluate_and_auto_apply_reallocation(db_session, run, admin_user, params)
    assert res_run.approval_status == "Rejected"
    db_session.refresh(t1)
    assert t1.assigned_excavator_id == e1.id

    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.resource_id == str(run.id), AuditLog.action == "reallocation_auto_rejected")
        .first()
    )
    assert audit is not None
    assert "performance_comparison" in audit.details


def test_auto_approval_applies_genuinely_better_allocation_and_records_comparison(db_session):
    params = db_session.query(OptimizationParameters).filter(OptimizationParameters.is_active == True).first()
    params.lambda_reassignment = 0.05
    db_session.commit()

    e1 = Excavator(
        excavator_code="EX-1", name="Far Exc", loading_capacity_tonnes=200,
        loading_rate_tonnes_per_min=30, latitude=-23.54, longitude=118.65,
        location_name="Far Pit", max_queue_capacity=4,
    )
    e2 = Excavator(
        excavator_code="EX-2", name="Near Exc", loading_capacity_tonnes=200,
        loading_rate_tonnes_per_min=60, latitude=-23.50, longitude=118.61,
        location_name="Near Pit", max_queue_capacity=4,
    )
    db_session.add_all([e1, e2])
    db_session.flush()

    t1 = Truck(
        truck_code="T-1", name="Truck 1", payload_capacity_tonnes=150,
        max_speed_kmh=45, latitude=-23.50, longitude=118.61,
        assigned_excavator_id=e1.id, status="Assigned",
    )
    db_session.add(t1)
    db_session.commit()

    run = run_safr_reoptimization(db_session, params, triggered_by_user="system", force_expand=True)
    admin_user = db_session.query(User).filter(User.username == "admin").first()
    applied = evaluate_and_auto_apply_reallocation(db_session, run, admin_user, params)
    assert applied.approval_status == "Approved"
    db_session.refresh(t1)
    assert t1.assigned_excavator_id == e2.id

    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.resource_id == str(run.id), AuditLog.action == "reallocation_auto_approved")
        .first()
    )
    assert audit is not None
    comp = audit.details["performance_comparison"]
    assert comp["cost_improvement"] > 0
    assert comp["new_total_cost"] < comp["previous_total_cost"]


def test_safety_validation_blocks_unsafe_allocation(db_session):
    n1 = RoadNode(node_code="N1", name="Yard", node_type="yard", latitude=-23.50, longitude=118.60)
    n2 = RoadNode(node_code="N2", name="Ex1", node_type="excavator", latitude=-23.51, longitude=118.61)
    db_session.add_all([n1, n2])
    db_session.flush()
    # Road is closed
    db_session.add(RoadEdge(edge_code="E1", name="Closed Road", from_node_id=n1.id, to_node_id=n2.id, distance_km=1.0, is_available=False))

    e_small = Excavator(
        excavator_code="EX-S", name="Small", loading_capacity_tonnes=100,
        loading_rate_tonnes_per_min=40, latitude=-23.51, longitude=118.61,
        location_name="Pit", node_id=n2.id, max_queue_capacity=4,
    )
    db_session.add(e_small)
    db_session.flush()

    t_heavy = Truck(
        truck_code="T-H", name="Heavy", payload_capacity_tonnes=200,
        max_speed_kmh=40, latitude=-23.50, longitude=118.60, current_node_id=n1.id,
    )
    db_session.add(t_heavy)
    db_session.commit()

    run = OptimizationRun(
        run_type="safr_reallocation", solver_used="ortools_cp_sat", status="completed",
        affected_truck_ids=[t_heavy.id], preserved_truck_ids=[], assignments_changed_count=1,
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        OptimizationRecommendation(
            optimization_run_id=run.id, truck_id=t_heavy.id,
            previous_excavator_id=None, recommended_excavator_id=e_small.id,
            is_affected=True, is_changed=True, assignment_cost=0.1, reason="Unsafe test",
        )
    )
    db_session.commit()

    admin_user = db_session.query(User).filter(User.username == "admin").first()
    params = db_session.query(OptimizationParameters).filter(OptimizationParameters.is_active == True).first()
    checked = evaluate_and_auto_apply_reallocation(db_session, run, admin_user, params)
    assert checked.approval_status == "Rejected"
    assert len(checked.constraint_violations) >= 2  # Capacity + closed road violation
    db_session.refresh(t_heavy)
    assert t_heavy.assigned_excavator_id is None


def test_websocket_jwt_auth_and_realtime_breakdown_workflow(client):
    admin_token = _login(client, "admin", "Admin@12345")
    manager_token = _login(client, "manager", "Manager@12345")
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}
    mgr_hdr = {"Authorization": f"Bearer {manager_token}"}

    # Unauthenticated / invalid token WebSocket connections must be rejected
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/fleet"):
            pass
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/fleet?token=invalid.jwt.token"):
            pass

    # Seed demo fleet & allocate initially
    assert client.post("/api/demo/seed", headers=admin_hdr).status_code == 200
    alloc = client.post("/api/optimization/allocate", headers=mgr_hdr, json={"use_cp_sat": False, "apply_immediately": True})
    assert alloc.status_code == 200

    driver101_token = _login(client, "driver101", "Driver@12345")
    driver102_token = _login(client, "driver102", "Driver@12345")

    trucks = client.get("/api/trucks", headers=mgr_hdr).json()
    t101 = next(t for t in trucks if t["truck_code"] == "TRK-101")
    t102 = next(t for t in trucks if t["truck_code"] == "TRK-102")
    t103 = next(t for t in trucks if t["truck_code"] == "TRK-103")

    with client.websocket_connect(f"/ws/fleet?token={manager_token}") as ws_mgr, \
         client.websocket_connect(f"/ws/fleet?token={driver101_token}") as ws_d101, \
         client.websocket_connect(f"/ws/fleet?token={driver102_token}") as ws_d102:

        # Initial connected greetings
        assert json.loads(ws_mgr.receive_text())["type"] == "connected"
        d1_conn = json.loads(ws_d101.receive_text())
        assert d1_conn["type"] == "connected"
        assert d1_conn["payload"]["assigned_truck_id"] == t101["id"]
        assert json.loads(ws_d102.receive_text())["type"] == "connected"

        # Ping/pong keep-alive
        ws_d101.send_text("ping")
        assert json.loads(ws_d101.receive_text())["type"] == "pong"

        # 1. GPS position update broadcasts to connected clients
        gps_res = client.post(
            f"/api/trucks/{t101['id']}/position",
            headers=mgr_hdr,
            json={"latitude": -23.5100, "longitude": 118.6160, "speed_kmh": 30, "heading_deg": 90, "data_origin": "live"},
        )
        assert gps_res.status_code == 200
        assert json.loads(ws_mgr.receive_text())["type"] == "gps_position_updated"
        assert json.loads(ws_d101.receive_text())["type"] == "gps_position_updated"
        assert json.loads(ws_d102.receive_text())["type"] == "gps_position_updated"

        # 2. Truck breakdown on TRK-103 -> SAFR + auto-approval + route recalc + WS notifications
        ev_res = client.post(
            "/api/events",
            headers=mgr_hdr,
            json={
                "event_type": "truck_breakdown",
                "title": "Engine fault on TRK-103",
                "truck_ids": [t103["id"]],
                "trigger_optimization": True,
            },
        )
        assert ev_res.status_code == 201

        mgr_msgs = [json.loads(ws_mgr.receive_text())["type"] for _ in range(2)]
        assert "operational_event" in mgr_msgs
        assert "reallocation_auto_applied" in mgr_msgs

        d1_notice = json.loads(ws_d101.receive_text())
        assert d1_notice["type"] == "fleet_disruption_notice"
        d2_notice = json.loads(ws_d102.receive_text())
        assert d2_notice["type"] == "fleet_disruption_notice"

        # 3. Excavator breakdown on TRK-101's excavator -> TRK-101 gets targeted driver_dispatch_updated with A* route
        t101_exc_id = t101["assigned_excavator_id"]
        ev_exc = client.post(
            "/api/events",
            headers=mgr_hdr,
            json={
                "event_type": "excavator_breakdown",
                "title": "Excavator hydraulic failure",
                "excavator_ids": [t101_exc_id],
                "trigger_optimization": True,
            },
        )
        assert ev_exc.status_code == 201

        mgr_exc_msgs = [json.loads(ws_mgr.receive_text())["type"] for _ in range(2)]
        assert "operational_event" in mgr_exc_msgs
        assert "reallocation_auto_applied" in mgr_exc_msgs

        d1_dispatch = json.loads(ws_d101.receive_text())
        assert d1_dispatch["type"] == "driver_dispatch_updated"
        assert d1_dispatch["payload"]["truck_id"] == t101["id"]
        assert d1_dispatch["payload"]["excavator_id"] != t101_exc_id
        assert d1_dispatch["payload"]["route"]["reachable"] is True
        assert len(d1_dispatch["payload"]["route"]["node_path"]) >= 2

        # 4. Road closure notification sent to drivers & operators
        edges = client.get("/api/road-network/edges", headers=mgr_hdr).json()
        road_upd = client.put(
            f"/api/road-network/edges/{edges[0]['id']}",
            headers=mgr_hdr,
            json={"is_available": False, "is_restricted": True},
        )
        assert road_upd.status_code == 200
        assert json.loads(ws_mgr.receive_text())["type"] == "road_status_updated"
        assert json.loads(ws_d101.receive_text())["type"] == "road_status_updated"


def test_driver_rbac_blocks_restricted_backend_endpoints(client):
    admin_token = _login(client, "admin", "Admin@12345")
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}
    assert client.post("/api/demo/seed", headers=admin_hdr).status_code == 200

    driver_token = _login(client, "driver101", "Driver@12345")
    drv_hdr = {"Authorization": f"Bearer {driver_token}"}

    restricted_gets = [
        "/api/trucks",
        "/api/excavators",
        "/api/events",
        "/api/reallocation/runs",
        "/api/analytics/overview",
        "/api/reports/export/csv",
        "/api/audit-logs",
        "/api/connectors",
        "/api/settings/optimization",
        "/api/users",
    ]
    for path in restricted_gets:
        assert client.get(path, headers=drv_hdr).status_code == 403, f"Expected 403 for driver on {path}"

    assert client.get("/api/driver/my-assignment", headers=drv_hdr).status_code == 200
