import { useState, type FormEvent } from "react";
import type { JobDetail, JobListItem, ResumeOption, TriageStatus } from "../types";

interface JobsViewProps {
  jobs: JobListItem[];
  resumes: ResumeOption[];
  selectedJob: JobDetail | null;
  onSelectJob: (jobId: number) => Promise<void>;
  onTriage: (jobId: number, status: TriageStatus) => Promise<void>;
  onRankAll: () => Promise<void>;
  onImportJob: (payload: {
    company: string;
    title?: string;
    url?: string;
    jd_text?: string;
    location?: string;
  }) => Promise<void>;
  onRecordApplication: (payload: {
    job_id: number;
    confirmed: boolean;
    submitted_resume_id?: number | null;
  }) => Promise<void>;
  busy: boolean;
}

function isSafeExternalHttps(url: string | null): boolean {
  if (!url) return false;
  return url.startsWith("https://");
}

export function JobsView({
  jobs,
  resumes,
  selectedJob,
  onSelectJob,
  onTriage,
  onRankAll,
  onImportJob,
  onRecordApplication,
  busy,
}: JobsViewProps) {
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<TriageStatus | "">("");
  const [sortBy, setSortBy] = useState<"score" | "newest">("score");

  const [importMode, setImportMode] = useState<"jd" | "url">("jd");
  const [company, setCompany] = useState("");
  const [title, setTitle] = useState("");
  const [location, setLocation] = useState("");
  const [url, setUrl] = useState("");
  const [jdText, setJdText] = useState("");

  const [confirmSubmitted, setConfirmSubmitted] = useState(false);
  const [selectedResumeId, setSelectedResumeId] = useState<string>("");

  const filtered = jobs
    .filter((job) => {
      if (statusFilter && job.triage_status !== statusFilter) return false;
      if (!search.trim()) return true;
      const q = search.trim().toLowerCase();
      return (
        job.company.toLowerCase().includes(q) ||
        job.title.toLowerCase().includes(q) ||
        (job.location ?? "").toLowerCase().includes(q)
      );
    })
    .sort((a, b) => {
      if (sortBy === "score") {
        return (b.latest_score?.score ?? -1) - (a.latest_score?.score ?? -1) || a.id - b.id;
      }
      return b.id - a.id;
    });

  async function handleImportSubmit(event: FormEvent) {
    event.preventDefault();
    await onImportJob(
      importMode === "url"
        ? {
            company,
            title: title || undefined,
            location: location || undefined,
            url,
          }
        : {
            company,
            title,
            location: location || undefined,
            jd_text: jdText,
            url: url || undefined,
          },
    );
    setCompany("");
    setTitle("");
    setLocation("");
    setUrl("");
    setJdText("");
  }

  return (
    <div className="space-y-6">
      <section className="rounded-lg border border-slate-200 bg-white p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">Import Job</h2>
          <div className="flex rounded-md border border-slate-200 text-xs">
            <button
              type="button"
              onClick={() => setImportMode("jd")}
              className={`px-3 py-1.5 font-medium ${
                importMode === "jd" ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-50"
              }`}
            >
              Pasted JD
            </button>
            <button
              type="button"
              onClick={() => setImportMode("url")}
              className={`px-3 py-1.5 font-medium ${
                importMode === "url"
                  ? "bg-slate-900 text-white"
                  : "text-slate-600 hover:bg-slate-50"
              }`}
            >
              Supported HTTPS URL
            </button>
          </div>
        </div>

        <form onSubmit={(e) => void handleImportSubmit(e)} className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <input
            required
            value={company}
            onChange={(e) => setCompany(e.target.value)}
            placeholder="Company *"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
          <input
            required={importMode === "jd"}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={importMode === "jd" ? "Role title *" : "Role title (optional)"}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
          <input
            value={location}
            onChange={(e) => setLocation(e.target.value)}
            placeholder="Location (optional)"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
          <input
            required={importMode === "url"}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder={
              importMode === "url"
                ? "https://boards.greenhouse.io/... *"
                : "Reference https:// URL (optional)"
            }
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm md:col-span-3"
          />
          {importMode === "jd" && (
            <textarea
              required
              rows={3}
              value={jdText}
              onChange={(e) => setJdText(e.target.value)}
              placeholder="Paste job description text here *"
              className="rounded-md border border-slate-300 px-3 py-1.5 text-sm md:col-span-3"
            />
          )}
          <div className="flex items-center justify-between md:col-span-3">
            <span className="text-xs text-slate-500">
              {importMode === "url"
                ? "Automated fetch accepts verified Greenhouse/Lever/Ashby HTTPS URLs only."
                : "Pasted JDs stay local-only and work offline."}
            </span>
            <button
              type="submit"
              disabled={busy}
              className="rounded-md bg-blue-700 px-4 py-1.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
            >
              Import Job
            </button>
          </div>
        </form>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <section className="rounded-lg border border-slate-200 bg-white p-5 lg:col-span-7">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search title, company, location"
                className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
              />
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as TriageStatus | "")}
                className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              >
                <option value="">All statuses</option>
                <option value="NEW">NEW</option>
                <option value="SHORTLISTED">SHORTLISTED</option>
                <option value="SKIPPED">SKIPPED</option>
                <option value="ARCHIVED">ARCHIVED</option>
              </select>
              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as "score" | "newest")}
                className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              >
                <option value="score">Sort: Highest score</option>
                <option value="newest">Sort: Newest</option>
              </select>
            </div>
            <button
              type="button"
              disabled={busy}
              onClick={() => void onRankAll()}
              className="rounded-md border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"
            >
              Run Deterministic Rank
            </button>
          </div>

          {filtered.length === 0 ? (
            <p className="py-6 text-center text-sm text-slate-500">No jobs match your filters.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                  <tr>
                    <th className="py-2 pr-3">Role</th>
                    <th className="py-2 pr-3">Score</th>
                    <th className="py-2 pr-3">Triage</th>
                    <th className="py-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {filtered.map((job) => (
                    <tr
                      key={job.id}
                      onClick={() => void onSelectJob(job.id)}
                      className={`cursor-pointer hover:bg-slate-50 ${
                        selectedJob?.id === job.id ? "bg-blue-50/50" : ""
                      }`}
                    >
                      <td className="py-2.5 pr-3">
                        <div className="font-medium text-slate-900">{job.title}</div>
                        <div className="text-xs text-slate-500">
                          {job.company} • {job.location ?? "Unspecified"} ({job.remote_type})
                        </div>
                        {job.possible_duplicate_of_id !== null && (
                          <div className="text-xs text-amber-700">
                            Possible duplicate of #{job.possible_duplicate_of_id}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 pr-3">
                        {job.latest_score ? (
                          <div>
                            <span className="font-semibold text-slate-900">
                              {job.latest_score.score}
                            </span>
                            <div className="text-xs text-slate-500">
                              {job.latest_score.eligibility}
                              {job.latest_score.stale ? " (stale)" : ""}
                            </div>
                          </div>
                        ) : (
                          <span className="text-xs text-slate-400">—</span>
                        )}
                      </td>
                      <td className="py-2.5 pr-3">
                        <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                          {job.triage_status}
                        </span>
                      </td>
                      <td
                        className="py-2.5 text-right"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="inline-flex gap-1">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onTriage(job.id, "SHORTLISTED")}
                            className="rounded border border-blue-200 bg-blue-50 px-2 py-1 text-xs font-medium text-blue-800 hover:bg-blue-100 disabled:opacity-50"
                          >
                            Shortlist
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onTriage(job.id, "SKIPPED")}
                            className="rounded border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-100 disabled:opacity-50"
                          >
                            Skip
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="rounded-lg border border-slate-200 bg-white p-5 lg:col-span-5">
          {!selectedJob ? (
            <p className="text-sm text-slate-500">
              Select a job row to inspect score evidence, requirements, and record an application.
            </p>
          ) : (
            <div className="space-y-4">
              <div>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h3 className="text-base font-semibold text-slate-900">{selectedJob.title}</h3>
                    <p className="text-sm text-slate-600">
                      {selectedJob.company} • {selectedJob.location ?? "Unspecified"}
                    </p>
                  </div>
                  {isSafeExternalHttps(selectedJob.canonical_url) && (
                    <a
                      href={selectedJob.canonical_url ?? undefined}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="shrink-0 rounded border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      Open URL ↗
                    </a>
                  )}
                </div>
              </div>

              {selectedJob.latest_score && (
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs space-y-1.5">
                  <div className="font-semibold text-slate-900">
                    Score {selectedJob.latest_score.score}/100 ({selectedJob.latest_score.eligibility})
                    {selectedJob.latest_score.recommended_resume_id
                      ? ` • Resume: ${selectedJob.latest_score.recommended_resume_id}`
                      : " • Select resume manually"}
                  </div>
                  <p className="text-slate-700">{selectedJob.latest_score.rationale}</p>
                  {selectedJob.latest_score.matched_skills.length > 0 && (
                    <p className="text-emerald-800">
                      Matched: {selectedJob.latest_score.matched_skills.join(", ")}
                    </p>
                  )}
                  {selectedJob.latest_score.missing_required_skills.length > 0 && (
                    <p className="text-amber-800">
                      Missing required: {selectedJob.latest_score.missing_required_skills.join(", ")}
                    </p>
                  )}
                  {selectedJob.latest_score.hard_blockers.length > 0 && (
                    <p className="text-rose-700">
                      Hard blockers: {selectedJob.latest_score.hard_blockers.join(", ")}
                    </p>
                  )}
                </div>
              )}

              <div className="rounded-md border border-slate-200 p-3 space-y-2">
                <div className="text-xs font-semibold uppercase tracking-wide text-slate-700">
                  Record Confirmed Application
                </div>
                <p className="text-xs text-slate-500">
                  Shortlisting authorizes preparation only. Record APPLIED only after you submit on
                  the employer portal.
                </p>
                <select
                  value={selectedResumeId}
                  onChange={(e) => setSelectedResumeId(e.target.value)}
                  className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs"
                >
                  <option value="">Submitted resume (optional / unspecified)</option>
                  {resumes.map((r) => (
                    <option key={r.id} value={String(r.id)}>
                      {r.label} ({r.version}){r.active ? "" : " [inactive]"}
                    </option>
                  ))}
                </select>
                <label className="flex items-center gap-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={confirmSubmitted}
                    onChange={(e) => setConfirmSubmitted(e.target.checked)}
                  />
                  I personally reviewed and submitted this application.
                </label>
                <button
                  type="button"
                  disabled={busy || !confirmSubmitted}
                  onClick={() => {
                    void onRecordApplication({
                      job_id: selectedJob.id,
                      confirmed: confirmSubmitted,
                      submitted_resume_id: selectedResumeId ? Number(selectedResumeId) : null,
                    }).then(() => setConfirmSubmitted(false));
                  }}
                  className="rounded-md bg-emerald-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
                >
                  Confirm & Record Applied
                </button>
              </div>

              <div>
                <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Job Description
                </div>
                <pre className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded border border-slate-200 bg-slate-50 p-3 font-sans text-xs text-slate-700">
                  {selectedJob.jd_text || "No description text captured."}
                </pre>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
