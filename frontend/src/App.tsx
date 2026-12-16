import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { ApplicationsView } from "./components/ApplicationsView";
import { InboxReviewView } from "./components/InboxReviewView";
import { JobsView } from "./components/JobsView";
import { TodayView } from "./components/TodayView";
import type {
  ApplicationItem,
  HealthResponse,
  InboxReviewItem,
  JobDetail,
  JobListItem,
  ResumeOption,
  TaskItem,
  TaskStatus,
  TriageStatus,
} from "./types";

type TabId = "today" | "jobs" | "applications" | "inbox";

export function App() {
  const [activeTab, setActiveTab] = useState<TabId>("today");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [jobs, setJobs] = useState<JobListItem[]>([]);
  const [selectedJob, setSelectedJob] = useState<JobDetail | null>(null);
  const [resumes, setResumes] = useState<ResumeOption[]>([]);
  const [applications, setApplications] = useState<ApplicationItem[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [inboxFilter, setInboxFilter] = useState("PENDING");
  const [inboxItems, setInboxItems] = useState<InboxReviewItem[]>([]);

  const refreshAll = useCallback(async () => {
    setError(null);
    try {
      const [h, j, r, a, t, inbox] = await Promise.all([
        api.getHealth(),
        api.listJobs(),
        api.listResumes(),
        api.listApplications(),
        api.listTasks(true),
        api.listInboxReview(inboxFilter),
      ]);
      setHealth(h);
      setJobs(j);
      setResumes(r);
      setApplications(a);
      setTasks(t);
      setInboxItems(inbox);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard data");
    } finally {
      setLoading(false);
    }
  }, [inboxFilter]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  async function runAction(fn: () => Promise<void>, successMessage?: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await fn();
      await refreshAll();
      if (successMessage) setNotice(successMessage);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <div>
            <h1 className="text-lg font-semibold text-slate-900">HITL Job Engine</h1>
            <p className="text-xs text-slate-500">
              Local-first workspace • Human review required for all submissions and email changes
            </p>
          </div>
          <nav className="flex flex-wrap items-center gap-1.5">
            {(
              [
                ["today", "Today"],
                ["jobs", `Jobs (${jobs.length})`],
                ["applications", `Applications (${applications.length})`],
                ["inbox", `Inbox Review (${inboxFilter === "PENDING" ? inboxItems.length : "…"})`],
              ] as [TabId, string][]
            ).map(([tab, label]) => (
              <button
                key={tab}
                type="button"
                onClick={() => setActiveTab(tab)}
                className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                  activeTab === tab
                    ? "bg-slate-900 text-white"
                    : "text-slate-700 hover:bg-slate-100"
                }`}
              >
                {label}
              </button>
            ))}
            <button
              type="button"
              disabled={busy}
              onClick={() => void refreshAll()}
              className="ml-2 rounded-md border border-slate-300 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              Refresh
            </button>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-4 px-4 py-6 sm:px-6">
        {error && (
          <div className="flex items-center justify-between rounded-md border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-800">
            <span>{error}</span>
            <button
              type="button"
              onClick={() => setError(null)}
              className="text-xs font-medium underline"
            >
              Dismiss
            </button>
          </div>
        )}

        {notice && (
          <div className="flex items-center justify-between rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-800">
            <span>{notice}</span>
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="text-xs font-medium underline"
            >
              Dismiss
            </button>
          </div>
        )}

        {loading ? (
          <div className="rounded-lg border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
            Loading local workspace…
          </div>
        ) : activeTab === "today" ? (
          <TodayView
            health={health}
            jobs={jobs}
            tasks={tasks}
            inboxPending={inboxFilter === "PENDING" ? inboxItems : []}
            onNavigate={setActiveTab}
            onUpdateTask={(taskId: number, status: TaskStatus) =>
              runAction(async () => {
                await api.updateTaskStatus(taskId, status);
              }, "Task updated.")
            }
            busy={busy}
          />
        ) : activeTab === "jobs" ? (
          <JobsView
            jobs={jobs}
            resumes={resumes}
            selectedJob={selectedJob}
            onSelectJob={async (jobId: number) => {
              setError(null);
              try {
                const detail = await api.getJob(jobId);
                setSelectedJob(detail);
              } catch (err) {
                setError(err instanceof Error ? err.message : "Failed to load job details");
              }
            }}
            onTriage={(jobId: number, status: TriageStatus) =>
              runAction(async () => {
                await api.updateJobTriage(jobId, status);
                if (selectedJob?.id === jobId) {
                  setSelectedJob(await api.getJob(jobId));
                }
              }, `Job #${jobId} marked ${status} (preparation only).`)
            }
            onRankAll={() =>
              runAction(async () => {
                const res = await api.rankJobs();
                setNotice(`Ranked ${res.ranked_count} active jobs (${res.cache_hits} cached).`);
              })
            }
            onImportJob={(payload) =>
              runAction(async () => {
                const created = await api.importJob(payload);
                setSelectedJob(await api.getJob(created.id));
              }, "Job imported.")
            }
            onRecordApplication={(payload) =>
              runAction(async () => {
                const res = await api.createApplication(payload);
                const warn = res.warnings.length ? ` Warning: ${res.warnings.join(" ")}` : "";
                setNotice(`Recorded confirmed application #${res.application_id}.${warn}`);
              })
            }
            busy={busy}
          />
        ) : activeTab === "applications" ? (
          <ApplicationsView
            applications={applications}
            onAddEvent={(appId, payload) =>
              runAction(async () => {
                await api.addApplicationEvent(appId, payload);
              }, "Application event recorded.")
            }
            busy={busy}
          />
        ) : (
          <InboxReviewView
            items={inboxItems}
            applications={applications}
            reviewFilter={inboxFilter}
            onChangeFilter={setInboxFilter}
            onResolve={(emailId, payload) =>
              runAction(async () => {
                const res = await api.resolveInboxItem(emailId, payload);
                const warn = res.warnings.length ? ` (${res.warnings.join(" ")})` : "";
                setNotice(`Inbox item #${emailId} ${res.review_state.toLowerCase()}.${warn}`);
              })
            }
            busy={busy}
          />
        )}
      </main>
    </div>
  );
}

export default App;
