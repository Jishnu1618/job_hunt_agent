import { useState } from "react";
import type { JobListItem, QueueState } from "../types";

interface ReviewQueueViewProps {
  jobs: JobListItem[];
  onAttachLink: (jobId: number, url: string) => Promise<void>;
  onUpdateQueue: (jobId: number, queueState: QueueState) => Promise<void>;
  onRankAll: () => Promise<void>;
  busy: boolean;
}

export function ReviewQueueView({
  jobs,
  onAttachLink,
  onUpdateQueue,
  onRankAll,
  busy,
}: ReviewQueueViewProps) {
  const [queueFilter, setQueueFilter] = useState<QueueState | "all">("needs_link");
  const [linkDrafts, setLinkDrafts] = useState<Record<number, string>>({});

  const visible = jobs.filter((job) => {
    if (queueFilter === "all") return job.queue_state !== "ready";
    return job.queue_state === queueFilter;
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-4">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Saved Hiring Posts & Incomplete Queue ({visible.length})
          </h2>
          <p className="text-xs text-slate-500">
            Attach verified public HTTPS links to missing-link opportunities or review incomplete JDs.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={queueFilter}
            onChange={(e) => setQueueFilter(e.target.value as QueueState | "all")}
            className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs"
          >
            <option value="needs_link">Needs Link</option>
            <option value="needs_review">Needs Review</option>
            <option value="unscreened">Unscreened</option>
            <option value="archived">Archived</option>
            <option value="all">All Non-Ready</option>
          </select>
          <button
            type="button"
            disabled={busy}
            onClick={() => void onRankAll()}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Re-rank Active
          </button>
        </div>
      </div>

      {!visible.length ? (
        <div className="rounded-lg border border-slate-200 bg-white p-6 text-center text-xs text-slate-500">
          No jobs in this queue.
        </div>
      ) : (
        <div className="space-y-3">
          {visible.map((job) => (
            <div key={job.id} className="rounded-lg border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="text-sm font-semibold text-slate-900">
                    #{job.id} {job.title} — {job.company}
                  </div>
                  <div className="mt-0.5 text-xs text-slate-600">
                    Queue: <strong>{job.queue_state}</strong> • Source: {job.source_kind} • Link
                    status: {job.link_verification_state}
                  </div>
                  {job.missing_fields.length > 0 && (
                    <div className="mt-1 text-xs text-amber-800">
                      Missing fields: {job.missing_fields.join(", ")}
                    </div>
                  )}
                  {job.post_url && job.post_url.startsWith("https://") && (
                    <a
                      href={job.post_url}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="mt-1 inline-block text-xs text-blue-700 hover:underline"
                    >
                      Original Post ↗
                    </a>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="url"
                    placeholder="https://company.example/jobs/123"
                    value={linkDrafts[job.id] ?? ""}
                    onChange={(e) =>
                      setLinkDrafts((prev) => ({ ...prev, [job.id]: e.target.value }))
                    }
                    className="w-64 rounded border border-slate-300 px-2.5 py-1 text-xs"
                  />
                  <button
                    type="button"
                    disabled={busy || !(linkDrafts[job.id] ?? "").trim()}
                    onClick={() => void onAttachLink(job.id, linkDrafts[job.id] ?? "")}
                    className="rounded bg-emerald-700 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
                  >
                    Attach HTTPS Link
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void onUpdateQueue(job.id, "archived")}
                    className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
                  >
                    Archive
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
