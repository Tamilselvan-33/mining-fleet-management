import React, { useCallback, useEffect, useRef, useState } from "react";
import L from "leaflet";
import {
  AlertTriangle,
  Database,
  Pause,
  Play,
  RotateCcw,
  SkipForward,
  Zap,
} from "lucide-react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import { useWebSocket } from "../context/WebSocketContext";

export const LiveFleetMap: React.FC = () => {
  const { hasRole } = useAuth();
  const { subscribe } = useWebSocket();
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<L.Map | null>(null);
  const hasFitBoundsRef = useRef(false);

  const [trucks, setTrucks] = useState<any[]>([]);
  const [excavators, setExcavators] = useState<any[]>([]);
  const [dumpSites, setDumpSites] = useState<any[]>([]);
  const [nodes, setNodes] = useState<any[]>([]);
  const [edges, setEdges] = useState<any[]>([]);
  const [simStatus, setSimStatus] = useState<any>(null);
  const [speedMult, setSpeedMult] = useState<number>(2);
  const [selectedTruckId, setSelectedTruckId] = useState<number | null>(null);
  const [lastSync, setLastSync] = useState<string>("");
  const [activityFeed, setActivityFeed] = useState<string[]>([]);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const pushActivity = useCallback((text: string) => {
    const stamp = new Date().toLocaleTimeString();
    setActivityFeed((prev) => [`[${stamp}] ${text}`, ...prev].slice(0, 12));
  }, []);

  const loadMapData = useCallback(async () => {
    const [t, e, d, n, ed, sim] = await Promise.all([
      apiRequest("/api/trucks"),
      apiRequest("/api/excavators"),
      apiRequest("/api/dump-sites"),
      apiRequest("/api/road-network/nodes"),
      apiRequest("/api/road-network/edges"),
      apiRequest("/api/simulator/status"),
    ]);
    setTrucks(t);
    setExcavators(e);
    setDumpSites(d);
    setNodes(n);
    setEdges(ed);
    setSimStatus(sim);
    setLastSync(new Date().toLocaleTimeString());
  }, []);

  useEffect(() => {
    loadMapData();
    const timer = setInterval(loadMapData, 10000);
    const unsub = subscribe((msg) => {
      if (msg.type === "reallocation_auto_applied") {
        pushActivity(
          `SAFR Auto-Reallocation (Run #${msg.payload.run_id}): ${msg.payload.assignments_changed_count} changed, ${msg.payload.preserved_count} preserved`
        );
        loadMapData();
      } else if (msg.type === "operational_event") {
        pushActivity(`Event [${msg.payload.severity}]: ${msg.payload.title}`);
        loadMapData();
      } else if (msg.type === "road_status_updated") {
        pushActivity(
          `Road ${msg.payload.edge_code}: ${msg.payload.is_available ? "Reopened" : "CLOSED"} (Cong: ${Math.round(
            (msg.payload.congestion_level || 0) * 100
          )}%)`
        );
        loadMapData();
      } else if (msg.type === "gps_position_updated" || msg.type === "reallocation_approved" || msg.type === "simulator_tick") {
        loadMapData();
      }
    });
    return () => {
      clearInterval(timer);
      unsub();
    };
  }, [subscribe, loadMapData, pushActivity]);

  useEffect(() => {
    if (!mapContainerRef.current) return;
    if (!mapInstanceRef.current) {
      mapInstanceRef.current = L.map(mapContainerRef.current).setView([-23.51, 118.618], 14);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution: "&copy; OpenStreetMap contributors",
      }).addTo(mapInstanceRef.current);
    }

    const map = mapInstanceRef.current;
    map.eachLayer((layer) => {
      if (!(layer instanceof L.TileLayer)) {
        map.removeLayer(layer);
      }
    });

    const nodeMap: Record<number, any> = {};
    nodes.forEach((n) => {
      nodeMap[n.id] = n;
      if (n.is_intersection) {
        L.circleMarker([n.latitude, n.longitude], {
          radius: 5,
          color: "#0f1e36",
          fillColor: "#f59e0b",
          fillOpacity: 0.9,
        })
          .bindPopup(`<strong>Intersection: ${n.name}</strong><br/>Code: ${n.node_code}`)
          .addTo(map);
      }
    });

    edges.forEach((edge) => {
      const fn = nodeMap[edge.from_node_id];
      const tn = nodeMap[edge.to_node_id];
      if (!fn || !tn) return;
      const color = !edge.is_available || edge.is_restricted
        ? "#dc2626"
        : edge.congestion_level >= 0.7
        ? "#d97706"
        : "#0d9488";
      L.polyline(
        [
          [fn.latitude, fn.longitude],
          [tn.latitude, tn.longitude],
        ],
        { color, weight: 4, opacity: 0.8, dashArray: !edge.is_available ? "6,6" : undefined }
      )
        .bindPopup(
          `<strong>${edge.edge_code}: ${edge.name}</strong><br/>Distance: ${edge.distance_km} km<br/>Congestion: ${Math.round(
            edge.congestion_level * 100
          )}%<br/>Speed: ${edge.current_speed_kmh}/${edge.max_speed_kmh} km/h<br/>Available: ${edge.is_available ? "Yes" : "CLOSED"}`
        )
        .addTo(map);
    });

    // Highlight selected truck's A* route
    const selectedTruck = trucks.find((t) => t.id === selectedTruckId) || trucks[0];
    if (selectedTruck?.current_route_json) {
      try {
        const r = JSON.parse(selectedTruck.current_route_json);
        const coords = (r.node_path || [])
          .map((nid: number) => nodeMap[nid])
          .filter(Boolean)
          .map((n: any) => [n.latitude, n.longitude] as [number, number]);
        if (coords.length >= 2) {
          L.polyline(coords, { color: "#2563eb", weight: 6, opacity: 0.9 })
            .bindPopup(`<strong>${selectedTruck.truck_code} Active A* Route</strong>`)
            .addTo(map);
        }
      } catch {
        // ignore invalid route json
      }
    }

    excavators.forEach((exc) => {
      const color = exc.is_available ? "#16a34a" : "#dc2626";
      L.circleMarker([exc.latitude, exc.longitude], {
        radius: 10,
        color: "#0f1e36",
        weight: 2,
        fillColor: color,
        fillOpacity: 0.95,
      })
        .bindPopup(
          `<strong>Excavator ${exc.excavator_code}</strong><br/>${exc.name}<br/>Status: ${exc.status}<br/>Queue: ${exc.assigned_truck_count}/${exc.max_queue_capacity}<br/>Origin: ${exc.data_origin}`
        )
        .addTo(map);
    });

    dumpSites.forEach((ds) => {
      L.circleMarker([ds.latitude, ds.longitude], {
        radius: 8,
        color: "#0f1e36",
        weight: 2,
        fillColor: "#8b5cf6",
        fillOpacity: 0.9,
      })
        .bindPopup(`<strong>Dump Site ${ds.site_code}</strong><br/>${ds.name}<br/>Material: ${ds.material_type}`)
        .addTo(map);
    });

    const seenCoords: Record<string, number> = {};
    trucks.forEach((tr) => {
      const key = `${tr.latitude.toFixed(4)},${tr.longitude.toFixed(4)}`;
      const idx = seenCoords[key] || 0;
      seenCoords[key] = idx + 1;
      const angle = idx * 0.9;
      const offset = idx === 0 ? 0 : 0.00022;
      const lat = tr.latitude + Math.sin(angle) * offset;
      const lon = tr.longitude + Math.cos(angle) * offset;

      const isSelected = tr.id === (selectedTruck?.id ?? null);
      const color = tr.status === "Breakdown" ? "#dc2626" : tr.assigned_excavator_id ? "#2563eb" : "#64748b";
      L.circleMarker([lat, lon], {
        radius: isSelected ? 9 : 7,
        color: isSelected ? "#0f1e36" : tr.is_stale ? "#f59e0b" : "#ffffff",
        weight: isSelected ? 3 : 2.5,
        fillColor: color,
        fillOpacity: 0.95,
      })
        .on("click", () => setSelectedTruckId(tr.id))
        .bindPopup(
          `<strong>Truck ${tr.truck_code}</strong><br/>Status: ${tr.status}<br/>Payload: ${tr.payload_capacity_tonnes}t<br/>Speed: ${
            tr.current_speed_kmh ?? 0
          } km/h • Heading: ${tr.heading_deg != null ? `${Math.round(tr.heading_deg)}°` : "N/A"}<br/>GPS: ${
            tr.is_stale ? `STALE (${tr.gps_warning || "outdated"})` : tr.freshness_status || "ok"
          }<br/>Source: ${tr.location_source} (${tr.data_origin})<br/>Updated: ${new Date(
            tr.last_gps_at || tr.last_updated
          ).toLocaleString()}`
        )
        .addTo(map);
    });

    if (!hasFitBoundsRef.current) {
      const pts: [number, number][] = [
        ...nodes.map((n) => [n.latitude, n.longitude] as [number, number]),
        ...trucks.map((t) => [t.latitude, t.longitude] as [number, number]),
        ...excavators.map((e) => [e.latitude, e.longitude] as [number, number]),
      ];
      if (pts.length > 0) {
        map.fitBounds(L.latLngBounds(pts), { padding: [30, 30], maxZoom: 15 });
        hasFitBoundsRef.current = true;
      }
    }
  }, [trucks, excavators, dumpSites, nodes, edges, selectedTruckId]);

  const handleLoadComplexMine = async () => {
    setBusyAction("complex");
    try {
      hasFitBoundsRef.current = false;
      const res = await apiRequest("/api/simulator/load-complex-mine", { method: "POST" });
      pushActivity(`Loaded complex mine (${res.trucks} trucks, ${res.excavators} excavators, ${res.edges} roads)`);
      await loadMapData();
    } finally {
      setBusyAction(null);
    }
  };

  const handleToggleSim = async () => {
    setBusyAction("sim");
    try {
      if (simStatus?.running) {
        await apiRequest("/api/simulator/stop", { method: "POST" });
        pushActivity("Demonstration simulator paused");
      } else {
        await apiRequest("/api/simulator/start", {
          method: "POST",
          body: JSON.stringify({ speed_multiplier: speedMult }),
        });
        pushActivity(`Demonstration simulator started (${speedMult}x)`);
      }
      await loadMapData();
    } finally {
      setBusyAction(null);
    }
  };

  const handleStepSim = async () => {
    setBusyAction("step");
    try {
      await apiRequest("/api/simulator/step", { method: "POST" });
      await loadMapData();
    } finally {
      setBusyAction(null);
    }
  };

  const handleTruckBreakdownToggle = async (truck: any) => {
    const isDown = truck.status === "Breakdown" || truck.status === "Under maintenance";
    await apiRequest("/api/events", {
      method: "POST",
      body: JSON.stringify({
        event_type: isDown ? "equipment_available" : "truck_breakdown",
        title: isDown ? `${truck.truck_code} repaired & available` : `Real-time breakdown on ${truck.truck_code}`,
        truck_ids: [truck.id],
        trigger_optimization: true,
      }),
    });
    await loadMapData();
  };

  const handleExcavatorBreakdownToggle = async (exc: any) => {
    const isDown = !exc.is_available || exc.status === "Breakdown";
    await apiRequest("/api/events", {
      method: "POST",
      body: JSON.stringify({
        event_type: isDown ? "equipment_available" : "excavator_breakdown",
        title: isDown ? `${exc.excavator_code} restored` : `Breakdown on ${exc.excavator_code}`,
        excavator_ids: [exc.id],
        trigger_optimization: true,
      }),
    });
    await loadMapData();
  };

  const handleToggleRoad = async (edge: any) => {
    await apiRequest(`/api/road-network/edges/${edge.id}`, {
      method: "PUT",
      body: JSON.stringify({ is_available: !edge.is_available, is_restricted: edge.is_available }),
    });
    await loadMapData();
  };

  const excById: Record<number, any> = {};
  excavators.forEach((e) => {
    excById[e.id] = e;
  });

  const canControl = hasRole("administrator", "fleet_manager", "dispatcher");

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-bold text-navy-900">Live Fleet Map &amp; Real-Time Simulator</h2>
          <p className="text-xs text-slate-500">
            Last sync: {lastSync || "Loading..."} • Click any truck to highlight its active A* route (blue line).
          </p>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <StatusBadge value="Operational" />
          <StatusBadge value="Assigned" />
          <StatusBadge value="Breakdown" />
          {simStatus?.running && <StatusBadge value="demonstration" />}
        </div>
      </div>

      {/* Real-Time Demonstration Simulator Control Bar */}
      {canControl && (
        <div className="bg-white p-3 rounded-lg border border-teal-200 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            {hasRole("administrator", "fleet_manager") && (
              <button
                onClick={handleLoadComplexMine}
                disabled={busyAction !== null}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded bg-purple-700 hover:bg-purple-800 text-white font-semibold disabled:opacity-60"
              >
                <Database className="w-3.5 h-3.5" />
                {busyAction === "complex" ? "Loading..." : "Load Complex Mine (12 Trucks, 24 Roads)"}
              </button>
            )}
            <button
              onClick={handleToggleSim}
              disabled={busyAction !== null}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded text-white font-semibold ${
                simStatus?.running ? "bg-amber-600 hover:bg-amber-700" : "bg-teal-600 hover:bg-teal-700"
              }`}
            >
              {simStatus?.running ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
              {simStatus?.running ? "Pause Live Sim" : "Start Real-Time Sim"}
            </button>
            <button
              onClick={handleStepSim}
              disabled={busyAction !== null || simStatus?.running}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded border border-slate-300 hover:bg-slate-50 font-medium text-navy-900 disabled:opacity-50"
            >
              <SkipForward className="w-3.5 h-3.5" />
              Step 1 Tick
            </button>
            <select
              value={speedMult}
              onChange={(e) => setSpeedMult(Number(e.target.value))}
              className="border border-slate-300 rounded px-2 py-1.5 bg-white font-medium"
            >
              <option value={1}>1x Speed</option>
              <option value={2}>2x Speed</option>
              <option value={5}>5x Speed</option>
            </select>
          </div>
          <div className="text-slate-600">
            <strong>Demonstration Simulator</strong> • Ticks: {simStatus?.tick_count ?? 0} (not real GPS)
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <div className="xl:col-span-2 bg-white rounded-lg border border-slate-200 overflow-hidden">
          <div ref={mapContainerRef} className="w-full h-[500px]" />
        </div>

        {/* Live Activity + Excavator/Road Quick Triggers */}
        <div className="space-y-4">
          <div className="bg-white rounded-lg border border-slate-200 p-3 space-y-2">
            <div className="flex items-center gap-1.5 text-xs font-bold text-navy-900">
              <Zap className="w-4 h-4 text-teal-600" />
              <span>Real-Time Reallocation &amp; Event Feed</span>
            </div>
            <div className="space-y-1 max-h-40 overflow-y-auto text-[11px] font-mono text-slate-700">
              {activityFeed.length === 0 ? (
                <div className="text-slate-400 font-sans">Start simulation or trigger a breakdown to watch live updates.</div>
              ) : (
                activityFeed.map((item, i) => (
                  <div key={i} className="p-1.5 rounded bg-slate-50 border border-slate-100">
                    {item}
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="bg-white rounded-lg border border-slate-200 p-3 space-y-2">
            <div className="text-xs font-bold text-navy-900">Excavators (One-Click Breakdown)</div>
            <div className="space-y-1.5 text-xs">
              {excavators.map((exc) => {
                const isDown = !exc.is_available || exc.status === "Breakdown";
                return (
                  <div key={exc.id} className="flex items-center justify-between p-2 rounded bg-slate-50 border border-slate-100">
                    <div>
                      <span className="font-bold text-navy-900">{exc.excavator_code}</span>{" "}
                      <span className="text-slate-500">({exc.assigned_truck_count}/{exc.max_queue_capacity})</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusBadge value={exc.status} />
                      {canControl && (
                        <button
                          onClick={() => handleExcavatorBreakdownToggle(exc)}
                          className={`px-2 py-1 rounded text-[11px] font-semibold text-white ${
                            isDown ? "bg-emerald-600 hover:bg-emerald-700" : "bg-red-600 hover:bg-red-700"
                          }`}
                        >
                          {isDown ? "Restore" : "Break"}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="bg-white rounded-lg border border-slate-200 p-3 space-y-2">
            <div className="text-xs font-bold text-navy-900">Key Haul Roads (Close / Reopen)</div>
            <div className="space-y-1 max-h-40 overflow-y-auto text-xs">
              {edges.map((ed) => (
                <div key={ed.id} className="flex items-center justify-between p-1.5 rounded bg-slate-50 border border-slate-100">
                  <span className="truncate pr-2">
                    <strong>{ed.edge_code}</strong> ({Math.round(ed.congestion_level * 100)}%)
                  </span>
                  {canControl && (
                    <button
                      onClick={() => handleToggleRoad(ed)}
                      className={`px-2 py-0.5 rounded text-[11px] font-medium border ${
                        ed.is_available
                          ? "border-red-300 text-red-700 hover:bg-red-50"
                          : "border-emerald-300 text-emerald-700 hover:bg-emerald-50"
                      }`}
                    >
                      {ed.is_available ? "Close" : "Open"}
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Live Fleet Allocations Table */}
      <div className="bg-white rounded-lg border border-slate-200 overflow-x-auto">
        <div className="p-3 border-b border-slate-200 text-xs font-bold text-navy-900">
          Live Fleet Allocations &amp; Truck Breakdown Triggers ({trucks.length} Trucks)
        </div>
        <table className="w-full text-xs text-left">
          <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
            <tr>
              <th className="p-2.5">Truck</th>
              <th className="p-2.5">Status</th>
              <th className="p-2.5">Assigned Excavator</th>
              <th className="p-2.5">Speed / Heading</th>
              <th className="p-2.5">Current Road / Location</th>
              <th className="p-2.5">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {trucks.map((tr) => {
              const isDown = tr.status === "Breakdown" || tr.status === "Under maintenance";
              const exc = tr.assigned_excavator_id ? excById[tr.assigned_excavator_id] : null;
              return (
                <tr
                  key={tr.id}
                  onClick={() => setSelectedTruckId(tr.id)}
                  className={`cursor-pointer hover:bg-slate-50 ${
                    selectedTruckId === tr.id ? "bg-teal-50/60" : ""
                  }`}
                >
                  <td className="p-2.5 font-bold text-navy-900">{tr.truck_code}</td>
                  <td className="p-2.5"><StatusBadge value={tr.status} /></td>
                  <td className="p-2.5 font-semibold text-teal-700">
                    {exc ? `${exc.excavator_code} (${exc.location_name})` : "Unassigned"}
                  </td>
                  <td className="p-2.5">
                    {tr.current_speed_kmh} km/h • {tr.heading_deg != null ? `${Math.round(tr.heading_deg)}°` : "N/A"}
                  </td>
                  <td className="p-2.5">{tr.current_location}</td>
                  <td className="p-2.5" onClick={(e) => e.stopPropagation()}>
                    {canControl && (
                      <button
                        onClick={() => handleTruckBreakdownToggle(tr)}
                        className={`inline-flex items-center gap-1 px-2.5 py-1 rounded text-[11px] font-semibold text-white ${
                          isDown ? "bg-emerald-600 hover:bg-emerald-700" : "bg-red-600 hover:bg-red-700"
                        }`}
                      >
                        {isDown ? <RotateCcw className="w-3 h-3" /> : <AlertTriangle className="w-3 h-3" />}
                        {isDown ? "Recover" : "Break Truck"}
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};
