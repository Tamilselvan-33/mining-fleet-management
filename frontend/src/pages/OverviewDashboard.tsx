import React, { useEffect, useState } from "react";
import { AlertTriangle, Cpu, Database, Fuel, Pickaxe, RefreshCw, Truck } from "lucide-react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";

export const OverviewDashboard: React.FC = () => {
  const { hasRole } = useAuth();
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [seeding, setSeeding] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const loadOverview = async () => {
    setLoading(true);
    try {
      const res = await apiRequest("/api/analytics/overview");
      setData(res);
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadOverview();
  }, []);

  const handleSeedDemo = async () => {
    setSeeding(true);
    try {
      const res = await apiRequest("/api/demo/seed", { method: "POST" });
      setMsg(res.message);
      await loadOverview();
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setSeeding(false);
    }
  };

  if (loading && !data) {
    return <div className="text-sm text-slate-500">Loading fleet overview...</div>;
  }

  const counts = data?.fleet_counts || {};
  const kpis = data?.kpis || {};
  const origins: string[] = data?.data_origins_present || [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-bold text-navy-900">Fleet Operations Overview</h2>
          <div className="flex items-center gap-2 mt-1">
            <span className="text-xs text-slate-500">Active Data Origins:</span>
            {origins.length === 0 ? (
              <span className="text-xs text-slate-400">No equipment loaded</span>
            ) : (
              origins.map((o) => <StatusBadge key={o} value={o} />)
            )}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {hasRole("administrator", "fleet_manager") && counts.total_trucks === 0 && (
            <button
              onClick={handleSeedDemo}
              disabled={seeding}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded bg-purple-700 hover:bg-purple-800 text-white text-xs font-medium"
            >
              <Database className="w-3.5 h-3.5" />
              {seeding ? "Loading Demo..." : "Load Demonstration Dataset"}
            </button>
          )}
          <button
            onClick={loadOverview}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded bg-white border border-slate-300 hover:bg-slate-50 text-xs font-medium text-slate-700"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </button>
        </div>
      </div>

      {msg && (
        <div className="p-3 rounded bg-teal-50 border border-teal-200 text-xs text-teal-900">
          {msg}
        </div>
      )}

      {origins.includes("demonstration") && (
        <div className="p-3 rounded bg-purple-50 border border-purple-200 text-xs text-purple-900">
          <strong>Demonstration Data Notice:</strong> Records tagged <code>demonstration</code> are for software workflow testing only and do not represent live mine telemetry.
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white p-4 rounded-lg border border-slate-200">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>Fleet Utilization</span>
            <Truck className="w-4 h-4 text-teal-600" />
          </div>
          <div className="text-2xl font-bold text-navy-900 mt-1">{kpis.fleet_utilization_pct ?? 0}%</div>
          <div className="text-xs text-slate-500 mt-1">
            {counts.assigned_trucks ?? 0} assigned / {counts.total_trucks ?? 0} total trucks
          </div>
        </div>

        <div className="bg-white p-4 rounded-lg border border-slate-200">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>Excavator Availability</span>
            <Pickaxe className="w-4 h-4 text-emerald-600" />
          </div>
          <div className="text-2xl font-bold text-navy-900 mt-1">
            {counts.operational_excavators ?? 0} / {counts.total_excavators ?? 0}
          </div>
          <div className="text-xs text-slate-500 mt-1">
            {counts.unavailable_excavators ?? 0} unavailable
          </div>
        </div>

        <div className="bg-white p-4 rounded-lg border border-slate-200">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>Avg Waiting & Est. Fuel</span>
            <Fuel className="w-4 h-4 text-amber-600" />
          </div>
          <div className="text-2xl font-bold text-navy-900 mt-1">{kpis.avg_truck_waiting_min ?? 0} min</div>
          <div className="text-xs text-slate-500 mt-1">
            Est. Fuel: {kpis.estimated_fuel_liters ?? 0} L (model-based)
          </div>
        </div>

        <div className="bg-white p-4 rounded-lg border border-slate-200">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>Active Disruptions</span>
            <AlertTriangle className="w-4 h-4 text-red-600" />
          </div>
          <div className="text-2xl font-bold text-navy-900 mt-1">{kpis.active_disruptions ?? 0}</div>
          <div className="text-xs text-slate-500 mt-1">
            Material Hauled: {kpis.material_transported_tonnes ?? 0} t
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white p-5 rounded-lg border border-slate-200">
          <h3 className="text-sm font-semibold text-navy-900 mb-3">Truck Status Breakdown</h3>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 text-xs">
            {[
              ["Available", counts.available_trucks],
              ["Assigned", counts.assigned_trucks],
              ["In Transit", counts.in_transit_trucks],
              ["Loading", counts.loading_trucks],
              ["Idle", counts.idle_trucks],
              ["Maintenance", counts.maintenance_trucks],
              ["Breakdown", counts.breakdown_trucks],
            ].map(([label, val]) => (
              <div key={String(label)} className="p-2.5 bg-slate-50 rounded border border-slate-100">
                <div className="text-slate-500">{label}</div>
                <div className="text-base font-bold text-navy-900">{val ?? 0}</div>
              </div>
            ))}
          </div>
        </div>

        <div className="bg-white p-5 rounded-lg border border-slate-200">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-semibold text-navy-900">Recent Optimization Activity</h3>
            <Cpu className="w-4 h-4 text-teal-600" />
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead className="text-slate-500 border-b border-slate-200">
                <tr>
                  <th className="py-2">Run</th>
                  <th className="py-2">Type</th>
                  <th className="py-2">Changed</th>
                  <th className="py-2">Preserved</th>
                  <th className="py-2">Approval</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.recent_optimization_runs || []).map((r: any) => (
                  <tr key={r.id}>
                    <td className="py-2 font-medium">#{r.id}</td>
                    <td className="py-2">{r.run_type}</td>
                    <td className="py-2">{r.assignments_changed_count}</td>
                    <td className="py-2">{r.preserved_count}</td>
                    <td className="py-2">
                      <StatusBadge value={r.approval_status} />
                    </td>
                  </tr>
                ))}
                {(data?.recent_optimization_runs || []).length === 0 && (
                  <tr>
                    <td colSpan={5} className="py-4 text-center text-slate-400">
                      No optimization runs recorded yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
};
