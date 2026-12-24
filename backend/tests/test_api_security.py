def _login(client, username, password):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_invalid_login_and_role_restrictions(client):
    bad = client.post("/api/auth/login", json={"username": "admin", "password": "wrongpassword"})
    assert bad.status_code == 401

    unauth = client.get("/api/trucks")
    assert unauth.status_code == 401

    viewer_token = _login(client, "viewer", "Viewer@12345")
    res = client.post(
        "/api/trucks",
        headers={"Authorization": f"Bearer {viewer_token}"},
        json={
            "truck_code": "T-UNAUTH", "name": "Unauth", "payload_capacity_tonnes": 100,
            "max_speed_kmh": 40, "latitude": -23.5, "longitude": 118.6,
        },
    )
    assert res.status_code == 403


def test_end_to_end_fleet_workflow_and_audit_logs(client):
    admin_token = _login(client, "admin", "Admin@12345")
    dispatcher_token = _login(client, "dispatcher", "Dispatch@12345")
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}
    disp_hdr = {"Authorization": f"Bearer {dispatcher_token}"}

    # 1. Seed demonstration dataset
    seed_res = client.post("/api/demo/seed", headers=admin_hdr)
    assert seed_res.status_code == 200

    # 2. Initial allocation
    alloc_res = client.post(
        "/api/optimization/allocate",
        headers=admin_hdr,
        json={"use_cp_sat": False, "apply_immediately": True},
    )
    assert alloc_res.status_code == 200
    assert alloc_res.json()["status"] == "completed"
    assert alloc_res.json()["approval_status"] == "Approved"

    # 3. Trigger excavator breakdown event -> triggers SAFR
    excs = client.get("/api/excavators", headers=disp_hdr).json()
    target_exc_id = excs[0]["id"]
    ev_res = client.post(
        "/api/events",
        headers=disp_hdr,
        json={
            "event_type": "excavator_breakdown",
            "title": "Hydraulic failure on EX-01",
            "excavator_ids": [target_exc_id],
            "trigger_optimization": True,
        },
    )
    assert ev_res.status_code == 201
    run_id = ev_res.json()["optimization_run_id"]
    assert run_id is not None

    # 4. Event deduplication check
    dup_res = client.post(
        "/api/events",
        headers=disp_hdr,
        json={
            "event_type": "excavator_breakdown",
            "title": "Hydraulic failure on EX-01",
            "excavator_ids": [target_exc_id],
            "trigger_optimization": True,
        },
    )
    assert dup_res.status_code == 201
    assert dup_res.json()["deduplicated"] is True

    # 5. Verify SAFR reallocation was automatically applied (no manual middleman needed)
    safr_res = client.get(f"/api/reallocation/{run_id}", headers=disp_hdr)
    assert safr_res.status_code == 200
    assert safr_res.json()["approval_status"] == "Approved"

    # 6. Admin Shift Auto-Setup (number of trucks + today's location -> auto-allocate)
    nodes = client.get("/api/road-network/nodes", headers=admin_hdr).json()
    shift_res = client.post(
        "/api/optimization/shift-setup",
        headers=admin_hdr,
        json={"active_truck_count": 6, "default_node_id": nodes[0]["id"]},
    )
    assert shift_res.status_code == 200
    assert shift_res.json()["approval_status"] == "Approved"
    assert len(shift_res.json()["recommendations"]) == 6

    # 7. Driver login & Driver Portal isolation
    driver_token = _login(client, "driver101", "Driver@12345")
    drv_hdr = {"Authorization": f"Bearer {driver_token}"}
    drv_me = client.get("/api/driver/my-assignment", headers=drv_hdr)
    assert drv_me.status_code == 200
    assert drv_me.json()["my_truck"]["truck_code"] == "TRK-101"
    assert drv_me.json()["target_excavator"] is not None
    assert len(drv_me.json()["other_trucks"]) >= 1
    # Driver cannot run optimization or modify settings
    assert client.post("/api/optimization/allocate", headers=drv_hdr, json={}).status_code == 403

    # 6. Reports & Benchmark & Audit Logs
    csv_rep = client.get("/api/reports/export/csv", headers=disp_hdr)
    assert csv_rep.status_code == 200
    assert "Truck Code" in csv_rep.text

    pdf_rep = client.get("/api/reports/export/pdf", headers=disp_hdr)
    assert pdf_rep.status_code == 200
    assert pdf_rep.content.startswith(b"%PDF")

    bench = client.post(
        "/api/calibration/benchmark",
        headers=admin_hdr,
        json={"disrupted_excavator_ids": [target_exc_id]},
    )
    assert bench.status_code == 200
    assert "baseline_method" in bench.json() and "safr_method" in bench.json()

    audits = client.get("/api/audit-logs", headers=admin_hdr).json()
    assert len(audits) >= 4
