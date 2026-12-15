import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/api/client";
import { extractApiError } from "@/api/errors";
import { useAuth } from "@/context/AuthContext";

type LeaveTypeValue = "FULL_DAY" | "HALF_DAY";
type HalfDaySessionValue = "FIRST_HALF" | "SECOND_HALF";
type LeaveStatusValue = "PENDING" | "APPROVED" | "REJECTED" | "CANCELLED" | "REVOKED";
type LeaveActionValue = "approve" | "reject" | "revoke" | "cancel";
type StatusTab = "PENDING" | "APPROVED" | "REJECTED" | "ALL";
type Feedback = { type: "success" | "error"; message: string };

interface LeaveDocument {
  id: number;
  original_filename: string;
  mime_type: string;
  file_size_bytes: number;
  created_at: string;
}

interface LeaveApproval {
  id: number;
  action: string;
  actor_id: number | null;
  actor_role: string;
  remarks: string | null;
  created_at: string;
}

interface LeaveApplication {
  id: number;
  learner_id: number;
  learner_code: string;
  learner_name: string;
  batch_id: number;
  batch_name: string;
  leave_type: LeaveTypeValue;
  half_day_session: HalfDaySessionValue | null;
  from_date: string;
  to_date: string;
  working_days_count: number;
  reason: string;
  status: LeaveStatusValue;
  submitted_at: string;
  documents: LeaveDocument[];
  approvals: LeaveApproval[];
}

const STATUS_TABS: { key: StatusTab; label: string }[] = [
  { key: "PENDING", label: "Pending" },
  { key: "APPROVED", label: "Approved" },
  { key: "REJECTED", label: "Rejected" },
  { key: "ALL", label: "All" },
];

const STATUS_BADGE: Record<string, string> = {
  PENDING: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  APPROVED: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  REJECTED: "bg-red-500/15 text-red-700 dark:text-red-300",
  CANCELLED: "bg-zinc-500/10 text-zinc-600 dark:text-zinc-300",
  REVOKED: "bg-purple-500/15 text-purple-700 dark:text-purple-300",
};

function typeLabel(leave: LeaveApplication): string {
  if (leave.leave_type === "FULL_DAY") return "Full Day";
  return leave.half_day_session === "SECOND_HALF"
    ? "Half Day (Second Half)"
    : "Half Day (First Half)";
}

function dayLabel(leave: LeaveApplication): string {
  return `${leave.working_days_count} ${leave.working_days_count === 1 ? "day" : "days"}`;
}

function latestRemark(leave: LeaveApplication): string | null {
  for (let i = leave.approvals.length - 1; i >= 0; i -= 1) {
    const remarks = leave.approvals[i].remarks;
    if (remarks && remarks.trim()) return remarks;
  }
  return null;
}

function formatDateTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

function Modal({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <div
      className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div className="bg-card border border-border rounded-xl max-w-3xl w-full max-h-[90vh] overflow-y-auto p-4 space-y-3">
        <div className="flex items-center justify-between gap-3">
          <h2 className="font-semibold text-sm">{title}</h2>
          <button type="button" onClick={onClose} className="text-xs px-2 py-1 rounded bg-muted">
            Close
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-xs font-medium text-muted-foreground">{label}</div>
      <div className="mt-0.5">{value}</div>
    </div>
  );
}

export function LeavesPage() {
  const { user } = useAuth();
  const qc = useQueryClient();

  const [statusTab, setStatusTab] = useState<StatusTab>("PENDING");
  const [leaveType, setLeaveType] = useState<LeaveTypeValue>("FULL_DAY");
  const [halfSession, setHalfSession] = useState<HalfDaySessionValue>("FIRST_HALF");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [reason, setReason] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [previewDoc, setPreviewDoc] = useState<{ url: string; filename: string; mime: string } | null>(null);

  const [detailsLeave, setDetailsLeave] = useState<LeaveApplication | null>(null);
  const [decision, setDecision] = useState<{
    action: "approve" | "reject";
    leave: LeaveApplication;
  } | null>(null);
  const [decisionRemarks, setDecisionRemarks] = useState("");
  const [revokeTarget, setRevokeTarget] = useState<LeaveApplication | null>(null);
  const [revokeReason, setRevokeReason] = useState("");
  const [dialogError, setDialogError] = useState<string | null>(null);

  const leavesQuery = useQuery({
    queryKey: ["leaves", statusTab],
    queryFn: async () =>
      (
        await apiClient.get("/leaves", {
          // "All" intentionally sends no filter; the API contract has no multi-status filter.
          params: statusTab === "ALL" ? {} : { status_filter: statusTab },
        })
      ).data as LeaveApplication[],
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
      setFeedback({ type: "success", message: "Leave application submitted." });
      setReason("");
      setFile(null);
      qc.invalidateQueries({ queryKey: ["leaves"] });
    },
    onError: (err: unknown) =>
      setFeedback({
        type: "error",
        message: extractApiError(err, "Submission failed."),
      }),
  });

  const actionMutation = useMutation({
    mutationFn: async ({
      id,
      action,
      text,
    }: {
      id: number;
      action: LeaveActionValue;
      text?: string;
    }) => {
      if (action === "cancel") return (await apiClient.post(`/leaves/${id}/cancel`)).data;
      if (action === "revoke")
        return (await apiClient.post(`/leaves/${id}/revoke`, { reason: text })).data;
      // Approve/reject remarks are optional per LeaveDecisionRequest.
      return (
        await apiClient.post(`/leaves/${id}/${action}`, {
          remarks: text?.trim() ? text.trim() : null,
        })
      ).data;
    },
    onSuccess: (_data, vars) => {
      const messages: Record<LeaveActionValue, string> = {
        approve: "Leave approved.",
        reject: "Leave rejected.",
        revoke: "Leave revoked.",
        cancel: "Leave application cancelled.",
      };
      setFeedback({ type: "success", message: messages[vars.action] });
      setDecision(null);
      setRevokeTarget(null);
      setDialogError(null);
      setDecisionRemarks("");
      setRevokeReason("");
      qc.invalidateQueries({ queryKey: ["leaves"] });
    },
    onError: (err: any, vars) => {
      const message = extractApiError(err, "Action failed.");
      // Cancel has no dialog; every other action reports inside its dialog.
      if (vars.action === "cancel") setFeedback({ type: "error", message });
      else setDialogError(message);
    },
  });

  const openDocument = async (leaveId: number, download = false) => {
    try {
      const res = await apiClient.get(`/leaves/${leaveId}/document-url`, { params: { download } });
      if (download) {
        window.open(res.data.url, "_blank", "noopener,noreferrer");
      } else {
        setPreviewDoc({ url: res.data.url, filename: res.data.filename, mime: res.data.mime_type });
      }
    } catch (err: unknown) {
      setFeedback({
        type: "error",
        message: extractApiError(err, "Unable to load document."),
      });
    }
  };

  const openDecision = (action: "approve" | "reject", leave: LeaveApplication) => {
    setDialogError(null);
    setDecisionRemarks("");
    setDecision({ action, leave });
  };

  const openRevoke = (leave: LeaveApplication) => {
    setDialogError(null);
    setRevokeReason("");
    setRevokeTarget(leave);
  };

  const submitDecision = () => {
    if (!decision) return;
    actionMutation.mutate({
      id: decision.leave.id,
      action: decision.action,
      text: decisionRemarks,
    });
  };

  const submitRevoke = () => {
    if (!revokeTarget) return;
    const trimmed = revokeReason.trim();
    if (trimmed.length < 3) {
      setDialogError("A revocation reason is required (at least 3 characters).");
      return;
    }
    actionMutation.mutate({ id: revokeTarget.id, action: "revoke", text: trimmed });
  };

  const rows = leavesQuery.data || [];
  const emptyLabel =
    statusTab === "ALL"
      ? "No leave applications found."
      : `No ${statusTab.toLowerCase()} leave applications.`;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Leave Management</h1>

      {feedback && (
        <div
          className={`p-3 rounded-lg bg-card border text-sm ${
            feedback.type === "success"
              ? "border-emerald-500/30 text-emerald-700 dark:text-emerald-300"
              : "border-red-500/30 text-red-700 dark:text-red-300"
          }`}
        >
          {feedback.message}
        </div>
      )}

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
              onChange={(e) => setLeaveType(e.target.value as LeaveTypeValue)}
              className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
            >
              <option value="FULL_DAY">Full Day</option>
              <option value="HALF_DAY">Half Day</option>
            </select>

            {leaveType === "HALF_DAY" && (
              <select
                value={halfSession}
                onChange={(e) => setHalfSession(e.target.value as HalfDaySessionValue)}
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

      <div className="flex flex-wrap gap-2">
        {STATUS_TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setStatusTab(tab.key)}
            className={`px-3 py-1.5 rounded-lg border text-sm font-medium ${
              statusTab === tab.key
                ? "bg-primary text-primary-foreground border-primary"
                : "bg-card border-border hover:bg-muted/60"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div className="bg-card border border-border rounded-xl overflow-x-auto">
        {leavesQuery.isPending ? (
          <div className="p-6 text-sm text-muted-foreground">Loading leave applications...</div>
        ) : leavesQuery.isError ? (
          <div className="p-6 space-y-2">
            <p className="text-sm text-red-700 dark:text-red-300">
              {extractApiError(leavesQuery.error, "Failed to load leave applications.")}
            </p>
            <button
              type="button"
              onClick={() => leavesQuery.refetch()}
              className="text-xs text-primary hover:underline"
            >
              Retry
            </button>
          </div>
        ) : rows.length === 0 ? (
          <div className="p-6 text-sm text-muted-foreground">{emptyLabel}</div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-muted/60 text-left">
              <tr>
                <th className="p-3">Learner</th>
                <th className="p-3">Batch</th>
                <th className="p-3">Type</th>
                <th className="p-3">Dates / Duration</th>
                <th className="p-3">Reason</th>
                <th className="p-3">Submitted</th>
                <th className="p-3">Status</th>
                <th className="p-3">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((lv) => {
                const remark = latestRemark(lv);
                return (
                  <tr key={lv.id}>
                    <td className="p-3">
                      <div className="font-medium">{lv.learner_name}</div>
                      <div className="text-xs text-muted-foreground">{lv.learner_code}</div>
                    </td>
                    <td className="p-3 text-xs">{lv.batch_name}</td>
                    <td className="p-3 text-xs">{typeLabel(lv)}</td>
                    <td className="p-3 text-xs">
                      <div>
                        {lv.from_date} {"\u2192"} {lv.to_date}
                      </div>
                      <div className="text-muted-foreground">{dayLabel(lv)}</div>
                    </td>
                    <td className="p-3 text-xs max-w-xs">
                      <span className="line-clamp-2" title={lv.reason}>
                        {lv.reason}
                      </span>
                    </td>
                    <td className="p-3 text-xs text-muted-foreground">
                      {formatDateTime(lv.submitted_at)}
                    </td>
                    <td className="p-3">
                      <span
                        className={`px-2 py-0.5 rounded text-xs font-semibold ${
                          STATUS_BADGE[lv.status] || "bg-muted"
                        }`}
                      >
                        {lv.status}
                      </span>
                      {remark && (
                        <div className="mt-1 text-[11px] text-muted-foreground max-w-[180px] truncate" title={remark}>
                          {remark}
                        </div>
                      )}
                    </td>
                    <td className="p-3">
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          onClick={() => setDetailsLeave(lv)}
                          className="text-xs text-primary hover:underline"
                        >
                          Details
                        </button>
                        {lv.documents?.length > 0 && (
                          <button
                            type="button"
                            onClick={() => openDocument(lv.id, false)}
                            className="text-xs text-primary hover:underline"
                          >
                            Preview Doc
                          </button>
                        )}
                        {user?.role === "LEARNER" && lv.status === "PENDING" && (
                          <button
                            type="button"
                            disabled={actionMutation.isPending}
                            onClick={() => actionMutation.mutate({ id: lv.id, action: "cancel" })}
                            className="text-xs text-red-600 hover:underline disabled:opacity-50"
                          >
                            Cancel
                          </button>
                        )}
                        {(user?.role === "ADMIN" || user?.role === "TRAINER") &&
                          lv.status === "PENDING" && (
                            <>
                              <button
                                type="button"
                                disabled={actionMutation.isPending}
                                onClick={() => openDecision("approve", lv)}
                                className="text-xs text-emerald-600 hover:underline disabled:opacity-50"
                              >
                                Approve
                              </button>
                              <button
                                type="button"
                                disabled={actionMutation.isPending}
                                onClick={() => openDecision("reject", lv)}
                                className="text-xs text-red-600 hover:underline disabled:opacity-50"
                              >
                                Reject
                              </button>
                            </>
                          )}
                        {user?.role === "ADMIN" && lv.status === "APPROVED" && (
                          <button
                            type="button"
                            disabled={actionMutation.isPending}
                            onClick={() => openRevoke(lv)}
                            className="text-xs text-amber-600 hover:underline disabled:opacity-50"
                          >
                            Revoke
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {detailsLeave && (
        <Modal title="Leave Application Details" onClose={() => setDetailsLeave(null)}>
          <div className="space-y-4 text-sm">
            <div className="grid gap-3 sm:grid-cols-2">
              <Detail
                label="Applicant"
                value={`${detailsLeave.learner_name} (${detailsLeave.learner_code})`}
              />
              <Detail label="Batch" value={detailsLeave.batch_name} />
              <Detail label="Type" value={typeLabel(detailsLeave)} />
              <Detail
                label="Dates"
                value={`${detailsLeave.from_date} \u2192 ${detailsLeave.to_date} (${dayLabel(
                  detailsLeave,
                )})`}
              />
              <Detail label="Submitted" value={formatDateTime(detailsLeave.submitted_at)} />
              <Detail label="Status" value={detailsLeave.status} />
            </div>

            <div>
              <div className="text-xs font-medium text-muted-foreground">Reason</div>
              <p className="mt-1 whitespace-pre-wrap">{detailsLeave.reason}</p>
            </div>

            {detailsLeave.documents?.length > 0 && (
              <div>
                <div className="text-xs font-medium text-muted-foreground">Documents</div>
                <ul className="mt-1 space-y-1">
                  {detailsLeave.documents.map((doc) => (
                    <li
                      key={doc.id}
                      className="flex items-center justify-between gap-2 rounded border border-border px-2 py-1"
                    >
                      <span className="truncate text-xs">{doc.original_filename}</span>
                      <button
                        type="button"
                        onClick={() => {
                          const leaveId = detailsLeave.id;
                          setDetailsLeave(null);
                          openDocument(leaveId, false);
                        }}
                        className="text-xs text-primary hover:underline"
                      >
                        Preview
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div>
              <div className="text-xs font-medium text-muted-foreground">Approval History</div>
              {detailsLeave.approvals?.length ? (
                <ul className="mt-1 space-y-2">
                  {detailsLeave.approvals.map((approval) => (
                    <li key={approval.id} className="rounded-lg border border-border p-2 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold">{approval.action}</span>
                        <span className="text-muted-foreground">
                          {formatDateTime(approval.created_at)}
                        </span>
                      </div>
                      <div className="text-muted-foreground">By {approval.actor_role}</div>
                      {approval.remarks && (
                        <div className="mt-1 whitespace-pre-wrap">{approval.remarks}</div>
                      )}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1 text-xs text-muted-foreground">No decisions recorded yet.</p>
              )}
            </div>
          </div>
        </Modal>
      )}

      {decision && (
        <Modal
          title={decision.action === "approve" ? "Approve Leave" : "Reject Leave"}
          onClose={() => {
            if (!actionMutation.isPending) {
              setDecision(null);
              setDialogError(null);
            }
          }}
        >
          <div className="space-y-3 text-sm">
            <div className="rounded-lg border border-border bg-muted/40 p-3 space-y-1">
              <div className="font-semibold">
                {decision.leave.learner_name} ({decision.leave.learner_code})
              </div>
              <div className="text-xs text-muted-foreground">
                {decision.leave.batch_name} · {typeLabel(decision.leave)}
              </div>
              <div className="text-xs text-muted-foreground">
                {decision.leave.from_date} {"\u2192"} {decision.leave.to_date} (
                {dayLabel(decision.leave)})
              </div>
              <div className="text-xs whitespace-pre-wrap">{decision.leave.reason}</div>
            </div>

            <label className="flex flex-col gap-1 text-xs font-medium">
              Remarks (optional)
              <textarea
                rows={3}
                value={decisionRemarks}
                onChange={(e) => {
                  setDecisionRemarks(e.target.value);
                  setDialogError(null);
                }}
                placeholder="Add a note for the learner"
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </label>

            {dialogError && (
              <p className="text-xs text-red-700 dark:text-red-300">{dialogError}</p>
            )}

            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={actionMutation.isPending}
                onClick={() => {
                  setDecision(null);
                  setDialogError(null);
                }}
                className="px-3 py-2 rounded-lg border border-border text-sm"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={actionMutation.isPending}
                onClick={submitDecision}
                className={`px-3 py-2 rounded-lg text-sm font-medium text-white ${
                  decision.action === "approve" ? "bg-emerald-600" : "bg-red-600"
                }`}
              >
                {actionMutation.isPending
                  ? "Saving..."
                  : decision.action === "approve"
                    ? "Approve Leave"
                    : "Reject Leave"}
              </button>
            </div>
          </div>
        </Modal>
      )}

      {revokeTarget && (
        <Modal
          title="Revoke Approved Leave"
          onClose={() => {
            if (!actionMutation.isPending) {
              setRevokeTarget(null);
              setDialogError(null);
            }
          }}
        >
          <div className="space-y-3 text-sm">
            <div className="rounded-lg border border-border bg-muted/40 p-3 space-y-1">
              <div className="font-semibold">
                {revokeTarget.learner_name} ({revokeTarget.learner_code})
              </div>
              <div className="text-xs text-muted-foreground">
                {revokeTarget.from_date} {"\u2192"} {revokeTarget.to_date} (
                {dayLabel(revokeTarget)})
              </div>
            </div>

            <label className="flex flex-col gap-1 text-xs font-medium">
              Revocation Reason (required)
              <textarea
                rows={3}
                value={revokeReason}
                onChange={(e) => {
                  setRevokeReason(e.target.value);
                  setDialogError(null);
                }}
                placeholder="Explain why the approved leave is being revoked"
                className="px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </label>

            {dialogError && (
              <p className="text-xs text-red-700 dark:text-red-300">{dialogError}</p>
            )}

            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={actionMutation.isPending}
                onClick={() => {
                  setRevokeTarget(null);
                  setDialogError(null);
                }}
                className="px-3 py-2 rounded-lg border border-border text-sm"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={actionMutation.isPending}
                onClick={submitRevoke}
                className="px-3 py-2 rounded-lg bg-amber-600 text-sm font-medium text-white"
              >
                {actionMutation.isPending ? "Revoking..." : "Revoke Leave"}
              </button>
            </div>
          </div>
        </Modal>
      )}

      {previewDoc && (
        <Modal title={previewDoc.filename} onClose={() => setPreviewDoc(null)}>
          {previewDoc.mime === "application/pdf" ? (
            <iframe
              src={previewDoc.url}
              title={previewDoc.filename}
              className="w-full h-96 rounded border border-border"
            />
          ) : (
            <img
              src={previewDoc.url}
              alt={previewDoc.filename}
              className="max-h-96 mx-auto rounded"
            />
          )}
        </Modal>
      )}
    </div>
  );
}
