import { useState, type FormEvent } from "react";
import type { DiscoveryStatusResponse, SourceConfigItem } from "../types";

interface DiscoverViewProps {
  status: DiscoveryStatusResponse | null;
  sources: SourceConfigItem[];
  onStartRun: (sourceId?: string) => Promise<void>;
  onCancelRun: () => Promise<void>;
  onIntakeUrls: (urlsText: string) => Promise<void>;
  onIntakePost: (payload: {
    text: string;
    post_url?: string;
    company?: string;
    title?: string;
    location?: string;
  }) => Promise<void>;
  busy: boolean;
}

export function DiscoverView({
  status,
  sources,
  onStartRun,
  onCancelRun,
  onIntakeUrls,
  onIntakePost,
  busy,
}: DiscoverViewProps) {
  const [selectedSource, setSelectedSource] = useState("");
  const [bulkUrls, setBulkUrls] = useState("");
  const [postText, setPostText] = useState("");
  const [postUrl, setPostUrl] = useState("");
  const [postCompany, setPostCompany] = useState("");
  const [postTitle, setPostTitle] = useState("");
  const [postLocation, setPostLocation] = useState("");

  const active = Boolean(status?.worker.active);
  const approvedSources = sources.filter((s) => s.enabled && s.access_status === "approved");

  async function handleBulkUrls(e: FormEvent) {
    e.preventDefault();
    await onIntakeUrls(bulkUrls);
    setBulkUrls("");
  }

  async function handlePostSubmit(e: FormEvent) {
    e.preventDefault();
    await onIntakePost({
      text: postText,
      post_url: postUrl.trim() || undefined,
      company: postCompany.trim() || undefined,
      title: postTitle.trim() || undefined,
      location: postLocation.trim() || undefined,
    });
    setPostText("");
    setPostUrl("");
    setPostCompany("");
    setPostTitle("");
    setPostLocation("");
  }

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Discovery Runner {active ? "• Running (polling every 2s)" : "• Idle"}
            </h2>
            {status?.worker.last_error && (
              <p className="mt-1 text-xs text-rose-700">Last error: {status.worker.last_error}</p>
            )}
            {status?.worker.last_summary && (
              <p className="mt-1 text-xs text-slate-600">
                Last summary: {JSON.stringify(status.worker.last_summary)}
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={selectedSource}
              onChange={(e) => setSelectedSource(e.target.value)}
              className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs"
            >
              <option value="">All Approved Sources (Priority Order)</option>
              {approvedSources.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.id} ({s.name})
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={busy || active}
              onClick={() => void onStartRun(selectedSource || undefined)}
              className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              Start Discovery
            </button>
            <button
              type="button"
              disabled={!active && !busy}
              onClick={() => void onCancelRun()}
              className="rounded-md border border-rose-300 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-800 hover:bg-rose-100 disabled:opacity-50"
            >
              Cancel Run
            </button>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <form
          onSubmit={(e) => void handleBulkUrls(e)}
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2 className="text-sm font-semibold text-slate-900">Bulk Job / Source URL Intake</h2>
          <p className="text-xs text-slate-500">
            Vacancies import directly; listing homepages save for review without auto-enrolling;
            blocked URLs are preserved cleanly.
          </p>
          <textarea
            rows={4}
            required
            placeholder={"https://careers.example.com/jobs/123\nhttps://company.example/careers"}
            value={bulkUrls}
            onChange={(e) => setBulkUrls(e.target.value)}
            className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
          />
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-blue-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-600 disabled:opacity-50"
          >
            Import URLs
          </button>
        </form>

        <form
          onSubmit={(e) => void handlePostSubmit(e)}
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2 className="text-sm font-semibold text-slate-900">
            Import Hiring Post (LinkedIn / Recruiter Note)
          </h2>
          <p className="text-xs text-slate-500">
            Posts without a direct job link are preserved in the Needs Link queue so you can attach
            a URL later.
          </p>
          <div className="grid grid-cols-3 gap-2">
            <input
              type="text"
              placeholder="Company (opt)"
              value={postCompany}
              onChange={(e) => setPostCompany(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1 text-xs"
            />
            <input
              type="text"
              placeholder="Title (opt)"
              value={postTitle}
              onChange={(e) => setPostTitle(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1 text-xs"
            />
            <input
              type="text"
              placeholder="Location (opt)"
              value={postLocation}
              onChange={(e) => setPostLocation(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1 text-xs"
            />
          </div>
          <input
            type="url"
            placeholder="Original post URL (optional https://...)"
            value={postUrl}
            onChange={(e) => setPostUrl(e.target.value)}
            className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs"
          />
          <textarea
            rows={3}
            required
            placeholder="Paste copied hiring post text…"
            value={postText}
            onChange={(e) => setPostText(e.target.value)}
            className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs"
          />
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Save Hiring Post
          </button>
        </form>
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-4">
        <h2 className="mb-3 text-sm font-semibold text-slate-900">Recent Discovery Runs</h2>
        {!status?.runs.length ? (
          <p className="text-xs text-slate-500">No discovery runs recorded yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-1.5 pr-3">Run</th>
                  <th className="py-1.5 pr-3">Source</th>
                  <th className="py-1.5 pr-3">Status</th>
                  <th className="py-1.5 pr-3">Pages / Actions / LLM</th>
                  <th className="py-1.5 pr-3">Inserted</th>
                  <th className="py-1.5">Stop Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {status.runs.map((r) => (
                  <tr key={r.id}>
                    <td className="py-2 pr-3 font-mono">#{r.id}</td>
                    <td className="py-2 pr-3 font-medium text-slate-900">{r.source_id}</td>
                    <td className="py-2 pr-3">{r.status}</td>
                    <td className="py-2 pr-3">
                      {r.pages_visited} / {r.actions_used} / {r.llm_calls_used}
                    </td>
                    <td className="py-2 pr-3 font-semibold">{r.jobs_inserted}</td>
                    <td className="py-2 text-slate-600">{r.stop_reason ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
