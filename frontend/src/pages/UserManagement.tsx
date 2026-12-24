import React, { useEffect, useState } from "react";
import { Plus } from "lucide-react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

export const UserManagement: React.FC = () => {
  const [users, setUsers] = useState<any[]>([]);
  const [trucks, setTrucks] = useState<any[]>([]);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({ username: "", email: "", full_name: "", password: "", role_name: "driver", assigned_truck_id: "" });
  const [msg, setMsg] = useState<string | null>(null);

  const loadUsers = async () => {
    const [res, tr] = await Promise.all([apiRequest<any[]>("/api/users"), apiRequest<any[]>("/api/trucks")]);
    setUsers(res);
    setTrucks(tr);
  };

  useEffect(() => {
    loadUsers();
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest("/api/users", {
        method: "POST",
        body: JSON.stringify({
          ...form,
          assigned_truck_id: form.assigned_truck_id ? Number(form.assigned_truck_id) : null,
        }),
      });
      setShowCreate(false);
      setMsg("User created.");
      await loadUsers();
    } catch (err: any) {
      setMsg(err.message);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-bold text-navy-900">User & Role Management</h2>
        <button
          onClick={() => setShowCreate(!showCreate)}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded bg-teal-600 hover:bg-teal-700 text-white text-xs font-medium"
        >
          <Plus className="w-3.5 h-3.5" />
          Add User
        </button>
      </div>

      {msg && <div className="p-3 rounded bg-slate-100 border border-slate-300 text-xs">{msg}</div>}

      {showCreate && (
        <form onSubmit={handleCreate} className="bg-white p-4 rounded-lg border border-slate-200 grid grid-cols-2 md:grid-cols-5 gap-3 text-xs">
          <input required placeholder="Username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} className="border p-2 rounded" />
          <input required type="email" placeholder="Email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className="border p-2 rounded" />
          <input required placeholder="Full Name" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} className="border p-2 rounded" />
          <input required type="password" placeholder="Password (min 8 chars)" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} className="border p-2 rounded" />
          <select value={form.role_name} onChange={(e) => setForm({ ...form, role_name: e.target.value })} className="border p-2 rounded">
            <option value="driver">Truck Driver</option>
            <option value="administrator">Administrator</option>
            <option value="fleet_manager">Fleet Manager</option>
            <option value="dispatcher">Dispatcher</option>
            <option value="viewer">Viewer</option>
          </select>
          {form.role_name === "driver" && (
            <select value={form.assigned_truck_id} onChange={(e) => setForm({ ...form, assigned_truck_id: e.target.value })} className="border p-2 rounded">
              <option value="">Link Truck...</option>
              {trucks.map((t) => <option key={t.id} value={t.id}>{t.truck_code}</option>)}
            </select>
          )}
          <button type="submit" className="bg-navy-900 text-white rounded px-4 py-2 font-medium">Create User</button>
        </form>
      )}

      <div className="bg-white rounded-lg border border-slate-200 overflow-x-auto">
        <table className="w-full text-xs text-left">
          <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
            <tr>
              <th className="p-3">Username</th>
              <th className="p-3">Full Name</th>
              <th className="p-3">Email</th>
              <th className="p-3">Role</th>
              <th className="p-3">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {users.map((u) => (
              <tr key={u.id}>
                <td className="p-3 font-semibold">{u.username}</td>
                <td className="p-3">{u.full_name}</td>
                <td className="p-3">{u.email}</td>
                <td className="p-3 capitalize">{u.role?.name?.replace("_", " ")}</td>
                <td className="p-3"><StatusBadge value={u.is_active ? "Operational" : "Offline"} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
