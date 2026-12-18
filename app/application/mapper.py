"""Deterministic canonical mapper + single batched PRIVATE LLM mapper/drafter (A3)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.application.policy import FormFieldDescriptor, FormObservation, is_consent_or_legal_field
from app.application.qa_bank import QaBankItem, match_approved_qa_entry
from app.llm import LLMProvider, LLMRequest, ProviderUnavailableError, parse_structured_json
from app.profile.validator import CandidateProfile

ALLOWED_CANONICAL_KEYS: tuple[str, ...] = (
    "identity.name",
    "identity.email",
    "identity.phone",
    "identity.work_authorization",
    "identity.notice_period_days",
    "identity.expected_salary_text",
    "identity.portfolio_url",
    "identity.address_line",
    "identity.city",
    "identity.state",
    "identity.postal_code",
    "identity.country",
    "identity.linkedin_url",
    "identity.github_url",
    "identity.highest_degree",
    "identity.gpa_text",
    "education.degree",
    "education.graduation_year",
    "education.field_of_study",
    "screening_question",
    "unknown",
)

_CANONICAL_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("identity.email", re.compile(r"\b(?:e-?mail|email\s*address)\b", re.I)),
    ("identity.phone", re.compile(r"\b(?:phone|mobile|telephone|contact\s*number)\b", re.I)),
    ("identity.linkedin_url", re.compile(r"\blinkedin\b", re.I)),
    ("identity.github_url", re.compile(r"\bgithub\b", re.I)),
    (
        "identity.portfolio_url",
        re.compile(r"\b(?:portfolio|personal\s+website|website\s+url|blog)\b", re.I),
    ),
    ("identity.name", re.compile(r"\b(?:full\s*name|your\s*name|applicant\s*name|^name$)\b", re.I)),
    ("identity.city", re.compile(r"\b(?:city|current\s*location|town)\b", re.I)),
    ("identity.state", re.compile(r"\b(?:state|province|region)\b", re.I)),
    ("identity.postal_code", re.compile(r"\b(?:postal\s*code|zip\s*code|pin\s*code)\b", re.I)),
    ("identity.country", re.compile(r"\bcountry\b", re.I)),
    ("identity.address_line", re.compile(r"\b(?:street\s*address|address\s*line|address)\b", re.I)),
    (
        "identity.work_authorization",
        re.compile(r"\b(?:work\s*authorization|authorized\s+to\s+work|visa\s+sponsorship)\b", re.I),
    ),
    ("identity.notice_period_days", re.compile(r"\bnotice\s*period\b", re.I)),
    (
        "identity.expected_salary_text",
        re.compile(r"\b(?:expected\s*salary|compensation|ctc)\b", re.I),
    ),
    ("identity.gpa_text", re.compile(r"\b(?:gpa|cgpa|grade\s*point)\b", re.I)),
    (
        "education.graduation_year",
        re.compile(r"\b(?:graduation\s*year|year\s+of\s+graduation|expected\s+graduation)\b", re.I),
    ),
    ("education.field_of_study", re.compile(r"\b(?:major|field\s+of\s+study|discipline)\b", re.I)),
    (
        "identity.highest_degree",
        re.compile(r"\b(?:highest\s*degree|education\s*level|degree)\b", re.I),
    ),
]


class ProposedFieldMappingItem(BaseModel):
    """One batched mapping or grounded draft answer proposed by local PRIVATE LLM."""

    model_config = ConfigDict(extra="forbid")

    element_id: str = Field(min_length=1, max_length=64)
    canonical_key: str = Field(min_length=1, max_length=120)
    draft_answer: str = Field(default="", max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=10)
    needs_human_review: bool = True
    reason: str = Field(default="", max_length=300)


class BatchedFieldMappingResponse(BaseModel):
    """Single batched LLM response covering all unresolved fields on a form page."""

    model_config = ConfigDict(extra="forbid")

    mappings: list[ProposedFieldMappingItem] = Field(default_factory=list, max_length=45)


@dataclass(slots=True)
class PlannedFieldProposal:
    """Internal representation persisted into ApplicationFieldFill rows."""

    element_id: str
    field_key: str
    field_label: str
    field_kind: str
    source_type: str
    evidence_ids: list[str]
    proposed_value: str
    approval_status: str
    error_message: str | None = None


@dataclass(slots=True)
class BatchedMappingOutcome:
    """Result from Tier 1 deterministic + Tier 2 batched PRIVATE LLM mapping."""

    proposals: list[PlannedFieldProposal] = field(default_factory=list)
    llm_calls_used: int = 0
    warnings: list[str] = field(default_factory=list)


def resolve_canonical_value(canonical_key: str, profile: CandidateProfile) -> str | None:
    """Resolve a verified local profile value for a canonical key (never fabricated)."""
    mapping: dict[str, object | None] = {
        "identity.name": profile.identity.name,
        "identity.email": profile.identity.email,
        "identity.phone": profile.identity.phone,
        "identity.work_authorization": profile.identity.work_authorization,
        "identity.notice_period_days": (
            str(profile.identity.notice_period_days)
            if profile.identity.notice_period_days is not None
            else None
        ),
        "identity.expected_salary_text": profile.identity.expected_salary_text,
        "identity.portfolio_url": profile.identity.portfolio_url,
        "identity.address_line": profile.identity.address_line,
        "identity.city": profile.identity.city,
        "identity.state": profile.identity.state,
        "identity.postal_code": profile.identity.postal_code,
        "identity.country": profile.identity.country,
        "identity.linkedin_url": profile.identity.linkedin_url,
        "identity.github_url": profile.identity.github_url,
        "identity.highest_degree": profile.identity.highest_degree or profile.education.degree,
        "identity.gpa_text": profile.identity.gpa_text,
        "education.degree": profile.education.degree,
        "education.graduation_year": (
            str(profile.education.graduation_year)
            if profile.education.graduation_year is not None
            else None
        ),
        "education.field_of_study": profile.education.field_of_study,
    }
    raw = mapping.get(canonical_key)
    if raw is None:
        return None
    text = str(raw).strip()
    return text if text else None


def deterministic_match_field(field: FormFieldDescriptor) -> str | None:
    """Match unambiguous profile fields cleanly via label and HTML attribute patterns."""
    combined = " ".join([field.label, field.name_attr, field.id_attr, field.placeholder]).strip()
    if not combined:
        return None
    if field.kind == "email":
        return "identity.email"
    if field.kind == "tel":
        return "identity.phone"
    for canonical_key, pattern in _CANONICAL_RULES:
        if pattern.search(combined):
            return canonical_key
    return None


def _select_option_match(value: str, options: list[str]) -> str | None:
    if not options:
        return value
    low = value.strip().lower()
    for opt in options:
        if opt.strip().lower() == low:
            return opt
    for opt in options:
        if low in opt.strip().lower() or opt.strip().lower() in low:
            return opt
    return None


def map_form_fields_batched(
    observation: FormObservation,
    *,
    profile: CandidateProfile,
    qa_entries: list[QaBankItem],
    job_title: str,
    job_company: str,
    job_jd_excerpt: str,
    provider: LLMProvider | None,
) -> BatchedMappingOutcome:
    """Map page fields deterministically, then batch remaining items in one PRIVATE call."""
    outcome = BatchedMappingOutcome()
    unresolved: list[FormFieldDescriptor] = []

    for form_field in observation.fields:
        if form_field.kind == "file" or is_consent_or_legal_field(form_field):
            continue

        qa_hit = match_approved_qa_entry(qa_entries, form_field.label)
        if qa_hit is not None:
            matched_val = (
                _select_option_match(qa_hit.answer_text, form_field.options)
                if form_field.kind == "select"
                else qa_hit.answer_text
            )
            if matched_val is not None:
                outcome.proposals.append(
                    PlannedFieldProposal(
                        element_id=form_field.element_id,
                        field_key=qa_hit.canonical_key or f"qa_bank:{qa_hit.id}",
                        field_label=form_field.label,
                        field_kind=form_field.kind,
                        source_type="qa_bank",
                        evidence_ids=list(qa_hit.evidence_ids),
                        proposed_value=matched_val,
                        approval_status="auto_approved_verified",
                    )
                )
                continue

        canon_key = deterministic_match_field(form_field)
        if canon_key is not None:
            val = resolve_canonical_value(canon_key, profile)
            if val is not None:
                matched_opt = (
                    _select_option_match(val, form_field.options)
                    if form_field.kind == "select"
                    else val
                )
                if matched_opt is not None:
                    outcome.proposals.append(
                        PlannedFieldProposal(
                            element_id=form_field.element_id,
                            field_key=canon_key,
                            field_label=form_field.label,
                            field_kind=form_field.kind,
                            source_type="profile_identity",
                            evidence_ids=[],
                            proposed_value=matched_opt,
                            approval_status="auto_approved_verified",
                        )
                    )
                    continue

        unresolved.append(form_field)

    if not unresolved or provider is None:
        for form_field in unresolved:
            outcome.proposals.append(
                PlannedFieldProposal(
                    element_id=form_field.element_id,
                    field_key="screening_question" if form_field.kind == "textarea" else "unknown",
                    field_label=form_field.label,
                    field_kind=form_field.kind,
                    source_type="manual_override",
                    evidence_ids=[],
                    proposed_value="",
                    approval_status="pending_human",
                    error_message=(
                        "Needs owner input (no matching local fact or local LLM disabled)."
                    ),
                )
            )
        return outcome

    # Build verified evidence inventory so batched PRIVATE LLM can cite ONLY real evidence IDs.
    verified_evidence: list[dict[str, object]] = []
    valid_ev_ids: set[str] = set()
    for proj in profile.projects:
        valid_ev_ids.add(proj.id)
        verified_evidence.append(
            {
                "id": proj.id,
                "type": "project",
                "title": proj.title,
                "skills": proj.skills,
                "summary": proj.summary or "",
            }
        )
    for exp in profile.experience:
        valid_ev_ids.add(exp.id)
        verified_evidence.append(
            {
                "id": exp.id,
                "type": "experience",
                "title": f"{exp.title} @ {exp.company} ({exp.months} months)",
                "skills": exp.skills,
            }
        )

    prompt_payload = {
        "job": {
            "title": job_title,
            "company": job_company,
            "jd_excerpt": job_jd_excerpt[:2500],
        },
        "allowed_canonical_keys": list(ALLOWED_CANONICAL_KEYS),
        "verified_skills": [s.name for s in profile.skills if s.level == "ready"],
        "verified_coursework": profile.coursework[:25],
        "verified_evidence": verified_evidence[:25],
        "unresolved_fields": [
            {
                "element_id": f.element_id,
                "kind": f.kind,
                "label": f.label,
                "required": f.required,
                "options": f.options[:30],
            }
            for f in unresolved
        ],
    }

    req = LLMRequest(
        task_name="batched_application_field_mapping",
        classification="PRIVATE",
        system_prompt=(
            "You map unresolved job application form fields and draft concise screening answers "
            "using ONLY the verified local candidate data provided. Never invent experience, "
            "degrees, authorization, or evidence IDs. Respond strictly with ONE JSON object "
            "matching this exact schema (NO extra keys):\n"
            '{"mappings": [{"element_id": "<exact element_id>", '
            '"canonical_key": "<one of allowed_canonical_keys>", '
            '"draft_answer": "<concise answer or empty string>", '
            '"evidence_ids": ["<verified id from verified_evidence>"], '
            '"needs_human_review": true, "reason": "<concise reason>"}]}'
        ),
        user_prompt=json.dumps(prompt_payload),
        sanitized_approved=False,
        max_tokens=1600,
        timeout_seconds=90.0 if provider.provider_kind == "ollama" else 30.0,
    )

    by_id: dict[str, ProposedFieldMappingItem] = {}
    try:
        resp = provider.generate_json(req)
        outcome.llm_calls_used += 1
        parsed = parse_structured_json(resp.raw_text, BatchedFieldMappingResponse)
        by_id = {m.element_id: m for m in parsed.mappings}
    except (ProviderUnavailableError, ValidationError, ValueError) as exc:
        outcome.warnings.append(f"Batched local field mapping degraded to human review: {exc}")

    for form_field in unresolved:
        item = by_id.get(form_field.element_id)
        if item is None:
            outcome.proposals.append(
                PlannedFieldProposal(
                    element_id=form_field.element_id,
                    field_key="screening_question" if form_field.kind == "textarea" else "unknown",
                    field_label=form_field.label,
                    field_kind=form_field.kind,
                    source_type="manual_override",
                    evidence_ids=[],
                    proposed_value="",
                    approval_status="pending_human",
                    error_message="Unmapped field requires owner input.",
                )
            )
            continue

        key = item.canonical_key if item.canonical_key in ALLOWED_CANONICAL_KEYS else "unknown"
        grounded_ev = [eid for eid in item.evidence_ids if eid in valid_ev_ids]
        canonical_val = resolve_canonical_value(key, profile)

        if (
            canonical_val is not None
            and not item.needs_human_review
            and key != "screening_question"
        ):
            matched_opt = (
                _select_option_match(canonical_val, form_field.options)
                if form_field.kind == "select"
                else canonical_val
            )
            if matched_opt is not None:
                outcome.proposals.append(
                    PlannedFieldProposal(
                        element_id=form_field.element_id,
                        field_key=key,
                        field_label=form_field.label,
                        field_kind=form_field.kind,
                        source_type="profile_identity",
                        evidence_ids=grounded_ev,
                        proposed_value=matched_opt,
                        approval_status="pending_human",
                    )
                )
                continue

        # Screening question draft or ambiguous mapping always requires human approval.
        draft = item.draft_answer.strip()
        if form_field.kind == "select" and draft:
            opt_match = _select_option_match(draft, form_field.options)
            draft = opt_match or ""
        outcome.proposals.append(
            PlannedFieldProposal(
                element_id=form_field.element_id,
                field_key=key,
                field_label=form_field.label,
                field_kind=form_field.kind,
                source_type="local_llm_draft" if draft else "manual_override",
                evidence_ids=grounded_ev,
                proposed_value=draft,
                approval_status="pending_human",
                error_message=item.reason or None,
            )
        )

    return outcome
