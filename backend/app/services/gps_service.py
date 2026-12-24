from datetime import datetime, timedelta, timezone
import math
from typing import Any, Dict, Optional
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.equipment import Truck, TruckPosition
from app.models.optimization import OptimizationParameters
from app.models.road_network import RoadEdge, RoadNode
from app.services.routing_engine import haversine_km

settings = get_settings()

VALID_GPS_ORIGINS = {"live", "demonstration", "manual", "imported"}
DEFAULT_SOURCE_BY_ORIGIN = {
    "live": "gps_telemetry",
    "demonstration": "demonstration_feed",
    "manual": "manual_update",
    "imported": "csv_import",
}
MAX_FUTURE_SKEW_SECONDS = 60


class InvalidGpsDataError(ValueError):
    """Raised when GPS coordinates, speed, heading, origin, or timestamp are invalid."""


class OutdatedGpsUpdateError(ValueError):
    """Raised when a GPS update is older than or conflicts with an already recorded newer position."""


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_stale_gps_threshold_sec(db: Optional[Session] = None) -> int:
    if db is not None:
        active = (
            db.query(OptimizationParameters)
            .filter(OptimizationParameters.is_active == True)
            .order_by(OptimizationParameters.version.desc())
            .first()
        )
        if active and active.stale_gps_threshold_sec is not None:
            return int(active.stale_gps_threshold_sec)
    return int(settings.GPS_STALE_THRESHOLD_SECONDS)


def validate_gps_payload(
    latitude: Optional[float],
    longitude: Optional[float],
    speed_kmh: Optional[float] = 0.0,
    heading_deg: Optional[float] = None,
    recorded_at: Optional[datetime] = None,
    data_origin: str = "manual",
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    if latitude is None or longitude is None:
        raise InvalidGpsDataError("Latitude and longitude are required.")
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        raise InvalidGpsDataError("Latitude and longitude must be finite numbers.")
    if latitude < -90.0 or latitude > 90.0:
        raise InvalidGpsDataError(f"Invalid latitude {latitude}: must be between -90 and 90.")
    if longitude < -180.0 or longitude > 180.0:
        raise InvalidGpsDataError(f"Invalid longitude {longitude}: must be between -180 and 180.")

    spd = 0.0 if speed_kmh is None else float(speed_kmh)
    if not math.isfinite(spd) or spd < 0.0 or spd > 120.0:
        raise InvalidGpsDataError(f"Invalid speed_kmh {spd}: must be between 0 and 120 km/h.")

    hdg: Optional[float] = None
    if heading_deg is not None:
        hdg = float(heading_deg)
        if not math.isfinite(hdg) or hdg < 0.0 or hdg >= 360.0:
            raise InvalidGpsDataError(f"Invalid heading_deg {hdg}: must be in [0, 360).")

    origin = (data_origin or "manual").strip().lower()
    if origin not in VALID_GPS_ORIGINS:
        raise InvalidGpsDataError(
            f"Invalid data_origin '{data_origin}'. Allowed: {sorted(VALID_GPS_ORIGINS)}."
        )

    now_utc = ensure_utc(now or datetime.now(timezone.utc))
    ts = ensure_utc(recorded_at) if recorded_at is not None else now_utc
    if ts > now_utc + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise InvalidGpsDataError(
            f"GPS timestamp {ts.isoformat()} is too far in the future (now={now_utc.isoformat()})."
        )

    return {
        "latitude": float(latitude),
        "longitude": float(longitude),
        "speed_kmh": spd,
        "heading_deg": hdg,
        "recorded_at": ts,
        "data_origin": origin,
    }


def _point_to_segment_km(
    lat: float,
    lon: float,
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """Approximate planar distance in km from point to segment using local equirectangular projection."""
    km_per_lat = 111.32
    km_per_lon = 111.32 * max(0.01, math.cos(math.radians(lat)))

    px, py = 0.0, 0.0
    ax, ay = (lon1 - lon) * km_per_lon, (lat1 - lat) * km_per_lat
    bx, by = (lon2 - lon) * km_per_lon, (lat2 - lat) * km_per_lat

    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return math.hypot(px - ax, py - ay)

    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def resolve_road_position(
    db: Session,
    latitude: Optional[float],
    longitude: Optional[float],
    snap_max_km: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Match valid GPS coordinates to the mine road network (nearest node, road edge, and intersection).
    Does not assign a road node or segment if GPS data is missing or outside snap_max_km.
    """
    max_km = snap_max_km if snap_max_km is not None else float(settings.ROAD_SNAP_MAX_DISTANCE_KM)

    if (
        latitude is None
        or longitude is None
        or not (math.isfinite(latitude) and math.isfinite(longitude))
        or latitude < -90.0
        or latitude > 90.0
        or longitude < -180.0
        or longitude > 180.0
    ):
        return {
            "sufficient": False,
            "reason": "Insufficient or invalid GPS coordinates for road matching.",
            "current_node_id": None,
            "current_node_code": None,
            "current_node_name": None,
            "current_edge_id": None,
            "current_edge_code": None,
            "current_edge_name": None,
            "nearest_intersection": None,
            "distance_to_network_km": None,
        }

    nodes = db.query(RoadNode).all()
    if not nodes:
        return {
            "sufficient": False,
            "reason": "Road network has no configured nodes.",
            "current_node_id": None,
            "current_node_code": None,
            "current_node_name": None,
            "current_edge_id": None,
            "current_edge_code": None,
            "current_edge_name": None,
            "nearest_intersection": None,
            "distance_to_network_km": None,
        }

    node_map = {n.id: n for n in nodes}
    edges = db.query(RoadEdge).all()

    nearest_node = min(nodes, key=lambda n: haversine_km(latitude, longitude, n.latitude, n.longitude))
    nearest_node_dist = haversine_km(latitude, longitude, nearest_node.latitude, nearest_node.longitude)

    intersections = [n for n in nodes if n.is_intersection]
    nearest_int = None
    nearest_int_dist = None
    if intersections:
        nearest_int = min(intersections, key=lambda n: haversine_km(latitude, longitude, n.latitude, n.longitude))
        nearest_int_dist = haversine_km(latitude, longitude, nearest_int.latitude, nearest_int.longitude)

    nearest_edge = None
    nearest_edge_dist = float("inf")
    for edge in edges:
        fn = node_map.get(edge.from_node_id)
        tn = node_map.get(edge.to_node_id)
        if not fn or not tn:
            continue
        dist = _point_to_segment_km(latitude, longitude, fn.latitude, fn.longitude, tn.latitude, tn.longitude)
        if dist < nearest_edge_dist:
            nearest_edge_dist = dist
            nearest_edge = edge

    network_dist = min(nearest_node_dist, nearest_edge_dist) if nearest_edge is not None else nearest_node_dist
    if network_dist > max_km:
        return {
            "sufficient": False,
            "reason": (
                f"Position is {round(network_dist, 3)} km from the nearest mine road "
                f"(exceeds {max_km} km threshold); road position not assigned."
            ),
            "current_node_id": None,
            "current_node_code": None,
            "current_node_name": None,
            "current_edge_id": None,
            "current_edge_code": None,
            "current_edge_name": None,
            "nearest_intersection": None,
            "distance_to_network_km": round(network_dist, 4),
        }

    snapped_node = nearest_node if nearest_node_dist <= max_km else None
    if snapped_node is None and nearest_edge is not None:
        fn = node_map[nearest_edge.from_node_id]
        tn = node_map[nearest_edge.to_node_id]
        d_fn = haversine_km(latitude, longitude, fn.latitude, fn.longitude)
        d_tn = haversine_km(latitude, longitude, tn.latitude, tn.longitude)
        snapped_node = fn if d_fn <= d_tn else tn

    snapped_edge = nearest_edge if (nearest_edge is not None and nearest_edge_dist <= max_km) else None

    intersection_info = None
    if nearest_int is not None and nearest_int_dist is not None and nearest_int_dist <= max_km * 4.0:
        intersection_info = {
            "node_id": nearest_int.id,
            "node_code": nearest_int.node_code,
            "name": nearest_int.name,
            "distance_km": round(nearest_int_dist, 4),
        }

    return {
        "sufficient": True,
        "reason": "Matched to mine road network.",
        "current_node_id": snapped_node.id if snapped_node else None,
        "current_node_code": snapped_node.node_code if snapped_node else None,
        "current_node_name": snapped_node.name if snapped_node else None,
        "current_edge_id": snapped_edge.id if snapped_edge else None,
        "current_edge_code": snapped_edge.edge_code if snapped_edge else None,
        "current_edge_name": snapped_edge.name if snapped_edge else None,
        "nearest_intersection": intersection_info,
        "distance_to_network_km": round(network_dist, 4),
    }


def evaluate_gps_freshness(
    truck: Truck,
    stale_threshold_sec: int,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    now_utc = ensure_utc(now or datetime.now(timezone.utc))

    if truck.latitude is None or truck.longitude is None:
        return {
            "is_stale": True,
            "is_live_gps": False,
            "position_age_sec": None,
            "stale_threshold_sec": stale_threshold_sec,
            "freshness_status": "missing",
            "gps_warning": "Missing GPS coordinates.",
        }

    ref_ts = truck.last_gps_at or truck.last_updated
    if ref_ts is None:
        return {
            "is_stale": True,
            "is_live_gps": False,
            "position_age_sec": None,
            "stale_threshold_sec": stale_threshold_sec,
            "freshness_status": "missing",
            "gps_warning": "No GPS timestamp recorded.",
        }

    ref_utc = ensure_utc(ref_ts)
    age_sec = round(max(0.0, (now_utc - ref_utc).total_seconds()), 2)
    is_stale = (truck.last_gps_at is None) or (age_sec > stale_threshold_sec)
    is_live = (truck.data_origin == "live") and (not is_stale)

    if truck.last_gps_at is None:
        status = "stale"
        warning = (
            f"No GPS fix recorded yet (last equipment update {int(age_sec)}s ago); "
            "position cannot be treated as live GPS."
        )
    elif is_stale:
        status = "stale"
        warning = (
            f"GPS position is stale ({int(age_sec)}s old, threshold {stale_threshold_sec}s). "
            "Updates have stopped arriving; do not treat as live."
        )
    elif truck.data_origin != "live":
        status = truck.data_origin
        warning = f"Position source is '{truck.data_origin}' (not live GPS hardware)."
    else:
        status = "live"
        warning = None

    return {
        "is_stale": is_stale,
        "is_live_gps": is_live,
        "position_age_sec": age_sec,
        "stale_threshold_sec": stale_threshold_sec,
        "freshness_status": status,
        "gps_warning": warning,
    }


def record_truck_gps_update(
    db: Session,
    truck: Truck,
    latitude: Optional[float],
    longitude: Optional[float],
    speed_kmh: Optional[float] = 0.0,
    heading_deg: Optional[float] = None,
    recorded_at: Optional[datetime] = None,
    source: Optional[str] = None,
    data_origin: str = "manual",
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    validated = validate_gps_payload(
        latitude=latitude,
        longitude=longitude,
        speed_kmh=speed_kmh,
        heading_deg=heading_deg,
        recorded_at=recorded_at,
        data_origin=data_origin,
        now=now,
    )
    ts: datetime = validated["recorded_at"]
    lat: float = validated["latitude"]
    lon: float = validated["longitude"]
    spd: float = validated["speed_kmh"]
    hdg: Optional[float] = validated["heading_deg"]
    origin: str = validated["data_origin"]
    src = (source or "").strip() or DEFAULT_SOURCE_BY_ORIGIN[origin]

    if truck.last_gps_at is not None:
        current_ts = ensure_utc(truck.last_gps_at)
        if ts < current_ts:
            raise OutdatedGpsUpdateError(
                f"Older GPS update ({ts.isoformat()}) rejected; newer position recorded at {current_ts.isoformat()}."
            )
        if ts == current_ts:
            same_coords = abs(lat - truck.latitude) < 1e-7 and abs(lon - truck.longitude) < 1e-7
            same_speed = abs(spd - truck.current_speed_kmh) < 1e-3
            same_heading = (hdg is None and truck.heading_deg is None) or (
                hdg is not None and truck.heading_deg is not None and abs(hdg - truck.heading_deg) < 1e-3
            )
            if same_coords and same_speed and same_heading:
                return {
                    "accepted": False,
                    "duplicate": True,
                    "truck": truck,
                    "position": None,
                    "road_position": resolve_road_position(db, truck.latitude, truck.longitude),
                    "freshness": evaluate_gps_freshness(truck, get_stale_gps_threshold_sec(db), now=now),
                    "message": "Duplicate GPS update ignored.",
                }
            raise OutdatedGpsUpdateError(
                f"Conflicting GPS update at identical timestamp ({ts.isoformat()}) rejected."
            )

    road_pos = resolve_road_position(db, lat, lon)

    truck.latitude = lat
    truck.longitude = lon
    truck.current_speed_kmh = spd
    truck.heading_deg = hdg
    truck.last_gps_at = ts
    truck.data_origin = origin
    truck.location_source = src
    if road_pos["sufficient"]:
        truck.current_node_id = road_pos["current_node_id"]
        if road_pos["current_edge_name"]:
            truck.current_location = road_pos["current_edge_name"]
        elif road_pos["current_node_name"]:
            truck.current_location = road_pos["current_node_name"]
    else:
        truck.current_node_id = None

    pos_record = TruckPosition(
        truck_id=truck.id,
        latitude=lat,
        longitude=lon,
        speed_kmh=spd,
        heading_deg=hdg,
        source=src,
        data_origin=origin,
        recorded_at=ts,
    )
    db.add(pos_record)
    db.commit()
    db.refresh(truck)
    db.refresh(pos_record)

    threshold = get_stale_gps_threshold_sec(db)
    freshness = evaluate_gps_freshness(truck, threshold, now=now)

    return {
        "accepted": True,
        "duplicate": False,
        "truck": truck,
        "position": pos_record,
        "road_position": road_pos,
        "freshness": freshness,
        "message": "GPS position recorded.",
    }
