import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiClient } from "@/api/client";
import { extractApiError, extractApiErrorFromBlob } from "@/api/errors";
import { useAuth } from "@/context/AuthContext";

type ReportTab = "daily" | "monthly" | "batch-wise" | "learner";
type ExportFormat = "xlsx" | "csv";
type Feedback = { type: "success" | "error"; message: string };

interface BatchOption {
  id: number;
  batch_code?: string;
  batch_name: string;
}

interface LearnerOption {
  id: number;
  full_name: string;
  learner_code: string;
  is_active?: boolean;
}

interface DailyReportRow {
  learner_id: number;
  learner_code: string;
  learner_name: string;
  status: string;
}

interface DailyReport {
  batch_id: number;
  batch_name: string;
  report_date: string;
  is_working_day: boolean;
  day_status: string;
  summary: Record<string, number>;
  learners: DailyReportRow[];
}

interface MonthlyReportRow {
  learner_id: number;
  learner_code: string;
  learner_name: string;
  assignment_start: string;
  assignment_end: string;
  total_working_days: number;
  countable_working_days: number;
  present_days: number;
  late_days: number;
  absent_days: number;
  approved_full_leave_days: number;
  approved_half_leave_days: number;
  approved_leave_days: number;
  attendance_percentage: number | null;
  attendance_percentage_display: string;
}

interface MonthlyReport {
  batch_id: number;
  batch_name: string;
  year: number;
  month: number;
  learners: MonthlyReportRow[];
}

interface BatchWiseRow {
  batch_id: number;
  batch_code: string;
  batch_name: string;
  course_name: string;
  status: string;
  total_learners: number;
  day_status: string;
  present_today: number;
  late_today: number;
  absent_today: number;
  on_leave_today: number;
  not_marked_today: number;
  absent_inclusive_today: number;
  average_attendance_percentage: number | null;
  average_attendance_display: string;
}

interface BatchPeriodRow {
  batch_id: number;
  batch_name: string;
  course_name: string;
  effective_start_date: string;
  effective_end_date: string | null;
  assignment_status: string;
  total_working_days: number;
  countable_working_days: number;
  present_days: number;
  late_days: number;
  absent_days: number;
  approved_full_leave_days: number;
  approved_half_leave_days: number;
  approved_leave_days: number;
  attendance_percentage: number | null;
  attendance_percentage_display: string;
}

interface LearnerReport {
  learner_id: number;
  learner_code: string;
  learner_name: string;
  overall_weighted_percentage: number | null;
  overall_weighted_display: string;
  batch_periods: BatchPeriodRow[];
}

const REPORT_TABS: { key: ReportTab; label: string; roles: string[] }[] = [
  { key: "daily", label: "Daily Attendance", roles: ["ADMIN", "TRAINER"] },
  { key: "monthly", label: "Monthly Attendance", roles: ["ADMIN", "TRAINER"] },
  { key: "batch-wise", label: "Batch-Wise", roles: ["ADMIN", "TRAINER"] },
  { key: "learner", label: "Individual Learner", roles: ["ADMIN", "TRAINER", "LEARNER"] },
];

const STATUS_BADGE: Record<string, string> = {
  PRESENT: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  LATE: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  ABSENT: "bg-red-500/15 text-red-700 dark:text-red-300",
  ON_LEAVE: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
  UNMARKED: "bg-zinc-500/10 text-zinc-600 dark:text-zinc-300",
  HOLIDAY: "bg-indigo-500/15 text-indigo-700 dark:text-indigo-300",
  WEEKLY_OFF: "bg-indigo-500/15 text-indigo-700 dark:text-indigo-300",
  HALF_DAY_LEAVE: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
  PARTIAL_DAY: "bg-purple-500/15 text-purple-700 dark:text-purple-300",
};

const TOKEN_LABELS: Record<string, string> = {
  PRESENT: "Present",
  ABSENT: "Absent",
  LATE: "Late",
  ON_LEAVE: "On Leave",
  UNMARKED: "Not Marked",
  HOLIDAY: "Holiday",
  WEEKLY_OFF: "Weekly Off",
  HALF_DAY_LEAVE: "Half Day Leave",
  PARTIAL_DAY: "Partial Day",
  FIRST_HALF: "First Half",
  SECOND_HALF: "Second Half",
  ACTIVE: "Active",
  COMPLETED: "Completed",
  INACTIVE: "Inactive",
};

/** Local (not UTC) calendar date, so the default report date matches the user's day. */
function todayIso(): string {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

function currentMonthValue(): string {
  return todayIso().slice(0, 7);
}

/** Parse an `<input type="month">` value ("YYYY-MM") into the API's year/month params. */
function monthValueToParams(value: string): { year: number; month: number } | null {
  const match = /^(\d{4})-(\d{2})$/.exec(value);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  if (!Number.isFinite(year) || month < 1 || month > 12) return null;
  return { year, month };
}

function filenameFromHeaders(headers: unknown, fallback: string): string {
  const disposition = (headers as Record<string, unknown> | undefined)?.["content-disposition"];
  if (typeof disposition === "string") {
    const match = /filename="?([^";]+)"?/.exec(disposition);
    if (match && match[1].trim()) return match[1].trim();
  }
  return fallback;
}

function formatPercent(value: number | null | undefined, display?: string | null): string {
  if (display && display.trim()) return display;
  if (value === null || value === undefined || Number.isNaN(value)) return "N/A";
  return `${value.toFixed(2)}%`;
}

function formatDays(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return Number.isInteger(value) ? String(value) : value.toFixed(2);
}

/** "HALF_DAY_LEAVE (FIRST_HALF) + PRESENT" -> "Half Day Leave (First Half) + Present". */
function humanizeStatus(status: string): string {
  if (!status) return "";
  return status
    .split(/([^A-Za-z0-9_]+)/)
    .map((token) => TOKEN_LABELS[token] ?? token)
    .join("");
}

function statusBadgeClass(status: string): string {
  const prefix = status.split(" ")[0];
  return STATUS_BADGE[status] ?? STATUS_BADGE[prefix] ?? "bg-muted";
}

function StatCard({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="bg-card border border-border rounded-xl p-4">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-2xl font-bold mt-1">{value}</div>
    </div>
  );
}

function LoadingRow({ label }: { label: string }) {
  return <div className="p-6 text-sm text-muted-foreground">{label}</div>;
}

function ErrorRow({
  error,
  fallback,
  onRetry,
}: {
  error: unknown;
  fallback: string;
  onRetry: () => void;
}) {
  return (
    <div className="p-6 space-y-2">
      <p className="text-sm text-red-700 dark:text-red-300">
        {extractApiError(error, fallback)}
      </p>
      <button type="button" onClick={onRetry} className="text-xs text-primary hover:underline">
        Retry
      </button>
    </div>
  );
}

function EmptyRow({ message }: { message: string }) {
  return <div className="p-6 text-sm text-muted-foreground">{message}</div>;
}

function ChartCard({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="bg-card border border-border rounded-xl p-4">
      <h2 className="font-semibold mb-4">{title}</h2>
      <div className="h-72">{children}</div>
    </div>
  );
}

const AXIS_PROPS = { stroke: "currentColor", tick: { fontSize: 11 } } as const;

export function ReportsPage() {
  const { user } = useAuth();

  const [tab, setTab] = useState<ReportTab>("monthly");
  const [batchId, setBatchId] = useState<number | "">("");
  const [reportDate, setReportDate] = useState(todayIso());
  const [monthValue, setMonthValue] = useState(currentMonthValue());
  const [learnerId, setLearnerId] = useState<number | "">("");
  const [learnerAllTime, setLearnerAllTime] = useState(true);
  const [exportFeedback, setExportFeedback] = useState<Feedback | null>(null);

  const allowedTabs = REPORT_TABS.filter((t) => !!user && t.roles.includes(user.role));
  const activeTab: ReportTab = allowedTabs.some((t) => t.key === tab)
    ? tab
    : (allowedTabs[0]?.key ?? "learner");

  const periodParams = monthValueToParams(monthValue);
  const canPickBatch = user?.role === "ADMIN" || user?.role === "TRAINER";

  const batchesQuery = useQuery({
    queryKey: ["report-batches", user?.role],
    queryFn: async () =>
      (
        await apiClient.get(user?.role === "ADMIN" ? "/admin/batches" : "/attendance/trainer/batches")
      ).data as BatchOption[],
    enabled: canPickBatch,
  });

  // Trainer rosters are only exposed through the attendance sheet, so trainers
  // pick from learners assigned to the batch today.
  const learnerOptionsQuery = useQuery({
    queryKey: ["report-learner-options", user?.role, batchId],
    queryFn: async (): Promise<LearnerOption[]> => {
      if (user?.role === "ADMIN") {
        const rows = (
          await apiClient.get("/admin/learners", {
            params: batchId === "" ? {} : { batch_id: batchId },
          })
        ).data as any[];
        return rows.map((r) => ({
          id: r.id as number,
          full_name: r.full_name as string,
          learner_code: r.learner_code as string,
          is_active: r.is_active as boolean,
        }));
      }
      const rows = (
        await apiClient.get("/attendance/sheet", {
          params: { batch_id: batchId, attendance_date: todayIso() },
        })
      ).data as any[];
      return rows.map((r) => ({
        id: r.learner_id as number,
        full_name: r.full_name as string,
        learner_code: r.learner_code as string,
      }));
    },
    enabled:
      activeTab === "learner" &&
      (user?.role === "ADMIN" || (user?.role === "TRAINER" && batchId !== "")),
  });

  const dailyQuery = useQuery({
    queryKey: ["report-daily", batchId, reportDate],
    queryFn: async () =>
      (
        await apiClient.get("/reports/daily", {
          params: { batch_id: batchId, report_date: reportDate },
        })
      ).data as DailyReport,
    enabled: activeTab === "daily" && batchId !== "" && !!reportDate && canPickBatch,
  });

  const monthlyQuery = useQuery({
    queryKey: ["report-monthly", batchId, periodParams?.year, periodParams?.month],
    queryFn: async () =>
      (
        await apiClient.get("/reports/monthly", {
          params: {
            batch_id: batchId,
            year: periodParams!.year,
            month: periodParams!.month,
          },
        })
      ).data as MonthlyReport,
    enabled: activeTab === "monthly" && batchId !== "" && !!periodParams && canPickBatch,
  });

  const batchWiseQuery = useQuery({
    queryKey: ["report-batch-wise", user?.role],
    queryFn: async () => (await apiClient.get("/reports/batch-wise")).data as BatchWiseRow[],
    enabled: activeTab === "batch-wise" && canPickBatch,
  });

  const learnerReportQuery = useQuery({
    queryKey: [
      "report-learner",
      user?.role,
      learnerId,
      learnerAllTime,
      periodParams?.year,
      periodParams?.month,
    ],
    queryFn: async () => {
      if (user?.role === "LEARNER") {
        const params =
          learnerAllTime || !periodParams
            ? {}
            : { year: periodParams.year, month: periodParams.month };
        return (await apiClient.get("/reports/my", { params })).data as LearnerReport;
      }
      const params: Record<string, number> = {};
      if (!learnerAllTime && periodParams) {
        params.year = periodParams.year;
        params.month = periodParams.month;
      }
      return (await apiClient.get(`/reports/learner/${learnerId}`, { params }))
        .data as LearnerReport;
    },
    enabled:
      activeTab === "learner" && (user?.role === "LEARNER" || learnerId !== ""),
  });

  const dailyReport = dailyQuery.data;
  const monthlyReport = monthlyQuery.data;
  const batchWiseRows = batchWiseQuery.data;
  const learnerReport = learnerReportQuery.data;

  const dailyBuckets = dailyReport
    ? [
        { label: "Present", count: dailyReport.summary.present ?? 0 },
        { label: "Late", count: dailyReport.summary.late ?? 0 },
        { label: "Absent", count: dailyReport.summary.absent ?? 0 },
        { label: "On Leave", count: dailyReport.summary.on_leave ?? 0 },
        { label: "Not Marked", count: dailyReport.summary.unmarked ?? 0 },
      ]
    : [];

  const monthlyTotals = monthlyReport?.learners.reduce(
    (acc, row) => ({
      present: acc.present + row.present_days,
      late: acc.late + row.late_days,
      absent: acc.absent + row.absent_days,
      onLeave: acc.onLeave + row.approved_leave_days,
    }),
    { present: 0, late: 0, absent: 0, onLeave: 0 },
  );

  const monthlyBuckets = monthlyTotals
    ? [
        { label: "Present", count: monthlyTotals.present },
        { label: "Late", count: monthlyTotals.late },
        { label: "Absent", count: monthlyTotals.absent },
        { label: "Approved Leave", count: monthlyTotals.onLeave },
      ]
    : [];

  const batchWiseTotals = batchWiseRows?.reduce(
    (acc, row) => ({
      learners: acc.learners + row.total_learners,
      present: acc.present + row.present_today,
      absent: acc.absent + row.absent_today,
      onLeave: acc.onLeave + row.on_leave_today,
      notMarked: acc.notMarked + row.not_marked_today,
    }),
    { learners: 0, present: 0, absent: 0, onLeave: 0, notMarked: 0 },
  );

  const exportTarget = (
    format: ExportFormat,
  ): { params: Record<string, string | number>; filename: string } | { error: string } => {
    const params: Record<string, string | number> = { report_type: activeTab, format };
    let stamp = "all";

    if (activeTab === "daily") {
      if (batchId === "" || !reportDate) {
        return { error: "Select a batch and a report date before exporting." };
      }
      params.batch_id = Number(batchId);
      params.report_date = reportDate;
      stamp = reportDate;
    } else if (activeTab === "monthly") {
      if (batchId === "" || !periodParams) {
        return { error: "Select a batch and a month before exporting." };
      }
      params.batch_id = Number(batchId);
      params.year = periodParams.year;
      params.month = periodParams.month;
      stamp = monthValue;
    } else if (activeTab === "batch-wise") {
      stamp = todayIso();
    } else if (activeTab === "learner") {
      if (user?.role !== "LEARNER") {
        if (learnerId === "") return { error: "Select a learner before exporting." };
        params.learner_id = Number(learnerId);
      }
      if (!learnerAllTime) {
        if (!periodParams) return { error: "Select a month or export all time." };
        params.year = periodParams.year;
        params.month = periodParams.month;
        stamp = monthValue;
      } else {
        stamp = "all-time";
      }
    }

    return { params, filename: `calibo-${activeTab}-report-${stamp}.${format}` };
  };

  const downloadExport = async (format: ExportFormat) => {
    const target = exportTarget(format);
    if ("error" in target) {
      setExportFeedback({ type: "error", message: target.error });
      return;
    }
    setExportFeedback(null);
    try {
      const res = await apiClient.get("/reports/export", {
        params: target.params,
        responseType: "blob",
      });
      const filename = filenameFromHeaders(res.headers, target.filename);
      const url = URL.createObjectURL(res.data);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setExportFeedback({ type: "success", message: `Downloaded ${filename}.` });
    } catch (err) {
      setExportFeedback({
        type: "error",
        message: await extractApiErrorFromBlob(err, "Export failed."),
      });
    }
  };

  const exportDisabledReason = () => {
    const probe = exportTarget("csv");
    return "error" in probe ? probe.error : null;
  };
  const disabledExportMessage = exportDisabledReason();

  const batchSelect = (
    <label className="flex flex-col gap-1 text-xs font-medium">
      Batch
      <select
        value={batchId}
        onChange={(e) => {
          setBatchId(e.target.value ? Number(e.target.value) : "");
          // A learner picked for the previous batch must not leak across.
          setLearnerId("");
          setExportFeedback(null);
        }}
        className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
      >
        <option value="">
          {batchesQuery.isPending ? "Loading batches..." : "Select Batch"}
        </option>
        {(batchesQuery.data || []).map((b) => (
          <option key={b.id} value={b.id}>
            {b.batch_name}
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Reports &amp; Exports</h1>
          <p className="text-xs text-muted-foreground">
            Attendance figures follow the BRD formula: (present + late) / countable working days.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => downloadExport("xlsx")}
            className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-medium disabled:opacity-50"
          >
            Export Excel (.xlsx)
          </button>
          <button
            type="button"
            onClick={() => downloadExport("csv")}
            className="px-3 py-1.5 rounded-lg border border-border bg-card text-xs font-medium disabled:opacity-50"
          >
            Export CSV (.csv)
          </button>
        </div>
      </div>

      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Report sections">
        {allowedTabs.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={activeTab === t.key}
            onClick={() => {
              setTab(t.key);
              setExportFeedback(null);
            }}
            className={`px-3 py-1.5 rounded-lg border text-sm font-medium ${
              activeTab === t.key
                ? "bg-primary text-primary-foreground border-primary"
                : "bg-card border-border hover:bg-muted/60"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {exportFeedback && (
        <div
          className={`p-3 rounded-lg bg-card border text-sm ${
            exportFeedback.type === "success"
              ? "border-emerald-500/30 text-emerald-700 dark:text-emerald-300"
              : "border-red-500/30 text-red-700 dark:text-red-300"
          }`}
        >
          {exportFeedback.message}
        </div>
      )}

      {activeTab !== "learner" && canPickBatch && (
        <div className="flex flex-wrap gap-3 bg-card border border-border rounded-xl p-4">
          {batchSelect}

          {activeTab === "daily" && (
            <label className="flex flex-col gap-1 text-xs font-medium">
              Report Date
              <input
                type="date"
                value={reportDate}
                onChange={(e) => {
                  setReportDate(e.target.value);
                  setExportFeedback(null);
                }}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </label>
          )}

          {activeTab === "monthly" && (
            <label className="flex flex-col gap-1 text-xs font-medium">
              Month
              <input
                type="month"
                value={monthValue}
                onChange={(e) => {
                  setMonthValue(e.target.value);
                  setExportFeedback(null);
                }}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </label>
          )}

          {activeTab === "batch-wise" && (
            <p className="self-end pb-2 text-xs text-muted-foreground">
              Batch-wise figures are calculated as of today for every batch you can access.
            </p>
          )}

          {batchesQuery.isError && (
            <p className="self-end pb-2 text-xs text-red-700 dark:text-red-300">
              {extractApiError(batchesQuery.error, "Could not load batches.")}
            </p>
          )}
        </div>
      )}

      {activeTab === "learner" && (
        <div className="flex flex-wrap gap-3 bg-card border border-border rounded-xl p-4">
          {canPickBatch && batchSelect}

          {canPickBatch && (
            <label className="flex flex-col gap-1 text-xs font-medium">
              Learner
              <select
                value={learnerId}
                onChange={(e) => {
                  setLearnerId(e.target.value ? Number(e.target.value) : "");
                  setExportFeedback(null);
                }}
                disabled={user?.role === "TRAINER" && batchId === ""}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              >
                <option value="">
                  {learnerOptionsQuery.isPending
                    ? "Loading learners..."
                    : user?.role === "TRAINER" && batchId === ""
                      ? "Select a batch first"
                      : "Select Learner"}
                </option>
                {(learnerOptionsQuery.data || []).map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.full_name} ({l.learner_code})
                    {l.is_active === false ? " — inactive" : ""}
                  </option>
                ))}
              </select>
            </label>
          )}

          <label className="flex flex-col justify-end gap-1 text-xs font-medium">
            <span className="inline-flex items-center gap-2 pb-2">
              <input
                type="checkbox"
                checked={learnerAllTime}
                onChange={(e) => {
                  setLearnerAllTime(e.target.checked);
                  setExportFeedback(null);
                }}
              />
              All time
            </span>
          </label>

          {!learnerAllTime && (
            <label className="flex flex-col gap-1 text-xs font-medium">
              Month
              <input
                type="month"
                value={monthValue}
                onChange={(e) => {
                  setMonthValue(e.target.value);
                  setExportFeedback(null);
                }}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </label>
          )}

          {learnerOptionsQuery.isError && (
            <p className="self-end pb-2 text-xs text-red-700 dark:text-red-300">
              {extractApiError(learnerOptionsQuery.error, "Could not load learners.")}
            </p>
          )}
        </div>
      )}

      {activeTab === "daily" && (
        <>
          {batchId === "" ? (
            <div className="bg-card border border-border rounded-xl">
              <EmptyRow message="Select a batch to view its daily attendance report." />
            </div>
          ) : !reportDate ? (
            <div className="bg-card border border-border rounded-xl">
              <EmptyRow message="Select a report date to view the daily attendance report." />
            </div>
          ) : dailyQuery.isPending ? (
            <div className="bg-card border border-border rounded-xl">
              <LoadingRow label="Loading daily report..." />
            </div>
          ) : dailyQuery.isError ? (
            <div className="bg-card border border-border rounded-xl">
              <ErrorRow
                error={dailyQuery.error}
                fallback="Could not load the daily report."
                onRetry={() => dailyQuery.refetch()}
              />
            </div>
          ) : dailyReport ? (
            <>
              <div className="text-sm text-muted-foreground">
                {dailyReport.batch_name} — {dailyReport.report_date} —{" "}
                {humanizeStatus(dailyReport.day_status)}
              </div>

              {!dailyReport.is_working_day && (
                <div className="p-3 rounded-lg bg-card border border-border text-sm text-muted-foreground">
                  This date is a {humanizeStatus(dailyReport.day_status).toLowerCase()} for the
                  batch, so no attendance is expected.
                </div>
              )}

              <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
                <StatCard label="Present" value={formatDays(dailyReport.summary.present)} />
                <StatCard label="Late" value={formatDays(dailyReport.summary.late)} />
                <StatCard label="Absent" value={formatDays(dailyReport.summary.absent)} />
                <StatCard label="On Leave" value={formatDays(dailyReport.summary.on_leave)} />
                <StatCard label="Not Marked" value={formatDays(dailyReport.summary.unmarked)} />
                <StatCard label="Learners Expected" value={formatDays(dailyReport.summary.total)} />
              </div>

              {dailyReport.learners.length > 0 && (
                <ChartCard title="Daily Attendance Breakdown">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={dailyBuckets}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis dataKey="label" {...AXIS_PROPS} />
                      <YAxis allowDecimals {...AXIS_PROPS} />
                      <Tooltip />
                      <Bar dataKey="count" fill="#3b82f6" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </ChartCard>
              )}

              <div className="bg-card border border-border rounded-xl overflow-x-auto">
                {dailyReport.learners.length === 0 ? (
                  <EmptyRow message="No learners were assigned to this batch on the selected date." />
                ) : (
                  <table className="w-full text-sm">
                    <thead className="bg-muted/60 text-left">
                      <tr>
                        <th className="p-3">Learner Code</th>
                        <th className="p-3">Learner Name</th>
                        <th className="p-3">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {dailyReport.learners.map((row) => (
                        <tr key={row.learner_id}>
                          <td className="p-3 text-xs text-muted-foreground">{row.learner_code}</td>
                          <td className="p-3">{row.learner_name}</td>
                          <td className="p-3">
                            <span
                              className={`px-2 py-0.5 rounded text-xs font-semibold ${statusBadgeClass(
                                row.status,
                              )}`}
                            >
                              {humanizeStatus(row.status)}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </>
          ) : null}
        </>
      )}

      {activeTab === "monthly" && (
        <>
          {batchId === "" ? (
            <div className="bg-card border border-border rounded-xl">
              <EmptyRow message="Select a batch to view its monthly attendance report." />
            </div>
          ) : !periodParams ? (
            <div className="bg-card border border-border rounded-xl">
              <EmptyRow message="Select a month to view the monthly attendance report." />
            </div>
          ) : monthlyQuery.isPending ? (
            <div className="bg-card border border-border rounded-xl">
              <LoadingRow label="Loading monthly report..." />
            </div>
          ) : monthlyQuery.isError ? (
            <div className="bg-card border border-border rounded-xl">
              <ErrorRow
                error={monthlyQuery.error}
                fallback="Could not load the monthly report."
                onRetry={() => monthlyQuery.refetch()}
              />
            </div>
          ) : monthlyReport ? (
            <>
              <div className="text-sm text-muted-foreground">
                {monthlyReport.batch_name} — {monthlyReport.year}-
                {String(monthlyReport.month).padStart(2, "0")} —{" "}
                {monthlyReport.learners.length} learner
                {monthlyReport.learners.length === 1 ? "" : "s"}
              </div>

              {monthlyTotals && (
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                  <StatCard label="Learners" value={monthlyReport.learners.length} />
                  <StatCard
                    label="Present Day-Records"
                    value={formatDays(monthlyTotals.present)}
                  />
                  <StatCard label="Absent Day-Records" value={formatDays(monthlyTotals.absent)} />
                  <StatCard
                    label="Approved Leave Day-Records"
                    value={formatDays(monthlyTotals.onLeave)}
                  />
                </div>
              )}

              {monthlyReport.learners.length > 0 && (
                <ChartCard title="Attendance Day Breakdown (sum across learners)">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={monthlyBuckets}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis dataKey="label" {...AXIS_PROPS} />
                      <YAxis allowDecimals {...AXIS_PROPS} />
                      <Tooltip />
                      <Bar dataKey="count" fill="#10b981" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </ChartCard>
              )}

              <div className="bg-card border border-border rounded-xl overflow-x-auto">
                {monthlyReport.learners.length === 0 ? (
                  <EmptyRow message="No learners were assigned to this batch in the selected month." />
                ) : (
                  <table className="w-full text-sm">
                    <thead className="bg-muted/60 text-left">
                      <tr>
                        <th className="p-3">Learner</th>
                        <th className="p-3">Assignment Period</th>
                        <th className="p-3">Working Days</th>
                        <th className="p-3">Countable</th>
                        <th className="p-3">Present</th>
                        <th className="p-3">Late</th>
                        <th className="p-3">Absent</th>
                        <th className="p-3">Approved Leave</th>
                        <th className="p-3">Attendance %</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {monthlyReport.learners.map((row) => (
                        <tr key={row.learner_id}>
                          <td className="p-3">
                            <div className="font-medium">{row.learner_name}</div>
                            <div className="text-xs text-muted-foreground">
                              {row.learner_code}
                            </div>
                          </td>
                          <td className="p-3 text-xs">
                            {row.assignment_start} {"\u2192"} {row.assignment_end}
                          </td>
                          <td className="p-3 text-xs">{formatDays(row.total_working_days)}</td>
                          <td className="p-3 text-xs">
                            {formatDays(row.countable_working_days)}
                          </td>
                          <td className="p-3 text-xs">{formatDays(row.present_days)}</td>
                          <td className="p-3 text-xs">{formatDays(row.late_days)}</td>
                          <td className="p-3 text-xs">{formatDays(row.absent_days)}</td>
                          <td
                            className="p-3 text-xs"
                            title={`Full day: ${formatDays(
                              row.approved_full_leave_days,
                            )} · Half day: ${formatDays(row.approved_half_leave_days)}`}
                          >
                            {formatDays(row.approved_leave_days)}
                          </td>
                          <td className="p-3 text-xs font-semibold">
                            {formatPercent(
                              row.attendance_percentage,
                              row.attendance_percentage_display,
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </>
          ) : null}
        </>
      )}

      {activeTab === "batch-wise" && (
        <>
          {batchWiseQuery.isPending ? (
            <div className="bg-card border border-border rounded-xl">
              <LoadingRow label="Loading batch-wise report..." />
            </div>
          ) : batchWiseQuery.isError ? (
            <div className="bg-card border border-border rounded-xl">
              <ErrorRow
                error={batchWiseQuery.error}
                fallback="Could not load the batch-wise report."
                onRetry={() => batchWiseQuery.refetch()}
              />
            </div>
          ) : batchWiseRows ? (
            <>
              {batchWiseTotals && (
                <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
                  <StatCard label="Batches" value={batchWiseRows.length} />
                  <StatCard label="Active Learners" value={formatDays(batchWiseTotals.learners)} />
                  <StatCard label="Present Today" value={formatDays(batchWiseTotals.present)} />
                  <StatCard label="Absent Today" value={formatDays(batchWiseTotals.absent)} />
                  <StatCard
                    label="Not Marked Today"
                    value={formatDays(batchWiseTotals.notMarked)}
                  />
                </div>
              )}

              {batchWiseRows.length > 0 && (
                <ChartCard title="Average Weighted Attendance % by Batch">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={batchWiseRows}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis dataKey="batch_name" {...AXIS_PROPS} />
                      <YAxis domain={[0, 100]} {...AXIS_PROPS} />
                      <Tooltip />
                      <Bar
                        dataKey="average_attendance_percentage"
                        fill="#8b5cf6"
                        radius={[6, 6, 0, 0]}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </ChartCard>
              )}

              <div className="bg-card border border-border rounded-xl overflow-x-auto">
                {batchWiseRows.length === 0 ? (
                  <EmptyRow message="No batches are available for your account." />
                ) : (
                  <table className="w-full text-sm">
                    <thead className="bg-muted/60 text-left">
                      <tr>
                        <th className="p-3">Batch</th>
                        <th className="p-3">Course</th>
                        <th className="p-3">Status</th>
                        <th className="p-3">Learners</th>
                        <th className="p-3">Present Today</th>
                        <th className="p-3">Absent Today</th>
                        <th className="p-3">On Leave</th>
                        <th className="p-3">Not Marked</th>
                        <th className="p-3">Average Attendance %</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {batchWiseRows.map((row) => (
                        <tr key={row.batch_id}>
                          <td className="p-3">
                            <div className="font-medium">{row.batch_name}</div>
                            <div className="text-xs text-muted-foreground">{row.batch_code}</div>
                          </td>
                          <td className="p-3 text-xs">{row.course_name}</td>
                          <td className="p-3 text-xs">{humanizeStatus(row.status)}</td>
                          <td className="p-3 text-xs">{formatDays(row.total_learners)}</td>
                          <td className="p-3 text-xs">{formatDays(row.present_today)}</td>
                          <td className="p-3 text-xs">{formatDays(row.absent_today)}</td>
                          <td className="p-3 text-xs">{formatDays(row.on_leave_today)}</td>
                          <td className="p-3 text-xs">{formatDays(row.not_marked_today)}</td>
                          <td className="p-3 text-xs font-semibold">
                            {formatPercent(
                              row.average_attendance_percentage,
                              row.average_attendance_display,
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>

              <p className="text-xs text-muted-foreground">
                Today's counts treat unmarked learners on a working day as not attended, and show
                weekly offs and holidays as zero.
              </p>
            </>
          ) : null}
        </>
      )}

      {activeTab === "learner" && (
        <>
          {user?.role !== "LEARNER" && learnerId === "" ? (
            <div className="bg-card border border-border rounded-xl">
              <EmptyRow
                message={
                  user?.role === "TRAINER" && batchId === ""
                    ? "Select one of your batches, then a learner."
                    : "Select a learner to view their individual report."
                }
              />
            </div>
          ) : learnerReportQuery.isPending ? (
            <div className="bg-card border border-border rounded-xl">
              <LoadingRow label="Loading learner report..." />
            </div>
          ) : learnerReportQuery.isError ? (
            <div className="bg-card border border-border rounded-xl">
              <ErrorRow
                error={learnerReportQuery.error}
                fallback="Could not load the learner report."
                onRetry={() => learnerReportQuery.refetch()}
              />
            </div>
          ) : learnerReport ? (
            <>
              <div className="text-sm text-muted-foreground">
                {learnerReport.learner_name} ({learnerReport.learner_code})
                {learnerAllTime
                  ? " — all assignments"
                  : ` — ${monthValue}`}
              </div>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <StatCard label="Batch Periods" value={learnerReport.batch_periods.length} />
                <StatCard
                  label="Overall Weighted Attendance"
                  value={formatPercent(
                    learnerReport.overall_weighted_percentage,
                    learnerReport.overall_weighted_display,
                  )}
                />
                <StatCard
                  label="Countable Days (all periods)"
                  value={formatDays(
                    learnerReport.batch_periods.reduce(
                      (sum, p) => sum + p.countable_working_days,
                      0,
                    ),
                  )}
                />
                <StatCard
                  label="Present Days (all periods)"
                  value={formatDays(
                    learnerReport.batch_periods.reduce((sum, p) => sum + p.present_days, 0),
                  )}
                />
              </div>

              <div className="bg-card border border-border rounded-xl overflow-x-auto">
                {learnerReport.batch_periods.length === 0 ? (
                  <EmptyRow message="No batch assignments found for this learner." />
                ) : (
                  <table className="w-full text-sm">
                    <thead className="bg-muted/60 text-left">
                      <tr>
                        <th className="p-3">Batch</th>
                        <th className="p-3">Course</th>
                        <th className="p-3">Period</th>
                        <th className="p-3">Status</th>
                        <th className="p-3">Countable</th>
                        <th className="p-3">Present</th>
                        <th className="p-3">Late</th>
                        <th className="p-3">Absent</th>
                        <th className="p-3">Approved Leave</th>
                        <th className="p-3">Attendance %</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {learnerReport.batch_periods.map((row) => (
                        <tr key={row.batch_id}>
                          <td className="p-3 font-medium">{row.batch_name}</td>
                          <td className="p-3 text-xs">{row.course_name}</td>
                          <td className="p-3 text-xs">
                            {row.effective_start_date} {"\u2192"}{" "}
                            {row.effective_end_date ?? "Present"}
                          </td>
                          <td className="p-3 text-xs">{humanizeStatus(row.assignment_status)}</td>
                          <td className="p-3 text-xs">
                            {formatDays(row.countable_working_days)}
                          </td>
                          <td className="p-3 text-xs">{formatDays(row.present_days)}</td>
                          <td className="p-3 text-xs">{formatDays(row.late_days)}</td>
                          <td className="p-3 text-xs">{formatDays(row.absent_days)}</td>
                          <td
                            className="p-3 text-xs"
                            title={`Full day: ${formatDays(
                              row.approved_full_leave_days,
                            )} · Half day: ${formatDays(row.approved_half_leave_days)}`}
                          >
                            {formatDays(row.approved_leave_days)}
                          </td>
                          <td className="p-3 text-xs font-semibold">
                            {formatPercent(
                              row.attendance_percentage,
                              row.attendance_percentage_display,
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </>
          ) : null}
        </>
      )}

      {disabledExportMessage && (
        <p className="text-xs text-muted-foreground">{disabledExportMessage}</p>
      )}
    </div>
  );
}
