import heapq
import math
from typing import Dict, List, Optional, Tuple
import networkx as nx
from sqlalchemy.orm import Session

from app.models.road_network import RoadEdge, RoadNode


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers between two lat/lon points."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


class RoadNetworkRouter:
    """NetworkX-backed road network graph with A* congestion-aware pathfinding."""

    def __init__(self, db: Session):
        self.db = db
        self.nodes: Dict[int, RoadNode] = {
            n.id: n for n in db.query(RoadNode).all()
        }
        self.edges: List[RoadEdge] = db.query(RoadEdge).all()
        self.graph = self._build_graph()
        self.max_network_speed_kmh = max(
            (e.max_speed_kmh for e in self.edges if e.is_available and not e.is_restricted),
            default=50.0,
        )

    def _edge_cost_minutes(self, edge: RoadEdge) -> Tuple[float, float, float]:
        """Return (effective_cost_min, base_travel_min, congestion_penalty_min)."""
        effective_speed = max(5.0, min(edge.current_speed_kmh, edge.max_speed_kmh))
        # Congestion slows effective speed and adds penalty
        congestion_multiplier = 1.0 + (edge.congestion_level * 1.5)
        condition_multiplier = max(1.0, edge.condition_factor)
        base_travel_min = (edge.distance_km / effective_speed) * 60.0
        effective_travel_min = base_travel_min * congestion_multiplier * condition_multiplier
        congestion_penalty_min = effective_travel_min - base_travel_min
        return effective_travel_min, base_travel_min, congestion_penalty_min

    def _build_graph(self) -> nx.DiGraph:
        g = nx.DiGraph()
        for node_id, node in self.nodes.items():
            g.add_node(node_id, lat=node.latitude, lon=node.longitude, name=node.name)

        for edge in self.edges:
            # Never add closed or restricted roads to the routable graph
            if not edge.is_available or edge.is_restricted:
                continue
            cost_min, base_min, cong_pen = self._edge_cost_minutes(edge)
            attrs = {
                "edge_id": edge.id,
                "edge_code": edge.edge_code,
                "distance_km": edge.distance_km,
                "weight": cost_min,
                "base_travel_min": base_min,
                "congestion_penalty_min": cong_pen,
                "congestion_level": edge.congestion_level,
            }
            g.add_edge(edge.from_node_id, edge.to_node_id, **attrs)
            if edge.is_bidirectional:
                g.add_edge(edge.to_node_id, edge.from_node_id, **attrs)
        return g

    def _heuristic_min(self, node_a: int, node_b: int) -> float:
        """Admissible A* heuristic: straight-line distance / max permitted speed across network."""
        na = self.nodes.get(node_a)
        nb = self.nodes.get(node_b)
        if not na or not nb:
            return 0.0
        dist_km = haversine_km(na.latitude, na.longitude, nb.latitude, nb.longitude)
        return (dist_km / max(self.max_network_speed_kmh, 1.0)) * 60.0

    def find_shortest_path(self, start_node_id: int, end_node_id: int) -> dict:
        if start_node_id not in self.nodes or end_node_id not in self.nodes:
            return {
                "reachable": False,
                "node_path": [],
                "edge_path": [],
                "total_distance_km": 0.0,
                "estimated_travel_min": 0.0,
                "congestion_penalty_min": 0.0,
                "reason": "Start or destination node does not exist in the road network.",
            }

        if start_node_id == end_node_id:
            return {
                "reachable": True,
                "node_path": [start_node_id],
                "edge_path": [],
                "total_distance_km": 0.0,
                "estimated_travel_min": 0.0,
                "congestion_penalty_min": 0.0,
                "reason": "Origin and destination are at the same node.",
            }

        # Explicit A* implementation using heapq for full transparency and admissibility
        open_heap: List[Tuple[float, int]] = [(self._heuristic_min(start_node_id, end_node_id), start_node_id)]
        came_from: Dict[int, int] = {}
        g_score: Dict[int, float] = {start_node_id: 0.0}
        closed_set = set()

        while open_heap:
            _, current = heapq.heappop(open_heap)
            if current == end_node_id:
                node_path = [current]
                while current in came_from:
                    current = came_from[current]
                    node_path.append(current)
                node_path.reverse()

                edge_path = []
                total_dist = 0.0
                total_time = 0.0
                total_cong_pen = 0.0
                for u, v in zip(node_path[:-1], node_path[1:]):
                    edata = self.graph[u][v]
                    edge_path.append(edata["edge_id"])
                    total_dist += edata["distance_km"]
                    total_time += edata["weight"]
                    total_cong_pen += edata["congestion_penalty_min"]

                return {
                    "reachable": True,
                    "node_path": node_path,
                    "edge_path": edge_path,
                    "total_distance_km": round(total_dist, 4),
                    "estimated_travel_min": round(total_time, 3),
                    "congestion_penalty_min": round(total_cong_pen, 3),
                    "reason": "Feasible A* congestion-aware route found.",
                }

            if current in closed_set:
                continue
            closed_set.add(current)

            for neighbor in self.graph.successors(current):
                if neighbor in closed_set:
                    continue
                edge_weight = self.graph[current][neighbor]["weight"]
                tentative_g = g_score[current] + edge_weight
                if tentative_g < g_score.get(neighbor, float("inf")):
                    came_from[neighbor] = current
                    g_score[neighbor] = tentative_g
                    f_score = tentative_g + self._heuristic_min(neighbor, end_node_id)
                    heapq.heappush(open_heap, (f_score, neighbor))

        return {
            "reachable": False,
            "node_path": [],
            "edge_path": [],
            "total_distance_km": 0.0,
            "estimated_travel_min": 0.0,
            "congestion_penalty_min": 0.0,
            "reason": "No feasible route exists (road closed, restricted, or disconnected).",
        }
