import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, Copy } from "lucide-react";
import { apiClient } from "@/api/client";
import { extractApiError } from "@/api/errors";

type RevealedPassword = { title: string; account: string; password: string } | null;

type Feedback = { type: "success" | "error"; message: string };

interface BatchRow {
  id: number;
  batch_code: string;
  batch_name: string;
  course_name: string;
  start_date: string;
  end_date: string;
  status: string;
  learner_count?: number;
  trainer_names?: string[];
}

interface TrainerRow {
  id: number;
  trainer_code: string;
  full_name: string;
  email: string;
  is_active: boolean;
  assigned_batches: { id: number; batch_name: string; status: string }[];
}

/** Unique, positive, ascending trainer ids — the API takes a set of ids. */
function dedupeTrainerIds(ids: number[]): number[] {
  return Array.from(new Set(ids.filter((id) => Number.isInteger(id) && id > 0))).sort(
    (a, b) => a - b,
  );
}

/** Active batch links returned by GET /admin/trainers are the source of truth. */
function deriveAssignedTrainerIds(trainers: TrainerRow[], batchId: number): number[] {
  return dedupeTrainerIds(
    trainers
      .filter((t) => (t.assigned_batches || []).some((b) => b.id === batchId))
      .map((t) => t.id),
  );
}

function toggleTrainerId(ids: number[], trainerId: number): number[] {
  if (ids.includes(trainerId)) return dedupeTrainerIds(ids.filter((id) => id !== trainerId));
  return dedupeTrainerIds([...ids, trainerId]);
}

function trainerSetChanged(current: number[], next: number[]): boolean {
  return dedupeTrainerIds(current).join(",") !== dedupeTrainerIds(next).join(",");
}

function AdminModal({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="admin-modal-title"
    >
      <div className="w-full max-w-3xl max-h-[90vh] overflow-y-auto space-y-4 rounded-xl border border-border bg-card p-5 shadow-xl">
        <div className="flex items-center justify-between gap-3">
          <h2 id="admin-modal-title" className="text-lg font-bold">
            {title}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border px-3 py-1.5 text-xs font-medium hover:bg-muted"
          >
            Close
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

function BatchTrainersForm({
  batch,
  trainers,
  onClose,
}: {
  batch: BatchRow;
  trainers: TrainerRow[];
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const initialIds = deriveAssignedTrainerIds(trainers, batch.id);
  const [selected, setSelected] = useState<number[]>(initialIds);
  const [feedback, setFeedback] = useState<Feedback | null>(null);

  const save = useMutation({
    mutationFn: async (trainerIds: number[]) =>
      (await apiClient.post(`/admin/batches/${batch.id}/assign-trainers`, {
        trainer_ids: trainerIds,
      })).data as { trainer_names?: string[] },
    onSuccess: () => {
      setFeedback({
        type: "success",
        message: `Trainer assignments saved for ${batch.batch_name}.`,
      });
      // Batch rows show trainer names; trainer rows show assigned batches.
      qc.invalidateQueries({ queryKey: ["batches"] });
      qc.invalidateQueries({ queryKey: ["trainers"] });
      qc.invalidateQueries({ queryKey: ["report-batches"] });
      qc.invalidateQueries({ queryKey: ["attendance-batches"] });
    },
    onError: (err: unknown) => {
      setFeedback({
        type: "error",
        message: extractApiError(err, "Could not update trainer assignments."),
      });
    },
  });

  const toggle = (trainerId: number) => {
    setSelected((prev) => toggleTrainerId(prev, trainerId));
    setFeedback(null);
  };

  const assigned = trainers.filter((t) => selected.includes(t.id));
  const available = trainers.filter((t) => !selected.includes(t.id));
  const changed = trainerSetChanged(initialIds, selected);

  const handleSave = () => {
    if (!changed) {
      setFeedback({
        type: "error",
        message: "No changes to save — this trainer set is already assigned to the batch.",
      });
      return;
    }
    save.mutate(dedupeTrainerIds(selected));
  };

  const panelClass = "rounded-lg border border-border p-3 space-y-2";
  const optionClass =
    "flex items-start gap-2 rounded border border-border/60 px-2 py-1.5 hover:bg-muted/40";

  return (
    <div className="space-y-4 text-sm">
      <div className="grid gap-4 md:grid-cols-2">
        <div className={panelClass}>
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Assigned to this batch ({assigned.length})
          </h3>
          <div className="space-y-1.5 max-h-64 overflow-y-auto">
            {assigned.length === 0 ? (
              <p className="text-xs text-muted-foreground">No trainers are assigned to this batch.</p>
            ) : (
              assigned.map((t) => (
                <label key={t.id} className={optionClass}>
                  <input
                    type="checkbox"
                    checked
                    disabled={save.isPending}
                    onChange={() => toggle(t.id)}
                    className="mt-0.5"
                  />
                  <span className="min-w-0">
                    <span className="block font-medium">{t.full_name}</span>
                    <span className="block text-xs text-muted-foreground break-all">
                      {t.trainer_code} · {t.email}
                      {t.is_active ? "" : " · inactive"}
                    </span>
                  </span>
                </label>
              ))
            )}
          </div>
        </div>

        <div className={panelClass}>
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Available trainers ({available.length})
          </h3>
          <div className="space-y-1.5 max-h-64 overflow-y-auto">
            {available.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                Every trainer is already assigned to this batch.
              </p>
            ) : (
              available.map((t) => {
                const otherBatches = (t.assigned_batches || [])
                  .filter((b) => b.id !== batch.id)
                  .map((b) => b.batch_name);
                return (
                  <label key={t.id} className={optionClass}>
                    <input
                      type="checkbox"
                      checked={false}
                      disabled={save.isPending}
                      onChange={() => toggle(t.id)}
                      className="mt-0.5"
                    />
                    <span className="min-w-0">
                      <span className="block font-medium">{t.full_name}</span>
                      <span className="block text-xs text-muted-foreground break-all">
                        {t.trainer_code} · {t.email}
                        {t.is_active ? "" : " · inactive"}
                      </span>
                      {otherBatches.length > 0 && (
                        <span className="block text-[11px] text-muted-foreground">
                          Also on: {otherBatches.join(", ")}
                        </span>
                      )}
                    </span>
                  </label>
                );
              })
            )}
          </div>
        </div>
      </div>

      {feedback && (
        <p
          className={`text-sm ${
            feedback.type === "success"
              ? "text-emerald-700 dark:text-emerald-300"
              : "text-red-700 dark:text-red-300"
          }`}
        >
          {feedback.message}
        </p>
      )}

      <div className="flex flex-wrap items-center justify-end gap-2">
        {!changed && !save.isPending && (
          <span className="mr-auto text-xs text-muted-foreground">
            Toggle trainers to change this batch's assignments.
          </span>
        )}
        <button
          type="button"
          onClick={onClose}
          disabled={save.isPending}
          className="rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-muted disabled:opacity-50"
        >
          Close
        </button>
        <button
          type="button"
          onClick={handleSave}
          disabled={save.isPending || !changed}
          className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
        >
          {save.isPending ? "Saving..." : "Save Assignments"}
        </button>
      </div>
    </div>
  );
}

/**
 * Admin-only trainer assignment for one batch.
 *
 * `POST /admin/batches/{batch_id}/assign-trainers` replaces the batch's active
 * trainer set with the submitted `trainer_ids`, so the dialog always submits the
 * complete desired set (no duplicate rows can be created client-side).
 */
function BatchTrainersDialog({ batch, onClose }: { batch: BatchRow; onClose: () => void }) {
  const trainersQuery = useQuery({
    queryKey: ["trainers"],
    queryFn: async () => (await apiClient.get("/admin/trainers")).data as TrainerRow[],
  });
  const trainers = trainersQuery.data || [];
  // Prefer the live trainer rows once loaded, so the header stays correct after a save.
  const activeNames = trainersQuery.isPending
    ? batch.trainer_names || []
    : trainers
        .filter((t) => deriveAssignedTrainerIds(trainers, batch.id).includes(t.id))
        .map((t) => t.full_name);

  return (
    <AdminModal title="Trainer Assignment" onClose={onClose}>
      <div className="rounded-lg border border-border bg-muted/40 p-3 space-y-1 text-sm">
        <div className="font-semibold">
          {batch.batch_name}{" "}
          <span className="font-mono text-xs text-muted-foreground">{batch.batch_code}</span>
        </div>
        <div className="text-xs text-muted-foreground">
          {batch.course_name} · {batch.start_date} {"\u2192"} {batch.end_date} · {batch.status} ·{" "}
          {batch.learner_count ?? 0} learners
        </div>
        <div className="text-xs text-muted-foreground">
          Currently assigned:{" "}
          {activeNames.length ? activeNames.join(", ") : "No trainers assigned"}
        </div>
      </div>

      {trainersQuery.isPending ? (
        <p className="text-sm text-muted-foreground">Loading trainers...</p>
      ) : trainersQuery.isError ? (
        <div className="space-y-2">
          <p className="text-sm text-red-700 dark:text-red-300">
            {extractApiError(trainersQuery.error, "Could not load trainers.")}
          </p>
          <button
            type="button"
            onClick={() => trainersQuery.refetch()}
            className="text-xs text-primary hover:underline"
          >
            Retry
          </button>
        </div>
      ) : trainers.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No trainers exist yet. Create a trainer from the Trainers page first.
        </p>
      ) : (
        <BatchTrainersForm key={batch.id} batch={batch} trainers={trainers} onClose={onClose} />
      )}
    </AdminModal>
  );
}

/**
 * One-time temporary-password dialog.
 *
 * The password only ever lives in React state for the lifetime of this dialog and
 * is discarded when it closes (no localStorage / sessionStorage / cookies).
 */
function TemporaryPasswordDialog({ data, onClose }: { data: RevealedPassword; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const password = data?.password ?? "";

  useEffect(() => {
    setCopied(false);
  }, [password]);

  if (!data) return null;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(data.password);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" role="dialog" aria-modal="true" aria-labelledby="temporary-password-title">
      <div className="w-full max-w-md space-y-4 rounded-xl border border-border bg-card p-5 shadow-xl">
        <h2 id="temporary-password-title" className="text-lg font-bold">{data.title}</h2>
        <p className="text-sm text-muted-foreground">
          Account: <span className="font-mono text-foreground">{data.account}</span>
        </p>
        <div className="rounded-lg border border-border bg-background p-3">
          <code className="block break-all font-mono text-sm">{data.password}</code>
        </div>
        <button
          type="button"
          onClick={copy}
          className="inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground"
        >
          {copied ? <Check size={16} /> : <Copy size={16} />}
          {copied ? "Copied" : "Copy password"}
        </button>
        <div className="flex items-start gap-2 rounded-lg bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-400">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          <span>
            This temporary password will not be shown again. Copy it now and share it with the user
            through a secure channel. They must change it at first login.
          </span>
        </div>
        <div className="flex justify-end">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-muted"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}


export function AdminCoursesPage() {
  const qc = useQueryClient();
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [msg, setMsg] = useState<Feedback | null>(null);
  const courses = useQuery({ queryKey: ["courses"], queryFn: async () => (await apiClient.get("/admin/courses")).data as any[] });
  const create = useMutation({
    mutationFn: async () => apiClient.post("/admin/courses", { course_code: code, course_name: name }),
    onSuccess: () => {
      setCode("");
      setName("");
      qc.invalidateQueries({ queryKey: ["courses"] });
    },
  });
  const toggle = useMutation({
    mutationFn: async (id: number) => apiClient.post(`/admin/courses/${id}/toggle-status`),
    onSuccess: () => {
      setMsg({ type: "success", message: "Course status updated." });
      qc.invalidateQueries({ queryKey: ["courses"] });
    },
    onError: (err: unknown) => setMsg({ type: "error", message: extractApiError(err, "Could not update course status.") }),
  });

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Course Management</h1>
      {msg && <div className={`p-3 rounded-lg bg-card border border-border text-sm ${msg.type === "error" ? "border-red-500/30 text-red-700 dark:text-red-300" : "border-emerald-500/30 text-emerald-700 dark:text-emerald-300"}`}>{msg.message}</div>}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
        className="flex flex-wrap gap-3 bg-card border border-border rounded-xl p-4"
      >
        <input required placeholder="Course Code (e.g. AI101)" value={code} onChange={(e) => setCode(e.target.value)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required placeholder="Course Name" value={name} onChange={(e) => setName(e.target.value)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm flex-1" />
        <button className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium">Add Course</button>
      </form>
      <div className="bg-card border border-border rounded-xl overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-muted/60 text-left">
            <tr><th className="p-3">Code</th><th className="p-3">Name</th><th className="p-3">Status</th><th className="p-3">Action</th></tr>
          </thead>
          <tbody className="divide-y divide-border">
            {(courses.data || []).map((c) => (
              <tr key={c.id}>
                <td className="p-3 font-mono text-xs">{c.course_code}</td>
                <td className="p-3">{c.course_name}</td>
                <td className="p-3">{c.is_active ? "Active" : "Inactive"}</td>
                <td className="p-3"><button onClick={() => toggle.mutate(c.id)} disabled={toggle.isPending} className={`text-xs ${toggle.isPending ? "text-muted-foreground" : "text-primary"} hover:underline disabled:opacity-50`}>{toggle.isPending ? "Toggling..." : "Toggle Status"}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function AdminBatchesPage() {
  const qc = useQueryClient();
  const [batchName, setBatchName] = useState("");
  const [courseId, setCourseId] = useState<number | "">("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [msg, setMsg] = useState<Feedback | null>(null);
  const [managingBatch, setManagingBatch] = useState<BatchRow | null>(null);

  const courses = useQuery({ queryKey: ["courses"], queryFn: async () => (await apiClient.get("/admin/courses")).data as any[] });
  const batches = useQuery({ queryKey: ["batches"], queryFn: async () => (await apiClient.get("/admin/batches")).data as BatchRow[] });
  const create = useMutation({
    mutationFn: async () => apiClient.post("/admin/batches", { batch_name: batchName, course_id: Number(courseId), start_date: startDate, end_date: endDate }),
    onSuccess: (res) => {
      setBatchName("");
      setMsg({ type: "success", message: `${res.data.batch_name} created. Assign trainers from the Actions column.` });
      qc.invalidateQueries({ queryKey: ["batches"] });
    },
    onError: (err: unknown) =>
      setMsg({ type: "error", message: extractApiError(err, "Could not create the batch.") }),
  });

  const batchRows = batches.data || [];

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Batch Management</h1>
      {msg && (
        <div
          className={`p-3 rounded-lg bg-card border text-sm ${
            msg.type === "success"
              ? "border-emerald-500/30 text-emerald-700 dark:text-emerald-300"
              : "border-red-500/30 text-red-700 dark:text-red-300"
          }`}
        >
          {msg.message}
        </div>
      )}
      {courses.isError && (
        <p className="text-xs text-red-700 dark:text-red-300">
          {extractApiError(courses.error, "Could not load courses.")}
        </p>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
        className="grid grid-cols-1 md:grid-cols-5 gap-3 bg-card border border-border rounded-xl p-4"
      >
        <input required placeholder="Batch Name" value={batchName} onChange={(e) => setBatchName(e.target.value)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <select required value={courseId} onChange={(e) => setCourseId(e.target.value ? Number(e.target.value) : "")} className="px-3 py-2 rounded-lg border border-border bg-background text-sm">
          <option value="">Select Course</option>
          {(courses.data || []).filter((c) => c.is_active).map((c) => <option key={c.id} value={c.id}>{c.course_name}</option>)}
        </select>
        <input required type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <button
          disabled={create.isPending}
          className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50"
        >
          {create.isPending ? "Creating..." : "Create Batch"}
        </button>
      </form>
      <div className="bg-card border border-border rounded-xl overflow-x-auto">
        {batches.isPending ? (
          <p className="p-6 text-sm text-muted-foreground">Loading batches...</p>
        ) : batches.isError ? (
          <div className="p-6 space-y-2">
            <p className="text-sm text-red-700 dark:text-red-300">
              {extractApiError(batches.error, "Could not load batches.")}
            </p>
            <button
              type="button"
              onClick={() => batches.refetch()}
              className="text-xs text-primary hover:underline"
            >
              Retry
            </button>
          </div>
        ) : batchRows.length === 0 ? (
          <p className="p-6 text-sm text-muted-foreground">
            No batches yet. Create one above to start assigning trainers.
          </p>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-muted/60 text-left">
              <tr><th className="p-3">Code</th><th className="p-3">Batch</th><th className="p-3">Course</th><th className="p-3">Dates</th><th className="p-3">Trainers</th><th className="p-3">Learners</th><th className="p-3">Status</th><th className="p-3">Actions</th></tr>
            </thead>
            <tbody className="divide-y divide-border">
              {batchRows.map((b) => (
                <tr key={b.id}>
                  <td className="p-3 font-mono text-xs">{b.batch_code}</td>
                  <td className="p-3 font-medium">{b.batch_name}</td>
                  <td className="p-3">{b.course_name}</td>
                  <td className="p-3 text-xs">{b.start_date} → {b.end_date}</td>
                  <td className="p-3 text-xs">
                    {b.trainer_names?.length
                      ? b.trainer_names.join(", ")
                      : <span className="text-muted-foreground">Unassigned</span>}
                  </td>
                  <td className="p-3">{b.learner_count}</td>
                  <td className="p-3 text-xs font-semibold">{b.status}</td>
                  <td className="p-3">
                    <button
                      type="button"
                      onClick={() => {
                        setMsg(null);
                        setManagingBatch(b);
                      }}
                      className="text-xs text-primary hover:underline"
                    >
                      Manage Trainers
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {managingBatch && (
        <BatchTrainersDialog
          batch={managingBatch}
          onClose={() => setManagingBatch(null)}
        />
      )}
    </div>
  );
}

export function AdminTrainersPage() {
  const qc = useQueryClient();
  const [form, setForm] = useState({ full_name: "", email: "", username: "", mobile_number: "", temporary_password: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [revealed, setRevealed] = useState<RevealedPassword>(null);

  const trainers = useQuery({ queryKey: ["trainers"], queryFn: async () => (await apiClient.get("/admin/trainers")).data as any[] });
  const create = useMutation({
    mutationFn: async () => apiClient.post("/admin/trainers", { ...form, temporary_password: form.temporary_password || undefined }),
    onSuccess: (res) => {
      setMsg("Trainer provisioned. Share the temporary password securely.");
      setRevealed({ title: "Trainer account created", account: res.data.username, password: res.data.temporary_password });
      setForm({ full_name: "", email: "", username: "", mobile_number: "", temporary_password: "" });
      qc.invalidateQueries({ queryKey: ["trainers"] });
    },
    onError: (err: unknown) => setMsg(extractApiError(err, "Provisioning failed.")),
  });
  const resetPassword = useMutation({
    mutationFn: async ({ id, password }: { id: number; username: string; password: string }) =>
      apiClient.post(`/admin/trainers/${id}/reset-password`, { temporary_password: password }),
    onSuccess: (res, vars) => {
      setMsg("Temporary password reset. Existing sessions were revoked.");
      setRevealed({ title: "Trainer password reset", account: vars.username, password: res.data.temporary_password });
      qc.invalidateQueries({ queryKey: ["trainers"] });
    },
    onError: (err: unknown) => setMsg(extractApiError(err, "Password reset failed.")),
  });
  const toggle = useMutation({
    mutationFn: async (id: number) => apiClient.post(`/admin/trainers/${id}/toggle-status`),
    onSuccess: () => {
      setMsg("Trainer status updated.");
      qc.invalidateQueries({ queryKey: ["trainers"] });
    },
    onError: (err: unknown) => setMsg(extractApiError(err, "Could not update trainer status.")),
  });

  const handleReset = (trainer: any) => {
    const password = window.prompt(
      `New temporary password for ${trainer.username} (min 8 chars, upper/lower/digit/symbol):`,
    );
    if (!password) return;
    resetPassword.mutate({ id: trainer.id, username: trainer.username, password });
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Trainer Management</h1>
      {msg && <div className="p-3 rounded-lg bg-card border border-border text-sm">{msg}</div>}
      <form onSubmit={(e) => { e.preventDefault(); create.mutate(); }} className="grid grid-cols-1 md:grid-cols-6 gap-3 bg-card border border-border rounded-xl p-4">
        <input required placeholder="Full Name" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required type="email" placeholder="Email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required placeholder="Username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required placeholder="Mobile" value={form.mobile_number} onChange={(e) => setForm({ ...form, mobile_number: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input type="password" placeholder="Temp Password (opt)" value={form.temporary_password} onChange={(e) => setForm({ ...form, temporary_password: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <button className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium">Add Trainer</button>
      </form>
      <div className="bg-card border border-border rounded-xl overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-muted/60 text-left">
            <tr><th className="p-3">Code</th><th className="p-3">Name</th><th className="p-3">Email</th><th className="p-3">Status</th><th className="p-3">Action</th></tr>
          </thead>
          <tbody className="divide-y divide-border">
            {(trainers.data || []).map((t) => (
              <tr key={t.id}>
                <td className="p-3 font-mono text-xs">{t.trainer_code}</td>
                <td className="p-3 font-medium">{t.full_name}</td>
                <td className="p-3 text-xs">{t.email}</td>
                <td className="p-3">{t.is_active ? "Active" : "Inactive"}</td>
                <td className="p-3 space-x-3 whitespace-nowrap">
                  <button onClick={() => toggle.mutate(t.id)} disabled={toggle.isPending} className={`text-xs ${toggle.isPending ? "text-muted-foreground" : "text-primary"} hover:underline disabled:opacity-50`}>{toggle.isPending ? "Toggling..." : "Toggle Status"}</button>
                  <button onClick={() => handleReset(t)} className="text-xs text-primary hover:underline">Reset Password</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <TemporaryPasswordDialog data={revealed} onClose={() => setRevealed(null)} />
    </div>
  );
}

export function AdminLearnersPage() {
  const qc = useQueryClient();
  const [form, setForm] = useState({ full_name: "", email: "", username: "", mobile_number: "", joining_date: "", batch_id: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [revealed, setRevealed] = useState<RevealedPassword>(null);
  const batches = useQuery({ queryKey: ["batches"], queryFn: async () => (await apiClient.get("/admin/batches")).data as any[] });
  const learners = useQuery({ queryKey: ["learners"], queryFn: async () => (await apiClient.get("/admin/learners")).data as any[] });
  const create = useMutation({
    mutationFn: async () => apiClient.post("/admin/learners", { ...form, batch_id: Number(form.batch_id) }),
    onSuccess: (res) => {
      setMsg("Learner registered. Share the temporary password securely.");
      setRevealed({ title: "Learner account created", account: res.data.username, password: res.data.temporary_password });
      setForm({ full_name: "", email: "", username: "", mobile_number: "", joining_date: "", batch_id: "" });
      qc.invalidateQueries({ queryKey: ["learners"] });
    },
    onError: (err: unknown) => setMsg(extractApiError(err, "Registration failed.")),
  });
  const resetPassword = useMutation({
    mutationFn: async ({ id, password }: { id: number; username: string; password: string }) =>
      apiClient.post(`/admin/learners/${id}/reset-password`, { temporary_password: password }),
    onSuccess: (res, vars) => {
      setMsg("Temporary password reset. Existing sessions were revoked.");
      setRevealed({ title: "Learner password reset", account: vars.username, password: res.data.temporary_password });
      qc.invalidateQueries({ queryKey: ["learners"] });
    },
    onError: (err: unknown) => setMsg(extractApiError(err, "Password reset failed.")),
  });
  const transfer = useMutation({
    mutationFn: async ({ learnerId, targetBatchId, effectiveDate }: any) =>
      apiClient.post(`/admin/learners/${learnerId}/transfer-batch`, { target_batch_id: targetBatchId, effective_date: effectiveDate }),
    onSuccess: (res) => {
      setMsg(res.data.message);
      qc.invalidateQueries({ queryKey: ["learners"] });
    },
    onError: (err: unknown) => setMsg(extractApiError(err, "Transfer failed.")),
  });

  const handleReset = (learner: any) => {
    const password = window.prompt(
      `New temporary password for ${learner.username} (min 8 chars, upper/lower/digit/symbol):`,
    );
    if (!password) return;
    resetPassword.mutate({ id: learner.id, username: learner.username, password });
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Learner Management</h1>
      {msg && <div className="p-3 rounded-lg bg-card border border-border text-sm">{msg}</div>}
      <form onSubmit={(e) => { e.preventDefault(); create.mutate(); }} className="grid grid-cols-1 md:grid-cols-7 gap-3 bg-card border border-border rounded-xl p-4">
        <input required placeholder="Full Name" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required type="email" placeholder="Email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required placeholder="Username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required placeholder="Mobile" value={form.mobile_number} onChange={(e) => setForm({ ...form, mobile_number: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required type="date" value={form.joining_date} onChange={(e) => setForm({ ...form, joining_date: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <select required value={form.batch_id} onChange={(e) => setForm({ ...form, batch_id: e.target.value })} className="px-3 py-2 rounded-lg border border-border bg-background text-sm">
          <option value="">Batch *</option>
          {(batches.data || []).filter((b) => b.status === "ACTIVE").map((b) => <option key={b.id} value={b.id}>{b.batch_name}</option>)}
        </select>
        <button className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium">Register</button>
      </form>
      <div className="bg-card border border-border rounded-xl overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-muted/60 text-left">
            <tr><th className="p-3">Code</th><th className="p-3">Name</th><th className="p-3">Active Batch</th><th className="p-3">Course</th><th className="p-3">Status</th><th className="p-3">Actions</th></tr>
          </thead>
          <tbody className="divide-y divide-border">
            {(learners.data || []).map((l) => (
              <tr key={l.id}>
                <td className="p-3 font-mono text-xs">{l.learner_code}</td>
                <td className="p-3 font-medium">{l.full_name}</td>
                <td className="p-3 text-xs">{l.active_batch_name}</td>
                <td className="p-3 text-xs">{l.active_course_name}</td>
                <td className="p-3">{l.is_active ? "Active" : "Inactive"}</td>
                <td className="p-3 space-x-3 whitespace-nowrap">
                  <button
                    onClick={() => {
                      const bid = window.prompt("Target Batch ID:");
                      const eff = window.prompt("Effective Date (YYYY-MM-DD):", new Date().toISOString().slice(0, 10));
                      if (bid && eff) transfer.mutate({ learnerId: l.id, targetBatchId: Number(bid), effectiveDate: eff });
                    }}
                    className="text-xs text-primary hover:underline"
                  >
                    Transfer Batch
                  </button>
                  <button onClick={() => handleReset(l)} className="text-xs text-primary hover:underline">Reset Password</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <TemporaryPasswordDialog data={revealed} onClose={() => setRevealed(null)} />
    </div>
  );
}

export function AdminHolidaysPage() {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [holidayDate, setHolidayDate] = useState("");
  const [scope, setScope] = useState<"ACADEMY" | "BATCH">("ACADEMY");
  const [batchId, setBatchId] = useState("");
  const [msg, setMsg] = useState<Feedback | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const holidays = useQuery({ queryKey: ["holidays"], queryFn: async () => (await apiClient.get("/holidays")).data as any[] });
  const batches = useQuery({ queryKey: ["batches"], queryFn: async () => (await apiClient.get("/admin/batches")).data as any[] });

  const create = useMutation({
    mutationFn: async (confirmed: boolean) =>
      apiClient.post("/holidays", { name, holiday_date: holidayDate, scope, batch_id: scope === "BATCH" ? Number(batchId) : null, confirmed }),
    onSuccess: () => {
      setMsg({ type: "success", message: `${name.trim() || "Holiday"} added to the holiday calendar.` });
      setName("");
      setHolidayDate("");
      qc.invalidateQueries({ queryKey: ["holidays"] });
    },
    onError: (err: unknown) =>
      setMsg({ type: "error", message: extractApiError(err, "Could not create the holiday.") }),
  });

  /** Shape of POST /holidays/preview-impact; treated as a defensive read, not a contract. */
  type HolidayImpact = {
    affected_attendance_count?: number;
    affected_leave_count?: number;
    requires_confirmation?: boolean;
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (previewing || create.isPending) return;
    // The preview endpoint does not validate batch_id, so a batch-scoped preview
    // without one would report academy-wide counts.
    if (scope === "BATCH" && !batchId) {
      setMsg({ type: "error", message: "Select a batch before checking the holiday impact." });
      return;
    }

    setMsg(null);
    setPreviewing(true);
    try {
      const impact = (await apiClient.post("/holidays/preview-impact", null, {
        params: { holiday_date: holidayDate, scope, batch_id: scope === "BATCH" ? Number(batchId) : undefined },
      })).data as HolidayImpact | undefined;

      const asCount = (value: unknown) =>
        typeof value === "number" && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
      const attendanceCount = asCount(impact?.affected_attendance_count);
      const leaveCount = asCount(impact?.affected_leave_count);

      if (impact?.requires_confirmation ?? (attendanceCount > 0 || leaveCount > 0)) {
        if (!window.confirm(`Warning: ${attendanceCount} attendance and ${leaveCount} leave records will be affected. Continue?`)) {
          return;
        }
      }
      create.mutate(true);
    } catch (err: unknown) {
      setMsg({ type: "error", message: extractApiError(err, "Could not check the holiday impact. Please try again.") });
    } finally {
      setPreviewing(false);
    }
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Holiday Management</h1>
      {msg && (
        <div
          className={`p-3 rounded-lg bg-card border text-sm ${
            msg.type === "success"
              ? "border-emerald-500/30 text-emerald-700 dark:text-emerald-300"
              : "border-red-500/30 text-red-700 dark:text-red-300"
          }`}
        >
          {msg.message}
        </div>
      )}
      <form onSubmit={handleCreate} className="grid grid-cols-1 md:grid-cols-5 gap-3 bg-card border border-border rounded-xl p-4">
        <input required placeholder="Holiday Name" value={name} onChange={(e) => setName(e.target.value)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <input required type="date" value={holidayDate} onChange={(e) => setHolidayDate(e.target.value)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm" />
        <select value={scope} onChange={(e) => setScope(e.target.value as any)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm">
          <option value="ACADEMY">Academy-Wide</option>
          <option value="BATCH">Batch-Specific</option>
        </select>
        {scope === "BATCH" && (
          <select required value={batchId} onChange={(e) => setBatchId(e.target.value)} className="px-3 py-2 rounded-lg border border-border bg-background text-sm">
            <option value="">Select Batch</option>
            {(batches.data || []).map((b) => <option key={b.id} value={b.id}>{b.batch_name}</option>)}
          </select>
        )}
        <button
          disabled={previewing || create.isPending}
          className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50"
        >
          {previewing ? "Checking impact..." : create.isPending ? "Adding..." : "Add Holiday"}
        </button>
      </form>
      <div className="bg-card border border-border rounded-xl overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-muted/60 text-left">
            <tr><th className="p-3">Date</th><th className="p-3">Name</th><th className="p-3">Scope</th><th className="p-3">Batch</th></tr>
          </thead>
          <tbody className="divide-y divide-border">
            {(holidays.data || []).map((h) => (
              <tr key={h.id}>
                <td className="p-3 font-mono text-xs">{h.holiday_date}</td>
                <td className="p-3 font-medium">{h.name}</td>
                <td className="p-3 text-xs">{h.scope}</td>
                <td className="p-3 text-xs">{h.batch_name || "All Batches"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function AdminSettingsPage() {
  const qc = useQueryClient();
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const settingsQuery = useQuery({
    queryKey: ["system-settings"],
    queryFn: async () => (await apiClient.get("/admin/settings")).data,
  });
  const [draft, setDraft] = useState<any>(null);
  const current = draft || settingsQuery.data;

  const save = useMutation({
    mutationFn: async () => apiClient.put("/admin/settings", current),
    onSuccess: () => {
      setSaveError(null);
      setSavedMsg("System settings saved.");
      qc.invalidateQueries({ queryKey: ["system-settings"] });
    },
    onError: (err: unknown) => {
      setSavedMsg(null);
      setSaveError(extractApiError(err, "Could not save system settings."));
    },
  });

  if (!current) return <div className="text-sm text-muted-foreground">Loading settings...</div>;

  return (
    <div className="max-w-2xl space-y-6">
      <h1 className="text-2xl font-bold">System Settings</h1>
      {savedMsg && <div className="p-3 rounded-lg bg-emerald-500/10 text-emerald-600 text-sm">{savedMsg}</div>}
      {saveError && <div className="p-3 rounded-lg bg-red-500/10 border border-red-500/30 text-red-600 dark:text-red-400 text-sm">{saveError}</div>}
      <div className="bg-card border border-border rounded-xl p-5 space-y-4">
        <div>
          <label className="block text-sm font-medium mb-1">Leave Approval Authority</label>
          <select
            value={current.leave_approval_authority}
            onChange={(e) => setDraft({ ...current, leave_approval_authority: e.target.value })}
            className="w-full px-3 py-2 rounded-lg border border-border bg-background text-sm"
          >
            <option value="TRAINER_ENABLED">Trainer & Admin Enabled</option>
            <option value="ADMIN_ONLY">Admin Only</option>
          </select>
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">Past-Date Leave Limit (days; 0 = disallow)</label>
          <input
            type="number"
            value={current.past_leave_max_days}
            onChange={(e) => setDraft({ ...current, past_leave_max_days: Number(e.target.value) })}
            className="w-full px-3 py-2 rounded-lg border border-border bg-background text-sm"
          />
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">Trainer Attendance Correction Window (days)</label>
          <input
            type="number"
            value={current.trainer_correction_days}
            onChange={(e) => setDraft({ ...current, trainer_correction_days: Number(e.target.value) })}
            className="w-full px-3 py-2 rounded-lg border border-border bg-background text-sm"
          />
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">Pending Leave Reminder Delay (hours)</label>
          <input
            type="number"
            value={current.pending_leave_reminder_hours}
            onChange={(e) => setDraft({ ...current, pending_leave_reminder_hours: Number(e.target.value) })}
            className="w-full px-3 py-2 rounded-lg border border-border bg-background text-sm"
          />
        </div>
        <button
          onClick={() => save.mutate()}
          disabled={save.isPending}
          className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50"
        >
          {save.isPending ? "Saving..." : "Save Settings"}
        </button>
      </div>
    </div>
  );
}
