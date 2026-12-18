import { useState, type FormEvent } from "react";
import type {
  ApplicationAttemptItem,
  ApplicationItem,
  ApplicationWorkerStatus,
  RecruitmentStatus,
} from "../types";

const STATUS_OPTIONS: RecruitmentStatus[] = [
  "APPLIED",
  "OA",
  "INTERVIEW",
  "OFFER",
  "OFFER_ACCEPTED",
  "OFFER_DECLINED",
  "REJECTED",
  "WITHDRAWN",
];

interface ApplicationsViewProps {
  applications: ApplicationItem[];
  attempts: ApplicationAttemptItem[];
  appWorker: ApplicationWorkerStatus | null;
  onRunAttempt: (attemptId: number) => Promise<void>;
  onApproveFields: (
    attemptId: number,
    decisions: Array<{
      field_fill_id: number;
      decision: "approve" | "reject" | "skip";
      approved_value?: string | null;
    }>,
  ) => Promise<void>;
  onConfirmAttemptSubmitted: (attemptId: number) => Promise<void>;
  onAbortAttempt: (attemptId: number) => Promise<void>;
  onAddEvent: (
    applicationId: number,
    payload: { event_type: string; summary: string; new_status?: string | null },
  ) => Promise<void>;
  busy: boolean;
}

export function ApplicationsView({
  applications,
  attempts,
  appWorker,
  onRunAttempt,
  onApproveFields,
  onConfirmAttemptSubmitted,
  onAbortAttempt,
  onAddEvent,
  busy,
}: ApplicationsViewProps) {
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [draftEdits, setDraftEdits] = useState<Record<number, string>>({});
  const [eventType, setEventType] = useState("STATUS_UPDATE");
  const [newStatus, setNewStatus] = useState<string>("OA");
  const [summary, setSummary] = useState("");

  async function handleEventSubmit(e: FormEvent, applicationId: number) {
    e.preventDefault();
    await onAddEvent(applicationId, {
      event_type: eventType,
      summary,
      new_status: newStatus || null,
    });
    setSummary("");
  }

  return (
    <div className="space-y-6">
      <section className="surface-card p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              HITL Application Browser Sessions
            </h2>
            <p className="text-xs text-slate-500">
              Local PRIVATE LLM only. Hard Stop 1 approves preparation; Hard Stop 2 halts before
              Submit so you verify and submit manually.
            </p>
          </div>
          {appWorker?.active && (
            <span className="rounded bg-indigo-100 px-2.5 py-1 text-xs font-medium text-indigo-800">
              Browser Running (Attempt #{appWorker.attempt_id})
            </span>
          )}
        </div>

        {attempts.length === 0 ? (
          <p className="py-4 text-center text-xs text-slate-500">
            No prepared attempts yet. Open a ready job in Ranked Jobs and click Prepare HITL
            Application (Hard Stop 1).
          </p>
        ) : (
          <div className="space-y-3">
            {attempts.map((att) => {
              const pendingFields = att.fields.filter((f) => f.approval_status === "pending_human");
              const isTerminal =
                att.status === "submitted_confirmed" || att.status === "aborted";
              return (
                <div key={att.id} className="card-hover rounded-md border border-slate-200/90 p-4 space-y-3 tabular-nums">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-sm font-semibold text-slate-900">
                        Attempt #{att.id}: {att.job_title}{" "}
                        <span className="font-normal text-slate-600">@ {att.job_company}</span>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                        <span className="rounded bg-slate-100 px-2 py-0.5 font-medium text-slate-800">
                          {att.status}
                        </span>
                        <span>Step {att.wizard_step}</span>
                        <span>Resume: {att.resume_label ?? "Unspecified"}</span>
                      </div>
                    </div>

                    {!isTerminal && (
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          disabled={busy || Boolean(appWorker?.active)}
                          onClick={() => void onRunAttempt(att.id)}
                          className="rounded bg-indigo-700 px-3 py-1 text-xs font-medium text-white hover:bg-indigo-800 disabled:opacity-50"
                        >
                          Launch / Resume Prefill (Headed)
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void onConfirmAttemptSubmitted(att.id)}
                          className="rounded bg-emerald-700 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
                        >
                          Confirm Manually Submitted
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void onAbortAttempt(att.id)}
                          className="rounded border border-rose-300 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                        >
                          Abort
                        </button>
                      </div>
                    )}
                  </div>

                  {att.human_reason && (
                    <div className="rounded bg-amber-50 px-3 py-2 text-xs text-amber-900">
                      <strong>Human Review:</strong> {att.human_reason}
                    </div>
                  )}

                  {pendingFields.length > 0 && (
                    <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
                      <div className="text-xs font-semibold text-slate-700">
                        Pending Screening / Field Approvals ({pendingFields.length})
                      </div>
                      {pendingFields.map((pf) => {
                        const val = draftEdits[pf.id] ?? pf.proposed_value;
                        return (
                          <div
                            key={pf.id}
                            className="space-y-1.5 rounded border border-slate-200 bg-white p-2.5 text-xs"
                          >
                            <div className="font-medium text-slate-900">
                              {pf.field_label || pf.field_key}{" "}
                              <span className="font-normal text-slate-500">
                                ({pf.source_type}
                                {pf.evidence_ids.length
                                  ? ` • evidence: ${pf.evidence_ids.join(", ")}`
                                  : ""}
                                )
                              </span>
                            </div>
                            <textarea
                              rows={2}
                              value={val}
                              onChange={(e) =>
                                setDraftEdits((prev) => ({ ...prev, [pf.id]: e.target.value }))
                              }
                              className="w-full rounded border border-slate-300 p-1.5 text-xs"
                            />
                            <div className="flex gap-2">
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() =>
                                  void onApproveFields(att.id, [
                                    {
                                      field_fill_id: pf.id,
                                      decision: "approve",
                                      approved_value: val,
                                    },
                                  ])
                                }
                                className="rounded bg-emerald-700 px-2.5 py-1 text-white hover:bg-emerald-800"
                              >
                                Approve Answer
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() =>
                                  void onApproveFields(att.id, [
                                    { field_fill_id: pf.id, decision: "skip" },
                                  ])
                                }
                                className="rounded border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-100"
                              >
                                Skip
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      <section className="surface-card p-5">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Confirmed Applications</h2>
          <p className="text-xs text-slate-500">
            Timeline events, submitted resume version, and computed 14-day follow-up indicators.
          </p>
        </div>
        <span className="text-xs font-medium text-slate-600">{applications.length} total</span>
      </div>

      {applications.length === 0 ? (
        <p className="py-6 text-center text-sm text-slate-500">
          No confirmed applications recorded yet. Record an application from the Jobs tab after
          submitting manually.
        </p>
      ) : (
        <div className="space-y-3">
          {applications.map((app) => {
            const isExpanded = expandedId === app.id;
            return (
              <div key={app.id} className="card-hover rounded-md border border-slate-200/90 p-4 tabular-nums">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-sm font-semibold text-slate-900">
                      {app.title_snapshot}{" "}
                      <span className="font-normal text-slate-600">@ {app.company_snapshot}</span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                      <span className="rounded bg-blue-50 px-2 py-0.5 font-medium text-blue-800">
                        {app.recruitment_status}
                      </span>
                      <span>
                        Resume: {app.submitted_resume_label ?? "Unspecified"}
                      </span>
                      <span>•</span>
                      <span>
                        Submitted:{" "}
                        {app.submitted_at
                          ? new Date(app.submitted_at).toLocaleDateString()
                          : "Timestamp unknown"}
                      </span>
                      {app.follow_up_due && (
                        <span className="rounded bg-amber-100 px-2 py-0.5 font-medium text-amber-900">
                          Follow-up due ({app.days_since_activity}d)
                        </span>
                      )}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setExpandedId(isExpanded ? null : app.id)}
                    className="rounded border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    {isExpanded ? "Hide timeline" : `Timeline (${app.events.length})`}
                  </button>
                </div>

                {isExpanded && (
                  <div className="panel-reveal mt-4 border-t border-slate-100 pt-3 space-y-3">
                    <ul className="space-y-1.5 text-xs">
                      {app.events.map((ev) => (
                        <li key={ev.id} className="text-slate-700">
                          <span className="font-medium text-slate-900">[{ev.event_type}]</span>{" "}
                          {ev.summary}{" "}
                          <span className="text-slate-400">
                            ({ev.source} • {new Date(ev.recorded_at).toLocaleString()})
                          </span>
                        </li>
                      ))}
                    </ul>

                    <form
                      onSubmit={(e) => void handleEventSubmit(e, app.id)}
                      className="grid grid-cols-1 gap-2 rounded bg-slate-50 p-3 sm:grid-cols-4"
                    >
                      <select
                        value={newStatus}
                        onChange={(e) => setNewStatus(e.target.value)}
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-xs"
                      >
                        <option value="">Keep status</option>
                        {STATUS_OPTIONS.map((st) => (
                          <option key={st} value={st}>
                            Set: {st}
                          </option>
                        ))}
                      </select>
                      <input
                        required
                        value={eventType}
                        onChange={(e) => setEventType(e.target.value)}
                        placeholder="Event type"
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-xs"
                      />
                      <input
                        required
                        value={summary}
                        onChange={(e) => setSummary(e.target.value)}
                        placeholder="Summary note *"
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-xs sm:col-span-2"
                      />
                      <div className="sm:col-span-4 flex justify-end">
                        <button
                          type="submit"
                          disabled={busy}
                          className="rounded bg-slate-900 px-3 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                        >
                          Record Confirmed Event
                        </button>
                      </div>
                    </form>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      </section>
    </div>
  );
}
