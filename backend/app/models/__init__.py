from app.models.user import Role, User, AuditLog
from app.models.equipment import DumpSite, Excavator, Truck, TruckPosition, EquipmentStatusHistory
from app.models.road_network import RoadNode, RoadEdge, IntersectionReservation, RouteHistory
from app.models.optimization import (
    OptimizationParameters,
    TruckAssignment,
    AssignmentHistory,
    OptimizationRun,
    OptimizationRecommendation,
    DispatchApproval,
)
from app.models.events import OperationalEvent, EventAffectedEquipment
from app.models.telemetry import FuelRecord, ProductionRecord, DataSourceConnection

__all__ = [
    "Role",
    "User",
    "AuditLog",
    "DumpSite",
    "Excavator",
    "Truck",
    "TruckPosition",
    "EquipmentStatusHistory",
    "RoadNode",
    "RoadEdge",
    "IntersectionReservation",
    "RouteHistory",
    "OptimizationParameters",
    "TruckAssignment",
    "AssignmentHistory",
    "OptimizationRun",
    "OptimizationRecommendation",
    "DispatchApproval",
    "OperationalEvent",
    "EventAffectedEquipment",
    "FuelRecord",
    "ProductionRecord",
    "DataSourceConnection",
]
