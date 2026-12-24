from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import ROLE_ADMINISTRATOR, ROLE_DISPATCHER, ROLE_DRIVER, ROLE_FLEET_MANAGER, require_roles
from app.models.equipment import Truck
from app.models.user import User
from app.services.driver_awareness import build_driver_awareness_package

router = APIRouter(tags=["Driver Portal"])


@router.get("/api/driver/my-assignment")
def get_my_driver_assignment(
    nearby_radius_km: float = Query(default=2.0, gt=0.05, le=50.0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_DRIVER, ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER, ROLE_DISPATCHER])),
):
    """
    Driver-focused awareness & navigation endpoint: returns current truck GPS/road state,
    active destination (excavator or dump site), A* turn-by-turn & alternative routes,
    nearby trucks with distance/heading/movement relation, traffic conflict alerts,
    intersection reservations, and full mine road network map context.
    """
    if not current_user.assigned_truck_id:
        raise HTTPException(
            status_code=404,
            detail="No truck is linked to your driver account. Contact an administrator.",
        )

    my_truck = db.query(Truck).filter(Truck.id == current_user.assigned_truck_id).first()
    if not my_truck:
        raise HTTPException(status_code=404, detail="Assigned truck not found.")

    return build_driver_awareness_package(
        db=db,
        my_truck=my_truck,
        nearby_radius_km=nearby_radius_km,
    )
