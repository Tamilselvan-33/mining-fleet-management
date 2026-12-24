from app.models.equipment import Excavator, Truck
from app.models.optimization import OptimizationParameters
from app.services.optimizer import run_initial_allocation


def _get_params(db) -> OptimizationParameters:
    return db.query(OptimizationParameters).filter(OptimizationParameters.is_active == True).first()


def test_normal_multi_truck_allocation(db_session):
    params = _get_params(db_session)
    e1 = Excavator(
        excavator_code="EX-1", name="Exc 1", loading_capacity_tonnes=200,
        loading_rate_tonnes_per_min=50, latitude=-23.50, longitude=118.61,
        location_name="North", max_queue_capacity=4,
    )
    e2 = Excavator(
        excavator_code="EX-2", name="Exc 2", loading_capacity_tonnes=200,
        loading_rate_tonnes_per_min=50, latitude=-23.52, longitude=118.63,
        location_name="South", max_queue_capacity=4,
    )
    db_session.add_all([e1, e2])
    db_session.flush()

    for i in range(5):
        db_session.add(
            Truck(
                truck_code=f"T-{i+1}", name=f"Truck {i+1}", payload_capacity_tonnes=150,
                max_speed_kmh=45, latitude=-23.50 - (i * 0.004), longitude=118.61,
            )
        )
    db_session.commit()

    res = run_initial_allocation(db_session, params)
    assert res["status"] == "completed"
    assert len(res["assignments"]) == 5
    # Verify multiple trucks assigned to at least one excavator
    counts = {}
    for eid in res["assignments"].values():
        counts[eid] = counts.get(eid, 0) + 1
    assert max(counts.values()) >= 2


def test_capacity_mismatch_and_unavailable_equipment(db_session):
    params = _get_params(db_session)
    e_small = Excavator(
        excavator_code="EX-S", name="Small Exc", loading_capacity_tonnes=100,
        loading_rate_tonnes_per_min=30, latitude=-23.50, longitude=118.61,
        location_name="West", max_queue_capacity=3,
    )
    e_down = Excavator(
        excavator_code="EX-D", name="Down Exc", loading_capacity_tonnes=250,
        loading_rate_tonnes_per_min=50, latitude=-23.50, longitude=118.61,
        location_name="East", status="Breakdown", is_available=False, max_queue_capacity=3,
    )
    db_session.add_all([e_small, e_down])
    db_session.flush()

    t_heavy = Truck(
        truck_code="T-HEAVY", name="Heavy Truck", payload_capacity_tonnes=200,
        max_speed_kmh=40, latitude=-23.50, longitude=118.61,
    )
    t_down = Truck(
        truck_code="T-DOWN", name="Broken Truck", payload_capacity_tonnes=80,
        max_speed_kmh=40, latitude=-23.50, longitude=118.61, status="Breakdown",
    )
    db_session.add_all([t_heavy, t_down])
    db_session.commit()

    res = run_initial_allocation(db_session, params)
    assert res["status"] == "infeasible"
    assert "explanation" in res
    assert len(res["infeasibility_notes"]) >= 1


def test_reassignment_penalty_discourages_unnecessary_switch(db_session):
    params = _get_params(db_session)
    params.lambda_reassignment = 0.80  # High stability weight
    db_session.commit()

    e1 = Excavator(
        excavator_code="EX-1", name="Exc 1", loading_capacity_tonnes=200,
        loading_rate_tonnes_per_min=50, latitude=-23.50, longitude=118.61,
        location_name="North", max_queue_capacity=3,
    )
    e2 = Excavator(
        excavator_code="EX-2", name="Exc 2", loading_capacity_tonnes=200,
        loading_rate_tonnes_per_min=50, latitude=-23.5005, longitude=118.6105,
        location_name="Near North", max_queue_capacity=3,
    )
    db_session.add_all([e1, e2])
    db_session.flush()

    t1 = Truck(
        truck_code="T-1", name="Truck 1", payload_capacity_tonnes=150,
        max_speed_kmh=45, latitude=-23.5005, longitude=118.6105,
        assigned_excavator_id=e1.id, status="Assigned",
    )
    db_session.add(t1)
    db_session.commit()

    res = run_initial_allocation(db_session, params)
    assert res["status"] == "completed"
    assert res["assignments"][t1.id] == e1.id
