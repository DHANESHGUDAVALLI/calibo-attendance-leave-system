import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/api/client";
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

export function AttendancePage() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const todayStr = new Date().toISOString().slice(0, 10);

  const [selectedBatchId, setSelectedBatchId] = useState<number | "">("");
  const [attendanceDate, setAttendanceDate] = useState(todayStr);
  const [drafts, setDrafts] = useState<Record<number, { status?: string; remHalf?: string; reason?: string }>>({});
  const [feedback, setFeedback] = useState<string | null>(null);

  const batchesQuery = useQuery({
    queryKey: ["attendance-batches", user?.role],
    queryFn: async () => {
      const url = user?.role === "ADMIN" ? "/admin/batches" : "/attendance/trainer/batches";
      return (await apiClient.get(url)).data as any[];
    },
    enabled: user?.role === "ADMIN" || user?.role === "TRAINER",
  });

  const sheetQuery = useQuery({
    queryKey: ["attendance-sheet", selectedBatchId, attendanceDate],
    queryFn: async () =>
      (
        await apiClient.get("/attendance/sheet", {
          params: { batch_id: selectedBatchId, attendance_date: attendanceDate },
        })
      ).data as any[],
    enabled: !!selectedBatchId && (user?.role === "ADMIN" || user?.role === "TRAINER"),
  });

  const saveMutation = useMutation({
    mutationFn: async () => {
      const rows = sheetQuery.data || [];
      const items = rows
        .filter((r) => !r.is_leave_locked)
        .map((r) => {
          const d = drafts[r.learner_id] || {};
          if (r.day_mode === "HALF_DAY_LEAVE" || r.day_mode === "PARTIAL_DAY") {
            return {
              learner_id: r.learner_id,
              remaining_half_status: d.remHalf || r.remaining_half_status || "PRESENT",
              reason: d.reason || undefined,
            };
          }
          return {
            learner_id: r.learner_id,
            full_day_status: d.status || r.full_day_status || "PRESENT",
            reason: d.reason || undefined,
          };
        });
      return (
        await apiClient.post("/attendance/mark", {
          batch_id: Number(selectedBatchId),
          attendance_date: attendanceDate,
          items,
        })
      ).data;
    },
    onSuccess: () => {
      setFeedback("Attendance saved successfully.");
      qc.invalidateQueries({ queryKey: ["attendance-sheet"] });
    },
    onError: (err: any) => {
      setFeedback(err?.response?.data?.detail || "Failed to save attendance.");
    },
  });

  const myAttendanceQuery = useQuery({
    queryKey: ["my-attendance"],
    queryFn: async () => (await apiClient.get("/attendance/my")).data as any[],
    enabled: user?.role === "LEARNER",
  });

  if (user?.role === "LEARNER") {
    const periods = myAttendanceQuery.data || [];
    const current = periods[0];
    return (
      <div className="space-y-6">
        <h1 className="text-2xl font-bold">My Attendance Calendar</h1>
        {current && (
          <div className="bg-card border border-border rounded-xl p-4 space-y-4">
            <div className="flex flex-wrap gap-4 text-sm">
              <span>Batch: <strong>{current.batch_name}</strong></span>
              <span>Attendance: <strong>{current.percentage_display}</strong></span>
              <span>Present: <strong>{current.present_days}</strong></span>
              <span>Late: <strong>{current.late_days}</strong></span>
              <span>Absent: <strong>{current.absent_days}</strong></span>
              <span>Approved Leave: <strong>{current.approved_leave_days}</strong></span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-7 gap-2">
              {current.calendar_days.map((day: any) => (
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
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Daily Attendance Management</h1>
      <div className="flex flex-wrap gap-4 bg-card border border-border rounded-xl p-4">
        <select
          value={selectedBatchId}
          onChange={(e) => setSelectedBatchId(e.target.value ? Number(e.target.value) : "")}
          className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
        >
          <option value="">Select Batch</option>
          {(batchesQuery.data || []).map((b) => (
            <option key={b.id} value={b.id}>
              {b.batch_name} ({b.status})
            </option>
          ))}
        </select>

        <input
          type="date"
          max={todayStr}
          value={attendanceDate}
          onChange={(e) => setAttendanceDate(e.target.value)}
          className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
        />

        {selectedBatchId && (
          <button
            onClick={() => saveMutation.mutate()}
            disabled={saveMutation.isPending}
            className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium"
          >
            {saveMutation.isPending ? "Saving..." : "Submit Attendance"}
          </button>
        )}
      </div>

      {feedback && (
        <div className="p-3 rounded-lg bg-card border border-border text-sm">{feedback}</div>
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
            <tbody className="divide-y divide-border">
              {(sheetQuery.data || []).map((r) => {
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
                            value={d.remHalf ?? r.remaining_half_status ?? "PRESENT"}
                            onChange={(e) =>
                              setDrafts((prev) => ({
                                ...prev,
                                [r.learner_id]: { ...prev[r.learner_id], remHalf: e.target.value },
                              }))
                            }
                            className="px-2 py-1 rounded border border-border bg-background text-xs"
                          >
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
                            value={d.status ?? r.full_day_status ?? "PRESENT"}
                          onChange={(e) =>
                            setDrafts((prev) => ({
                              ...prev,
                              [r.learner_id]: { ...prev[r.learner_id], status: e.target.value },
                            }))
                          }
                          className="px-2 py-1 rounded border border-border bg-background text-xs"
                        >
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
                          onChange={(e) =>
                            setDrafts((prev) => ({
                              ...prev,
                              [r.learner_id]: { ...prev[r.learner_id], reason: e.target.value },
                            }))
                          }
                          className="w-full px-2 py-1 rounded border border-border bg-background text-xs"
                        />
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
