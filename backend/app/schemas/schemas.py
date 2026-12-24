from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


# --- Auth & Users ---
class LoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=80)
    password: str = Field(..., min_length=4, max_length=128)


class RoleOut(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class UserOut(BaseModel):
    id: int
    username: str
    email: str
    full_name: str
    is_active: bool
    role: RoleOut
    assigned_truck_id: Optional[int] = None
    last_login_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=80)
    email: str = Field(..., pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    full_name: str = Field(..., min_length=2, max_length=150)
    password: str = Field(..., min_length=8, max_length=128)
    role_name: str
    assigned_truck_id: Optional[int] = None


class UserUpdate(BaseModel):
    full_name: Optional[str] = None
    role_name: Optional[str] = None
    assigned_truck_id: Optional[int] = None
    is_active: Optional[bool] = None


# --- Equipment ---
class TruckCreate(BaseModel):
    truck_code: str = Field(..., min_length=2, max_length=40)
    name: str = Field(..., min_length=2, max_length=120)
    payload_capacity_tonnes: float = Field(..., gt=0, le=1000)
    max_speed_kmh: float = Field(..., gt=0, le=120)
    current_speed_kmh: float = Field(default=0.0, ge=0, le=120)
    heading_deg: Optional[float] = Field(default=None, ge=0.0, lt=360.0)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    current_location: str = "Dispatch Yard"
    current_node_id: Optional[int] = None
    status: str = "Available"
    fuel_consumption_rate_lph: float = Field(default=45.0, gt=0)
    fuel_rate_loaded_lph: float = Field(default=62.0, gt=0)
    fuel_rate_empty_lph: float = Field(default=38.0, gt=0)
    fuel_rate_idle_lph: float = Field(default=12.0, gt=0)
    estimated_fuel_level_pct: Optional[float] = Field(default=None, ge=0, le=100)
    data_origin: str = "manual"


class TruckUpdate(BaseModel):
    name: Optional[str] = None
    payload_capacity_tonnes: Optional[float] = Field(default=None, gt=0)
    max_speed_kmh: Optional[float] = Field(default=None, gt=0)
    current_speed_kmh: Optional[float] = Field(default=None, ge=0, le=120)
    heading_deg: Optional[float] = Field(default=None, ge=0.0, lt=360.0)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    current_location: Optional[str] = None
    current_node_id: Optional[int] = None
    status: Optional[str] = None
    estimated_fuel_level_pct: Optional[float] = Field(default=None, ge=0, le=100)
    is_active: Optional[bool] = None


class TruckOut(BaseModel):
    id: int
    truck_code: str
    name: str
    payload_capacity_tonnes: float
    max_speed_kmh: float
    current_speed_kmh: float
    heading_deg: Optional[float] = None
    latitude: float
    longitude: float
    current_location: str
    current_node_id: Optional[int] = None
    assigned_excavator_id: Optional[int] = None
    assigned_dump_site_id: Optional[int] = None
    status: str
    fuel_consumption_rate_lph: float
    estimated_fuel_level_pct: Optional[float] = None
    is_active: bool
    data_origin: str
    location_source: str
    current_route_json: Optional[str] = None
    last_gps_at: Optional[datetime] = None
    last_updated: datetime
    position_age_sec: Optional[float] = None
    is_stale: bool = True
    is_live_gps: bool = False
    freshness_status: str = "missing"
    gps_warning: Optional[str] = None
    road_position: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(from_attributes=True)


class TruckGpsUpdateRequest(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    speed_kmh: float = Field(default=0.0, ge=0, le=120)
    heading_deg: Optional[float] = Field(default=None, ge=0.0, lt=360.0)
    recorded_at: Optional[datetime] = None
    source: Optional[str] = Field(default=None, max_length=60)
    data_origin: str = Field(default="manual", max_length=30)


class TruckPositionOut(BaseModel):
    id: int
    truck_id: int
    latitude: float
    longitude: float
    speed_kmh: float
    heading_deg: Optional[float] = None
    source: str
    data_origin: str
    recorded_at: datetime
    model_config = ConfigDict(from_attributes=True)


class GpsSettingsUpdate(BaseModel):
    stale_gps_threshold_sec: int = Field(..., ge=5, le=86400)


class ExcavatorCreate(BaseModel):
    excavator_code: str = Field(..., min_length=2, max_length=40)
    name: str = Field(..., min_length=2, max_length=120)
    loading_capacity_tonnes: float = Field(..., gt=0, le=1500)
    loading_rate_tonnes_per_min: float = Field(..., gt=0, le=500)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    location_name: str = "Pit Bench"
    node_id: Optional[int] = None
    status: str = "Operational"
    is_available: bool = True
    max_queue_capacity: int = Field(default=5, ge=1, le=30)
    data_origin: str = "manual"


class ExcavatorUpdate(BaseModel):
    name: Optional[str] = None
    loading_capacity_tonnes: Optional[float] = Field(default=None, gt=0)
    loading_rate_tonnes_per_min: Optional[float] = Field(default=None, gt=0)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    location_name: Optional[str] = None
    node_id: Optional[int] = None
    status: Optional[str] = None
    is_available: Optional[bool] = None
    max_queue_capacity: Optional[int] = Field(default=None, ge=1, le=30)
    is_active: Optional[bool] = None


class ExcavatorOut(BaseModel):
    id: int
    excavator_code: str
    name: str
    loading_capacity_tonnes: float
    loading_rate_tonnes_per_min: float
    latitude: float
    longitude: float
    location_name: str
    node_id: Optional[int] = None
    status: str
    is_available: bool
    is_active: bool
    max_queue_capacity: int
    data_origin: str
    last_updated: datetime
    assigned_truck_count: int = 0
    estimated_waiting_min: float = 0.0
    model_config = ConfigDict(from_attributes=True)


# --- Road Network & Routing ---
class RoadNodeCreate(BaseModel):
    node_code: str
    name: str
    node_type: str
    latitude: float
    longitude: float
    is_intersection: bool = False


class RoadEdgeCreate(BaseModel):
    edge_code: str
    name: str
    from_node_id: int
    to_node_id: int
    distance_km: float = Field(..., gt=0)
    max_speed_kmh: float = Field(default=45.0, gt=0)
    current_speed_kmh: float = Field(default=40.0, gt=0)
    road_condition: str = "Good"
    congestion_level: float = Field(default=0.0, ge=0.0, le=1.0)
    is_available: bool = True
    is_restricted: bool = False
    is_bidirectional: bool = True


class RoadEdgeUpdate(BaseModel):
    current_speed_kmh: Optional[float] = Field(default=None, gt=0)
    road_condition: Optional[str] = None
    congestion_level: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    is_available: Optional[bool] = None
    is_restricted: Optional[bool] = None


class RouteOptimizeRequest(BaseModel):
    truck_id: Optional[int] = None
    from_node_id: int
    to_node_id: int
    reserve_intersections: bool = False


# --- Optimization & Reallocation ---
class AllocateRequest(BaseModel):
    use_cp_sat: bool = False
    apply_immediately: bool = True  # Automatically apply best allocation without middleman delay


class ShiftTruckLocationInput(BaseModel):
    truck_id: int
    node_id: Optional[int] = None
    current_location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None


class ShiftAutoSetupRequest(BaseModel):
    active_truck_count: Optional[int] = Field(default=None, ge=1)
    default_node_id: Optional[int] = None
    default_location_name: Optional[str] = None
    truck_overrides: List[ShiftTruckLocationInput] = Field(default_factory=list)


class ReallocationTriggerRequest(BaseModel):
    disrupted_truck_ids: List[int] = Field(default_factory=list)
    disrupted_excavator_ids: List[int] = Field(default_factory=list)
    blocked_edge_ids: List[int] = Field(default_factory=list)
    force_expand: bool = False
    auto_apply: bool = True


class ApprovalDecisionRequest(BaseModel):
    notes: Optional[str] = None
    manual_overrides: Optional[Dict[int, int]] = None


# --- Events ---
class EventCreateRequest(BaseModel):
    event_type: str
    title: str = Field(..., min_length=3, max_length=160)
    description: Optional[str] = None
    severity: Optional[str] = None
    truck_ids: List[int] = Field(default_factory=list)
    excavator_ids: List[int] = Field(default_factory=list)
    road_edge_ids: List[int] = Field(default_factory=list)
    trigger_optimization: bool = True


# --- Settings & Calibration ---
class OptimizationSettingsUpdate(BaseModel):
    name: str = "Updated Operational Configuration"
    alpha_travel_time: float = Field(..., ge=0, le=10)
    beta_waiting_time: float = Field(..., ge=0, le=10)
    gamma_fuel: float = Field(..., ge=0, le=10)
    lambda_reassignment: float = Field(..., ge=0, le=10)
    mu_congestion: float = Field(..., ge=0, le=10)
    max_acceptable_waiting_min: float = Field(default=15.0, gt=0)
    optimization_timeout_sec: int = Field(default=15, ge=1, le=120)
    reallocation_expansion_limit: int = Field(default=5, ge=1, le=100)
    congestion_threshold: float = Field(default=0.75, ge=0.1, le=1.0)
    event_cooldown_sec: int = Field(default=30, ge=0, le=3600)
    stale_gps_threshold_sec: Optional[int] = Field(default=None, ge=5, le=86400)
    notes: Optional[str] = None


class CalibrationEvaluateRequest(BaseModel):
    candidates: List[Dict[str, Any]]


class BenchmarkRequest(BaseModel):
    disrupted_excavator_ids: List[int] = Field(..., min_length=1)
