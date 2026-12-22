import type {
  ApplicationAttemptItem,
  ApplicationItem,
  ApplicationWorkerStatus,
  DiscoveryStatusResponse,
  EmailDraftItem,
  EmailTone,
  GmailOAuthStatus,
  HealthResponse,
  InboxReviewItem,
  JobDetail,
  JobListItem,
  LocalIdentityConfig,
  ProfileOverviewResponse,
  ProfileSourceType,
  QaBankItem,
  QueueState,
  ResumeOption,
  SourceConfigItem,
  SourcesResponse,
  TaskItem,
  TaskStatus,
  TriageStatus,
} from "./types";

let cachedCsrfToken: string | null = null;

async function ensureSession(): Promise<string> {
  if (cachedCsrfToken) {
    return cachedCsrfToken;
  }
  const resp = await fetch("/api/session", { credentials: "same-origin" });
  if (!resp.ok) {
    throw new Error(`Session initialization failed (${resp.status})`);
  }
  const data = (await resp.json()) as { csrf_token: string };
  cachedCsrfToken = data.csrf_token;
  return cachedCsrfToken;
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  retryOnAuth = true,
): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  const isMutation = method !== "GET" && method !== "HEAD";
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  if (path !== "/api/health") {
    const csrf = await ensureSession();
    if (isMutation) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const resp = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
  });

  if (resp.status === 401 && retryOnAuth && path !== "/api/health") {
    cachedCsrfToken = null;
    await ensureSession();
    return apiRequest<T>(path, options, false);
  }

  if (!resp.ok) {
    let message = `Request failed (${resp.status})`;
    try {
      const errBody = (await resp.json()) as { detail?: string };
      if (errBody.detail) {
        message = errBody.detail;
      }
    } catch {
      // Ignore non-JSON error payloads.
    }
    throw new Error(message);
  }

  return (await resp.json()) as T;
}

export const api = {
  getHealth: () => apiRequest<HealthResponse>("/api/health"),

  listJobs: (params?: {
    activeOnly?: boolean;
    triageStatus?: TriageStatus | "";
    queueState?: QueueState | "";
    eligibility?: string;
    highFit?: boolean;
    search?: string;
    limit?: number;
  }) => {
    const search = new URLSearchParams();
    search.set("active_only", String(params?.activeOnly ?? true));
    if (params?.triageStatus) search.set("triage_status", params.triageStatus);
    if (params?.queueState) search.set("queue_state", params.queueState);
    if (params?.eligibility) search.set("eligibility", params.eligibility);
    if (params?.highFit) search.set("high_fit", "true");
    if (params?.search) search.set("search", params.search);
    search.set("limit", String(params?.limit ?? 200));
    return apiRequest<JobListItem[]>(`/api/jobs?${search.toString()}`);
  },

  getJob: (jobId: number) => apiRequest<JobDetail>(`/api/jobs/${jobId}`),

  rankJobs: (useLlm = false) =>
    apiRequest<{ ranked_count: number; cache_hits: number }>("/api/jobs/rank", {
      method: "POST",
      body: JSON.stringify({ use_llm: useLlm, use_cache: true }),
    }),

  importJob: (payload: {
    company: string;
    title?: string;
    url?: string;
    jd_text?: string;
    location?: string;
  }) =>
    apiRequest<{ id: number; company: string; title: string; triage_status: TriageStatus }>(
      "/api/jobs/import",
      { method: "POST", body: JSON.stringify(payload) },
    ),

  patchJob: (
    jobId: number,
    payload: {
      direct_job_url?: string;
      mark_verified?: boolean;
      title?: string;
      company?: string;
      location?: string;
      jd_text?: string;
      queue_state?: QueueState;
    },
  ) =>
    apiRequest<JobListItem>(`/api/jobs/${jobId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  mergeJobs: (keepId: number, dupId: number) =>
    apiRequest<{ keep_job_id: number; archived_duplicate_id: number }>(
      `/api/jobs/${keepId}/merge/${dupId}`,
      { method: "POST" },
    ),

  splitDuplicate: (jobId: number) =>
    apiRequest<{ job_id: number; possible_duplicate_of_id: number | null }>(
      `/api/jobs/${jobId}/split-duplicate`,
      { method: "POST" },
    ),

  updateJobTriage: (jobId: number, triage_status: TriageStatus) =>
    apiRequest<{ id: number; triage_status: TriageStatus }>(`/api/jobs/${jobId}/triage`, {
      method: "PATCH",
      body: JSON.stringify({ triage_status }),
    }),

  listSources: () => apiRequest<SourcesResponse>("/api/sources"),

  saveSource: (source: SourceConfigItem) =>
    apiRequest<SourcesResponse>("/api/sources", {
      method: "POST",
      body: JSON.stringify(source),
    }),

  patchSource: (
    sourceId: string,
    patch: Partial<Pick<SourceConfigItem, "enabled" | "access_status" | "priority" | "start_url">>,
  ) =>
    apiRequest<SourceConfigItem>(`/api/sources/${encodeURIComponent(sourceId)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),

  getProfileOverview: (statusFilter = "") => {
    const q = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
    return apiRequest<ProfileOverviewResponse>(`/api/profile/evidence${q}`);
  },

  importProfile: (payload: {
    source_type: ProfileSourceType;
    label?: string;
    url?: string;
    content?: string;
    file_name?: string;
    file_base64?: string;
  }) =>
    apiRequest<{
      source_id: number;
      import_status: string;
      proposed_count: number;
      conflicting_count: number;
      warning: string | null;
    }>("/api/profile/import", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  reviewProfileEvidence: (payload: {
    approve_ids?: number[];
    reject_ids?: number[];
    resolve_conflict_keep_id?: number | null;
  }) =>
    apiRequest<{ approved: number; rejected: number }>("/api/profile/review", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  buildProfileSnapshot: (preferences?: {
    role_families?: string[];
    locations?: string[];
    max_required_experience_years?: number;
    avoid_roles?: string[];
  }) =>
    apiRequest<{ version_number: number; master_verified_skills: string[] }>(
      "/api/profile/snapshot",
      {
        method: "POST",
        body: JSON.stringify(preferences ?? {}),
      },
    ),

  deleteProfileSource: (sourceId: number) =>
    apiRequest<{ source_id: number; stale_claims: number; invalidated_scores: number }>(
      `/api/profile/sources/${sourceId}`,
      { method: "DELETE" },
    ),

  getDiscoveryStatus: () => apiRequest<DiscoveryStatusResponse>("/api/discovery/runs"),

  startDiscoveryRun: (sourceId?: string) =>
    apiRequest<{ active: boolean; mode: string | null }>("/api/discovery/runs", {
      method: "POST",
      body: JSON.stringify({ source_id: sourceId ?? null }),
    }),

  cancelDiscovery: () =>
    apiRequest<{ active: boolean; cancel_requested: boolean }>("/api/discovery/cancel", {
      method: "POST",
    }),

  intakeUrls: (urlsText: string) =>
    apiRequest<{
      submitted_count: number;
      jobs_created_or_updated: number;
      saved_source_reviews: number;
      restricted_count: number;
    }>("/api/intake/urls", {
      method: "POST",
      body: JSON.stringify({ urls_text: urlsText }),
    }),

  intakeHiringPost: (payload: {
    text: string;
    post_url?: string;
    company?: string;
    title?: string;
    location?: string;
  }) =>
    apiRequest<{ intake_id: number; job_id: number | null; queue_state: string | null }>(
      "/api/intake/post",
      { method: "POST", body: JSON.stringify(payload) },
    ),

  intakePastedJd: (payload: {
    company: string;
    title: string;
    jd_text: string;
    direct_job_url?: string;
    location?: string;
  }) =>
    apiRequest<{ intake_id: number; job_id: number | null; queue_state: string | null }>(
      "/api/intake/paste",
      { method: "POST", body: JSON.stringify(payload) },
    ),

  exportJobs: async (fmt: "csv" | "json", params?: { queueState?: string; highFit?: boolean }) => {
    await ensureSession();
    const qs = new URLSearchParams({ format: fmt });
    if (params?.queueState) qs.set("queue_state", params.queueState);
    if (params?.highFit) qs.set("high_fit", "true");
    const resp = await fetch(`/api/export?${qs.toString()}`, { credentials: "same-origin" });
    if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
    return resp.text();
  },

  listResumes: () => apiRequest<ResumeOption[]>("/api/resumes"),

  listApplications: () => apiRequest<ApplicationItem[]>("/api/applications"),

  createApplication: (payload: {
    job_id: number;
    confirmed: boolean;
    submitted_resume_id?: number | null;
    submitted_at?: string | null;
    allow_reapply?: boolean;
  }) =>
    apiRequest<{
      application_id: number;
      job_id: number;
      recruitment_status: string;
      warnings: string[];
    }>("/api/applications", { method: "POST", body: JSON.stringify(payload) }),

  addApplicationEvent: (
    applicationId: number,
    payload: { event_type: string; summary: string; new_status?: string | null },
  ) =>
    apiRequest<{ application_id: number; recruitment_status: string; event_id: number }>(
      `/api/applications/${applicationId}/events`,
      { method: "POST", body: JSON.stringify(payload) },
    ),

  listInboxReview: (reviewState = "PENDING") => {
    const query = reviewState ? `?review_state=${encodeURIComponent(reviewState)}` : "";
    return apiRequest<InboxReviewItem[]>(`/api/inbox/review${query}`);
  },

  resolveInboxItem: (
    emailId: number,
    payload: {
      action: "accept" | "dismiss";
      target_application_id?: number | null;
      override_status?: string | null;
      create_off_system?: boolean;
      off_system_company?: string | null;
      off_system_title?: string | null;
    },
  ) =>
    apiRequest<{
      email_id: number;
      review_state: string;
      application_id: number | null;
      created_off_system_application: boolean;
      warnings: string[];
    }>(`/api/inbox/review/${emailId}`, { method: "PATCH", body: JSON.stringify(payload) }),

  listTasks: (openOnly = true) => apiRequest<TaskItem[]>(`/api/tasks?open_only=${openOnly}`),

  updateTaskStatus: (taskId: number, status: TaskStatus) =>
    apiRequest<{ id: number; status: TaskStatus }>(`/api/tasks/${taskId}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),

  listAttempts: () => apiRequest<ApplicationAttemptItem[]>("/api/applications/attempts"),

  getApplicationWorkerStatus: () =>
    apiRequest<ApplicationWorkerStatus>("/api/applications/worker-status"),

  prepareAttempt: (payload: { job_id: number; resume_id?: number | null }) =>
    apiRequest<ApplicationAttemptItem>("/api/applications/attempts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  runAttempt: (attemptId: number, headless = false) =>
    apiRequest<ApplicationWorkerStatus>(`/api/applications/attempts/${attemptId}/run`, {
      method: "POST",
      body: JSON.stringify({ headless }),
    }),

  approveAttemptFields: (
    attemptId: number,
    decisions: Array<{
      field_fill_id: number;
      decision: "approve" | "reject" | "skip";
      approved_value?: string | null;
    }>,
  ) =>
    apiRequest<ApplicationAttemptItem>(
      `/api/applications/attempts/${attemptId}/approve-fields`,
      { method: "POST", body: JSON.stringify({ decisions }) },
    ),

  confirmAttemptSubmitted: (attemptId: number, confirmed: boolean) =>
    apiRequest<{
      application_id: number;
      job_id: number;
      recruitment_status: string;
      warnings: string[];
    }>(`/api/applications/attempts/${attemptId}/confirm-submitted`, {
      method: "POST",
      body: JSON.stringify({ confirmed }),
    }),

  abortAttempt: (attemptId: number) =>
    apiRequest<ApplicationAttemptItem>(`/api/applications/attempts/${attemptId}/abort`, {
      method: "POST",
    }),

  getLocalIdentity: () => apiRequest<LocalIdentityConfig>("/api/profile/identity"),

  patchLocalIdentity: (payload: Partial<LocalIdentityConfig>) =>
    apiRequest<LocalIdentityConfig>("/api/profile/identity", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  listQaBank: () => apiRequest<QaBankItem[]>("/api/profile/qa-bank"),

  upsertQaBank: (payload: {
    question_pattern: string;
    answer_text: string;
    canonical_key?: string | null;
    approved?: boolean;
  }) =>
    apiRequest<QaBankItem>("/api/profile/qa-bank", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deleteQaBank: (entryId: number) =>
    apiRequest<{ deleted_id: number }>(`/api/profile/qa-bank/${entryId}`, { method: "DELETE" }),

  listEmailDrafts: () => apiRequest<EmailDraftItem[]>("/api/email-drafts"),

  generateEmailDraft: (payload: {
    recipient_email: string;
    job_id?: number | null;
    resume_id?: number | null;
    company?: string;
    role_title?: string;
    job_description?: string;
    tone?: EmailTone;
    save_to_gmail?: boolean;
  }) =>
    apiRequest<EmailDraftItem>("/api/email-drafts/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  patchEmailDraft: (
    draftId: number,
    payload: {
      recipient_email?: string;
      subject?: string;
      body_text?: string;
      resume_id?: number | null;
      clear_resume?: boolean;
    },
  ) =>
    apiRequest<EmailDraftItem>(`/api/email-drafts/${draftId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  saveEmailDraftToGmail: (draftId: number) =>
    apiRequest<EmailDraftItem>(`/api/email-drafts/${draftId}/save-to-gmail`, {
      method: "POST",
    }),

  deleteEmailDraft: (draftId: number) =>
    apiRequest<{ deleted_id: number }>(`/api/email-drafts/${draftId}`, { method: "DELETE" }),

  getGmailOAuthStatus: () => apiRequest<GmailOAuthStatus>("/api/gmail/oauth/status"),

  saveGmailOAuthClient: (payload: { client_id: string; client_secret?: string }) =>
    apiRequest<GmailOAuthStatus>("/api/gmail/oauth/client", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  startGmailOAuth: () =>
    apiRequest<{ auth_url: string }>("/api/gmail/oauth/start", { method: "POST" }),

  disconnectGmailOAuth: () =>
    apiRequest<GmailOAuthStatus>("/api/gmail/oauth/disconnect", { method: "POST" }),
};
