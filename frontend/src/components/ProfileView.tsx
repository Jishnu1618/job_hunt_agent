import { useState, type FormEvent } from "react";
import type {
  LocalIdentityConfig,
  ProfileOverviewResponse,
  ProfileSourceType,
  QaBankItem,
} from "../types";

interface ProfileViewProps {
  overview: ProfileOverviewResponse | null;
  localIdentity: LocalIdentityConfig | null;
  qaBank: QaBankItem[];
  onImport: (payload: {
    source_type: ProfileSourceType;
    label?: string;
    url?: string;
    content?: string;
    file_name?: string;
    file_base64?: string;
  }) => Promise<void>;
  onReview: (payload: {
    approve_ids?: number[];
    reject_ids?: number[];
    resolve_conflict_keep_id?: number | null;
  }) => Promise<void>;
  onBuildSnapshot: (preferences?: {
    role_families?: string[];
    locations?: string[];
    max_required_experience_years?: number;
    avoid_roles?: string[];
  }) => Promise<void>;
  onDeleteSource: (sourceId: number) => Promise<void>;
  onUpdateIdentity: (payload: Partial<LocalIdentityConfig>) => Promise<void>;
  onUpsertQa: (payload: {
    question_pattern: string;
    answer_text: string;
    canonical_key?: string | null;
  }) => Promise<void>;
  onDeleteQa: (entryId: number) => Promise<void>;
  busy: boolean;
}

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.byteLength; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

export function ProfileView({
  overview,
  localIdentity,
  qaBank,
  onImport,
  onReview,
  onBuildSnapshot,
  onDeleteSource,
  onUpdateIdentity,
  onUpsertQa,
  onDeleteQa,
  busy,
}: ProfileViewProps) {
  const [sourceType, setSourceType] = useState<ProfileSourceType>("resume");
  const [label, setLabel] = useState("");
  const [url, setUrl] = useState("");
  const [content, setContent] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const [roleFamilies, setRoleFamilies] = useState("backend, software, ai_data");
  const [locations, setLocations] = useState("Bengaluru, Remote");
  const [maxYears, setMaxYears] = useState(1);
  const [avoidRoles, setAvoidRoles] = useState("manual_qa, sales");

  const [idName, setIdName] = useState(localIdentity?.name ?? "");
  const [idEmail, setIdEmail] = useState(localIdentity?.email ?? "");
  const [idPhone, setIdPhone] = useState(localIdentity?.phone ?? "");
  const [idCity, setIdCity] = useState(localIdentity?.city ?? "");
  const [idLinkedin, setIdLinkedin] = useState(localIdentity?.linkedin_url ?? "");
  const [idGithub, setIdGithub] = useState(localIdentity?.github_url ?? "");
  const [idWorkAuth, setIdWorkAuth] = useState(localIdentity?.work_authorization ?? "");

  const [qaQuestion, setQaQuestion] = useState("");
  const [qaAnswer, setQaAnswer] = useState("");

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    let fileName: string | undefined;
    let fileBase64: string | undefined;
    if (selectedFile) {
      const buf = await selectedFile.arrayBuffer();
      fileName = selectedFile.name;
      fileBase64 = arrayBufferToBase64(buf);
    }
    await onImport({
      source_type: sourceType,
      label: label.trim() || undefined,
      url: url.trim() || undefined,
      content: content.trim() || undefined,
      file_name: fileName,
      file_base64: fileBase64,
    });
    setLabel("");
    setUrl("");
    setContent("");
    setSelectedFile(null);
  }

  async function handleSnapshot(e: FormEvent) {
    e.preventDefault();
    await onBuildSnapshot({
      role_families: roleFamilies
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      locations: locations
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      max_required_experience_years: Number(maxYears) || 0,
      avoid_roles: avoidRoles
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
    });
  }

  const evidence = (overview?.evidence ?? []).filter(
    (ev) => statusFilter === "all" || ev.verification_status === statusFilter,
  );
  const proposedIds = evidence
    .filter((ev) => ev.verification_status === "proposed")
    .map((ev) => ev.id);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2 className="text-sm font-semibold text-slate-900">
            Import Candidate Material (Local Privacy-Preserving)
          </h2>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-700">Material Type</label>
              <select
                value={sourceType}
                onChange={(e) => setSourceType(e.target.value as ProfileSourceType)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              >
                <option value="resume">Resume (PDF/DOCX/TXT)</option>
                <option value="transcript">Academic Transcript (PDF/CSV/TXT)</option>
                <option value="portfolio">Portfolio (URL/MD/HTML)</option>
                <option value="github">GitHub Repo (Public HTTPS URL)</option>
                <option value="project">Project Notes</option>
                <option value="coursework">Coursework / Certifications</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700">Label / Variant</label>
              <input
                type="text"
                placeholder="e.g. backend_v1"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700">
              Upload Local File (.pdf, .docx, .txt, .md, .csv)
            </label>
            <input
              type="file"
              accept=".pdf,.docx,.txt,.md,.csv"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
              className="mt-1 block w-full text-xs text-slate-700"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700">
              Or Public HTTPS URL (Portfolio or GitHub Repo)
            </label>
            <input
              type="url"
              placeholder="https://github.com/owner/repo"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700">
              Or Paste Project / Coursework / Resume Text
            </label>
            <textarea
              rows={3}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="Paste skills, coursework, or project description…"
              className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
            />
          </div>

          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Import Source
          </button>
        </form>

        <form
          onSubmit={(e) => void handleSnapshot(e)}
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2 className="text-sm font-semibold text-slate-900">
            Search Preferences & Verified Snapshot
          </h2>
          <div>
            <label className="block text-xs font-medium text-slate-700">
              Target Role Families (comma-separated)
            </label>
            <input
              type="text"
              value={roleFamilies}
              onChange={(e) => setRoleFamilies(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-700">
                Preferred Locations
              </label>
              <input
                type="text"
                value={locations}
                onChange={(e) => setLocations(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700">
                Max Required Experience (yrs)
              </label>
              <input
                type="number"
                min={0}
                max={30}
                value={maxYears}
                onChange={(e) => setMaxYears(Number(e.target.value))}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              />
            </div>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-700">Avoided Roles</label>
            <input
              type="text"
              value={avoidRoles}
              onChange={(e) => setAvoidRoles(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
            />
          </div>
          <div className="flex flex-wrap items-center gap-3 pt-1">
            <button
              type="submit"
              disabled={busy}
              className="rounded-md bg-emerald-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
            >
              Build Verified Snapshot
            </button>
            {overview?.latest_snapshot && (
              <span className="text-xs text-slate-600">
                Latest snapshot: <strong>v{overview.latest_snapshot.version_number}</strong> •{" "}
                {overview.latest_snapshot.snapshot.skills?.length ?? 0} verified skills
              </span>
            )}
          </div>
        </form>
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-900">
            Imported Sources & Resume Variants ({overview?.sources.length ?? 0})
          </h2>
        </div>
        {!overview?.sources.length ? (
          <p className="text-xs text-slate-500">No profile sources imported yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-1.5 pr-3">ID</th>
                  <th className="py-1.5 pr-3">Type</th>
                  <th className="py-1.5 pr-3">Label</th>
                  <th className="py-1.5 pr-3">Status</th>
                  <th className="py-1.5">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {overview.sources.map((src) => (
                  <tr key={src.id}>
                    <td className="py-2 pr-3 font-mono">#{src.id}</td>
                    <td className="py-2 pr-3">{src.source_type}</td>
                    <td className="py-2 pr-3 font-medium text-slate-900">{src.label}</td>
                    <td className="py-2 pr-3">{src.import_status}</td>
                    <td className="py-2">
                      {src.import_status !== "deleted" && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void onDeleteSource(src.id)}
                          className="text-rose-700 hover:underline disabled:opacity-50"
                        >
                          Delete Source
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-900">
            Extracted Evidence & Conflicts ({evidence.length})
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1 text-xs"
            >
              <option value="all">All statuses</option>
              <option value="proposed">Proposed</option>
              <option value="verified">Verified</option>
              <option value="conflicting">Conflicting</option>
              <option value="rejected">Rejected</option>
            </select>
            {proposedIds.length > 0 && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void onReview({ approve_ids: proposedIds })}
                className="rounded bg-emerald-700 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
              >
                Approve All Proposed ({proposedIds.length})
              </button>
            )}
          </div>
        </div>
        {!evidence.length ? (
          <p className="text-xs text-slate-500">No evidence items match this filter.</p>
        ) : (
          <div className="max-h-96 overflow-y-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-1.5 pr-3">Claim</th>
                  <th className="py-1.5 pr-3">Context</th>
                  <th className="py-1.5 pr-3">Source / Locator</th>
                  <th className="py-1.5 pr-3">Status</th>
                  <th className="py-1.5">Review</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {evidence.map((ev) => (
                  <tr key={ev.id}>
                    <td className="py-2 pr-3 font-medium text-slate-900">
                      {ev.fact_type}: {ev.fact_value}
                    </td>
                    <td className="py-2 pr-3 text-slate-600">{ev.context}</td>
                    <td className="py-2 pr-3 text-slate-600">
                      {ev.source_label} ({ev.locator})
                    </td>
                    <td className="py-2 pr-3">
                      <span
                        className={`rounded px-1.5 py-0.5 font-medium ${
                          ev.verification_status === "verified"
                            ? "bg-emerald-100 text-emerald-800"
                            : ev.verification_status === "conflicting"
                              ? "bg-rose-100 text-rose-800"
                              : "bg-amber-100 text-amber-800"
                        }`}
                      >
                        {ev.verification_status}
                      </span>
                    </td>
                    <td className="space-x-2 py-2">
                      {ev.verification_status === "conflicting" ? (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void onReview({ resolve_conflict_keep_id: ev.id })}
                          className="text-blue-700 hover:underline"
                        >
                          Keep This Claim
                        </button>
                      ) : (
                        <>
                          {ev.verification_status !== "verified" && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void onReview({ approve_ids: [ev.id] })}
                              className="text-emerald-700 hover:underline"
                            >
                              Approve
                            </button>
                          )}
                          {ev.verification_status !== "rejected" && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void onReview({ reject_ids: [ev.id] })}
                              className="text-rose-700 hover:underline"
                            >
                              Reject
                            </button>
                          )}
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void onUpdateIdentity({
              name: idName.trim() || undefined,
              email: idEmail.trim() || undefined,
              phone: idPhone.trim() || undefined,
              city: idCity.trim() || undefined,
              linkedin_url: idLinkedin.trim() || undefined,
              github_url: idGithub.trim() || undefined,
              work_authorization: idWorkAuth.trim() || undefined,
            });
          }}
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2 className="text-sm font-semibold text-slate-900">
            Extended Application Identity (Local Only — Never Sent to Cloud LLMs)
          </h2>
          <div className="grid grid-cols-2 gap-2 text-xs">
            <input
              type="text"
              placeholder={`Name (${localIdentity?.name ?? "Full Name"})`}
              value={idName}
              onChange={(e) => setIdName(e.target.value)}
              className="rounded border border-slate-300 px-2.5 py-1.5"
            />
            <input
              type="email"
              placeholder={`Email (${localIdentity?.email ?? "you@example.com"})`}
              value={idEmail}
              onChange={(e) => setIdEmail(e.target.value)}
              className="rounded border border-slate-300 px-2.5 py-1.5"
            />
            <input
              type="text"
              placeholder={`Phone (${localIdentity?.phone ?? "+91-..."})`}
              value={idPhone}
              onChange={(e) => setIdPhone(e.target.value)}
              className="rounded border border-slate-300 px-2.5 py-1.5"
            />
            <input
              type="text"
              placeholder={`City (${localIdentity?.city ?? "Bengaluru"})`}
              value={idCity}
              onChange={(e) => setIdCity(e.target.value)}
              className="rounded border border-slate-300 px-2.5 py-1.5"
            />
            <input
              type="url"
              placeholder={`LinkedIn URL (${localIdentity?.linkedin_url ?? "https://linkedin.com/in/..."})`}
              value={idLinkedin}
              onChange={(e) => setIdLinkedin(e.target.value)}
              className="rounded border border-slate-300 px-2.5 py-1.5"
            />
            <input
              type="url"
              placeholder={`GitHub URL (${localIdentity?.github_url ?? "https://github.com/..."})`}
              value={idGithub}
              onChange={(e) => setIdGithub(e.target.value)}
              className="rounded border border-slate-300 px-2.5 py-1.5"
            />
          </div>
          <input
            type="text"
            placeholder={`Work Authorization (${localIdentity?.work_authorization ?? "Authorized to work in India"})`}
            value={idWorkAuth}
            onChange={(e) => setIdWorkAuth(e.target.value)}
            className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs"
          />
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Save Private Identity Locally
          </button>
        </form>

        <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="text-sm font-semibold text-slate-900">
            Approved Q&amp;A Bank (Local Reusable Screening Answers)
          </h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!qaQuestion.trim() || !qaAnswer.trim()) return;
              void onUpsertQa({
                question_pattern: qaQuestion.trim(),
                answer_text: qaAnswer.trim(),
              }).then(() => {
                setQaQuestion("");
                setQaAnswer("");
              });
            }}
            className="space-y-2 text-xs"
          >
            <input
              type="text"
              placeholder="Question pattern (e.g. Notice period, Expected graduation year)"
              value={qaQuestion}
              onChange={(e) => setQaQuestion(e.target.value)}
              className="w-full rounded border border-slate-300 px-2.5 py-1.5"
            />
            <textarea
              rows={2}
              placeholder="Approved answer"
              value={qaAnswer}
              onChange={(e) => setQaAnswer(e.target.value)}
              className="w-full rounded border border-slate-300 px-2.5 py-1.5"
            />
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              Save Approved Q&amp;A
            </button>
          </form>
          {qaBank.length > 0 && (
            <div className="max-h-40 space-y-1.5 overflow-y-auto pt-2 text-xs">
              {qaBank.map((q) => (
                <div
                  key={q.id}
                  className="flex items-start justify-between gap-2 rounded border border-slate-100 bg-slate-50 p-2"
                >
                  <div>
                    <div className="font-medium text-slate-900">{q.question_pattern}</div>
                    <div className="text-slate-600">{q.answer_text}</div>
                  </div>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void onDeleteQa(q.id)}
                    className="text-rose-700 hover:underline"
                  >
                    Delete
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
