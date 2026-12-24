from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text
from app.core.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class OperationalEvent(Base):
    __tablename__ = "operational_events"

    id = Column(Integer, primary_key=True, index=True)
    event_type = Column(String(60), nullable=False, index=True)
    # truck_breakdown, excavator_breakdown, road_closure, major_congestion,
    # equipment_available, equipment_unavailable, queue_increase, production_change
    severity = Column(String(20), nullable=False, index=True)  # Low, Medium, High, Critical
    priority = Column(Integer, default=3, nullable=False)  # 1 (highest) - 5
    title = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    dedup_key = Column(String(120), nullable=True, index=True)
    status = Column(String(30), default="Active", nullable=False, index=True)  # Active, Acknowledged, Resolved, Deduplicated
    requires_optimization = Column(Boolean, default=True, nullable=False)
    optimization_run_id = Column(Integer, nullable=True)
    reported_by = Column(String(80), nullable=True)
    data_origin = Column(String(30), default="manual", nullable=False)
    metadata_json = Column(JSON, nullable=True)
    occurred_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class EventAffectedEquipment(Base):
    __tablename__ = "event_affected_equipment"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("operational_events.id", ondelete="CASCADE"), nullable=False, index=True)
    equipment_type = Column(String(30), nullable=False)  # truck, excavator, road_edge
    equipment_id = Column(Integer, nullable=False)
    impact_role = Column(String(60), nullable=False)  # direct_source, assigned_to_failed_excavator, route_blocked, queue_impacted
