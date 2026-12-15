import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/api/client";
import { extractApiError } from "@/api/errors";
import { useAuth } from "@/context/AuthContext";

const STATUS_BADGE: Record<string, string> = {
  PRESENT: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  ABSENT: "bg-red-500/15 text-red-700 dark:text-red-300 border-red-500/30",
  LATE: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30",
  ON_LEAVE: "bg-blue-500/15 text-blue-700 dark:text-blue-300 border-blue-500/30",
  HALF_DAY_LEAVE: "bg-purple-500/15 text-purple-700 dark:text-purple-300 border-purple-500/30",
  HOLIDAY: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30",
  WEEKLY_OFF: "bg-slate-500/10 text-slate-500 border-slate-400/20",
  UNMARKED: "bg-zinc-500/10 text-zinc-500 border-zinc-400/20",
  FUTURE: "bg-transparent text-muted-foreground border-border",
};

type AttendanceDraft = { status?: string; remHalf?: string; reason?: string };

type AttendanceMarkItem = {
  learner_id: number;
  full_day_status?: string;
  remaining_half_status?: string;
  reason?: string;
};

/** Row of `GET /attendance/sheet` (`AttendanceSheetLearnerRow`). */
type AttendanceSheetRow = {
  learner_id: number;
  learner_code: string;
  full_name: string;
  day_mode: string | null;
  full_day_status: string | null;
  leave_session: string | null;
  remaining_half_status: string | null;
  is_leave_locked: boolean;
  can_edit: boolean;
};

/** Option of `GET /admin/batches` (Admin) or `GET /attendance/trainer/batches` (Trainer). */
type BatchOption = {
  id: number;
  batch_name: string;
  status: string;
  batch_code?: string;
  course_name?: string;
};

type CalendarDay = {
  date: string;
  status: string;
  leave_session: string | null;
  remaining_half_status: string | null;
  holiday_name: string | null;
};

/** Period of `GET /attendance/my` (`LearnerAttendanceSummaryOut`). */
type LearnerAttendancePeriod = {
  batch_id: number;
  batch_name: string;
  course_name: string;
  effective_start_date: string;
  effective_end_date: string | null;
  countable_working_days: number;
  present_days: number;
  late_days: number;
  absent_days: number;
  approved_leave_days: number;
  percentage_display: string;
  calendar_days: CalendarDay[];
};

type FeedbackTone = "success" | "error" | "info";
type Feedback = { type: FeedbackTone; message: string };

const FEEDBACK_CLASS: Record<FeedbackTone, string> = {
  success: "border-emerald-500/30 text-emerald-700 dark:text-emerald-300",
  error: "border-red-500/30 text-red-700 dark:text-red-300",
  info: "border-border text-muted-foreground",
};

function isHalfDayMode(dayMode: string | null | undefined): boolean {
  return dayMode === "HALF_DAY_LEAVE" || dayMode === "PARTIAL_DAY";
}

/**
 * Build the submit payload from explicitly selected drafts only.
 *
 * Unmodified rows are intentionally omitted: the backend treats a missing row
 * as "leave it as is", while defaulting it to PRESENT would silently mark every
 * learner present. Leave-locked rows are never editable.
 */
function buildMarkItems(
  rows: AttendanceSheetRow[],
  drafts: Record<number, AttendanceDraft>,
): AttendanceMarkItem[] {
  const items: AttendanceMarkItem[] = [];
  for (const row of rows) {
    if (row.is_leave_locked) continue;
    const draft = drafts[row.learner_id];
    if (!draft) continue;
    const reason = draft.reason?.trim() ? draft.reason.trim() : undefined;
    if (isHalfDayMode(row.day_mode)) {
      if (!draft.remHalf) continue;
      items.push({
        learner_id: row.learner_id,
        remaining_half_status: draft.remHalf,
        reason,
      });
    } else {
      if (!draft.status) continue;
      items.push({ learner_id: row.learner_id, full_day_status: draft.status, reason });
    }
  }
  return items;
}

type OverrideDayMode = "FULL_DAY" | "HALF_DAY_LEAVE" | "PARTIAL_DAY" | "UNMARKED";

function buildOverridePayload(input: {
  learnerId: number;
  batchId: number;
  attendanceDate: string;
  dayMode: OverrideDayMode;
  fullDayStatus: string;
  leaveSession: string;
  remainingHalfStatus: string;
  reason: string;
}): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    learner_id: input.learnerId,
    batch_id: input.batchId,
    attendance_date: input.attendanceDate,
    day_mode: input.dayMode,
    reason: input.reason,
  };
  if (input.dayMode === "FULL_DAY") {
    payload.full_day_status = input.fullDayStatus;
  } else if (input.dayMode === "HALF_DAY_LEAVE") {
    payload.leave_session = input.leaveSession;
    payload.remaining_half_status = input.remainingHalfStatus;
  } else if (input.dayMode === "PARTIAL_DAY") {
    payload.remaining_half_status = input.remainingHalfStatus;
  }
  // UNMARKED deliberately sends no status fields (the API rejects combinations).
  return payload;
}

async function fetchAttendanceSheet(
  batchId: number,
  attendanceDate: string,
): Promise<AttendanceSheetRow[]> {
  return (
    await apiClient.get<AttendanceSheetRow[]>("/attendance/sheet", {
      params: { batch_id: batchId, attendance_date: attendanceDate },
    })
  ).data;
}

/** Skeleton used while a section has no data to show yet. */
function LoadingRows({ label, rows = 5 }: { label: string; rows?: number }) {
  return (
    <div className="space-y-2 p-4" role="status" aria-busy="true">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="h-9 rounded-lg bg-muted animate-pulse" />
      ))}
    </div>
  );
}

/** Full failure state: the request failed and no data was ever loaded. */
function StateError({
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
    <div className="space-y-3 p-6" role="alert">
      <p className="text-sm text-red-700 dark:text-red-300">{extractApiError(error, fallback)}</p>
      <button
        type="button"
        onClick={onRetry}
        disabled={isRetrying}
        className="px-3 py-1.5 rounded-lg border border-border text-xs font-medium hover:bg-muted disabled:opacity-50"
      >
        {isRetrying ? "Retrying..." : "Retry"}
      </button>
    </div>
  );
}

/** Successful response that contains no records. */
function StateEmpty({ title, message }: { title: string; message: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-1 px-6 py-10 text-center">
      <p className="text-sm font-medium">{title}</p>
      <p className="text-xs text-muted-foreground">{message}</p>
    </div>
  );
}

/** Non-blocking warning: cached rows stay visible while a refetch failed. */
function StaleBanner({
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
        {extractApiError(error, fallback)} Showing the last loaded attendance.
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

export function AttendancePage() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const todayStr = new Date().toISOString().slice(0, 10);

  const [selectedBatchId, setSelectedBatchId] = useState<number | "">("");
  const [attendanceDate, setAttendanceDate] = useState(todayStr);
  const [drafts, setDrafts] = useState<Record<number, AttendanceDraft>>({});
  const [feedback, setFeedback] = useState<Feedback | null>(null);

  // Admin-only attendance override (BRD §3.6/§4.4).
  const [overrideDate, setOverrideDate] = useState(todayStr);
  const [overrideLearnerId, setOverrideLearnerId] = useState<number | "">("");
  const [overrideMode, setOverrideMode] = useState<OverrideDayMode>("FULL_DAY");
  const [overrideFullDayStatus, setOverrideFullDayStatus] = useState("PRESENT");
  const [overrideLeaveSession, setOverrideLeaveSession] = useState("FIRST_HALF");
  const [overrideRemainingHalf, setOverrideRemainingHalf] = useState("PRESENT");
  const [overrideReason, setOverrideReason] = useState("");
  const [overrideFeedback, setOverrideFeedback] = useState<{
    type: "success" | "error";
    message: string;
  } | null>(null);

  const batchesQuery = useQuery<BatchOption[]>({
    queryKey: ["attendance-batches", user?.role],
    queryFn: async () => {
      const url = user?.role === "ADMIN" ? "/admin/batches" : "/attendance/trainer/batches";
      return (await apiClient.get<BatchOption[]>(url)).data;
    },
    enabled: user?.role === "ADMIN" || user?.role === "TRAINER",
  });

  const sheetQuery = useQuery<AttendanceSheetRow[]>({
    queryKey: ["attendance-sheet", selectedBatchId, attendanceDate],
    queryFn: () => fetchAttendanceSheet(Number(selectedBatchId), attendanceDate),
    enabled: !!selectedBatchId && (user?.role === "ADMIN" || user?.role === "TRAINER"),
  });

  // Roster for the override date (usually the same window as the sheet above).
  const overrideSheetQuery = useQuery<AttendanceSheetRow[]>({
    queryKey: ["attendance-sheet", selectedBatchId, overrideDate],
    queryFn: () => fetchAttendanceSheet(Number(selectedBatchId), overrideDate),
    enabled: !!selectedBatchId && user?.role === "ADMIN",
  });

  const myAttendanceQuery = useQuery<LearnerAttendancePeriod[]>({
    queryKey: ["my-attendance"],
    queryFn: async () => (await apiClient.get<LearnerAttendancePeriod[]>("/attendance/my")).data,
    enabled: user?.role === "LEARNER",
  });

  const sheetRows = sheetQuery.data ?? [];
  const overrideRoster = overrideSheetQuery.data ?? [];
  const selectedCount = buildMarkItems(sheetRows, drafts).length;

  const saveMutation = useMutation({
    mutationFn: async (vars: {
      batchId: number;
      date: string;
      items: AttendanceMarkItem[];
    }) => {
      return (
        await apiClient.post("/attendance/mark", {
          batch_id: vars.batchId,
          attendance_date: vars.date,
          items: vars.items,
        })
      ).data;
    },
    onSuccess: () => {
      setFeedback({ type: "success", message: "Attendance saved successfully." });
      qc.invalidateQueries({ queryKey: ["attendance-sheet"] });
    },
    onError: (err: unknown) => {
      setFeedback({ type: "error", message: extractApiError(err, "Failed to save attendance.") });
    },
  });

  const overrideMutation = useMutation({
    mutationFn: async (payload: Record<string, unknown>) =>
      (await apiClient.post("/attendance/admin-override", payload)).data as {
        message?: string;
      },
    onSuccess: (data) => {
      setOverrideFeedback({
        type: "success",
        message: data?.message || "Attendance overridden successfully.",
      });
      // Each override needs a fresh, explicit reason.
      setOverrideReason("");
      qc.invalidateQueries({ queryKey: ["attendance-sheet"] });
    },
    onError: (err: unknown) => {
      setOverrideFeedback({
        type: "error",
        message: extractApiError(err, "Failed to apply attendance override."),
      });
    },
  });

  const handleBatchChange = (value: string) => {
    setSelectedBatchId(value ? Number(value) : "");
    // Drafts belong to the previous batch; never carry them across.
    setDrafts({});
    setFeedback(null);
    // The override roster is scoped to the batch, so reset its selection too.
    setOverrideLearnerId("");
    setOverrideFeedback(null);
    saveMutation.reset();
  };

  const handleDateChange = (value: string) => {
    // An empty date would fire an invalid sheet request; keep the last valid date.
    if (!value) return;
    setAttendanceDate(value);
    // Drafts belong to the previous date; never carry them across.
    setDrafts({});
    setFeedback(null);
    saveMutation.reset();
  };

  const updateDraft = (learnerId: number, patch: Partial<AttendanceDraft>) => {
    setDrafts((prev) => ({
      ...prev,
      [learnerId]: { ...prev[learnerId], ...patch },
    }));
    // The selection changed, so any "nothing selected"/save message is stale.
    setFeedback(null);
  };

  const handleSubmit = () => {
    if (selectedBatchId === "") return;
    const items = buildMarkItems(sheetRows, drafts);
    if (items.length === 0) {
      setFeedback({
        type: "info",
        message:
          "No attendance entries selected. Choose Present, Absent, or Late for at least one learner before submitting.",
      });
      return;
    }
    saveMutation.mutate({
      batchId: Number(selectedBatchId),
      date: attendanceDate,
      items,
    });
  };

  const handleOverrideDateChange = (value: string) => {
    if (!value) return;
    setOverrideDate(value);
    // The roster is date-scoped; a learner selected for the old date may not apply.
    setOverrideLearnerId("");
    setOverrideFeedback(null);
    overrideMutation.reset();
  };

  const handleOverrideSubmit = () => {
    // Defense in depth: the panel is Admin-only and the API enforces the same rule.
    if (user?.role !== "ADMIN" || selectedBatchId === "") return;

    // Without a roster the membership check below would report a misleading
    // "not assigned" error; surface the real load failure instead.
    if (overrideSheetQuery.isError && !overrideSheetQuery.data) {
      setOverrideFeedback({
        type: "error",
        message: extractApiError(
          overrideSheetQuery.error,
          "Could not load learners for this batch and date.",
        ),
      });
      return;
    }

    if (overrideLearnerId === "") {
      setOverrideFeedback({ type: "error", message: "Select a learner to override." });
      return;
    }
    if (!overrideRoster.some((r) => r.learner_id === overrideLearnerId)) {
      setOverrideFeedback({
        type: "error",
        message: "The selected learner is not assigned to this batch on the chosen date.",
      });
      return;
    }
    const reason = overrideReason.trim();
    if (reason.length < 3) {
      setOverrideFeedback({
        type: "error",
        message: "A correction reason is required (at least 3 characters).",
      });
      return;
    }

    const payload = buildOverridePayload({
      learnerId: Number(overrideLearnerId),
      batchId: Number(selectedBatchId),
      attendanceDate: overrideDate,
      dayMode: overrideMode,
      fullDayStatus: overrideFullDayStatus,
      leaveSession: overrideLeaveSession,
      remainingHalfStatus: overrideRemainingHalf,
      reason,
    });
    overrideMutation.mutate(payload);
  };

  if (user?.role === "LEARNER") {
    const periods = myAttendanceQuery.data ?? [];
    const current = periods[0];
    const sheetFailed = myAttendanceQuery.isError && !myAttendanceQuery.data;

    return (
      <div className="space-y-6">
        <h1 className="text-2xl font-bold">My Attendance Calendar</h1>

        {myAttendanceQuery.isPending ? (
          <div className="bg-card border border-border rounded-xl">
            <LoadingRows label="Loading your attendance calendar..." rows={4} />
          </div>
        ) : sheetFailed ? (
          <div className="bg-card border border-border rounded-xl">
            <StateError
              error={myAttendanceQuery.error}
              fallback="Could not load your attendance calendar."
              onRetry={() => myAttendanceQuery.refetch()}
              isRetrying={myAttendanceQuery.isFetching}
            />
          </div>
        ) : (
          <>
            {myAttendanceQuery.isError && (
              <StaleBanner
                error={myAttendanceQuery.error}
                fallback="Could not refresh your attendance calendar."
                onRetry={() => myAttendanceQuery.refetch()}
                isRetrying={myAttendanceQuery.isFetching}
              />
            )}

            {current ? (
              <div className="bg-card border border-border rounded-xl p-4 space-y-4">
                <div className="flex flex-wrap gap-4 text-sm">
                  <span>Batch: <strong>{current.batch_name}</strong></span>
                  <span>Attendance: <strong>{current.percentage_display}</strong></span>
                  <span>Present: <strong>{current.present_days}</strong></span>
                  <span>Late: <strong>{current.late_days}</strong></span>
                  <span>Absent: <strong>{current.absent_days}</strong></span>
                  <span>Approved Leave: <strong>{current.approved_leave_days}</strong></span>
                </div>
                {current.calendar_days?.length ? (
                  <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-7 gap-2">
                    {current.calendar_days.map((day) => (
                      <div
                        key={day.date}
                        className={`p-2 rounded-lg border text-xs ${STATUS_BADGE[day.status] || ""}`}
                      >
                        <div className="font-semibold">{day.date}</div>
                        <div className="mt-1">{day.status}</div>
                        {day.leave_session && (
                          <div className="text-[10px]">
                            {day.leave_session} / {day.remaining_half_status || "UNMARKED"}
                          </div>
                        )}
                        {day.holiday_name && <div className="text-[10px]">{day.holiday_name}</div>}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    No calendar days recorded for this batch period yet.
                  </p>
                )}
              </div>
            ) : (
              <div className="bg-card border border-border rounded-xl">
                <StateEmpty
                  title="No attendance to show yet"
                  message="Your calendar appears here once an Admin enrolls you in a batch."
                />
              </div>
            )}
          </>
        )}
      </div>
    );
  }

  const batchEmpty = batchesQuery.isSuccess && (batchesQuery.data?.length ?? 0) === 0;
  const sheetFailed = sheetQuery.isError && !sheetQuery.data;
  const rosterEmpty = overrideSheetQuery.isSuccess && overrideRoster.length === 0;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Daily Attendance Management</h1>
      <div className="flex flex-wrap gap-4 bg-card border border-border rounded-xl p-4">
        <select
          value={selectedBatchId}
          onChange={(e) => handleBatchChange(e.target.value)}
          disabled={saveMutation.isPending || batchesQuery.isPending}
          className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
        >
          <option value="">
            {batchesQuery.isPending ? "Loading batches..." : "Select Batch"}
          </option>
          {(batchesQuery.data ?? []).map((b) => (
            <option key={b.id} value={b.id}>
              {b.batch_name} ({b.status})
            </option>
          ))}
        </select>

        <input
          type="date"
          max={todayStr}
          value={attendanceDate}
          onChange={(e) => handleDateChange(e.target.value)}
          disabled={saveMutation.isPending}
          className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
        />

        {selectedBatchId && (
          <>
            <button
              onClick={handleSubmit}
              disabled={saveMutation.isPending || sheetQuery.isFetching}
              className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium"
            >
              {saveMutation.isPending ? "Saving..." : "Submit Attendance"}
            </button>
            <span className="self-center text-xs text-muted-foreground">
              {selectedCount > 0
                ? `${selectedCount} learner${selectedCount === 1 ? "" : "s"} selected`
                : "Select a status for at least one learner"}
            </span>
          </>
        )}
      </div>

      {batchesQuery.isError && (
        <div className="bg-card border border-border rounded-xl">
          <StateError
            error={batchesQuery.error}
            fallback={
              user?.role === "ADMIN"
                ? "Could not load batches."
                : "Could not load your assigned batches."
            }
            onRetry={() => batchesQuery.refetch()}
            isRetrying={batchesQuery.isFetching}
          />
        </div>
      )}

      {batchEmpty && (
        <div className="bg-card border border-border rounded-xl">
          <StateEmpty
            title={user?.role === "ADMIN" ? "No batches yet" : "No batches assigned to you"}
            message={
              user?.role === "ADMIN"
                ? "Create a batch in Admin → Batches, then assign learners and trainers to mark attendance."
                : "An Admin needs to assign you to a batch before you can mark attendance."
            }
          />
        </div>
      )}

      {user?.role === "ADMIN" && selectedBatchId && (
        <div className="bg-card border border-border rounded-xl p-4 space-y-4">
          <div>
            <h2 className="text-lg font-semibold">Admin Attendance Override</h2>
            <p className="text-xs text-muted-foreground">
              Correct any learner's attendance regardless of the trainer correction window. The
              override is written to the attendance audit log and requires a reason.
            </p>
          </div>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <label className="flex flex-col gap-1 text-xs font-medium">
              Learner
              <select
                value={overrideLearnerId}
                onChange={(e) => {
                  setOverrideLearnerId(e.target.value ? Number(e.target.value) : "");
                  setOverrideFeedback(null);
                }}
                disabled={overrideMutation.isPending || overrideSheetQuery.isFetching}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              >
                <option value="">
                  {overrideSheetQuery.isFetching ? "Loading learners..." : "Select Learner"}
                </option>
                {overrideRoster.map((r) => (
                  <option key={r.learner_id} value={r.learner_id}>
                    {r.full_name} ({r.learner_code})
                  </option>
                ))}
              </select>
            </label>

            <label className="flex flex-col gap-1 text-xs font-medium">
              Attendance Date
              <input
                type="date"
                max={todayStr}
                value={overrideDate}
                onChange={(e) => handleOverrideDateChange(e.target.value)}
                disabled={overrideMutation.isPending}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </label>

            <label className="flex flex-col gap-1 text-xs font-medium">
              Override Type
              <select
                value={overrideMode}
                onChange={(e) => {
                  setOverrideMode(e.target.value as OverrideDayMode);
                  setOverrideFeedback(null);
                }}
                disabled={overrideMutation.isPending}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              >
                <option value="FULL_DAY">Full Day</option>
                <option value="HALF_DAY_LEAVE">Half-Day Leave</option>
                <option value="PARTIAL_DAY">Partial Day</option>
                <option value="UNMARKED">Unmarked (clear status)</option>
              </select>
            </label>

            {overrideMode === "FULL_DAY" && (
              <label className="flex flex-col gap-1 text-xs font-medium">
                Full-Day Status
                <select
                  value={overrideFullDayStatus}
                  onChange={(e) => {
                    setOverrideFullDayStatus(e.target.value);
                    setOverrideFeedback(null);
                  }}
                  disabled={overrideMutation.isPending}
                  className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
                >
                  <option value="PRESENT">Present</option>
                  <option value="ABSENT">Absent</option>
                  <option value="LATE">Late</option>
                  <option value="ON_LEAVE">On Leave</option>
                </select>
              </label>
            )}

            {overrideMode === "HALF_DAY_LEAVE" && (
              <label className="flex flex-col gap-1 text-xs font-medium">
                Leave Session
                <select
                  value={overrideLeaveSession}
                  onChange={(e) => {
                    setOverrideLeaveSession(e.target.value);
                    setOverrideFeedback(null);
                  }}
                  disabled={overrideMutation.isPending}
                  className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
                >
                  <option value="FIRST_HALF">First Half</option>
                  <option value="SECOND_HALF">Second Half</option>
                </select>
              </label>
            )}

            {(overrideMode === "HALF_DAY_LEAVE" || overrideMode === "PARTIAL_DAY") && (
              <label className="flex flex-col gap-1 text-xs font-medium">
                Remaining Half Status
                <select
                  value={overrideRemainingHalf}
                  onChange={(e) => {
                    setOverrideRemainingHalf(e.target.value);
                    setOverrideFeedback(null);
                  }}
                  disabled={overrideMutation.isPending}
                  className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
                >
                  <option value="PRESENT">Present</option>
                  <option value="LATE">Late</option>
                  <option value="ABSENT">Absent</option>
                </select>
              </label>
            )}
          </div>

          <label className="flex flex-col gap-1 text-xs font-medium">
            Correction Reason (required)
            <input
              value={overrideReason}
              onChange={(e) => {
                setOverrideReason(e.target.value);
                setOverrideFeedback(null);
              }}
              placeholder="Explain why this attendance record is being overridden"
              disabled={overrideMutation.isPending}
              className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
            />
          </label>

          {overrideSheetQuery.isError && (
            <div className="rounded-lg border border-border">
              <StateError
                error={overrideSheetQuery.error}
                fallback="Could not load learners for this batch and date."
                onRetry={() => overrideSheetQuery.refetch()}
                isRetrying={overrideSheetQuery.isFetching}
              />
            </div>
          )}

          {rosterEmpty && !overrideSheetQuery.isError && (
            <p className="text-xs text-muted-foreground">
              No learners are assigned to this batch on {overrideDate}, so there is nothing to
              override.
            </p>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleOverrideSubmit}
              disabled={overrideMutation.isPending || overrideSheetQuery.isFetching}
              className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium"
            >
              {overrideMutation.isPending ? "Applying..." : "Apply Override"}
            </button>
            {overrideFeedback && (
              <span
                role={overrideFeedback.type === "error" ? "alert" : "status"}
                className={`text-sm ${
                  overrideFeedback.type === "success"
                    ? "text-emerald-700 dark:text-emerald-300"
                    : "text-red-700 dark:text-red-300"
                }`}
              >
                {overrideFeedback.message}
              </span>
            )}
          </div>
        </div>
      )}

      {feedback && (
        <div
          role={feedback.type === "error" ? "alert" : "status"}
          className={`p-3 rounded-lg bg-card border text-sm ${FEEDBACK_CLASS[feedback.type]}`}
        >
          {feedback.message}
        </div>
      )}

      {selectedBatchId && sheetQuery.isError && sheetQuery.data && (
        <StaleBanner
          error={sheetQuery.error}
          fallback="Could not refresh the attendance sheet."
          onRetry={() => sheetQuery.refetch()}
          isRetrying={sheetQuery.isFetching}
        />
      )}

      {selectedBatchId && (
        <div className="bg-card border border-border rounded-xl overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-muted/60 text-left">
              <tr>
                <th className="p-3">Code</th>
                <th className="p-3">Learner</th>
                <th className="p-3">Status</th>
                <th className="p-3">Correction Reason (if editing)</th>
              </tr>
            </thead>
            {sheetQuery.isPending ? (
              <tbody>
                <tr>
                  <td colSpan={4} className="p-0">
                    <LoadingRows label="Loading the attendance sheet..." />
                  </td>
                </tr>
              </tbody>
            ) : sheetFailed ? (
              <tbody>
                <tr>
                  <td colSpan={4} className="p-0">
                    <StateError
                      error={sheetQuery.error}
                      fallback="Could not load the attendance sheet for this batch and date."
                      onRetry={() => sheetQuery.refetch()}
                      isRetrying={sheetQuery.isFetching}
                    />
                  </td>
                </tr>
              </tbody>
            ) : sheetRows.length === 0 ? (
              <tbody>
                <tr>
                  <td colSpan={4} className="p-0">
                    <StateEmpty
                      title="No learners to mark"
                      message={`No learners were assigned to this batch on ${attendanceDate}. Pick another batch or date.`}
                    />
                  </td>
                </tr>
              </tbody>
            ) : (
              <tbody className="divide-y divide-border">
                {sheetRows.map((r) => {
                  const d = drafts[r.learner_id] || {};
                  return (
                    <tr key={r.learner_id}>
                      <td className="p-3 font-mono text-xs">{r.learner_code}</td>
                      <td className="p-3 font-medium">{r.full_name}</td>
                      <td className="p-3">
                        {r.is_leave_locked ? (
                          <span className="px-2 py-1 rounded bg-blue-500/15 text-blue-600 text-xs font-semibold">
                            On Leave (Locked)
                          </span>
                        ) : r.day_mode === "HALF_DAY_LEAVE" || r.day_mode === "PARTIAL_DAY" ? (
                          <div className="flex items-center gap-2">
                            <span className="px-2 py-1 rounded bg-purple-500/15 text-purple-600 text-xs font-semibold">
                              {r.day_mode === "HALF_DAY_LEAVE" ? `${r.leave_session} Leave` : "Partial Day"}
                            </span>
                            <select
                              value={d.remHalf || r.remaining_half_status || ""}
                              onChange={(e) => updateDraft(r.learner_id, { remHalf: e.target.value })}
                              className="px-2 py-1 rounded border border-border bg-background text-xs"
                            >
                              <option value="">Select remaining half</option>
                              <option value="PRESENT">Remaining: Present</option>
                              <option value="LATE">Remaining: Late</option>
                              <option value="ABSENT">Remaining: Absent</option>
                            </select>
                          </div>
                        ) : (
                          <div className="flex items-center gap-2">
                            {r.day_mode === "UNMARKED" && (
                              <span className="px-2 py-1 rounded bg-zinc-500/10 text-zinc-500 text-xs font-semibold">
                                Not marked yet
                              </span>
                            )}
                            <select
                              value={d.status || r.full_day_status || ""}
                              onChange={(e) => updateDraft(r.learner_id, { status: e.target.value })}
                              className="px-2 py-1 rounded border border-border bg-background text-xs"
                            >
                              <option value="">Select status</option>
                              <option value="PRESENT">Present</option>
                              <option value="ABSENT">Absent</option>
                              <option value="LATE">Late</option>
                            </select>
                          </div>
                        )}
                      </td>
                      <td className="p-3">
                        {!r.is_leave_locked && (
                          <input
                            placeholder="Required when modifying existing record"
                            value={d.reason || ""}
                            onChange={(e) => updateDraft(r.learner_id, { reason: e.target.value })}
                            className="w-full px-2 py-1 rounded border border-border bg-background text-xs"
                          />
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            )}
          </table>
        </div>
      )}
    </div>
  );
}
