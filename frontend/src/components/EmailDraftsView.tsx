import { useState, type FormEvent } from "react";
import type {
  EmailDraftItem,
  EmailTone,
  GmailOAuthStatus,
  JobListItem,
  ResumeOption,
} from "../types";

interface EmailDraftsViewProps {
  drafts: EmailDraftItem[];
  gmailStatus: GmailOAuthStatus | null;
  jobs: JobListItem[];
  resumes: ResumeOption[];
  onGenerateDraft: (payload: {
    recipient_email: string;
    job_id?: number | null;
    resume_id?: number | null;
    company?: string;
    role_title?: string;
    job_description?: string;
    tone?: EmailTone;
    save_to_gmail?: boolean;
  }) => Promise<void>;
  onPatchDraft: (
    draftId: number,
    payload: {
      recipient_email?: string;
      subject?: string;
      body_text?: string;
    },
  ) => Promise<void>;
  onSaveToGmail: (draftId: number) => Promise<void>;
  onDeleteDraft: (draftId: number) => Promise<void>;
  onSaveGmailClient: (payload: { client_id: string; client_secret?: string }) => Promise<void>;
  onConnectGmail: () => Promise<void>;
  onDisconnectGmail: () => Promise<void>;
  busy: boolean;
}

export function EmailDraftsView({
  drafts,
  gmailStatus,
  jobs,
  resumes,
  onGenerateDraft,
  onPatchDraft,
  onSaveToGmail,
  onDeleteDraft,
  onSaveGmailClient,
  onConnectGmail,
  onDisconnectGmail,
  busy,
}: EmailDraftsViewProps) {
  const [selectedJobId, setSelectedJobId] = useState<string>("");
  const [recipientEmail, setRecipientEmail] = useState("");
  const [company, setCompany] = useState("");
  const [roleTitle, setRoleTitle] = useState("");
  const [jobDescription, setJobDescription] = useState("");
  const [tone, setTone] = useState<EmailTone>("concise");
  const [resumeId, setResumeId] = useState<string>("");

  const [showOAuthSetup, setShowOAuthSetup] = useState(false);
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");

  const [edits, setEdits] = useState<
    Record<number, { recipient_email: string; subject: string; body_text: string }>
  >({});

  function handleSelectJob(rawId: string) {
    setSelectedJobId(rawId);
    if (!rawId) return;
    const match = jobs.find((j) => String(j.id) === rawId);
    if (match) {
      setCompany(match.company);
      setRoleTitle(match.title);
      if (match.latest_score?.recommended_resume_id) {
        const resMatch = resumes.find(
          (r) => `${r.label}_${r.version}` === match.latest_score?.recommended_resume_id,
        );
        if (resMatch) setResumeId(String(resMatch.id));
      }
    }
  }

  async function submitCompose(saveToGmail: boolean) {
    await onGenerateDraft({
      recipient_email: recipientEmail.trim(),
      job_id: selectedJobId ? Number(selectedJobId) : null,
      resume_id: resumeId ? Number(resumeId) : null,
      company: company.trim(),
      role_title: roleTitle.trim(),
      job_description: jobDescription.trim(),
      tone,
      save_to_gmail: saveToGmail,
    });
    setRecipientEmail("");
    setJobDescription("");
  }

  async function handleOAuthClientSubmit(e: FormEvent) {
    e.preventDefault();
    await onSaveGmailClient({
      client_id: clientId.trim(),
      client_secret: clientSecret.trim(),
    });
    setClientId("");
    setClientSecret("");
    setShowOAuthSetup(false);
  }

  return (
    <div className="space-y-6">
      <section className="surface-card p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                Gmail Drafts Connection (Compose-Only, Never Auto-Sends)
              </h2>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                  gmailStatus?.connected
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-amber-100 text-amber-900"
                }`}
              >
                {gmailStatus?.connected ? "Connected" : "Not Connected"}
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              {gmailStatus?.client_configured
                ? `OAuth Client ready (${gmailStatus.client_id_preview ?? "configured"})`
                : "Configure your Google Desktop App OAuth Client ID once to push drafts to Gmail."}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => setShowOAuthSetup((v) => !v)}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {showOAuthSetup ? "Hide OAuth Setup" : "Configure OAuth Client"}
            </button>
            {gmailStatus?.client_configured && !gmailStatus.connected && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void onConnectGmail()}
                className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
              >
                Connect Gmail Drafts
              </button>
            )}
            {gmailStatus?.connected && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void onDisconnectGmail()}
                className="rounded-md border border-rose-200 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50"
              >
                Disconnect
              </button>
            )}
          </div>
        </div>

        {showOAuthSetup && (
          <form
            onSubmit={(e) => void handleOAuthClientSubmit(e)}
            className="panel-reveal mt-4 space-y-3 rounded-md border border-slate-200 bg-slate-50 p-4 text-xs"
          >
            <p className="text-slate-600">
              In Google Cloud Console: enable <strong>Gmail API</strong> -&gt; OAuth consent screen
              (add your Gmail as a Test User) -&gt; Create Credentials -&gt; OAuth Client ID (
              <strong>Desktop app</strong>). Stored locally in Windows Credential Manager.
            </p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <input
                required
                value={clientId}
                onChange={(e) => setClientId(e.target.value)}
                placeholder="Google OAuth Client ID *"
                className="rounded border border-slate-300 bg-white px-2.5 py-1.5"
              />
              <input
                type="password"
                value={clientSecret}
                onChange={(e) => setClientSecret(e.target.value)}
                placeholder="Client Secret (from Desktop App JSON)"
                className="rounded border border-slate-300 bg-white px-2.5 py-1.5"
              />
            </div>
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-slate-900 px-3 py-1.5 font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              Save OAuth Client
            </button>
          </form>
        )}
      </section>

      <section className="surface-card p-5">
        <div className="mb-3">
          <h2 className="text-base font-semibold text-slate-900">
            Draft Custom Application Email (Local PRIVATE Inference Only)
          </h2>
          <p className="text-xs text-slate-500">
            Grounded strictly in your verified local profile &amp; projects. Never leaks PII to cloud
            LLMs and never sends without your review in Gmail.
          </p>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submitCompose(false);
          }}
          className="space-y-3"
        >
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <div>
              <label className="block text-xs font-medium text-slate-700">Recipient Email *</label>
              <input
                required
                type="email"
                value={recipientEmail}
                onChange={(e) => setRecipientEmail(e.target.value)}
                placeholder="recruiter@company.com"
                className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700">
                Pre-fill from Saved Job (Optional)
              </label>
              <select
                value={selectedJobId}
                onChange={(e) => handleSelectJob(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              >
                <option value="">Custom JD / Manual details</option>
                {jobs.slice(0, 100).map((j) => (
                  <option key={j.id} value={String(j.id)}>
                    {j.company} — {j.title}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700">
                Attach Verified Resume (Optional)
              </label>
              <select
                value={resumeId}
                onChange={(e) => setResumeId(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              >
                <option value="">No PDF attachment</option>
                {resumes.map((r) => (
                  <option key={r.id} value={String(r.id)}>
                    {r.label} ({r.version})
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <input
              value={company}
              onChange={(e) => setCompany(e.target.value)}
              placeholder="Company name"
              className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
            <input
              value={roleTitle}
              onChange={(e) => setRoleTitle(e.target.value)}
              placeholder="Role title (e.g. Backend Engineering Intern)"
              className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
            <select
              value={tone}
              onChange={(e) => setTone(e.target.value as EmailTone)}
              className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
            >
              <option value="concise">Tone: Direct &amp; Concise</option>
              <option value="enthusiastic">Tone: Enthusiastic</option>
              <option value="referral">Tone: Referral Inquiry</option>
            </select>
          </div>

          <textarea
            rows={4}
            value={jobDescription}
            onChange={(e) => setJobDescription(e.target.value)}
            placeholder="Paste job description details, key skills, or recruiter note (leave blank if pre-filled from a saved job)"
            className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
          />

          <div className="flex flex-wrap items-center justify-end gap-2">
            <button
              type="submit"
              disabled={busy}
              className="rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
            >
              Generate Local Draft
            </button>
            <button
              type="button"
              disabled={busy || !recipientEmail.trim() || !gmailStatus?.connected}
              onClick={() => void submitCompose(true)}
              className="rounded-md bg-slate-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              Generate &amp; Save to Gmail Drafts
            </button>
          </div>
        </form>
      </section>

      <section className="surface-card p-5">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-base font-semibold text-slate-900">
            Saved Email Drafts ({drafts.length})
          </h2>
        </div>

        {drafts.length === 0 ? (
          <p className="py-6 text-center text-xs text-slate-500">
            No email drafts yet. Enter a recipient email and job description above to generate one.
          </p>
        ) : (
          <div className="space-y-4">
            {drafts.map((d) => {
              const cur = edits[d.id] ?? {
                recipient_email: d.recipient_email,
                subject: d.subject,
                body_text: d.body_text,
              };
              const isGmailSaved = d.status === "saved_to_gmail";
              return (
                <div
                  key={d.id}
                  className="card-hover rounded-md border border-slate-200 p-4 space-y-2.5 tabular-nums"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-semibold text-slate-900">Draft #{d.id}</span>
                      {(d.company || d.role_title) && (
                        <span className="text-slate-600">
                          {d.role_title || "Role"} {d.company ? `@ ${d.company}` : ""}
                        </span>
                      )}
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                          isGmailSaved
                            ? "bg-emerald-100 text-emerald-800"
                            : d.status === "gmail_error"
                              ? "bg-rose-100 text-rose-800"
                              : "bg-slate-100 text-slate-700"
                        }`}
                      >
                        {isGmailSaved ? `Gmail Draft (${d.gmail_draft_id})` : d.status}
                      </span>
                      <span className="text-slate-400">{d.generation_source}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void onPatchDraft(d.id, cur)}
                        className="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        Save Edits
                      </button>
                      <button
                        type="button"
                        disabled={busy || !gmailStatus?.connected}
                        onClick={() => void onSaveToGmail(d.id)}
                        className="rounded bg-slate-900 px-2.5 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                      >
                        {isGmailSaved ? "Re-save Gmail Draft" : "Save to Gmail Drafts"}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void onDeleteDraft(d.id)}
                        className="rounded border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
                      >
                        Delete
                      </button>
                    </div>
                  </div>

                  {d.error_message && (
                    <div className="rounded bg-rose-50 px-3 py-1.5 text-xs text-rose-800">
                      {d.error_message}
                    </div>
                  )}

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 text-xs">
                    <input
                      type="email"
                      value={cur.recipient_email}
                      onChange={(e) =>
                        setEdits((prev) => ({
                          ...prev,
                          [d.id]: { ...cur, recipient_email: e.target.value },
                        }))
                      }
                      className="rounded border border-slate-300 px-2.5 py-1.5"
                    />
                    <input
                      type="text"
                      value={cur.subject}
                      onChange={(e) =>
                        setEdits((prev) => ({
                          ...prev,
                          [d.id]: { ...cur, subject: e.target.value },
                        }))
                      }
                      className="rounded border border-slate-300 px-2.5 py-1.5 sm:col-span-2"
                    />
                  </div>
                  <textarea
                    rows={5}
                    value={cur.body_text}
                    onChange={(e) =>
                      setEdits((prev) => ({
                        ...prev,
                        [d.id]: { ...cur, body_text: e.target.value },
                      }))
                    }
                    className="w-full rounded border border-slate-300 p-2.5 text-xs leading-relaxed"
                  />
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
