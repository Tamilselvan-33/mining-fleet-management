# Stability-Aware Intelligent Mining Fleet Management System (SA-IMFMS)

A production-oriented open-pit mining fleet management and decision-support platform designed around **Minimum-Disruption Fleet Reallocation (SAFR)**.

## Core Capabilities

- **Initial Truck-to-Excavator Allocation**: Google OR-Tools Min-Cost Flow and CP-SAT optimization minimizing the normalized multi-objective cost $J = \alpha T + \beta Q + \gamma F + \lambda R + \mu C$ subject to equipment availability, payload compatibility, excavator queue capacity, and road reachability.
- **Stability-Aware Affected-Fleet Reoptimization (SAFR)**: Identifies the directly/indirectly affected fleet on disruptions (truck breakdown, excavator breakdown, road closure, congestion), preserves unaffected assignments when feasible, expands to the wider fleet only when required by infeasibility or waiting thresholds, and explains every change.
- **Human-in-the-Loop Dispatch Safety**: Never sends commands directly to vehicles. All reallocation recommendations require authorized human approval or rejection, recorded in `dispatch_approvals` and `audit_logs`.
- **Traffic-Aware A* Routing & Intersection Coordination**: NetworkX road graph with admissible A* pathfinding avoiding closed/restricted roads, plus reservation-based intersection scheduling with conflict detection.
- **Event Management**: Event validation, deduplication, cooldown debouncing, severity classification, and event-triggered SAFR optimization.
- **Analytics, Calibration & Benchmarking**: Fuel/waiting-time estimation, CSV/PDF report exports, parameter versioning, offline weight calibration, and fair Baseline vs. SAFR benchmarking.
- **Data Origin Isolation**: Explicitly distinguishes `live`, `imported`, `manual`, and `demonstration` records. External GPS/FMS connectors report `"Not connected — awaiting configuration."` until configured.

## Quick Start (Docker Compose)

1. Copy `.env.example` to `.env` and set a secure `SECRET_KEY` and PostgreSQL credentials.
2. Start the stack:
   ```bash
   docker compose up --build
   ```
3. Access:
   - Frontend UI: `http://localhost:3000`
   - Backend OpenAPI Docs: `http://localhost:8000/docs`

## Local Development

### Backend
```bash
cd backend
.venv\Scripts\activate  # or source .venv/bin/activate
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```

## Running Automated Tests

### Backend (`pytest`)
```bash
cd backend
.venv\Scripts\python.exe -m pytest -v
```

### Frontend (`vitest`)
```bash
cd frontend
npm test
```

## Documentation
- [Architecture Overview](docs/ARCHITECTURE.md)
- [Deployment & Production Guide](docs/DEPLOYMENT.md)
- [Database & Backup Guide](docs/DATABASE_AND_BACKUP.md)
- [Operator User Guide](docs/USER_GUIDE.md)
