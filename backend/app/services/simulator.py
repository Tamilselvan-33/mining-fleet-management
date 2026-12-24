import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.equipment import DumpSite, Excavator, Truck, TruckPosition
from app.models.road_network import IntersectionReservation, RoadEdge, RoadNode
from app.models.telemetry import FuelRecord, ProductionRecord
from app.services.cost_engine import UNAVAILABLE_EXCAVATOR_STATUSES, UNAVAILABLE_TRUCK_STATUSES
from app.services.driver_awareness import initial_bearing_deg, refresh_truck_active_route
from app.services.routing_engine import RoadNetworkRouter

logger = logging.getLogger(__name__)

SIMULATOR_DISCLAIMER = (
    "Demonstration Telemetry Simulator active (data_origin='demonstration'). "
    "Simulated truck motion is for testing real-time SAFR reallocation and routing only — not real GPS hardware."
)


class FleetSimulator:
    """
    Real-time demonstration fleet telemetry simulator.
    Advances operational trucks along their A* routes, cycles haul/load/dump states,
    updates dynamic road congestion, and broadcasts live ticks over WebSockets.
    """

    def __init__(self):
        self.running: bool = False
        self.speed_multiplier: float = 1.0
        self.tick_count: int = 0
        self.last_tick_at: Optional[datetime] = None
        self._task: Optional[asyncio.Task] = None
        # Per-truck state: {truck_id: {"edge_idx": int, "edge_progress": float, "dwell_ticks": int}}
        self._progress: Dict[int, Dict[str, Any]] = {}

    def reset_state(self) -> None:
        self._progress.clear()
        self.tick_count = 0

    def status(self) -> Dict[str, Any]:
        return {
            "running": self.running,
            "speed_multiplier": self.speed_multiplier,
            "tick_count": self.tick_count,
            "last_tick_at": self.last_tick_at,
            "is_demonstration": True,
            "disclaimer": SIMULATOR_DISCLAIMER,
        }

    async def start(self, speed_multiplier: float = 1.0) -> Dict[str, Any]:
        self.speed_multiplier = max(0.5, min(10.0, float(speed_multiplier)))
        if not self.running:
            self.running = True
            self._task = asyncio.create_task(self._run_loop())
        return self.status()

    async def stop(self) -> Dict[str, Any]:
        self.running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        return self.status()

    async def _run_loop(self) -> None:
        while self.running:
            try:
                db = SessionLocal()
                try:
                    self.step_once(db)
                finally:
                    db.close()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Simulator tick error: %s", exc)
            await asyncio.sleep(max(0.4, 1.5 / self.speed_multiplier))

    def step_once(self, db: Session) -> Dict[str, Any]:
        from app.api.ws import ws_manager

        now_utc = datetime.now(timezone.utc)
        sim_dt_sec = 18.0 * self.speed_multiplier

        trucks = db.query(Truck).filter(Truck.is_active == True).order_by(Truck.id).all()
        exc_map = {e.id: e for e in db.query(Excavator).all()}
        dump_map = {d.id: d for d in db.query(DumpSite).all()}
        nodes = {n.id: n for n in db.query(RoadNode).all()}
        edges = db.query(RoadEdge).all()
        edge_map = {e.id: e for e in edges}
        router = RoadNetworkRouter(db)

        edge_occupancy: Dict[int, int] = {}
        moved_trucks: List[Dict[str, Any]] = []

        for tr in trucks:
            if tr.status in UNAVAILABLE_TRUCK_STATUSES:
                self._progress.pop(tr.id, None)
                continue

            state = self._progress.setdefault(
                tr.id, {"edge_idx": 0, "edge_progress": 0.0, "dwell_ticks": 0}
            )

            # Check if assigned excavator became unavailable
            if tr.status in ("Assigned", "Available", "Traveling to excavator", "Loading"):
                exc = exc_map.get(tr.assigned_excavator_id) if tr.assigned_excavator_id else None
                if not exc or not exc.is_active or not exc.is_available or exc.status in UNAVAILABLE_EXCAVATOR_STATUSES:
                    tr.current_speed_kmh = 0.0
                    continue

            # Transition Available/Assigned -> Traveling to excavator
            if tr.status in ("Available", "Assigned") and tr.assigned_excavator_id:
                tr.status = "Traveling to excavator"
                refresh_truck_active_route(db, tr, router=router)
                state["edge_idx"] = 0
                state["edge_progress"] = 0.0

            # Dwell states: Loading / Dumping
            if tr.status == "Loading":
                tr.current_speed_kmh = 0.0
                if state["dwell_ticks"] > 0:
                    state["dwell_ticks"] -= 1
                    continue
                # Finished loading -> haul to dump site
                if tr.assigned_dump_site_id and tr.assigned_dump_site_id in dump_map:
                    tr.status = "Traveling to dump site"
                    refresh_truck_active_route(db, tr, router=router)
                    state["edge_idx"] = 0
                    state["edge_progress"] = 0.0
                    ws_manager.send_to_truck_sync(
                        tr.id,
                        "driver_dispatch_updated",
                        {
                            "truck_id": tr.id,
                            "truck_code": tr.truck_code,
                            "excavator_code": dump_map[tr.assigned_dump_site_id].site_code,
                            "excavator_location": dump_map[tr.assigned_dump_site_id].name,
                            "reason": "Loading complete — proceed to dump site.",
                        },
                    )
                continue

            if tr.status == "Dumping":
                tr.current_speed_kmh = 0.0
                if state["dwell_ticks"] > 0:
                    state["dwell_ticks"] -= 1
                    continue
                # Record simulated production & fuel
                if tr.assigned_excavator_id:
                    db.add(
                        ProductionRecord(
                            truck_id=tr.id,
                            excavator_id=tr.assigned_excavator_id,
                            dump_site_id=tr.assigned_dump_site_id,
                            tonnes_hauled=tr.payload_capacity_tonnes,
                            cycle_time_min=18.0,
                            waiting_time_min=2.0,
                            is_estimated=True,
                            data_origin="demonstration",
                        )
                    )
                    db.add(
                        FuelRecord(
                            truck_id=tr.id,
                            activity_type="loaded_travel",
                            duration_min=12.0,
                            fuel_liters=round(tr.fuel_rate_loaded_lph * (12.0 / 60.0), 2),
                            is_estimated=True,
                            data_origin="demonstration",
                        )
                    )
                tr.status = "Traveling to excavator"
                refresh_truck_active_route(db, tr, router=router)
                state["edge_idx"] = 0
                state["edge_progress"] = 0.0
                if tr.assigned_excavator_id and tr.assigned_excavator_id in exc_map:
                    exc = exc_map[tr.assigned_excavator_id]
                    ws_manager.send_to_truck_sync(
                        tr.id,
                        "driver_dispatch_updated",
                        {
                            "truck_id": tr.id,
                            "truck_code": tr.truck_code,
                            "excavator_code": exc.excavator_code,
                            "excavator_location": exc.location_name,
                            "reason": f"Dumping complete — return to {exc.excavator_code}.",
                        },
                    )
                continue

            # Moving states: Traveling to excavator / Traveling to dump site
            route_data = None
            if tr.current_route_json:
                try:
                    route_data = json.loads(tr.current_route_json)
                except Exception:
                    route_data = None

            # Recompute route if missing or contains newly closed/restricted road
            needs_recalc = not route_data or not route_data.get("reachable")
            if route_data and route_data.get("edge_path"):
                for eid in route_data["edge_path"]:
                    ed = edge_map.get(eid)
                    if not ed or not ed.is_available or ed.is_restricted:
                        needs_recalc = True
                        break

            if needs_recalc:
                refreshed = refresh_truck_active_route(db, tr, router=router)
                state["edge_idx"] = 0
                state["edge_progress"] = 0.0
                if not refreshed or not refreshed.get("reachable"):
                    tr.current_speed_kmh = 0.0
                    continue
                route_data = refreshed["route"]

            node_path: List[int] = route_data.get("node_path") or []
            edge_path: List[int] = route_data.get("edge_path") or []

            if not edge_path or state["edge_idx"] >= len(edge_path):
                # Arrived at destination
                tr.current_speed_kmh = 0.0
                if node_path:
                    dest_node = nodes.get(node_path[-1])
                    if dest_node:
                        tr.latitude = dest_node.latitude
                        tr.longitude = dest_node.longitude
                        tr.current_node_id = dest_node.id
                        tr.current_location = dest_node.name
                if tr.status == "Traveling to excavator":
                    tr.status = "Loading"
                    state["dwell_ticks"] = 2
                elif tr.status == "Traveling to dump site":
                    tr.status = "Dumping"
                    state["dwell_ticks"] = 2
                tr.last_gps_at = now_utc
                continue

            idx = state["edge_idx"]
            edge = edge_map.get(edge_path[idx])
            u_node = nodes.get(node_path[idx])
            v_node = nodes.get(node_path[idx + 1]) if idx + 1 < len(node_path) else None
            if not edge or not u_node or not v_node:
                state["edge_idx"] += 1
                state["edge_progress"] = 0.0
                continue

            # Advance along edge respecting speed & congestion
            effective_speed = max(
                10.0,
                min(tr.max_speed_kmh, edge.current_speed_kmh) / (1.0 + 0.7 * edge.congestion_level),
            )
            dist_step_km = (effective_speed * sim_dt_sec) / 3600.0
            frac_step = dist_step_km / max(0.05, edge.distance_km)
            new_prog = state["edge_progress"] + frac_step

            while new_prog >= 1.0 and state["edge_idx"] + 1 < len(edge_path):
                new_prog -= 1.0
                state["edge_idx"] += 1
                idx = state["edge_idx"]
                edge = edge_map.get(edge_path[idx]) or edge
                u_node = nodes.get(node_path[idx]) or u_node
                v_node = nodes.get(node_path[idx + 1]) if idx + 1 < len(node_path) else v_node

            if new_prog >= 1.0:
                # Reached end of final edge
                tr.latitude = v_node.latitude
                tr.longitude = v_node.longitude
                tr.current_node_id = v_node.id
                tr.current_location = v_node.name
                tr.current_speed_kmh = 0.0
                tr.heading_deg = round(
                    initial_bearing_deg(u_node.latitude, u_node.longitude, v_node.latitude, v_node.longitude), 1
                )
                state["edge_idx"] = len(edge_path)
                state["edge_progress"] = 0.0
                if tr.status == "Traveling to excavator":
                    tr.status = "Loading"
                    state["dwell_ticks"] = 2
                elif tr.status == "Traveling to dump site":
                    tr.status = "Dumping"
                    state["dwell_ticks"] = 2
            else:
                state["edge_progress"] = new_prog
                tr.latitude = round(u_node.latitude + (v_node.latitude - u_node.latitude) * new_prog, 6)
                tr.longitude = round(u_node.longitude + (v_node.longitude - u_node.longitude) * new_prog, 6)
                tr.current_node_id = u_node.id if new_prog < 0.5 else v_node.id
                tr.current_location = edge.name
                tr.current_speed_kmh = round(effective_speed, 1)
                tr.heading_deg = round(
                    initial_bearing_deg(u_node.latitude, u_node.longitude, v_node.latitude, v_node.longitude), 1
                )
                edge_occupancy[edge.id] = edge_occupancy.get(edge.id, 0) + 1

            tr.last_gps_at = now_utc
            tr.data_origin = "demonstration"
            tr.location_source = "demonstration_simulator"
            db.add(
                TruckPosition(
                    truck_id=tr.id,
                    latitude=tr.latitude,
                    longitude=tr.longitude,
                    speed_kmh=tr.current_speed_kmh,
                    heading_deg=tr.heading_deg,
                    source="demonstration_simulator",
                    data_origin="demonstration",
                    recorded_at=now_utc,
                )
            )
            moved_trucks.append(
                {
                    "truck_id": tr.id,
                    "truck_code": tr.truck_code,
                    "latitude": tr.latitude,
                    "longitude": tr.longitude,
                    "speed_kmh": tr.current_speed_kmh,
                    "heading_deg": tr.heading_deg,
                    "status": tr.status,
                }
            )

        # Update dynamic road congestion based on live occupancy on open roads
        for edge in edges:
            if not edge.is_available or edge.is_restricted:
                continue
            occ = edge_occupancy.get(edge.id, 0)
            # Smoothly blend baseline congestion with occupancy-driven traffic
            target_cong = min(0.95, 0.10 + 0.22 * occ)
            edge.congestion_level = round(0.5 * edge.congestion_level + 0.5 * target_cong, 2)
            edge.current_speed_kmh = round(
                max(12.0, edge.max_speed_kmh * (1.0 - 0.55 * edge.congestion_level)), 1
            )

        # Mark expired intersection reservations as Completed
        db.query(IntersectionReservation).filter(
            IntersectionReservation.status.in_(["Reserved", "Active", "Conflict_Delayed"]),
            IntersectionReservation.reserved_until < now_utc,
        ).update({"status": "Completed"}, synchronize_session=False)

        db.commit()
        self.tick_count += 1
        self.last_tick_at = now_utc

        ws_manager.broadcast_sync(
            "simulator_tick",
            {
                "tick_count": self.tick_count,
                "speed_multiplier": self.speed_multiplier,
                "moved_count": len(moved_trucks),
                "timestamp": now_utc.isoformat(),
                "is_demonstration": True,
            },
        )
        return {
            **self.status(),
            "moved_trucks": len(moved_trucks),
        }


fleet_simulator = FleetSimulator()
