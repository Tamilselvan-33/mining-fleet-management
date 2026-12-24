import csv
import io
from datetime import datetime, timezone
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from sqlalchemy.orm import Session

from app.models.equipment import Excavator, Truck
from app.models.events import OperationalEvent
from app.models.optimization import AssignmentHistory, OptimizationRun
from app.models.telemetry import FuelRecord, ProductionRecord


def generate_fleet_performance_csv(db: Session) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Truck Code", "Name", "Status", "Payload (t)", "Max Speed (km/h)",
        "Assigned Excavator ID", "Data Origin", "Last Updated",
    ])
    for t in db.query(Truck).order_by(Truck.truck_code).all():
        writer.writerow([
            t.truck_code,
            t.name,
            t.status,
            t.payload_capacity_tonnes,
            t.max_speed_kmh,
            t.assigned_excavator_id or "Unassigned",
            t.data_origin,
            t.last_updated.isoformat() if t.last_updated else "",
        ])
    return output.getvalue()


def generate_fleet_performance_pdf(db: Session) -> bytes:
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter
    y = height - 50

    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, y, "Stability-Aware Intelligent Mining Fleet Management System")
    y -= 18
    c.setFont("Helvetica", 10)
    c.drawString(40, y, f"Fleet & Optimization Summary Report — Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    y -= 24

    trucks = db.query(Truck).all()
    excavators = db.query(Excavator).all()
    runs = db.query(OptimizationRun).order_by(OptimizationRun.created_at.desc()).limit(10).all()
    events = db.query(OperationalEvent).order_by(OperationalEvent.occurred_at.desc()).limit(10).all()
    fuel_total = sum(r.fuel_liters for r in db.query(FuelRecord).all())
    prod_total = sum(r.tonnes_hauled for r in db.query(ProductionRecord).all())
    changes_total = db.query(AssignmentHistory).filter(AssignmentHistory.was_preserved == False).count()

    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, y, "1. Fleet Summary")
    y -= 16
    c.setFont("Helvetica", 10)
    c.drawString(50, y, f"Total Trucks: {len(trucks)} | Total Excavators: {len(excavators)}")
    y -= 14
    c.drawString(50, y, f"Total Estimated/Recorded Fuel: {fuel_total:.1f} L | Material Hauled: {prod_total:.1f} t")
    y -= 14
    c.drawString(50, y, f"Historical Assignment Changes: {changes_total}")
    y -= 24

    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, y, "2. Recent Optimization Runs")
    y -= 16
    c.setFont("Helvetica", 9)
    for r in runs:
        line = (
            f"Run #{r.id} [{r.run_type}] | Solver: {r.solver_used} | Status: {r.status} "
            f"| Changed: {r.assignments_changed_count} | Preserved: {len(r.preserved_truck_ids or [])} "
            f"| Approval: {r.approval_status}"
        )
        c.drawString(50, y, line[:105])
        y -= 13
        if y < 80:
            c.showPage()
            y = height - 50

    y -= 12
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, y, "3. Recent Operational Events")
    y -= 16
    c.setFont("Helvetica", 9)
    for ev in events:
        line = f"Event #{ev.id} [{ev.severity}] {ev.event_type}: {ev.title} ({ev.status})"
        c.drawString(50, y, line[:105])
        y -= 13
        if y < 60:
            c.showPage()
            y = height - 50

    c.save()
    return buffer.getvalue()
