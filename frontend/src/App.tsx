import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { ApplicationsView } from "./components/ApplicationsView";
import { DiscoverView } from "./components/DiscoverView";
import { EmailDraftsView } from "./components/EmailDraftsView";
import { InboxReviewView } from "./components/InboxReviewView";
import { JobsView } from "./components/JobsView";
import { ProfileView } from "./components/ProfileView";
import { ReviewQueueView } from "./components/ReviewQueueView";
import { SourcesView } from "./components/SourcesView";
import { ToastStack, type ToastMessage } from "./components/ToastStack";
import { TodayView } from "./components/TodayView";
import type {
  ApplicationAttemptItem,
  ApplicationItem,
  ApplicationWorkerStatus,
  DiscoveryStatusResponse,
  EmailDraftItem,
  GmailOAuthStatus,
  HealthResponse,
  InboxReviewItem,
  JobDetail,
  JobListItem,
  LocalIdentityConfig,
  ProfileOverviewResponse,
  QaBankItem,
  ResumeOption,
  SourcesResponse,
  TaskItem,
  TaskStatus,
  TriageStatus,
} from "./types";

type TabId =
  | "today"
  | "jobs"
  | "queue"
  | "discover"
  | "sources"
  | "profile"
  | "email"
  | "applications"
  | "inbox";

export function App() {
  const [activeTab, setActiveTab] = useState<TabId>("jobs");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const toastIdRef = useRef(1);

  const pushToast = useCallback((kind: ToastMessage["kind"], text: string) => {
    const id = toastIdRef.current++;
    setToasts((prev) => [...prev.slice(-3), { id, kind, text }]);
  }, []);

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [jobs, setJobs] = useState<JobListItem[]>([]);
  const [selectedJob, setSelectedJob] = useState<JobDetail | null>(null);
  const [resumes, setResumes] = useState<ResumeOption[]>([]);
  const [sourcesData, setSourcesData] = useState<SourcesResponse | null>(null);
  const [discoveryStatus, setDiscoveryStatus] = useState<DiscoveryStatusResponse | null>(null);
  const [profileOverview, setProfileOverview] = useState<ProfileOverviewResponse | null>(null);
  const [applications, setApplications] = useState<ApplicationItem[]>([]);
  const [attempts, setAttempts] = useState<ApplicationAttemptItem[]>([]);
  const [appWorker, setAppWorker] = useState<ApplicationWorkerStatus | null>(null);
  const [localIdentity, setLocalIdentity] = useState<LocalIdentityConfig | null>(null);
  const [qaBank, setQaBank] = useState<QaBankItem[]>([]);
  const [emailDrafts, setEmailDrafts] = useState<EmailDraftItem[]>([]);
  const [gmailStatus, setGmailStatus] = useState<GmailOAuthStatus | null>(null);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [inboxFilter, setInboxFilter] = useState("PENDING");
  const [inboxItems, setInboxItems] = useState<InboxReviewItem[]>([]);

  const refreshAll = useCallback(async () => {
    try {
      const [h, j, r, src, disc, prof, a, atts, aw, ident, qas, drafts, gStatus, t, inbox] =
        await Promise.all([
          api.getHealth(),
          api.listJobs(),
          api.listResumes(),
          api.listSources(),
          api.getDiscoveryStatus(),
          api.getProfileOverview(),
          api.listApplications(),
          api.listAttempts(),
          api.getApplicationWorkerStatus(),
          api.getLocalIdentity(),
          api.listQaBank(),
          api.listEmailDrafts(),
          api.getGmailOAuthStatus(),
          api.listTasks(true),
          api.listInboxReview(inboxFilter),
        ]);
      setHealth(h);
      setJobs(j);
      setResumes(r);
      setSourcesData(src);
      setDiscoveryStatus(disc);
      setProfileOverview(prof);
      setApplications(a);
      setAttempts(atts);
      setAppWorker(aw);
      setLocalIdentity(ident);
      setQaBank(qas);
      setEmailDrafts(drafts);
      setGmailStatus(gStatus);
      setTasks(t);
      setInboxItems(inbox);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Failed to load dashboard data");
    } finally {
      setLoading(false);
    }
  }, [inboxFilter, pushToast]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  // Simple 2-second polling while a local discovery run is active (§10.2).
  useEffect(() => {
    if (!discoveryStatus?.worker.active) return undefined;
    const timer = window.setInterval(() => {
      void api.getDiscoveryStatus().then(setDiscoveryStatus).catch(() => {});
    }, 2000);
    return () => window.clearInterval(timer);
  }, [discoveryStatus?.worker.active]);

  useEffect(() => {
    if (!appWorker?.active) return undefined;
    const timer = window.setInterval(() => {
      void Promise.all([api.getApplicationWorkerStatus(), api.listAttempts()])
        .then(([w, list]) => {
          setAppWorker(w);
          setAttempts(list);
        })
        .catch(() => {});
    }, 2000);
    return () => window.clearInterval(timer);
  }, [appWorker?.active]);

  async function runAction(fn: () => Promise<void>, successMessage?: string) {
    setBusy(true);
    try {
      await fn();
      await refreshAll();
      if (successMessage) pushToast("success", successMessage);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleExport(fmt: "csv" | "json", opts: { queueState?: string; highFit?: boolean }) {
    const content = await api.exportJobs(fmt, opts);
    const blob = new Blob([content], {
      type: fmt === "json" ? "application/json" : "text/csv;charset=utf-8",
    });
    const blobUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = blobUrl;
    a.download = `jobs_export.${fmt}`;
    a.click();
    URL.revokeObjectURL(blobUrl);
    pushToast("success", `Exported jobs_export.${fmt}.`);
  }

  const needsLinkCount = jobs.filter((j) => j.queue_state === "needs_link").length;

  return (
    <div className="min-h-screen bg-[#fafafa] text-slate-900">
      <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-semibold tracking-tight text-slate-900">
                  Job Intelligence Engine
                </h1>
                {health && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600 tabular-nums">
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        health.database_ready ? "bg-emerald-500" : "bg-amber-500"
                      }`}
                    />
                    {health.config.enable_form_assistant ? "HITL Agent Ready" : "Discovery Mode"}
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-500">
                Local-first privacy • Human Hard Stops on source approval, screening drafts &amp; submit
              </p>
            </div>
          </div>
          <nav className="flex flex-wrap items-center gap-1 rounded-lg border border-slate-200/80 bg-slate-100/70 p-1">
            {(
              [
                ["jobs", `Ranked Jobs (${jobs.length})`],
                ["queue", `Needs Link (${needsLinkCount})`],
                ["discover", discoveryStatus?.worker.active ? "Discover • Live" : "Discover"],
                ["sources", `Sources (${sourcesData?.sources.length ?? 0})`],
                ["profile", "Profile"],
                ["email", `Email Drafts (${emailDrafts.length})`],
                ["today", "Today"],
                [
                  "applications",
                  `Applications (${applications.length}${attempts.length ? ` • ${attempts.length}` : ""})`,
                ],
                ["inbox", "Inbox"],
              ] as [TabId, string][]
            ).map(([tab, label]) => (
              <button
                key={tab}
                type="button"
                onClick={() => setActiveTab(tab)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium tabular-nums ${
                  activeTab === tab
                    ? "bg-white text-slate-900 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {label}
              </button>
            ))}
            <button
              type="button"
              disabled={busy}
              onClick={() => void refreshAll()}
              className="ml-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              Refresh
            </button>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-4 px-4 py-6 sm:px-6">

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
              try {
                setSelectedJob(await api.getJob(jobId));
              } catch (err) {
                pushToast("error", err instanceof Error ? err.message : "Failed to load job details");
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
            onSplitDuplicate={(jobId: number) =>
              runAction(async () => {
                await api.splitDuplicate(jobId);
                if (selectedJob?.id === jobId) {
                  setSelectedJob(await api.getJob(jobId));
                }
              }, `Cleared duplicate flag on job #${jobId}.`)
            }
            onExport={handleExport}
            onRankAll={() =>
              runAction(async () => {
                const res = await api.rankJobs();
                pushToast("success", `Ranked ${res.ranked_count} active jobs (${res.cache_hits} cached).`);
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
                pushToast("success", `Recorded confirmed application #${res.application_id}.${warn}`);
              })
            }
            onPrepareAttempt={(payload) =>
              runAction(async () => {
                const att = await api.prepareAttempt(payload);
                setActiveTab("applications");
                pushToast(
                  "success",
                  `Prepared HITL Attempt #${att.id} (Hard Stop 1 passed). Launch Prefill in Applications.`,
                );
              })
            }
            busy={busy}
          />
        ) : activeTab === "queue" ? (
          <ReviewQueueView
            jobs={jobs}
            onAttachLink={(jobId, url) =>
              runAction(async () => {
                await api.patchJob(jobId, { direct_job_url: url });
              }, `Attached link to job #${jobId}.`)
            }
            onUpdateQueue={(jobId, queueState) =>
              runAction(async () => {
                await api.patchJob(jobId, { queue_state: queueState });
              }, `Updated queue state for job #${jobId}.`)
            }
            onRankAll={() =>
              runAction(async () => {
                const res = await api.rankJobs();
                pushToast("success", `Ranked ${res.ranked_count} active jobs.`);
              })
            }
            busy={busy}
          />
        ) : activeTab === "discover" ? (
          <DiscoverView
            status={discoveryStatus}
            sources={sourcesData?.sources ?? []}
            onStartRun={(sourceId) =>
              runAction(async () => {
                await api.startDiscoveryRun(sourceId);
              }, "Discovery started.")
            }
            onCancelRun={() =>
              runAction(async () => {
                await api.cancelDiscovery();
              }, "Cancellation requested.")
            }
            onIntakeUrls={(urlsText) =>
              runAction(async () => {
                const res = await api.intakeUrls(urlsText);
                pushToast(
                  "success",
                  `URLs processed: ${res.jobs_created_or_updated} jobs, ${res.saved_source_reviews} source reviews, ${res.restricted_count} restricted.`,
                );
              })
            }
            onIntakePost={(payload) =>
              runAction(async () => {
                const res = await api.intakeHiringPost(payload);
                pushToast("success", `Saved hiring post (job #${res.job_id}, queue=${res.queue_state}).`);
              })
            }
            busy={busy}
          />
        ) : activeTab === "sources" ? (
          <SourcesView
            data={sourcesData}
            onSaveSource={(source) =>
              runAction(async () => {
                await api.saveSource(source);
              }, `Saved source '${source.id}' to config/sources.yaml.`)
            }
            onPatchSource={(sourceId, patch) =>
              runAction(async () => {
                await api.patchSource(sourceId, patch);
              }, `Updated source '${sourceId}'.`)
            }
            busy={busy}
          />
        ) : activeTab === "profile" ? (
          <ProfileView
            overview={profileOverview}
            localIdentity={localIdentity}
            qaBank={qaBank}
            onImport={(payload) =>
              runAction(async () => {
                const res = await api.importProfile(payload);
                const warn = res.warning ? ` Warning: ${res.warning}` : "";
                pushToast(
                  "success",
                  `Imported source #${res.source_id} (${res.proposed_count} claims proposed, ${res.conflicting_count} conflicts).${warn}`,
                );
              })
            }
            onReview={(payload) =>
              runAction(async () => {
                const res = await api.reviewProfileEvidence(payload);
                pushToast("success", `Updated evidence: approved=${res.approved}, rejected=${res.rejected}.`);
              })
            }
            onBuildSnapshot={(prefs) =>
              runAction(async () => {
                const res = await api.buildProfileSnapshot(prefs);
                pushToast(
                  "success",
                  `Built verified snapshot v${res.version_number} (${res.master_verified_skills.length} skills).`,
                );
              })
            }
            onDeleteSource={(sourceId) =>
              runAction(async () => {
                const res = await api.deleteProfileSource(sourceId);
                pushToast(
                  "success",
                  `Deleted source #${res.source_id} (invalidated ${res.invalidated_scores} cached scores).`,
                );
              })
            }
            onUpdateIdentity={(payload) =>
              runAction(async () => {
                await api.patchLocalIdentity(payload);
              }, "Saved local private identity.")
            }
            onUpsertQa={(payload) =>
              runAction(async () => {
                await api.upsertQaBank(payload);
              }, "Saved Q&A entry.")
            }
            onDeleteQa={(entryId) =>
              runAction(async () => {
                await api.deleteQaBank(entryId);
              }, "Deleted Q&A entry.")
            }
            busy={busy}
          />
        ) : activeTab === "applications" ? (
          <ApplicationsView
            applications={applications}
            attempts={attempts}
            appWorker={appWorker}
            onRunAttempt={(attemptId) =>
              runAction(async () => {
                await api.runAttempt(attemptId, false);
              }, `Started HITL application session for attempt #${attemptId}.`)
            }
            onApproveFields={(attemptId, decisions) =>
              runAction(async () => {
                await api.approveAttemptFields(attemptId, decisions);
              }, `Saved field approvals for attempt #${attemptId}.`)
            }
            onConfirmAttemptSubmitted={(attemptId) =>
              runAction(async () => {
                const res = await api.confirmAttemptSubmitted(attemptId, true);
                pushToast("success", `Confirmed submitted application #${res.application_id}.`);
              })
            }
            onAbortAttempt={(attemptId) =>
              runAction(async () => {
                await api.abortAttempt(attemptId);
              }, `Aborted attempt #${attemptId}.`)
            }
            onAddEvent={(appId, payload) =>
              runAction(async () => {
                await api.addApplicationEvent(appId, payload);
              }, "Application event recorded.")
            }
            busy={busy}
          />
        ) : activeTab === "email" ? (
          <EmailDraftsView
            drafts={emailDrafts}
            gmailStatus={gmailStatus}
            jobs={jobs}
            resumes={resumes}
            onGenerateDraft={(payload) =>
              runAction(async () => {
                const res = await api.generateEmailDraft(payload);
                pushToast(
                  "success",
                  res.status === "saved_to_gmail"
                    ? `Draft #${res.id} saved to Gmail Drafts (${res.gmail_draft_id}).`
                    : `Draft #${res.id} generated (${res.generation_source}).`,
                );
              })
            }
            onPatchDraft={(draftId, payload) =>
              runAction(async () => {
                await api.patchEmailDraft(draftId, payload);
              }, `Saved changes to Draft #${draftId}.`)
            }
            onSaveToGmail={(draftId) =>
              runAction(async () => {
                const res = await api.saveEmailDraftToGmail(draftId);
                pushToast("success", `Saved to Gmail Drafts (id=${res.gmail_draft_id}).`);
              })
            }
            onDeleteDraft={(draftId) =>
              runAction(async () => {
                await api.deleteEmailDraft(draftId);
              }, `Deleted Draft #${draftId}.`)
            }
            onSaveGmailClient={(payload) =>
              runAction(async () => {
                await api.saveGmailOAuthClient(payload);
              }, "Saved Google OAuth Client locally.")
            }
            onConnectGmail={() =>
              runAction(async () => {
                const { auth_url } = await api.startGmailOAuth();
                window.open(auth_url, "_blank", "noopener,noreferrer");
                pushToast("info", "Complete Google sign-in in the new tab to authorize Gmail Drafts.");
                const pollStart = Date.now();
                const timer = window.setInterval(() => {
                  void api.getGmailOAuthStatus().then((st) => {
                    if (st.connected || Date.now() - pollStart > 120000) {
                      window.clearInterval(timer);
                      if (st.connected) {
                        setGmailStatus(st);
                        pushToast("success", "Gmail Drafts connected.");
                      }
                    }
                  });
                }, 2000);
              })
            }
            onDisconnectGmail={() =>
              runAction(async () => {
                await api.disconnectGmailOAuth();
              }, "Disconnected Gmail OAuth token.")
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
                pushToast("success", `Inbox item #${emailId} ${res.review_state.toLowerCase()}.${warn}`);
              })
            }
            busy={busy}
          />
        )}
      </main>
      <ToastStack toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}

export default App;
