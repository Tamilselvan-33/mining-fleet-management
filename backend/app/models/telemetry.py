from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from app.core.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class FuelRecord(Base):
    __tablename__ = "fuel_records"

    id = Column(Integer, primary_key=True, index=True)
    truck_id = Column(Integer, ForeignKey("trucks.id", ondelete="CASCADE"), nullable=False, index=True)
    activity_type = Column(String(40), nullable=False)  # loaded_travel, empty_travel, idling, loading, dumping
    duration_min = Column(Float, nullable=False)
    fuel_liters = Column(Float, nullable=False)
    is_estimated = Column(Boolean, default=True, nullable=False)
    data_origin = Column(String(30), default="manual", nullable=False)
    recorded_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class ProductionRecord(Base):
    __tablename__ = "production_records"

    id = Column(Integer, primary_key=True, index=True)
    truck_id = Column(Integer, ForeignKey("trucks.id", ondelete="CASCADE"), nullable=False, index=True)
    excavator_id = Column(Integer, ForeignKey("excavators.id"), nullable=False, index=True)
    dump_site_id = Column(Integer, ForeignKey("dump_sites.id"), nullable=True)
    tonnes_hauled = Column(Float, nullable=False)
    cycle_time_min = Column(Float, nullable=False)
    waiting_time_min = Column(Float, default=0.0, nullable=False)
    is_estimated = Column(Boolean, default=False, nullable=False)
    data_origin = Column(String(30), default="manual", nullable=False)
    recorded_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class DataSourceConnection(Base):
    __tablename__ = "data_source_connections"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), unique=True, nullable=False)
    connector_type = Column(String(40), nullable=False)  # gps_feed, fms_connector, telemetry_api, csv_import
    endpoint_url = Column(String(255), nullable=True)
    status = Column(String(80), default="Not connected — awaiting configuration.", nullable=False)
    is_configured = Column(Boolean, default=False, nullable=False)
    config_schema_json = Column(JSON, nullable=True)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
