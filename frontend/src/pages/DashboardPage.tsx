import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiClient } from "@/api/client";
import { useAuth } from "@/context/AuthContext";

function StatCard({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="bg-card border border-border rounded-xl p-4">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-2xl font-bold mt-1">{value}</div>
    </div>
  );
}

export function DashboardPage() {
  const { user } = useAuth();

  const adminQuery = useQuery({
    queryKey: ["admin-dashboard"],
    queryFn: async () => (await apiClient.get("/admin/dashboard")).data,
    enabled: user?.role === "ADMIN",
  });

  const trainerQuery = useQuery({
    queryKey: ["trainer-dashboard"],
    queryFn: async () => (await apiClient.get("/trainer/dashboard")).data,
    enabled: user?.role === "TRAINER",
  });

  const learnerQuery = useQuery({
    queryKey: ["learner-attendance-summary"],
    queryFn: async () => (await apiClient.get("/attendance/my")).data,
    enabled: user?.role === "LEARNER",
  });

  if (user?.role === "ADMIN" && adminQuery.data) {
    const d = adminQuery.data;
    return (
      <div className="space-y-6">
        <h1 className="text-2xl font-bold">Admin Dashboard</h1>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <StatCard label="Total Learners" value={d.total_learners} />
          <StatCard label="Total Trainers" value={d.total_trainers} />
          <StatCard label="Active Batches" value={d.total_active_batches} />
          <StatCard label="Academy Attendance %" value={d.overall_attendance_display} />
        </div>
        <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
          <StatCard label="Present Today" value={d.present_today} />
          <StatCard label="Late Today" value={d.late_today} />
          <StatCard label="Absent Today" value={d.absent_today} />
          <StatCard label="On Leave Today" value={d.on_leave_today} />
          <StatCard label="Not Marked Today" value={d.not_marked_today} />
        </div>
        <div className="text-xs text-muted-foreground">
          Expected today: {d.expected_today ?? 0} — absent including not marked:{" "}
          {d.absent_inclusive_today ?? 0} — Pending leaves: {d.pending_leave_applications}
        </div>
        <div className="bg-card border border-border rounded-xl p-4">
          <h2 className="font-semibold mb-4">Batch-Wise Weighted Attendance %</h2>
          <div className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={d.batch_wise}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="batch_name" />
                <YAxis domain={[0, 100]} />
                <Tooltip />
                <Bar dataKey="attendance_percentage" fill="#3b82f6" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>
    );
  }

  if (user?.role === "TRAINER" && trainerQuery.data) {
    const d = trainerQuery.data;
    return (
      <div className="space-y-6">
        <h1 className="text-2xl font-bold">Trainer Dashboard</h1>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <StatCard label="Assigned Batches" value={d.assigned_batches_count} />
          <StatCard label="Total Learners" value={d.total_learners} />
          <StatCard label="Pending Leaves" value={d.pending_leave_applications} />
          <StatCard label="Absent incl. Not Marked" value={d.absent_inclusive_today ?? d.absent_today} />
        </div>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <StatCard label="Present Today" value={d.present_today} />
          <StatCard label="Late Today" value={d.late_today} />
          <StatCard label="Absent Today" value={d.absent_today} />
          <StatCard label="On Leave Today" value={d.on_leave_today} />
        </div>
        <div className="text-xs text-muted-foreground">Not marked today: {d.not_marked_today}</div>
        <div className="bg-card border border-border rounded-xl p-4">
          <h2 className="font-semibold mb-4">Assigned Batch Attendance %</h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={d.batch_wise}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="batch_name" />
                <YAxis domain={[0, 100]} />
                <Tooltip />
                <Bar dataKey="attendance_percentage" fill="#10b981" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>
    );
  }

  if (user?.role === "LEARNER" && learnerQuery.data) {
    const periods = learnerQuery.data as any[];
    const current = periods[0];
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold">Learner Dashboard</h1>
          <p className="text-sm text-muted-foreground">
            {user.full_name} ({user.code}) — {user.batch_name} ({user.course_name})
          </p>
        </div>

        {current ? (
          <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
            <StatCard label="Countable Days" value={current.countable_working_days} />
            <StatCard label="Present Days" value={current.present_days} />
            <StatCard label="Late Days" value={current.late_days} />
            <StatCard label="Absent Days" value={current.absent_days} />
            <StatCard label="Attendance %" value={current.percentage_display} />
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">No active batch assignment found.</p>
        )}

        {periods.length > 1 && (
          <div className="bg-card border border-border rounded-xl p-4">
            <h2 className="font-semibold mb-3">Previous Batch History</h2>
            <div className="space-y-2">
              {periods.slice(1).map((p, idx) => (
                <div key={idx} className="flex justify-between text-sm border-b border-border pb-2">
                  <span>
                    {p.batch_name} ({p.course_name}) — {p.effective_start_date} to {p.effective_end_date}
                  </span>
                  <span className="font-semibold">{p.percentage_display}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    );
  }

  return <div className="text-sm text-muted-foreground">Loading dashboard...</div>;
}
