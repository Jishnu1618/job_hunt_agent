import type { HealthResponse, InboxReviewItem, JobListItem, TaskItem, TaskStatus } from "../types";

interface TodayViewProps {
  health: HealthResponse | null;
  jobs: JobListItem[];
  tasks: TaskItem[];
  inboxPending: InboxReviewItem[];
  onNavigate: (tab: "today" | "jobs" | "applications" | "inbox") => void;
  onUpdateTask: (taskId: number, status: TaskStatus) => Promise<void>;
  busy: boolean;
}

export function TodayView({
  health,
  jobs,
  tasks,
  inboxPending,
  onNavigate,
  onUpdateTask,
  busy,
}: TodayViewProps) {
  const highFitJobs = [...jobs]
    .filter((j) => j.triage_status === "NEW" || j.triage_status === "SHORTLISTED")
    .sort((a, b) => (b.latest_score?.score ?? -1) - (a.latest_score?.score ?? -1))
    .slice(0, 6);

  return (
    <div className="space-y-6">
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Active Queue
          </div>
          <div className="mt-1 text-2xl font-semibold text-slate-900">
            {jobs.filter((j) => j.triage_status === "NEW" || j.triage_status === "SHORTLISTED").length}
          </div>
          <button
            type="button"
            onClick={() => onNavigate("jobs")}
            className="mt-2 text-xs font-medium text-blue-700 hover:underline"
          >
            Review jobs →
          </button>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Open Tasks / Deadlines
          </div>
          <div className="mt-1 text-2xl font-semibold text-slate-900">{tasks.length}</div>
          <div className="mt-2 text-xs text-slate-500">
            {tasks[0]?.due_at
              ? `Next due: ${new Date(tasks[0].due_at).toLocaleString()}`
              : "No dated deadlines"}
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Inbox Review Queue
          </div>
          <div className="mt-1 text-2xl font-semibold text-slate-900">{inboxPending.length}</div>
          <button
            type="button"
            onClick={() => onNavigate("inbox")}
            className="mt-2 text-xs font-medium text-blue-700 hover:underline"
          >
            Review proposals →
          </button>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Local Readiness
          </div>
          {health ? (
            <ul className="mt-2 space-y-1 text-xs text-slate-700">
              <li>Database: {health.database_ready ? "Ready" : "Not migrated"}</li>
              <li>Profile: {health.profile_ready ? "Configured" : "Not found"}</li>
              <li>Scoring: {health.scoring_ready ? "Ready" : "Missing scoring.yaml"}</li>
              <li>Form Auto: {health.config.enable_form_assistant ? "Enabled" : "Manual mode"}</li>
            </ul>
          ) : (
            <div className="mt-2 text-xs text-slate-500">Checking backend…</div>
          )}
        </div>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="rounded-lg border border-slate-200 bg-white p-5">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-base font-semibold text-slate-900">Top Active Roles</h2>
            <button
              type="button"
              onClick={() => onNavigate("jobs")}
              className="text-xs font-medium text-blue-700 hover:underline"
            >
              View all
            </button>
          </div>
          {highFitJobs.length === 0 ? (
            <p className="text-sm text-slate-500">
              No active NEW or SHORTLISTED jobs yet. Import a job or run CLI discovery.
            </p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {highFitJobs.map((job) => (
                <li key={job.id} className="flex items-center justify-between gap-3 py-2.5">
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium text-slate-900">
                      {job.title} <span className="text-slate-500">@ {job.company}</span>
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                      <span>{job.location ?? "Unspecified"}</span>
                      <span>•</span>
                      <span>{job.triage_status}</span>
                      {job.latest_score && (
                        <>
                          <span>•</span>
                          <span>{job.latest_score.eligibility}</span>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="shrink-0 rounded-md bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-800">
                    {job.latest_score ? `${job.latest_score.score}/100` : "Unranked"}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="rounded-lg border border-slate-200 bg-white p-5">
          <h2 className="mb-3 text-base font-semibold text-slate-900">Urgent Deadlines & Tasks</h2>
          {tasks.length === 0 ? (
            <p className="text-sm text-slate-500">No open deadlines or follow-up tasks.</p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {tasks.map((task) => (
                <li key={task.id} className="flex items-start justify-between gap-3 py-2.5">
                  <div className="min-w-0">
                    <div className="text-sm font-medium text-slate-900">{task.title}</div>
                    <div className="mt-0.5 text-xs text-slate-500">
                      Type: {task.task_type}
                      {task.due_at
                        ? ` • Due ${new Date(task.due_at).toLocaleString()}${task.timezone ? ` (${task.timezone})` : ""}`
                        : " • Date unspecified"}
                    </div>
                  </div>
                  <div className="flex shrink-0 gap-1.5">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void onUpdateTask(task.id, "DONE")}
                      className="rounded border border-emerald-200 bg-emerald-50 px-2 py-1 text-xs font-medium text-emerald-800 hover:bg-emerald-100 disabled:opacity-50"
                    >
                      Done
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void onUpdateTask(task.id, "DISMISSED")}
                      className="rounded border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-100 disabled:opacity-50"
                    >
                      Dismiss
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
