# Database Setup, Migrations, and Backup Guide

## Schema & Migrations
The PostgreSQL schema is managed with Alembic (`backend/alembic/`).
- Apply migrations: `alembic upgrade head`
- Generate new migration: `alembic revision --autogenerate -m "description"`

Key tables include `users`, `roles`, `trucks`, `excavators`, `dump_sites`, `road_nodes`, `road_edges`, `truck_positions`, `equipment_status_history`, `truck_assignments`, `assignment_history`, `operational_events`, `event_affected_equipment`, `optimization_runs`, `optimization_recommendations`, `optimization_parameters`, `intersection_reservations`, `route_history`, `fuel_records`, `production_records`, `dispatch_approvals`, `audit_logs`, and `data_source_connections`.

## Backup & Recovery (PostgreSQL)
### Automated Daily Backup
```bash
docker exec sa_imfms_postgres pg_dump -U mining_user -F c mining_fleet > backup_$(date +%F).dump
```
### Restore
```bash
docker exec -i sa_imfms_postgres pg_restore -U mining_user -d mining_fleet --clean < backup_2026-12-23.dump
```
