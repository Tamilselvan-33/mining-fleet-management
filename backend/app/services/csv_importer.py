import csv
import io
from typing import Tuple
from sqlalchemy.orm import Session

from app.models.equipment import Excavator, Truck, TruckPosition
from app.models.road_network import RoadEdge, RoadNode


def import_trucks_csv(db: Session, csv_content: str) -> dict:
    """Import trucks from CSV with row-level validation and a detailed validation report."""
    reader = csv.DictReader(io.StringIO(csv_content))
    required_cols = {"truck_code", "name", "payload_capacity_tonnes", "max_speed_kmh", "latitude", "longitude"}
    if not reader.fieldnames or not required_cols.issubset(set(reader.fieldnames)):
        return {
            "imported_count": 0,
            "skipped_count": 0,
            "errors": [f"Missing required columns: {sorted(required_cols)}"],
        }

    imported = 0
    skipped = 0
    errors = []

    for row_num, row in enumerate(reader, start=2):
        try:
            code = (row.get("truck_code") or "").strip()
            name = (row.get("name") or "").strip()
            payload = float(row["payload_capacity_tonnes"])
            max_speed = float(row["max_speed_kmh"])
            lat = float(row["latitude"])
            lon = float(row["longitude"])

            if not code or not name or payload <= 0 or max_speed <= 0:
                raise ValueError("Invalid code, name, payload, or max_speed.")

            existing = db.query(Truck).filter(Truck.truck_code == code).first()
            if existing:
                skipped += 1
                errors.append(f"Row {row_num}: Truck '{code}' already exists (skipped).")
                continue

            truck = Truck(
                truck_code=code,
                name=name,
                payload_capacity_tonnes=payload,
                max_speed_kmh=max_speed,
                latitude=lat,
                longitude=lon,
                current_location=(row.get("current_location") or "Imported Yard").strip(),
                status=(row.get("status") or "Available").strip(),
                fuel_consumption_rate_lph=float(row.get("fuel_consumption_rate_lph") or 45.0),
                data_origin="imported",
                location_source="csv_import",
            )
            db.add(truck)
            imported += 1
        except Exception as exc:
            skipped += 1
            errors.append(f"Row {row_num}: {exc}")

    db.commit()
    return {"imported_count": imported, "skipped_count": skipped, "errors": errors}


def import_excavators_csv(db: Session, csv_content: str) -> dict:
    reader = csv.DictReader(io.StringIO(csv_content))
    required_cols = {"excavator_code", "name", "loading_capacity_tonnes", "loading_rate_tonnes_per_min", "latitude", "longitude"}
    if not reader.fieldnames or not required_cols.issubset(set(reader.fieldnames)):
        return {
            "imported_count": 0,
            "skipped_count": 0,
            "errors": [f"Missing required columns: {sorted(required_cols)}"],
        }

    imported = 0
    skipped = 0
    errors = []

    for row_num, row in enumerate(reader, start=2):
        try:
            code = (row.get("excavator_code") or "").strip()
            name = (row.get("name") or "").strip()
            cap = float(row["loading_capacity_tonnes"])
            rate = float(row["loading_rate_tonnes_per_min"])
            lat = float(row["latitude"])
            lon = float(row["longitude"])
            if not code or not name or cap <= 0 or rate <= 0:
                raise ValueError("Invalid excavator parameters.")

            if db.query(Excavator).filter(Excavator.excavator_code == code).first():
                skipped += 1
                errors.append(f"Row {row_num}: Excavator '{code}' already exists (skipped).")
                continue

            db.add(
                Excavator(
                    excavator_code=code,
                    name=name,
                    loading_capacity_tonnes=cap,
                    loading_rate_tonnes_per_min=rate,
                    latitude=lat,
                    longitude=lon,
                    location_name=(row.get("location_name") or "Pit Bench").strip(),
                    status=(row.get("status") or "Operational").strip(),
                    max_queue_capacity=int(row.get("max_queue_capacity") or 5),
                    data_origin="imported",
                )
            )
            imported += 1
        except Exception as exc:
            skipped += 1
            errors.append(f"Row {row_num}: {exc}")

    db.commit()
    return {"imported_count": imported, "skipped_count": skipped, "errors": errors}


def import_gps_history_csv(db: Session, csv_content: str) -> dict:
    reader = csv.DictReader(io.StringIO(csv_content))
    required_cols = {"truck_code", "latitude", "longitude", "speed_kmh"}
    if not reader.fieldnames or not required_cols.issubset(set(reader.fieldnames)):
        return {"imported_count": 0, "skipped_count": 0, "errors": [f"Missing required columns: {sorted(required_cols)}"]}

    imported = 0
    skipped = 0
    errors = []

    for row_num, row in enumerate(reader, start=2):
        try:
            code = (row.get("truck_code") or "").strip()
            truck = db.query(Truck).filter(Truck.truck_code == code).first()
            if not truck:
                raise ValueError(f"Truck '{code}' not found.")
            lat = float(row["latitude"])
            lon = float(row["longitude"])
            spd = float(row["speed_kmh"])
            db.add(
                TruckPosition(
                    truck_id=truck.id,
                    latitude=lat,
                    longitude=lon,
                    speed_kmh=spd,
                    source="csv_historical_gps",
                    data_origin="imported",
                )
            )
            imported += 1
        except Exception as exc:
            skipped += 1
            errors.append(f"Row {row_num}: {exc}")

    db.commit()
    return {"imported_count": imported, "skipped_count": skipped, "errors": errors}


def import_road_network_csv(db: Session, nodes_csv: str, edges_csv: str) -> dict:
    """Import road nodes and edges from CSV."""
    node_reader = csv.DictReader(io.StringIO(nodes_csv))
    edge_reader = csv.DictReader(io.StringIO(edges_csv))
    imported_nodes = 0
    imported_edges = 0
    errors = []

    for row_num, row in enumerate(node_reader, start=2):
        try:
            code = row["node_code"].strip()
            if db.query(RoadNode).filter(RoadNode.node_code == code).first():
                continue
            db.add(
                RoadNode(
                    node_code=code,
                    name=row["name"].strip(),
                    node_type=row.get("node_type", "junction").strip(),
                    latitude=float(row["latitude"]),
                    longitude=float(row["longitude"]),
                    is_intersection=row.get("is_intersection", "false").lower() == "true",
                    data_origin="imported",
                )
            )
            imported_nodes += 1
        except Exception as exc:
            errors.append(f"Nodes row {row_num}: {exc}")
    db.flush()

    node_by_code = {n.node_code: n.id for n in db.query(RoadNode).all()}
    for row_num, row in enumerate(edge_reader, start=2):
        try:
            ecode = row["edge_code"].strip()
            if db.query(RoadEdge).filter(RoadEdge.edge_code == ecode).first():
                continue
            fn = node_by_code.get(row["from_node_code"].strip())
            tn = node_by_code.get(row["to_node_code"].strip())
            if not fn or not tn:
                raise ValueError("from_node_code or to_node_code not found.")
            db.add(
                RoadEdge(
                    edge_code=ecode,
                    name=row.get("name", ecode).strip(),
                    from_node_id=fn,
                    to_node_id=tn,
                    distance_km=float(row["distance_km"]),
                    max_speed_kmh=float(row.get("max_speed_kmh") or 45.0),
                    current_speed_kmh=float(row.get("current_speed_kmh") or 40.0),
                    data_origin="imported",
                )
            )
            imported_edges += 1
        except Exception as exc:
            errors.append(f"Edges row {row_num}: {exc}")

    db.commit()
    return {
        "imported_nodes": imported_nodes,
        "imported_edges": imported_edges,
        "errors": errors,
    }
