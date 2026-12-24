# System Architecture

## Layered Design

1. **Data Input & Integration Layer**: Manual entry, CSV importers (`trucks`, `excavators`, `gps`, `road-network`), and configurable external connector interfaces (`DataSourceConnection`).
2. **Data Processing Layer**: Validation via Pydantic schemas, Haversine & A* travel-time calculations, queue waiting-time estimation, and transparent fuel estimation (`fuel_waiting.py`).
3. **Optimization Engine**:
   - `cost_engine.py`: Hard constraint enforcement + normalized objective $J = \alpha T + \beta Q + \gamma F + \lambda R + \mu C$.
   - `optimizer.py`: Google OR-Tools `SimpleMinCostFlow` and `CpModel` (CP-SAT).
   - `safr_engine.py`: Stability-Aware Affected-Fleet Reoptimization with unaffected preservation and controlled expansion.
4. **Traffic & Routing Engine**:
   - `routing_engine.py`: NetworkX `DiGraph` with admissible A* pathfinding.
   - `intersection.py`: Reservation-based intersection scheduling and conflict delay calculation.
5. **Event Management**: `event_manager.py` with cooldown debouncing, deduplication keys, and automatic SAFR triggering.
6. **Dispatch & Audit Layer**: Human-in-the-loop approval workflow (`DispatchApproval`, `AssignmentHistory`, `AuditLog`).
7. **Frontend Dashboard**: React 18, TypeScript, Tailwind CSS, Leaflet + OpenStreetMap, Recharts, and WebSocket live status indicator.
