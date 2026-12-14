import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/api/client";
import { useAuth } from "@/context/AuthContext";

export function LeavesPage() {
  const { user } = useAuth();
  const qc = useQueryClient();

  const [leaveType, setLeaveType] = useState<"FULL_DAY" | "HALF_DAY">("FULL_DAY");
  const [halfSession, setHalfSession] = useState<"FIRST_HALF" | "SECOND_HALF">("FIRST_HALF");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [reason, setReason] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [previewDoc, setPreviewDoc] = useState<{ url: string; filename: string; mime: string } | null>(null);

  const leavesQuery = useQuery({
    queryKey: ["leaves"],
    queryFn: async () => (await apiClient.get("/leaves")).data as any[],
  });

  const submitMutation = useMutation({
    mutationFn: async () => {
      const fd = new FormData();
      fd.append("leave_type", leaveType);
      fd.append("from_date", fromDate);
      fd.append("to_date", leaveType === "HALF_DAY" ? fromDate : toDate);
      fd.append("reason", reason);
      if (leaveType === "HALF_DAY") fd.append("half_day_session", halfSession);
      if (file) fd.append("document", file);
      return (await apiClient.post("/leaves", fd)).data;
    },
    onSuccess: () => {
      setMessage("Leave application submitted.");
      setReason("");
      setFile(null);
      qc.invalidateQueries({ queryKey: ["leaves"] });
    },
    onError: (err: any) => setMessage(err?.response?.data?.detail || "Submission failed."),
  });

  const actionMutation = useMutation({
    mutationFn: async ({ id, action, text }: { id: number; action: string; text?: string }) => {
      if (action === "cancel") return apiClient.post(`/leaves/${id}/cancel`);
      if (action === "revoke") return apiClient.post(`/leaves/${id}/revoke`, { reason: text || "Revoked by Admin" });
      return apiClient.post(`/leaves/${id}/${action}`, { remarks: text || null });
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["leaves"] }),
    onError: (err: any) => setMessage(err?.response?.data?.detail || "Action failed."),
  });

  const openDocument = async (leaveId: number, download = false) => {
    try {
      const res = await apiClient.get(`/leaves/${leaveId}/document-url`, { params: { download } });
      if (download) {
        window.open(res.data.url, "_blank", "noopener,noreferrer");
      } else {
        setPreviewDoc({ url: res.data.url, filename: res.data.filename, mime: res.data.mime_type });
      }
    } catch (err: any) {
      setMessage(err?.response?.data?.detail || "Unable to load document.");
    }
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Leave Management</h1>
      {message && <div className="p-3 rounded-lg bg-card border border-border text-sm">{message}</div>}

      {user?.role === "LEARNER" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submitMutation.mutate();
          }}
          className="bg-card border border-border rounded-xl p-4 space-y-4"
        >
          <h2 className="font-semibold">Apply for Leave</h2>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <select
              value={leaveType}
              onChange={(e) => setLeaveType(e.target.value as any)}
              className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
            >
              <option value="FULL_DAY">Full Day</option>
              <option value="HALF_DAY">Half Day</option>
            </select>

            {leaveType === "HALF_DAY" && (
              <select
                value={halfSession}
                onChange={(e) => setHalfSession(e.target.value as any)}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              >
                <option value="FIRST_HALF">First Half</option>
                <option value="SECOND_HALF">Second Half</option>
              </select>
            )}

            <input
              type="date"
              required
              value={fromDate}
              onChange={(e) => setFromDate(e.target.value)}
              className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
            />

            {leaveType === "FULL_DAY" && (
              <input
                type="date"
                required
                value={toDate}
                onChange={(e) => setToDate(e.target.value)}
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            )}
          </div>

          <textarea
            required
            placeholder="Reason for leave"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            className="w-full px-3 py-2 rounded-lg border border-border bg-background text-sm"
          />

          <div className="flex flex-wrap items-center justify-between gap-3">
            <input
              type="file"
              accept=".pdf,.jpg,.jpeg,.png"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
              className="text-xs"
            />
            <button
              type="submit"
              disabled={submitMutation.isPending}
              className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium"
            >
              {submitMutation.isPending ? "Submitting..." : "Submit Leave"}
            </button>
          </div>
        </form>
      )}

      <div className="bg-card border border-border rounded-xl overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-muted/60 text-left">
            <tr>
              <th className="p-3">Learner</th>
              <th className="p-3">Batch</th>
              <th className="p-3">Type</th>
              <th className="p-3">Dates</th>
              <th className="p-3">Reason</th>
              <th className="p-3">Status</th>
              <th className="p-3">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {(leavesQuery.data || []).map((lv) => (
              <tr key={lv.id}>
                <td className="p-3">{lv.learner_name}</td>
                <td className="p-3">{lv.batch_name}</td>
                <td className="p-3 text-xs">
                  {lv.leave_type} {lv.half_day_session ? `(${lv.half_day_session})` : ""}
                </td>
                <td className="p-3 text-xs">
                  {lv.from_date} → {lv.to_date} ({lv.working_days_count}d)
                </td>
                <td className="p-3 text-xs max-w-xs truncate">{lv.reason}</td>
                <td className="p-3">
                  <span className="px-2 py-0.5 rounded bg-muted text-xs font-semibold">{lv.status}</span>
                </td>
                <td className="p-3 flex flex-wrap gap-2">
                  {lv.documents?.length > 0 && (
                    <button
                      onClick={() => openDocument(lv.id, false)}
                      className="text-xs text-primary hover:underline"
                    >
                      Preview Doc
                    </button>
                  )}
                  {user?.role === "LEARNER" && lv.status === "PENDING" && (
                    <button
                      onClick={() => actionMutation.mutate({ id: lv.id, action: "cancel" })}
                      className="text-xs text-red-600 hover:underline"
                    >
                      Cancel
                    </button>
                  )}
                  {(user?.role === "ADMIN" || user?.role === "TRAINER") && lv.status === "PENDING" && (
                    <>
                      <button
                        onClick={() => {
                          const remarks = window.prompt("Approval remarks (optional):") || "";
                          actionMutation.mutate({ id: lv.id, action: "approve", text: remarks });
                        }}
                        className="text-xs text-emerald-600 hover:underline"
                      >
                        Approve
                      </button>
                      <button
                        onClick={() => {
                          const remarks = window.prompt("Rejection remarks:") || "";
                          actionMutation.mutate({ id: lv.id, action: "reject", text: remarks });
                        }}
                        className="text-xs text-red-600 hover:underline"
                      >
                        Reject
                      </button>
                    </>
                  )}
                  {user?.role === "ADMIN" && lv.status === "APPROVED" && (
                    <button
                      onClick={() => {
                        const r = window.prompt("Mandatory revocation reason:");
                        if (r && r.trim().length >= 3) {
                          actionMutation.mutate({ id: lv.id, action: "revoke", text: r });
                        }
                      }}
                      className="text-xs text-amber-600 hover:underline"
                    >
                      Revoke
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {previewDoc && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="bg-card border border-border rounded-xl max-w-3xl w-full p-4 space-y-3">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-sm">{previewDoc.filename}</span>
              <button onClick={() => setPreviewDoc(null)} className="text-xs px-2 py-1 rounded bg-muted">
                Close
              </button>
            </div>
            {previewDoc.mime === "application/pdf" ? (
              <iframe src={previewDoc.url} className="w-full h-96 rounded border border-border" />
            ) : (
              <img src={previewDoc.url} alt={previewDoc.filename} className="max-h-96 mx-auto rounded" />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
