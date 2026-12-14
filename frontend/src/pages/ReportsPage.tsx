import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiClient } from "@/api/client";
import { useAuth } from "@/context/AuthContext";

export function ReportsPage() {
  const { user } = useAuth();
  const now = new Date();
  const [reportType, setReportType] = useState<"daily" | "monthly" | "learner" | "batch-wise">(
    user?.role === "LEARNER" ? "learner" : "monthly"
  );
  const [batchId, setBatchId] = useState<number | "">("");
  const [reportDate, setReportDate] = useState(now.toISOString().slice(0, 10));
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);

  const batchesQuery = useQuery({
    queryKey: ["report-batches", user?.role],
    queryFn: async () => {
      const url = user?.role === "ADMIN" ? "/admin/batches" : "/attendance/trainer/batches";
      return (await apiClient.get(url)).data as any[];
    },
    enabled: user?.role === "ADMIN" || user?.role === "TRAINER",
  });

  const reportQuery = useQuery({
    queryKey: ["report-data", reportType, batchId, reportDate, year, month, user?.role],
    queryFn: async () => {
      if (user?.role === "LEARNER") {
        return (await apiClient.get("/reports/my", { params: { year, month } })).data;
      }
      if (reportType === "daily" && batchId) {
        return (await apiClient.get("/reports/daily", { params: { batch_id: batchId, report_date: reportDate } })).data;
      }
      if (reportType === "monthly" && batchId) {
        return (await apiClient.get("/reports/monthly", { params: { batch_id: batchId, year, month } })).data;
      }
      if (reportType === "batch-wise") {
        return (await apiClient.get("/reports/batch-wise")).data;
      }
      return null;
    },
  });

  const downloadExport = async (format: "xlsx" | "csv") => {
    const params: Record<string, any> = { report_type: reportType, format, year, month };
    if (batchId) params.batch_id = batchId;
    if (reportType === "daily") params.report_date = reportDate;
    const res = await apiClient.get("/reports/export", { params, responseType: "blob" });
    const url = URL.createObjectURL(res.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = `calibo_${reportType}_report.${format}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">Reports & Exports</h1>
        <div className="flex gap-2">
          <button
            onClick={() => downloadExport("xlsx")}
            className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-medium"
          >
            Export Excel (.xlsx)
          </button>
          <button
            onClick={() => downloadExport("csv")}
            className="px-3 py-1.5 rounded-lg border border-border bg-card text-xs font-medium"
          >
            Export CSV (.csv)
          </button>
        </div>
      </div>

      {user?.role !== "LEARNER" && (
        <div className="flex flex-wrap gap-3 bg-card border border-border rounded-xl p-4">
          <select
            value={reportType}
            onChange={(e) => setReportType(e.target.value as any)}
            className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
          >
            <option value="daily">Daily Attendance Report</option>
            <option value="monthly">Monthly Attendance Report</option>
            <option value="batch-wise">Batch-Wise Report</option>
          </select>

          {(reportType === "daily" || reportType === "monthly") && (
            <select
              value={batchId}
              onChange={(e) => setBatchId(e.target.value ? Number(e.target.value) : "")}
              className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
            >
              <option value="">Select Batch</option>
              {(batchesQuery.data || []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.batch_name}
                </option>
              ))}
            </select>
          )}

          {reportType === "daily" && (
            <input
              type="date"
              value={reportDate}
              onChange={(e) => setReportDate(e.target.value)}
              className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
            />
          )}

          {reportType === "monthly" && (
            <>
              <input
                type="number"
                value={year}
                onChange={(e) => setYear(Number(e.target.value))}
                className="w-24 px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
              <input
                type="number"
                min={1}
                max={12}
                value={month}
                onChange={(e) => setMonth(Number(e.target.value))}
                className="w-20 px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </>
          )}
        </div>
      )}

      <div className="bg-card border border-border rounded-xl p-4 overflow-x-auto">
        <pre className="text-xs whitespace-pre-wrap">{JSON.stringify(reportQuery.data, null, 2)}</pre>
      </div>
    </div>
  );
}
