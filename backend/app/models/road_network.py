from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, UniqueConstraint
from app.core.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class RoadNode(Base):
    __tablename__ = "road_nodes"

    id = Column(Integer, primary_key=True, index=True)
    node_code = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(120), nullable=False)
    node_type = Column(String(40), nullable=False)  # intersection, excavator, dump_site, junction, yard
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    elevation_m = Column(Float, default=0.0, nullable=False)
    is_intersection = Column(Boolean, default=False, nullable=False)
    data_origin = Column(String(30), default="manual", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class RoadEdge(Base):
    __tablename__ = "road_edges"
    __table_args__ = (
        UniqueConstraint("from_node_id", "to_node_id", name="uq_road_edge_nodes"),
    )

    id = Column(Integer, primary_key=True, index=True)
    edge_code = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(120), nullable=False)
    from_node_id = Column(Integer, ForeignKey("road_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    to_node_id = Column(Integer, ForeignKey("road_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    distance_km = Column(Float, nullable=False)
    max_speed_kmh = Column(Float, default=45.0, nullable=False)
    current_speed_kmh = Column(Float, default=40.0, nullable=False)
    road_condition = Column(String(30), default="Good", nullable=False)  # Good, Fair, Poor, Wet
    condition_factor = Column(Float, default=1.0, nullable=False)  # >= 1.0 multiplier
    congestion_level = Column(Float, default=0.0, nullable=False)  # 0.0 to 1.0
    is_available = Column(Boolean, default=True, nullable=False)
    is_restricted = Column(Boolean, default=False, nullable=False)
    is_bidirectional = Column(Boolean, default=True, nullable=False)
    data_origin = Column(String(30), default="manual", nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class IntersectionReservation(Base):
    __tablename__ = "intersection_reservations"

    id = Column(Integer, primary_key=True, index=True)
    node_id = Column(Integer, ForeignKey("road_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    truck_id = Column(Integer, ForeignKey("trucks.id", ondelete="CASCADE"), nullable=False, index=True)
    approach_edge_id = Column(Integer, ForeignKey("road_edges.id"), nullable=True)
    exit_edge_id = Column(Integer, ForeignKey("road_edges.id"), nullable=True)
    movement_direction = Column(String(60), nullable=False)
    estimated_arrival = Column(DateTime(timezone=True), nullable=False, index=True)
    reserved_until = Column(DateTime(timezone=True), nullable=False)
    waiting_delay_sec = Column(Float, default=0.0, nullable=False)
    status = Column(String(30), default="Reserved", nullable=False)  # Reserved, Active, Completed, Conflict_Delayed, Cancelled
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class RouteHistory(Base):
    __tablename__ = "route_history"

    id = Column(Integer, primary_key=True, index=True)
    truck_id = Column(Integer, ForeignKey("trucks.id", ondelete="CASCADE"), nullable=False, index=True)
    from_node_id = Column(Integer, ForeignKey("road_nodes.id"), nullable=False)
    to_node_id = Column(Integer, ForeignKey("road_nodes.id"), nullable=False)
    node_path = Column(JSON, nullable=False)
    edge_path = Column(JSON, nullable=False)
    total_distance_km = Column(Float, nullable=False)
    estimated_travel_min = Column(Float, nullable=False)
    congestion_penalty = Column(Float, default=0.0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
