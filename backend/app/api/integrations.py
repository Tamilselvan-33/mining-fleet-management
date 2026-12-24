from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    OPERATOR_ROLES,
    ROLE_ADMINISTRATOR,
    ROLE_FLEET_MANAGER,
    record_audit_log,
    require_roles,
)
from app.models.telemetry import DataSourceConnection
from app.models.user import AuditLog, User
from app.services.csv_importer import (
    import_excavators_csv,
    import_gps_history_csv,
    import_road_network_csv,
    import_trucks_csv,
)
from app.services.demo_seeder import seed_demonstration_dataset

router = APIRouter(tags=["Imports, Connectors, Audit & Demo"])


@router.post("/api/imports/trucks")
async def upload_trucks_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    content = (await file.read()).decode("utf-8", errors="replace")
    report = import_trucks_csv(db, content)
    record_audit_log(db=db, action="csv_import_trucks", resource_type="import", user=current_user, details=report)
    return report


@router.post("/api/imports/excavators")
async def upload_excavators_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    content = (await file.read()).decode("utf-8", errors="replace")
    report = import_excavators_csv(db, content)
    record_audit_log(db=db, action="csv_import_excavators", resource_type="import", user=current_user, details=report)
    return report


@router.post("/api/imports/gps")
async def upload_gps_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    content = (await file.read()).decode("utf-8", errors="replace")
    report = import_gps_history_csv(db, content)
    record_audit_log(db=db, action="csv_import_gps", resource_type="import", user=current_user, details=report)
    return report


@router.post("/api/imports/road-network")
async def upload_road_network_csv(
    nodes_file: UploadFile = File(...),
    edges_file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    nodes_csv = (await nodes_file.read()).decode("utf-8", errors="replace")
    edges_csv = (await edges_file.read()).decode("utf-8", errors="replace")
    report = import_road_network_csv(db, nodes_csv, edges_csv)
    record_audit_log(db=db, action="csv_import_road_network", resource_type="import", user=current_user, details=report)
    return report


@router.get("/api/connectors")
def list_connectors(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    return db.query(DataSourceConnection).order_by(DataSourceConnection.id).all()


@router.put("/api/connectors/{connector_id}")
def configure_connector(
    connector_id: int,
    endpoint_url: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR])),
):
    conn = db.query(DataSourceConnection).filter(DataSourceConnection.id == connector_id).first()
    if not conn:
        raise HTTPException(status_code=404, detail="Connector not found.")
    conn.endpoint_url = endpoint_url
    conn.is_configured = bool(endpoint_url.strip())
    conn.status = "Configured — ready for connection test." if conn.is_configured else "Not connected — awaiting configuration."
    db.commit()
    db.refresh(conn)
    record_audit_log(
        db=db,
        action="connector_configured",
        resource_type="connector",
        resource_id=str(conn.id),
        user=current_user,
        details={"endpoint_url": endpoint_url},
    )
    return conn


@router.get("/api/audit-logs")
def list_audit_logs(db: Session = Depends(get_db), _: User = Depends(require_roles(OPERATOR_ROLES))):
    return db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(200).all()


@router.post("/api/demo/seed")
def seed_demo_data(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR, ROLE_FLEET_MANAGER])),
):
    res = seed_demonstration_dataset(db)
    record_audit_log(
        db=db,
        action="demo_dataset_seeded",
        resource_type="system",
        user=current_user,
        details=res,
        request=request,
    )
    return res
