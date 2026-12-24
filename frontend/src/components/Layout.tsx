import React, { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Bell,
  Cpu,
  FileText,
  Fuel,
  GitBranch,
  History,
  LayoutDashboard,
  LogOut,
  Map as MapIcon,
  Menu,
  Navigation,
  Pickaxe,
  Settings,
  Sliders,
  TrafficCone,
  Truck,
  Users,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useWebSocket } from "../context/WebSocketContext";

const NAV_ITEMS = [
  { to: "/", label: "Overview Dashboard", icon: LayoutDashboard },
  { to: "/map", label: "Live Fleet Map", icon: MapIcon },
  { to: "/trucks", label: "Truck Management", icon: Truck },
  { to: "/excavators", label: "Excavator Management", icon: Pickaxe },
  { to: "/allocation", label: "Truck Allocation", icon: Cpu },
  { to: "/reallocation", label: "Dynamic Reallocation", icon: GitBranch },
  { to: "/traffic", label: "Traffic Management", icon: TrafficCone },
  { to: "/routes", label: "Route Planning", icon: Navigation },
  { to: "/disruptions", label: "Disruption Center", icon: AlertTriangle },
  { to: "/analytics", label: "Optimization Analytics", icon: BarChart3 },
  { to: "/fuel", label: "Fuel & Productivity", icon: Fuel },
  { to: "/reports", label: "Reports & Benchmark", icon: FileText },
  { to: "/calibration", label: "Calibration Settings", icon: Sliders },
  { to: "/users", label: "User Management", icon: Users, roles: ["administrator"] },
  { to: "/audit", label: "Audit Logs", icon: History },
  { to: "/settings", label: "System Settings", icon: Settings },
];

export const Layout: React.FC = () => {
  const { user, logout, hasRole } = useAuth();
  const { wsStatus, subscribe } = useWebSocket();
  const [liveNotice, setLiveNotice] = useState<string | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  useEffect(() => {
    return subscribe((msg) => {
      if (msg.type === "reallocation_auto_applied" || msg.type === "reallocation_approved") {
        setLiveNotice(
          `${msg.type === "reallocation_auto_applied" ? "Auto-Reallocation" : "Dispatch"} Applied (Run #${
            msg.payload.run_id
          }): ${msg.payload.assignments_changed_count} changed, ${msg.payload.preserved_count} preserved.`
        );
      } else if (msg.type === "operational_event") {
        setLiveNotice(`Operational Event [${msg.payload.severity}]: ${msg.payload.title}`);
      } else if (msg.type === "road_status_updated") {
        setLiveNotice(
          `Road ${msg.payload.edge_code} updated: ${msg.payload.is_available ? "Open" : "CLOSED"} (Congestion ${Math.round((msg.payload.congestion_level || 0) * 100)}%).`
        );
      } else if (msg.type === "driver_dispatch_updated") {
        setLiveNotice(
          `Dispatch Updated: Proceed to ${msg.payload.excavator_code || "updated destination"}${
            msg.payload.excavator_location ? ` (${msg.payload.excavator_location})` : ""
          }.`
        );
      } else if (msg.type === "road_traffic_alert") {
        setLiveNotice(`Traffic Alert: ${msg.payload.title}`);
      }
    });
  }, [subscribe]);

  const isDriver = user?.role.name === "driver";
  const navItems = isDriver
    ? [{ to: "/driver", label: "My Route & Fleet Map", icon: Navigation }]
    : NAV_ITEMS.filter((item) => !item.roles || hasRole(...item.roles));

  const sidebarContent = (
    <>
      <div className="px-4 py-4 border-b border-navy-700 flex items-center justify-between">
        <div>
          <div className="flex items-center gap-2 text-teal-500 font-bold text-sm tracking-wide">
            <Activity className="w-5 h-5" />
            <span>SA-IMFMS</span>
          </div>
          <p className="text-xs text-slate-400 mt-1">Stability-Aware Mining Fleet</p>
        </div>
        <button
          onClick={() => setMobileMenuOpen(false)}
          className="md:hidden text-slate-400 hover:text-white p-1"
          aria-label="Close navigation menu"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      <nav className="flex-1 overflow-y-auto py-3 px-2 space-y-0.5">
        {navItems.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              onClick={() => setMobileMenuOpen(false)}
              className={({ isActive }) =>
                `flex items-center gap-2.5 px-3 py-2 rounded text-xs font-medium transition-colors ${
                  isActive
                    ? "bg-teal-600 text-white"
                    : "text-slate-300 hover:bg-navy-800 hover:text-white"
                }`
              }
            >
              <Icon className="w-4 h-4 shrink-0" />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </nav>

      <div className="p-3 border-t border-navy-700 text-xs">
        <div className="flex items-center justify-between mb-2">
          <span className="text-slate-400">Telemetry Link</span>
          <span
            className={`inline-flex items-center gap-1 ${
              wsStatus === "connected"
                ? "text-emerald-400"
                : wsStatus === "reconnecting"
                ? "text-amber-400"
                : "text-red-400"
            }`}
          >
            {wsStatus === "connected" ? <Wifi className="w-3.5 h-3.5" /> : <WifiOff className="w-3.5 h-3.5" />}
            {wsStatus === "connected"
              ? "Connected"
              : wsStatus === "reconnecting"
              ? "Reconnecting..."
              : "Disconnected"}
          </span>
        </div>
        <div className="text-slate-300 font-medium truncate">{user?.full_name}</div>
        <div className="text-slate-400 capitalize mb-2">{user?.role.name.replace("_", " ")}</div>
        <button
          onClick={logout}
          className="w-full flex items-center justify-center gap-1.5 px-2 py-1.5 rounded bg-navy-800 hover:bg-navy-700 text-slate-200 transition-colors"
        >
          <LogOut className="w-3.5 h-3.5" />
          <span>Sign Out</span>
        </button>
      </div>
    </>
  );

  return (
    <div className="min-h-screen flex bg-slate-50">
      <aside className="hidden md:flex w-64 bg-navy-900 text-slate-200 flex-col shrink-0">
        {sidebarContent}
      </aside>

      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div className="fixed inset-0 bg-slate-900/50" onClick={() => setMobileMenuOpen(false)} />
          <aside className="relative z-10 w-64 bg-navy-900 text-slate-200 flex flex-col">
            {sidebarContent}
          </aside>
        </div>
      )}

      <main className="flex-1 flex flex-col min-w-0">
        <header className="bg-white border-b border-slate-200 px-4 md:px-6 py-3 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <button
              onClick={() => setMobileMenuOpen(true)}
              className="md:hidden p-1.5 rounded border border-slate-300 text-navy-900"
              aria-label="Open navigation menu"
            >
              <Menu className="w-4 h-4" />
            </button>
            <h1 className="text-xs sm:text-sm font-semibold text-navy-900 truncate">
              Stability-Aware Intelligent Mining Fleet Management System
            </h1>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            <span
              className={`md:hidden inline-flex items-center gap-1 text-xs font-medium ${
                wsStatus === "connected"
                  ? "text-emerald-700"
                  : wsStatus === "reconnecting"
                  ? "text-amber-700"
                  : "text-red-700"
              }`}
            >
              {wsStatus === "connected" ? <Wifi className="w-3.5 h-3.5" /> : <WifiOff className="w-3.5 h-3.5" />}
              <span className="hidden sm:inline">
                {wsStatus === "connected" ? "Connected" : wsStatus === "reconnecting" ? "Reconnecting..." : "Disconnected"}
              </span>
            </span>
            <div className="hidden sm:block text-xs text-slate-500">
              {isDriver
                ? "Driver Portal • Live Assignment & Fleet Awareness"
                : "Automated AI Dispatch • Full Audit Trail"}
            </div>
          </div>
        </header>
        {liveNotice && (
          <div className="bg-teal-50 border-b border-teal-200 px-4 md:px-6 py-2 flex items-center justify-between text-xs text-teal-900">
            <div className="flex items-center gap-2">
              <Bell className="w-3.5 h-3.5 text-teal-700 shrink-0" />
              <span>{liveNotice}</span>
            </div>
            <button onClick={() => setLiveNotice(null)} aria-label="Dismiss notification">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}
        <div className="flex-1 p-4 md:p-6 overflow-y-auto">
          <Outlet />
        </div>
      </main>
    </div>
  );
};
