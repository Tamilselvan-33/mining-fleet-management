from datetime import datetime, timedelta, timezone
import pytest

from app.models.equipment import Truck, TruckPosition
from app.models.road_network import RoadEdge, RoadNode
from app.services.gps_service import (
    InvalidGpsDataError,
    OutdatedGpsUpdateError,
    evaluate_gps_freshness,
    record_truck_gps_update,
    resolve_road_position,
    validate_gps_payload,
)


def _login(client, username, password):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_gps_payload_validation_rejects_invalid_values():
    # Invalid coordinates
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=95.0, longitude=118.6)
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=-91.0, longitude=118.6)
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=-23.5, longitude=185.0)
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=None, longitude=118.6)
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=float("nan"), longitude=118.6)

    # Invalid speed & heading
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=-23.5, longitude=118.6, speed_kmh=-5.0)
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=-23.5, longitude=118.6, speed_kmh=140.0)
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=-23.5, longitude=118.6, heading_deg=-1.0)
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=-23.5, longitude=118.6, heading_deg=360.0)

    # Future timestamp beyond skew tolerance
    future = datetime.now(timezone.utc) + timedelta(minutes=10)
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=-23.5, longitude=118.6, recorded_at=future)

    # Invalid data_origin
    with pytest.raises(InvalidGpsDataError):
        validate_gps_payload(latitude=-23.5, longitude=118.6, data_origin="fabricated")


def test_road_position_matching_and_insufficient_gps_guard(db_session):
    n1 = RoadNode(node_code="N-Y", name="Yard", node_type="yard", latitude=-23.5150, longitude=118.6100, is_intersection=False)
    n2 = RoadNode(node_code="N-I", name="North Int", node_type="intersection", latitude=-23.5100, longitude=118.6160, is_intersection=True)
    db_session.add_all([n1, n2])
    db_session.flush()
    edge = RoadEdge(edge_code="E-1", name="Yard Haul Road", from_node_id=n1.id, to_node_id=n2.id, distance_km=0.83)
    db_session.add(edge)
    db_session.commit()

    # Mid-segment GPS coordinate on the haul road
    mid = resolve_road_position(db_session, -23.5125, 118.6130)
    assert mid["sufficient"] is True
    assert mid["current_edge_id"] == edge.id
    assert mid["nearest_intersection"]["node_code"] == "N-I"

    # Far-away GPS coordinate (~50 km away) must NOT assign an incorrect road position
    far = resolve_road_position(db_session, -24.0000, 119.0000)
    assert far["sufficient"] is False
    assert far["current_node_id"] is None
    assert far["current_edge_id"] is None
    assert far["nearest_intersection"] is None


def test_gps_stale_detection_old_rejection_and_duplicates(db_session):
    truck = Truck(
        truck_code="TRK-G1",
        name="GPS Test Truck",
        payload_capacity_tonnes=150.0,
        max_speed_kmh=50.0,
        latitude=-23.5100,
        longitude=118.6160,
    )
    db_session.add(truck)
    db_session.commit()

    t_now = datetime.now(timezone.utc)
    t_older = t_now - timedelta(seconds=30)

    # Record fresh live GPS update
    res = record_truck_gps_update(
        db=db_session,
        truck=truck,
        latitude=-23.5105,
        longitude=118.6165,
        speed_kmh=32.5,
        heading_deg=145.0,
        recorded_at=t_now,
        data_origin="live",
        now=t_now,
    )
    assert res["accepted"] is True
    assert truck.heading_deg == 145.0
    assert res["freshness"]["is_stale"] is False
    assert res["freshness"]["is_live_gps"] is True
    assert res["freshness"]["freshness_status"] == "live"

    # Duplicate update with identical timestamp & values is ignored idempotently
    dup = record_truck_gps_update(
        db=db_session,
        truck=truck,
        latitude=-23.5105,
        longitude=118.6165,
        speed_kmh=32.5,
        heading_deg=145.0,
        recorded_at=t_now,
        data_origin="live",
        now=t_now,
    )
    assert dup["accepted"] is False
    assert dup["duplicate"] is True
    assert db_session.query(TruckPosition).filter(TruckPosition.truck_id == truck.id).count() == 1

    # Older timestamp must NOT overwrite newer position
    with pytest.raises(OutdatedGpsUpdateError):
        record_truck_gps_update(
            db=db_session,
            truck=truck,
            latitude=-23.5200,
            longitude=118.6200,
            speed_kmh=20.0,
            heading_deg=10.0,
            recorded_at=t_older,
            data_origin="live",
            now=t_now,
        )
    assert truck.latitude == -23.5105
    assert truck.heading_deg == 145.0

    # Stale detection after threshold expires
    future_eval = t_now + timedelta(seconds=200)
    stale_info = evaluate_gps_freshness(truck, stale_threshold_sec=120, now=future_eval)
    assert stale_info["is_stale"] is True
    assert stale_info["is_live_gps"] is False
    assert stale_info["position_age_sec"] >= 200.0
    assert "stale" in stale_info["gps_warning"].lower()


def test_gps_api_endpoints_and_origin_labelling(client):
    admin_token = _login(client, "admin", "Admin@12345")
    disp_token = _login(client, "dispatcher", "Dispatch@12345")
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}
    disp_hdr = {"Authorization": f"Bearer {disp_token}"}

    # Seed road network + demo trucks
    assert client.post("/api/demo/seed", headers=admin_hdr).status_code == 200
    trucks = client.get("/api/trucks", headers=disp_hdr).json()
    t_id = trucks[0]["id"]

    # Configure stale threshold to 30 seconds
    cfg = client.put("/api/gps/settings", headers=admin_hdr, json={"stale_gps_threshold_sec": 30})
    assert cfg.status_code == 200
    assert cfg.json()["stale_gps_threshold_sec"] == 30

    # Invalid coordinates / speed / heading rejected by API (422 / 400)
    assert client.post(
        f"/api/trucks/{t_id}/position",
        headers=disp_hdr,
        json={"latitude": 99.0, "longitude": 118.61, "speed_kmh": 20, "heading_deg": 90},
    ).status_code == 422
    assert client.post(
        f"/api/trucks/{t_id}/position",
        headers=disp_hdr,
        json={"latitude": -23.51, "longitude": 118.61, "speed_kmh": -2, "heading_deg": 90},
    ).status_code == 422
    assert client.post(
        f"/api/trucks/{t_id}/position",
        headers=disp_hdr,
        json={"latitude": -23.51, "longitude": 118.61, "speed_kmh": 20, "heading_deg": 360},
    ).status_code == 422

    # Valid demonstration GPS update
    t1 = datetime.now(timezone.utc) - timedelta(seconds=10)
    r_demo = client.post(
        f"/api/trucks/{t_id}/position",
        headers=disp_hdr,
        json={
            "latitude": -23.5100,
            "longitude": 118.6160,
            "speed_kmh": 35.0,
            "heading_deg": 75.5,
            "recorded_at": t1.isoformat(),
            "data_origin": "demonstration",
        },
    )
    assert r_demo.status_code == 200
    body_demo = r_demo.json()
    assert body_demo["accepted"] is True
    assert body_demo["truck"]["heading_deg"] == 75.5
    assert body_demo["truck"]["data_origin"] == "demonstration"
    assert body_demo["freshness"]["is_stale"] is False
    assert body_demo["freshness"]["is_live_gps"] is False
    assert body_demo["road_position"]["sufficient"] is True
    assert body_demo["road_position"]["nearest_intersection"]["node_code"] == "N-INT1"

    # Older update rejected with 409
    t_old = t1 - timedelta(seconds=60)
    r_old = client.post(
        f"/api/trucks/{t_id}/position",
        headers=disp_hdr,
        json={
            "latitude": -23.5200,
            "longitude": 118.6200,
            "speed_kmh": 15.0,
            "heading_deg": 10.0,
            "recorded_at": t_old.isoformat(),
            "data_origin": "manual",
        },
    )
    assert r_old.status_code == 409

    # Newer manual update accepted and persisted in history
    t2 = datetime.now(timezone.utc)
    r_manual = client.post(
        f"/api/trucks/{t_id}/position",
        headers=disp_hdr,
        json={
            "latitude": -23.5050,
            "longitude": 118.6220,
            "speed_kmh": 41.0,
            "heading_deg": 180.0,
            "recorded_at": t2.isoformat(),
            "data_origin": "manual",
        },
    )
    assert r_manual.status_code == 200
    assert r_manual.json()["truck"]["heading_deg"] == 180.0
    assert r_manual.json()["truck"]["data_origin"] == "manual"
    assert r_manual.json()["freshness"]["is_live_gps"] is False

    # Check GET /api/trucks/{id} & /positions history
    tr_get = client.get(f"/api/trucks/{t_id}", headers=disp_hdr).json()
    assert tr_get["heading_deg"] == 180.0
    assert tr_get["road_position"]["current_node_code"] == "N-INT2"

    hist = client.get(f"/api/trucks/{t_id}/positions", headers=disp_hdr).json()
    assert len(hist) == 2
    assert hist[0]["heading_deg"] == 180.0
    assert hist[1]["heading_deg"] == 75.5
