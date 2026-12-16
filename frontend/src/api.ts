import type {
  ApplicationItem,
  HealthResponse,
  InboxReviewItem,
  JobDetail,
  JobListItem,
  ResumeOption,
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

  listJobs: (params?: { activeOnly?: boolean; triageStatus?: TriageStatus | ""; limit?: number }) => {
    const search = new URLSearchParams();
    search.set("active_only", String(params?.activeOnly ?? true));
    if (params?.triageStatus) {
      search.set("triage_status", params.triageStatus);
    }
    search.set("limit", String(params?.limit ?? 100));
    return apiRequest<JobListItem[]>(`/api/jobs?${search.toString()}`);
  },

  getJob: (jobId: number) => apiRequest<JobDetail>(`/api/jobs/${jobId}`),

  rankJobs: () => apiRequest<{ ranked_count: number; cache_hits: number }>("/api/jobs/rank", { method: "POST" }),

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

  updateJobTriage: (jobId: number, triage_status: TriageStatus) =>
    apiRequest<{ id: number; triage_status: TriageStatus }>(`/api/jobs/${jobId}/triage`, {
      method: "PATCH",
      body: JSON.stringify({ triage_status }),
    }),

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

  listInboxReview: (reviewState: string | null = "PENDING") => {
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

  listTasks: (openOnly = true) =>
    apiRequest<TaskItem[]>(`/api/tasks?open_only=${String(openOnly)}`),

  updateTaskStatus: (taskId: number, status: TaskStatus) =>
    apiRequest<{ id: number; status: TaskStatus }>(`/api/tasks/${taskId}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
};
