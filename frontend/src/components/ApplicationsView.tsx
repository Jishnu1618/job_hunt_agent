import { useState, type FormEvent } from "react";
import type { ApplicationItem, RecruitmentStatus } from "../types";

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
  onAddEvent: (
    applicationId: number,
    payload: { event_type: string; summary: string; new_status?: string | null },
  ) => Promise<void>;
  busy: boolean;
}

export function ApplicationsView({ applications, onAddEvent, busy }: ApplicationsViewProps) {
  const [expandedId, setExpandedId] = useState<number | null>(null);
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
    <section className="rounded-lg border border-slate-200 bg-white p-5">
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
              <div key={app.id} className="rounded-md border border-slate-200 p-4">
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
                  <div className="mt-4 border-t border-slate-100 pt-3 space-y-3">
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
  );
}
