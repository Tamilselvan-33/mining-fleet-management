from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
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
from app.models.user import User
from app.services.demo_seeder import seed_complex_mine_dataset
from app.services.simulator import fleet_simulator

router = APIRouter(tags=["Real-Time Demonstration Simulator"])


class SimulatorStartRequest(BaseModel):
    speed_multiplier: float = Field(default=1.0, ge=0.5, le=10.0)


@router.get("/api/simulator/status")
def get_simulator_status(_: User = Depends(require_roles(OPERATOR_ROLES))):
    return fleet_simulator.status()


@router.post("/api/simulator/start")
async def start_simulator(
    payload: SimulatorStartRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    status_info = await fleet_simulator.start(speed_multiplier=payload.speed_multiplier)
    record_audit_log(
        db=db,
        action="simulator_started",
        resource_type="simulator",
        user=current_user,
        details={"speed_multiplier": payload.speed_multiplier},
        request=request,
    )
    return status_info


@router.post("/api/simulator/stop")
async def stop_simulator(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    status_info = await fleet_simulator.stop()
    record_audit_log(
        db=db,
        action="simulator_stopped",
        resource_type="simulator",
        user=current_user,
        request=request,
    )
    return status_info


@router.post("/api/simulator/step")
def step_simulator(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    return fleet_simulator.step_once(db)


@router.post("/api/simulator/load-complex-mine")
async def load_complex_mine(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    await fleet_simulator.stop()
    fleet_simulator.reset_state()
    res = seed_complex_mine_dataset(db, actor_user=current_user)
    record_audit_log(
        db=db,
        action="complex_mine_seeded",
        resource_type="system",
        user=current_user,
        details=res,
        request=request,
    )
    from app.api.ws import ws_manager

    ws_manager.broadcast_sync("simulator_tick", {"tick_count": 0, "reseeded": True})
    return res
