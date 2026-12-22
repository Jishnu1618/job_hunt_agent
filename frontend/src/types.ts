export type TriageStatus = "NEW" | "SHORTLISTED" | "SKIPPED" | "ARCHIVED";

export type QueueState =
  | "ready"
  | "needs_link"
  | "needs_review"
  | "unscreened"
  | "not_relevant"
  | "archived";

export type TaskStatus = "OPEN" | "DONE" | "DISMISSED";

export type RecruitmentStatus =
  | "APPLIED"
  | "OA"
  | "INTERVIEW"
  | "OFFER"
  | "OFFER_ACCEPTED"
  | "OFFER_DECLINED"
  | "REJECTED"
  | "WITHDRAWN";

export interface HealthResponse {
  status: string;
  database_ready: boolean;
  profile_ready: boolean;
  scoring_ready: boolean;
  config: {
    api_host: string;
    api_port: number;
    enable_public_llm: boolean;
    public_llm_provider: string;
    bulk_public_llm_provider?: string;
    enable_sanitized_cloud_planning?: boolean;
    enable_local_llm: boolean;
    enable_gmail_sync: boolean;
    enable_form_assistant: boolean;
  };
}

export interface EvidencePair {
  requirement_id: string;
  requirement: string;
  match_state: "matched" | "partial" | "missing" | "unknown" | "not_applicable";
  candidate_evidence_ids: string[];
  note: string;
}

export interface ResumeScoreDetail {
  resume_id: string;
  score: number;
  lower_score: number;
  upper_score: number;
  coverage: number;
  matched_skills: string[];
  missing_from_resume: string[];
}

export interface JobScoreSummary {
  eligibility: "eligible" | "needs_review" | "ineligible";
  score: number;
  fit_lower: number;
  fit_upper: number;
  evidence_coverage: number;
  score_status: "complete" | "provisional";
  high_fit: boolean;
  recommended_resume_id: string | null;
  runner_up_resume_id: string | null;
  resume_scores: Record<string, number>;
  resume_details?: ResumeScoreDetail[];
  missing_from_recommended_resume?: string[];
  matched_skills: string[];
  missing_required_skills: string[];
  missing_preferred_skills?: string[];
  unknowns: string[];
  hard_blockers: string[];
  evidence_pairs?: EvidencePair[];
  synonym_matches?: string[];
  extraction_source?: string;
  rationale: string;
  stale: boolean;
}

export interface JobListItem {
  id: number;
  company: string;
  title: string;
  location: string | null;
  remote_type: string;
  triage_status: TriageStatus;
  queue_state: QueueState;
  direct_job_url: string | null;
  post_url: string | null;
  link_verification_state: string;
  missing_fields: string[];
  source_kind: string;
  active: boolean;
  possible_duplicate_of_id: number | null;
  canonical_url: string | null;
  posted_at: string | null;
  last_seen_at: string | null;
  latest_score: JobScoreSummary | null;
}

export interface JobSourceItem {
  id: number;
  provider: string;
  board_id: string;
  external_id: string | null;
  source_url: string;
  active: boolean;
}

export interface JobDetail extends JobListItem {
  requisition_id: string | null;
  jd_text: string;
  sources: JobSourceItem[];
}

export interface ResumeOption {
  id: number;
  label: string;
  version: string;
  active: boolean;
}

export type SourceKind = "aggregator" | "company_portal" | "hiring_post" | "ats_feed";
export type SourceAccessMode = "browser" | "manual_import" | "api";
export type SourceAccessStatus = "pending_review" | "approved" | "restricted";

export interface SourceConfigItem {
  id: string;
  name: string;
  kind: SourceKind;
  priority: number;
  start_url: string | null;
  allowed_hosts: string[];
  access_mode: SourceAccessMode;
  access_status: SourceAccessStatus;
  enabled: boolean;
}

export interface DiscoveryLimits {
  total_run_seconds: number;
  per_source_seconds: number;
  per_source_actions: number;
  per_source_pages: number;
  per_source_detail_reads: number;
  per_source_llm_calls: number;
  total_llm_calls: number;
  max_retries: number;
  max_parallel_sources: number;
}

export interface SourcesResponse {
  configured: boolean;
  sources: SourceConfigItem[];
  limits: DiscoveryLimits;
  latest_runs: Record<
    string,
    {
      id: number;
      status: string;
      jobs_inserted: number;
      stop_reason: string | null;
      ended_at: string | null;
    }
  >;
}

export interface DiscoveryRunItem {
  id: number;
  source_id: string;
  status: string;
  actions_used: number;
  pages_visited: number;
  detail_reads: number;
  llm_calls_used: number;
  jobs_inserted: number;
  stop_reason: string | null;
  started_at: string | null;
  ended_at: string | null;
}

export interface DiscoveryStatusResponse {
  worker: {
    active: boolean;
    mode: string | null;
    target_source_id: string | null;
    cancel_requested: boolean;
    last_error: string | null;
    last_summary: Record<string, unknown> | null;
  };
  runs: DiscoveryRunItem[];
  intake_counts: Record<string, number>;
  intake_reviews: Array<{
    id: number;
    input_kind: string;
    detected_category: string;
    status: string;
    source_url: string | null;
    note: string;
    created_at: string;
  }>;
}

export type ProfileSourceType =
  | "resume"
  | "portfolio"
  | "transcript"
  | "github"
  | "project"
  | "coursework";

export interface ProfileOverviewResponse {
  sources: Array<{
    id: number;
    source_type: ProfileSourceType | string;
    label: string;
    version: number;
    import_status: string;
    created_at: string;
  }>;
  evidence: Array<{
    id: number;
    source_id: number;
    source_type: string;
    source_label: string;
    fact_type: string;
    fact_value: string;
    context: string;
    locator: string;
    excerpt: string;
    verification_status: "proposed" | "verified" | "conflicting" | "rejected" | "stale" | string;
  }>;
  resumes: Array<{
    id: number;
    label: string;
    version: string;
    active: boolean;
    skill_tags: string[];
    evidence_ids: string[];
  }>;
  latest_snapshot: {
    version_number: number;
    created_at: string;
    snapshot: {
      skills?: Array<{ name: string; contexts: string[]; status: string }>;
      projects?: string[];
      coursework?: string[];
      resume_coverage?: Record<string, string[]>;
    };
    preferences: {
      role_families?: string[];
      locations?: string[];
      max_required_experience_years?: number;
      avoid_roles?: string[];
    };
  } | null;
}

export interface ApplicationEventItem {
  id: number;
  event_type: string;
  summary: string;
  source: string;
  recorded_at: string;
}

export interface ApplicationItem {
  id: number;
  job_id: number | null;
  submitted_resume_id: number | null;
  submitted_resume_label: string | null;
  company_snapshot: string;
  title_snapshot: string;
  recruitment_status: RecruitmentStatus | string;
  submitted_at: string | null;
  confirmation_type: string;
  follow_up_due: boolean;
  likely_inactive: boolean;
  days_since_activity: number;
  events: ApplicationEventItem[];
}

export interface ProposedInboxEvent {
  classification: string;
  proposed_status: string | null;
  company_hint: string | null;
  role_hint: string | null;
  deadline_at: string | null;
  timezone: string | null;
  deadline_uncertain: boolean;
  stale_message: boolean;
  match_ambiguous: boolean;
  candidate_application_ids: number[];
  excerpt: string;
}

export interface InboxReviewItem {
  id: number;
  gmail_message_id: string;
  thread_id: string;
  received_at: string;
  sender: string;
  subject: string;
  classification: string;
  review_state: string;
  matched_application_id: number | null;
  proposal: ProposedInboxEvent;
}

export interface TaskItem {
  id: number;
  application_id: number | null;
  task_type: string;
  title: string;
  due_at: string | null;
  timezone: string | null;
  status: TaskStatus;
  event_id: number | null;
}

export interface ApplicationFieldFillItem {
  id: number;
  page_step: number;
  element_id: string | null;
  field_key: string;
  field_label: string;
  field_kind: string;
  source_type: string;
  evidence_ids: string[];
  proposed_value: string;
  approved_value: string | null;
  approval_status: string;
  fill_status: string;
  error_message: string | null;
}

export interface ApplicationAttemptItem {
  id: number;
  job_id: number;
  job_title: string;
  job_company: string;
  resume_id: number | null;
  resume_label: string | null;
  target_url: string;
  allowed_hosts: string[];
  status: string;
  current_page_url: string | null;
  wizard_step: number;
  actions_used: number;
  llm_calls_used: number;
  stop_reason: string | null;
  human_reason: string | null;
  history: string[];
  confirmed_application_id: number | null;
  started_at: string | null;
  ended_at: string | null;
  updated_at: string | null;
  fields: ApplicationFieldFillItem[];
}

export interface ApplicationWorkerStatus {
  active: boolean;
  attempt_id: number | null;
  last_error: string | null;
  last_summary: Record<string, unknown> | null;
}

export interface LocalIdentityConfig {
  name: string;
  email: string;
  phone?: string | null;
  work_authorization?: string | null;
  notice_period_days?: number | null;
  expected_salary_text?: string | null;
  portfolio_url?: string | null;
  address_line?: string | null;
  city?: string | null;
  state?: string | null;
  postal_code?: string | null;
  country?: string | null;
  linkedin_url?: string | null;
  github_url?: string | null;
  highest_degree?: string | null;
  gpa_text?: string | null;
}

export interface QaBankItem {
  id: number;
  question_pattern: string;
  canonical_key: string | null;
  answer_text: string;
  scope: string;
  evidence_ids: string[];
  approved: boolean;
}

export type EmailTone = "concise" | "enthusiastic" | "referral";

export interface EmailDraftItem {
  id: number;
  job_id: number | null;
  resume_id: number | null;
  recipient_email: string;
  company: string;
  role_title: string;
  job_description: string;
  tone: EmailTone | string;
  subject: string;
  body_text: string;
  grounded_evidence: string[];
  generation_source: string;
  gmail_draft_id: string | null;
  gmail_message_id: string | null;
  status: "drafted" | "saved_to_gmail" | "gmail_error" | string;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface GmailOAuthStatus {
  client_configured: boolean;
  client_id_preview: string | null;
  connected: boolean;
  scope: string;
}
