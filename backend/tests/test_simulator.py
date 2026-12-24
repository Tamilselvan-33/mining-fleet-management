def _login(client, username, password):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_complex_mine_simulator_steps_traffic_and_breakdown_reallocation(client):
    admin_token = _login(client, "admin", "Admin@12345")
    mgr_token = _login(client, "manager", "Manager@12345")
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}
    mgr_hdr = {"Authorization": f"Bearer {mgr_token}"}

    # 1. Load complex open-pit mine (14 nodes, 24 roads, 4 excavators, 2 dump sites, 12 trucks)
    load_res = client.post("/api/simulator/load-complex-mine", headers=admin_hdr)
    assert load_res.status_code == 200
    body = load_res.json()
    assert body["trucks"] == 12
    assert body["excavators"] == 4
    assert body["nodes"] == 14
    assert body["edges"] == 24

    trucks_before = client.get("/api/trucks", headers=mgr_hdr).json()
    t101_before = next(t for t in trucks_before if t["truck_code"] == "TRK-101")
    orig_lat, orig_lon = t101_before["latitude"], t101_before["longitude"]
    assert t101_before["assigned_excavator_id"] is not None
    assert t101_before["current_route_json"] is not None

    # 2. Step simulator multiple ticks -> trucks move along A* roads and cycle load/dump states
    for _ in range(5):
        step = client.post("/api/simulator/step", headers=mgr_hdr)
        assert step.status_code == 200
        assert step.json()["is_demonstration"] is True

    trucks_mid = client.get("/api/trucks", headers=mgr_hdr).json()
    t101_mid = next(t for t in trucks_mid if t["truck_code"] == "TRK-101")
    assert (t101_mid["latitude"], t101_mid["longitude"]) != (orig_lat, orig_lon)
    assert t101_mid["is_stale"] is False
    assert t101_mid["data_origin"] == "demonstration"

    # 3. Trigger truck breakdown on TRK-102 + excavator breakdown on TRK-101's excavator
    t102 = next(t for t in trucks_mid if t["truck_code"] == "TRK-102")
    ev_trk = client.post(
        "/api/events",
        headers=mgr_hdr,
        json={
            "event_type": "truck_breakdown",
            "title": "Real-time tire failure TRK-102",
            "truck_ids": [t102["id"]],
            "trigger_optimization": True,
        },
    )
    assert ev_trk.status_code == 201

    exc_id = t101_mid["assigned_excavator_id"]
    ev_exc = client.post(
        "/api/events",
        headers=mgr_hdr,
        json={
            "event_type": "excavator_breakdown",
            "title": "Excavator hydraulic breakdown",
            "excavator_ids": [exc_id],
            "trigger_optimization": True,
        },
    )
    assert ev_exc.status_code == 201
    run_id = ev_exc.json()["optimization_run_id"]
    safr_run = client.get(f"/api/reallocation/{run_id}", headers=mgr_hdr).json()
    assert safr_run["approval_status"] == "Approved"

    # 4. Step simulator again -> reassigned trucks continue moving along new A* routes
    step_after = client.post("/api/simulator/step", headers=mgr_hdr)
    assert step_after.status_code == 200

    # 5. Driver portal reflects updated destination & live awareness; driver blocked from simulator control
    driver_token = _login(client, "driver101", "Driver@12345")
    drv_hdr = {"Authorization": f"Bearer {driver_token}"}
    drv_view = client.get("/api/driver/my-assignment", headers=drv_hdr)
    assert drv_view.status_code == 200
    assert drv_view.json()["destination"]["id"] != exc_id
    assert len(drv_view.json()["map_context"]["edges"]) == 24
    assert client.post("/api/simulator/step", headers=drv_hdr).status_code == 403
