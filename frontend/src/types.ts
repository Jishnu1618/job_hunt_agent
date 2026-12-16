export type TriageStatus = "NEW" | "SHORTLISTED" | "SKIPPED" | "ARCHIVED";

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
    enable_local_llm: boolean;
    enable_gmail_sync: boolean;
    enable_form_assistant: boolean;
  };
}

export interface JobScoreSummary {
  eligibility: "eligible" | "needs_review" | "ineligible";
  score: number;
  recommended_resume_id: string | null;
  matched_skills: string[];
  missing_required_skills: string[];
  unknowns: string[];
  hard_blockers: string[];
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
  active: boolean;
  possible_duplicate_of_id: number | null;
  canonical_url: string | null;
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
