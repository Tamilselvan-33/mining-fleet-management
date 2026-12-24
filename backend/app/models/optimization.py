from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from app.core.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class OptimizationParameters(Base):
    __tablename__ = "optimization_parameters"

    id = Column(Integer, primary_key=True, index=True)
    version = Column(Integer, nullable=False, index=True)
    name = Column(String(120), nullable=False)
    alpha_travel_time = Column(Float, default=0.25, nullable=False)
    beta_waiting_time = Column(Float, default=0.25, nullable=False)
    gamma_fuel = Column(Float, default=0.15, nullable=False)
    lambda_reassignment = Column(Float, default=0.20, nullable=False)
    mu_congestion = Column(Float, default=0.15, nullable=False)
    max_acceptable_waiting_min = Column(Float, default=15.0, nullable=False)
    optimization_timeout_sec = Column(Integer, default=15, nullable=False)
    reallocation_expansion_limit = Column(Integer, default=5, nullable=False)
    congestion_threshold = Column(Float, default=0.75, nullable=False)
    event_cooldown_sec = Column(Integer, default=30, nullable=False)
    stale_gps_threshold_sec = Column(Integer, default=120, nullable=False)
    is_active = Column(Boolean, default=False, nullable=False, index=True)
    is_default_baseline = Column(Boolean, default=False, nullable=False)
    approved_by = Column(String(80), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class TruckAssignment(Base):
    __tablename__ = "truck_assignments"

    id = Column(Integer, primary_key=True, index=True)
    truck_id = Column(Integer, ForeignKey("trucks.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    excavator_id = Column(Integer, ForeignKey("excavators.id", ondelete="CASCADE"), nullable=False, index=True)
    dump_site_id = Column(Integer, ForeignKey("dump_sites.id"), nullable=True)
    optimization_run_id = Column(Integer, ForeignKey("optimization_runs.id"), nullable=True)
    assignment_cost = Column(Float, nullable=False)
    estimated_travel_min = Column(Float, nullable=False)
    estimated_waiting_min = Column(Float, nullable=False)
    estimated_fuel_liters = Column(Float, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    assigned_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AssignmentHistory(Base):
    __tablename__ = "assignment_history"

    id = Column(Integer, primary_key=True, index=True)
    truck_id = Column(Integer, ForeignKey("trucks.id", ondelete="CASCADE"), nullable=False, index=True)
    previous_excavator_id = Column(Integer, ForeignKey("excavators.id"), nullable=True)
    new_excavator_id = Column(Integer, ForeignKey("excavators.id"), nullable=True)
    optimization_run_id = Column(Integer, ForeignKey("optimization_runs.id"), nullable=True)
    reason = Column(String(255), nullable=False)
    changed_by = Column(String(80), nullable=True)
    was_preserved = Column(Boolean, default=False, nullable=False)
    recorded_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class OptimizationRun(Base):
    __tablename__ = "optimization_runs"

    id = Column(Integer, primary_key=True, index=True)
    run_type = Column(String(40), nullable=False, index=True)  # initial_allocation, safr_reallocation, manual_reoptimization
    solver_used = Column(String(60), nullable=False)  # ortools_min_cost_flow, ortools_cp_sat, safr_hybrid
    status = Column(String(30), nullable=False, index=True)  # pending, completed, infeasible, failed
    triggered_by_event_id = Column(Integer, ForeignKey("operational_events.id"), nullable=True)
    triggered_by_user = Column(String(80), nullable=True)
    parameter_version = Column(Integer, nullable=True)
    affected_truck_ids = Column(JSON, default=list, nullable=False)
    preserved_truck_ids = Column(JSON, default=list, nullable=False)
    expanded_to_full_fleet = Column(Boolean, default=False, nullable=False)
    expansion_reason = Column(Text, nullable=True)
    assignments_changed_count = Column(Integer, default=0, nullable=False)
    total_cost = Column(Float, nullable=True)
    expected_waiting_diff_min = Column(Float, default=0.0, nullable=False)
    expected_travel_diff_min = Column(Float, default=0.0, nullable=False)
    estimated_fuel_impact_liters = Column(Float, default=0.0, nullable=False)
    execution_duration_ms = Column(Float, default=0.0, nullable=False)
    infeasibility_explanation = Column(Text, nullable=True)
    constraint_violations = Column(JSON, default=list, nullable=False)
    approval_status = Column(String(30), default="Pending", nullable=False, index=True)  # Pending, Approved, Rejected, Auto_Applied_Initial
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class OptimizationRecommendation(Base):
    __tablename__ = "optimization_recommendations"

    id = Column(Integer, primary_key=True, index=True)
    optimization_run_id = Column(Integer, ForeignKey("optimization_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    truck_id = Column(Integer, ForeignKey("trucks.id", ondelete="CASCADE"), nullable=False)
    previous_excavator_id = Column(Integer, ForeignKey("excavators.id"), nullable=True)
    recommended_excavator_id = Column(Integer, ForeignKey("excavators.id"), nullable=True)
    is_affected = Column(Boolean, default=False, nullable=False)
    is_changed = Column(Boolean, default=False, nullable=False)
    distance_km = Column(Float, default=0.0, nullable=False)
    estimated_travel_min = Column(Float, default=0.0, nullable=False)
    estimated_queue_min = Column(Float, default=0.0, nullable=False)
    estimated_fuel_liters = Column(Float, default=0.0, nullable=False)
    assignment_cost = Column(Float, default=0.0, nullable=False)
    reason = Column(String(255), nullable=False)


class DispatchApproval(Base):
    __tablename__ = "dispatch_approvals"

    id = Column(Integer, primary_key=True, index=True)
    optimization_run_id = Column(Integer, ForeignKey("optimization_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    decision = Column(String(30), nullable=False)  # Approved, Rejected, Modified
    decided_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    notes = Column(Text, nullable=True)
    manual_overrides = Column(JSON, nullable=True)
    decided_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
