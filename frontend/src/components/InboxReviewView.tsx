import { useState } from "react";
import type { ApplicationItem, InboxReviewItem } from "../types";

interface InboxReviewViewProps {
  items: InboxReviewItem[];
  applications: ApplicationItem[];
  reviewFilter: string;
  onChangeFilter: (next: string) => void;
  onResolve: (
    emailId: number,
    payload: {
      action: "accept" | "dismiss";
      target_application_id?: number | null;
      create_off_system?: boolean;
      off_system_company?: string | null;
      off_system_title?: string | null;
    },
  ) => Promise<void>;
  busy: boolean;
}

export function InboxReviewView({
  items,
  applications,
  reviewFilter,
  onChangeFilter,
  onResolve,
  busy,
}: InboxReviewViewProps) {
  const [selectedTargets, setSelectedTargets] = useState<Record<number, string>>({});
  const [offSystemCompany, setOffSystemCompany] = useState<Record<number, string>>({});
  const [offSystemTitle, setOffSystemTitle] = useState<Record<number, string>>({});

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Inbox Review Queue</h2>
          <p className="text-xs text-slate-500">
            Proposed status updates from Gmail require human confirmation before mutating
            applications.
          </p>
        </div>
        <select
          value={reviewFilter}
          onChange={(e) => onChangeFilter(e.target.value)}
          className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
        >
          <option value="PENDING">PENDING</option>
          <option value="ACCEPTED">ACCEPTED</option>
          <option value="DISMISSED">DISMISSED</option>
          <option value="IGNORED">IGNORED</option>
        </select>
      </div>

      {items.length === 0 ? (
        <p className="py-6 text-center text-sm text-slate-500">
          No inbox items with status {reviewFilter}.
        </p>
      ) : (
        <div className="space-y-4">
          {items.map((item) => {
            const p = item.proposal;
            const chosenTarget =
              selectedTargets[item.id] ??
              (item.matched_application_id !== null ? String(item.matched_application_id) : "");

            return (
              <div key={item.id} className="rounded-md border border-slate-200 p-4 space-y-2.5">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-slate-900">{item.subject}</div>
                    <div className="text-xs text-slate-500">
                      From: {item.sender} • {new Date(item.received_at).toLocaleString()}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1.5 text-xs">
                    <span className="rounded bg-slate-100 px-2 py-0.5 font-medium text-slate-800">
                      {item.classification}
                    </span>
                    {p.proposed_status && (
                      <span className="rounded bg-blue-50 px-2 py-0.5 font-medium text-blue-800">
                        Proposed: {p.proposed_status}
                      </span>
                    )}
                    {p.stale_message && (
                      <span className="rounded bg-amber-100 px-2 py-0.5 font-medium text-amber-900">
                        Stale timestamp
                      </span>
                    )}
                    {p.deadline_uncertain && (
                      <span className="rounded bg-amber-100 px-2 py-0.5 font-medium text-amber-900">
                        Verify deadline
                      </span>
                    )}
                  </div>
                </div>

                {p.excerpt && <p className="text-xs text-slate-700">{p.excerpt}</p>}

                {item.review_state === "PENDING" && (
                  <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <select
                        value={chosenTarget}
                        onChange={(e) =>
                          setSelectedTargets((prev) => ({ ...prev, [item.id]: e.target.value }))
                        }
                        className="rounded border border-slate-300 px-2.5 py-1 text-xs"
                      >
                        <option value="">
                          {p.match_ambiguous
                            ? "Select matching application (ambiguous)..."
                            : "Create off-system application..."}
                        </option>
                        {applications.map((app) => (
                          <option key={app.id} value={String(app.id)}>
                            #{app.id} {app.title_snapshot} @ {app.company_snapshot} (
                            {app.recruitment_status})
                          </option>
                        ))}
                      </select>

                      {!chosenTarget && (
                        <>
                          <input
                            value={offSystemCompany[item.id] ?? p.company_hint ?? ""}
                            onChange={(e) =>
                              setOffSystemCompany((prev) => ({
                                ...prev,
                                [item.id]: e.target.value,
                              }))
                            }
                            placeholder="Company"
                            className="rounded border border-slate-300 px-2 py-1 text-xs"
                          />
                          <input
                            value={offSystemTitle[item.id] ?? p.role_hint ?? ""}
                            onChange={(e) =>
                              setOffSystemTitle((prev) => ({ ...prev, [item.id]: e.target.value }))
                            }
                            placeholder="Role title"
                            className="rounded border border-slate-300 px-2 py-1 text-xs"
                          />
                        </>
                      )}
                    </div>

                    <div className="flex gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          void onResolve(item.id, {
                            action: "accept",
                            target_application_id: chosenTarget ? Number(chosenTarget) : null,
                            create_off_system: !chosenTarget,
                            off_system_company: !chosenTarget
                              ? (offSystemCompany[item.id] ?? p.company_hint ?? null)
                              : null,
                            off_system_title: !chosenTarget
                              ? (offSystemTitle[item.id] ?? p.role_hint ?? null)
                              : null,
                          })
                        }
                        className="rounded bg-emerald-700 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
                      >
                        Accept
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void onResolve(item.id, { action: "dismiss" })}
                        className="rounded border border-slate-300 px-3 py-1 text-xs text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                      >
                        Dismiss
                      </button>
                    </div>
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
