import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiClient } from "@/api/client";
import { extractApiError } from "@/api/errors";
import { useAuth } from "@/context/AuthContext";

interface BatchWiseRow {
  batch_id: number;
  batch_name: string;
  attendance_percentage: number | null;
}

interface AdminDashboard {
  total_learners: number;
  total_trainers: number;
  total_active_batches: number;
  present_today: number;
  late_today: number;
  absent_today: number;
  on_leave_today: number;
  not_marked_today: number;
  expected_today?: number;
  absent_inclusive_today?: number;
  pending_leave_applications: number;
  overall_attendance_display: string;
  batch_wise: BatchWiseRow[];
}

interface TrainerDashboard {
  assigned_batches_count: number;
  total_learners: number;
  present_today: number;
  late_today: number;
  absent_today: number;
  on_leave_today: number;
  not_marked_today: number;
  absent_inclusive_today?: number;
  pending_leave_applications: number;
  batch_wise: BatchWiseRow[];
}

interface LearnerPeriod {
  batch_id: number;
  batch_name: string;
  course_name: string;
  effective_start_date: string;
  effective_end_date: string | null;
  countable_working_days: number;
  present_days: number;
  late_days: number;
  absent_days: number;
  percentage_display: string;
}

/** Matches the chart axis treatment used on the Reports page. */
const AXIS_PROPS = { stroke: "currentColor", tick: { fontSize: 11 } } as const;

function StatCard({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="bg-card border border-border rounded-xl p-4">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-2xl font-bold mt-1">{value}</div>
    </div>
  );
}

function ChartCard({
  title,
  height = "h-72",
  children,
}: {
  title: string;
  height?: string;
  children: ReactNode;
}) {
  return (
    <div className="bg-card border border-border rounded-xl p-4">
      <h2 className="font-semibold mb-4">{title}</h2>
      <div className={height}>{children}</div>
    </div>
  );
}

/** Placeholder shown only while the role's dashboard request is in flight. */
function DashboardLoading({ label }: { label: string }) {
  return (
    <div className="space-y-6" aria-busy="true" role="status">
      <div className="h-8 w-56 rounded bg-muted animate-pulse" />
      <span className="sr-only">{label}</span>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {Array.from({ length: 4 }).map((_, index) => (
          <div key={index} className="h-20 rounded-xl border border-border bg-card animate-pulse" />
        ))}
      </div>
      <div className="h-72 rounded-xl border border-border bg-card animate-pulse" />
    </div>
  );
}

/** Full failure state: no data has ever loaded, so no values may be shown. */
function DashboardError({
  title,
  error,
  fallback,
  onRetry,
  isRetrying,
}: {
  title: string;
  error: unknown;
  fallback: string;
  onRetry: () => void;
  isRetrying: boolean;
}) {
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">{title}</h1>
      <div
        role="alert"
        className="rounded-xl border border-red-500/30 bg-card p-6 space-y-3"
      >
        <p className="text-sm text-red-700 dark:text-red-300">
          {extractApiError(error, fallback)}
        </p>
        <button
          type="button"
          onClick={onRetry}
          disabled={isRetrying}
          className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50"
        >
          {isRetrying ? "Retrying..." : "Retry"}
        </button>
      </div>
    </div>
  );
}

/** Non-blocking warning: cached data is still shown while a refetch failed. */
function RefreshErrorBanner({
  error,
  fallback,
  onRetry,
  isRetrying,
}: {
  error: unknown;
  fallback: string;
  onRetry: () => void;
  isRetrying: boolean;
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-500/30 bg-card p-3"
    >
      <span className="text-xs text-amber-700 dark:text-amber-300">
        {extractApiError(error, fallback)} Showing the last loaded data.
      </span>
      <button
        type="button"
        onClick={onRetry}
        disabled={isRetrying}
        className="text-xs font-medium text-primary hover:underline disabled:opacity-50"
      >
        {isRetrying ? "Retrying..." : "Retry"}
      </button>
    </div>
  );
}

/** Successful response with no records for a section. */
function EmptySection({ title, message }: { title: string; message: string }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-border px-6 text-center">
      <p className="text-sm font-medium">{title}</p>
      <p className="text-xs text-muted-foreground">{message}</p>
    </div>
  );
}

function BatchWiseChart({ rows }: { rows: BatchWiseRow[] }) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={rows}>
        <CartesianGrid strokeDasharray="3 3" />
        <XAxis dataKey="batch_name" {...AXIS_PROPS} />
        <YAxis domain={[0, 100]} {...AXIS_PROPS} />
        <Tooltip />
        <Bar dataKey="attendance_percentage" fill="#3b82f6" radius={[6, 6, 0, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}

export function DashboardPage() {
  const { user } = useAuth();

  const adminQuery = useQuery<AdminDashboard>({
    queryKey: ["admin-dashboard"],
    queryFn: async () => (await apiClient.get<AdminDashboard>("/admin/dashboard")).data,
    enabled: user?.role === "ADMIN",
  });

  const trainerQuery = useQuery<TrainerDashboard>({
    queryKey: ["trainer-dashboard"],
    queryFn: async () => (await apiClient.get<TrainerDashboard>("/trainer/dashboard")).data,
    enabled: user?.role === "TRAINER",
  });

  const learnerQuery = useQuery<LearnerPeriod[]>({
    queryKey: ["learner-attendance-summary"],
    queryFn: async () => (await apiClient.get<LearnerPeriod[]>("/attendance/my")).data,
    enabled: user?.role === "LEARNER",
  });

  if (user?.role === "ADMIN") {
    if (adminQuery.isPending) return <DashboardLoading label="Loading admin dashboard..." />;
    if (!adminQuery.data) {
      return (
        <DashboardError
          title="Admin Dashboard"
          error={adminQuery.error}
          fallback="Could not load the admin dashboard."
          onRetry={() => adminQuery.refetch()}
          isRetrying={adminQuery.isFetching}
        />
      );
    }

    const d = adminQuery.data;
    return (
      <div className="space-y-6">
        <h1 className="text-2xl font-bold">Admin Dashboard</h1>
        {adminQuery.isError && (
          <RefreshErrorBanner
            error={adminQuery.error}
            fallback="Could not refresh the admin dashboard."
            onRetry={() => adminQuery.refetch()}
            isRetrying={adminQuery.isFetching}
          />
        )}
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
        <ChartCard title="Batch-Wise Weighted Attendance %">
          {d.batch_wise?.length ? (
            <BatchWiseChart rows={d.batch_wise} />
          ) : (
            <EmptySection
              title="No batch-wise data yet"
              message="Create an active batch with assigned learners to see batch-wise attendance."
            />
          )}
        </ChartCard>
      </div>
    );
  }

  if (user?.role === "TRAINER") {
    if (trainerQuery.isPending) return <DashboardLoading label="Loading trainer dashboard..." />;
    if (!trainerQuery.data) {
      return (
        <DashboardError
          title="Trainer Dashboard"
          error={trainerQuery.error}
          fallback="Could not load the trainer dashboard."
          onRetry={() => trainerQuery.refetch()}
          isRetrying={trainerQuery.isFetching}
        />
      );
    }

    const d = trainerQuery.data;
    return (
      <div className="space-y-6">
        <h1 className="text-2xl font-bold">Trainer Dashboard</h1>
        {trainerQuery.isError && (
          <RefreshErrorBanner
            error={trainerQuery.error}
            fallback="Could not refresh the trainer dashboard."
            onRetry={() => trainerQuery.refetch()}
            isRetrying={trainerQuery.isFetching}
          />
        )}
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
        <ChartCard title="Assigned Batch Attendance %" height="h-64">
          {d.batch_wise?.length ? (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={d.batch_wise}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="batch_name" {...AXIS_PROPS} />
                <YAxis domain={[0, 100]} {...AXIS_PROPS} />
                <Tooltip />
                <Bar dataKey="attendance_percentage" fill="#10b981" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <EmptySection
              title={
                d.assigned_batches_count === 0
                  ? "No batches assigned yet"
                  : "No batch-wise data yet"
              }
              message={
                d.assigned_batches_count === 0
                  ? "An Admin needs to assign you to a batch before attendance metrics appear."
                  : "Attendance appears once your batches have learners with countable days."
              }
            />
          )}
        </ChartCard>
      </div>
    );
  }

  if (user?.role === "LEARNER") {
    if (learnerQuery.isPending) return <DashboardLoading label="Loading learner dashboard..." />;
    if (!learnerQuery.data) {
      return (
        <DashboardError
          title="Learner Dashboard"
          error={learnerQuery.error}
          fallback="Could not load your attendance summary."
          onRetry={() => learnerQuery.refetch()}
          isRetrying={learnerQuery.isFetching}
        />
      );
    }

    const periods = learnerQuery.data;
    const current = periods[0];
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold">Learner Dashboard</h1>
          <p className="text-sm text-muted-foreground">
            {user.full_name} ({user.code})
            {user.batch_name ? ` — ${user.batch_name} (${user.course_name})` : ""}
          </p>
        </div>

        {learnerQuery.isError && (
          <RefreshErrorBanner
            error={learnerQuery.error}
            fallback="Could not refresh your attendance summary."
            onRetry={() => learnerQuery.refetch()}
            isRetrying={learnerQuery.isFetching}
          />
        )}

        {current ? (
          <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
            <StatCard label="Countable Days" value={current.countable_working_days} />
            <StatCard label="Present Days" value={current.present_days} />
            <StatCard label="Late Days" value={current.late_days} />
            <StatCard label="Absent Days" value={current.absent_days} />
            <StatCard label="Attendance %" value={current.percentage_display} />
          </div>
        ) : (
          <div className="rounded-xl border border-border bg-card p-6">
            <EmptySection
              title="No active batch assignment"
              message="Your attendance appears here once an Admin enrolls you in a batch."
            />
          </div>
        )}

        {periods.length > 1 && (
          <div className="bg-card border border-border rounded-xl p-4">
            <h2 className="font-semibold mb-3">Previous Batch History</h2>
            <div className="space-y-2">
              {periods.slice(1).map((p, idx) => (
                <div key={`${p.batch_id}-${idx}`} className="flex justify-between text-sm border-b border-border pb-2">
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

  // ProtectedRoute guarantees a role; this is only reachable for an unknown role.
  return <DashboardLoading label="Loading dashboard..." />;
}
