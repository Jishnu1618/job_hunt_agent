"""Unit tests for candidate profile and synthetic resume inventory validation."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from app.cli import main
from app.profile import compute_file_sha256, save_profile_atomic, validate_profile_file
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]


def _base_profile() -> dict[str, object]:
    return {
        "schema_version": 1,
        "profile_version": 1,
        "identity": {"name": "Example Candidate", "email": "candidate@example.invalid"},
        "education": {"degree": "B.Tech", "graduation_year": 2027},
        "preferences": {
            "role_families": ["backend"],
            "locations": ["Remote"],
            "employment_types": ["internship"],
            "max_required_experience_years": 2,
            "avoid_roles": ["manual_qa"],
        },
        "skills": [
            {"name": "Python", "level": "ready", "evidence": ["project_demo"]},
            {"name": "Redis", "level": "learning", "evidence": []},
        ],
        "projects": [{"id": "project_demo", "title": "Demo API", "skills": ["Python"]}],
    }


def test_example_profile_validates_cleanly(tmp_path: Path) -> None:
    """Verify config/profile.example.json passes validation with no errors or warnings."""
    result = validate_profile_file(
        REPO_ROOT / "config" / "profile.example.json",
        resumes_dir=tmp_path / "resumes",
    )
    assert result.valid is True
    assert result.errors == []
    assert result.warnings == []
    assert result.profile is not None
    assert result.profile.identity.phone is None
    assert result.profile.identity.work_authorization is None


def test_valid_synthetic_resume_pdf_and_sha256(tmp_path: Path) -> None:
    """Verify valid PDF inside resumes_dir with matching SHA-256 passes cleanly."""
    resumes_dir = tmp_path / "resumes"
    resumes_dir.mkdir(parents=True)
    pdf_path = resumes_dir / "backend_v1.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n% synthetic test pdf\n%%EOF\n")

    data = _base_profile()
    data["resumes"] = [
        {
            "id": "backend_v1",
            "label": "backend",
            "version": "v1",
            "local_path": "backend_v1.pdf",
            "sha256": compute_file_sha256(pdf_path),
            "skill_tags": ["Python", "SQL"],
            "active": True,
        }
    ]
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(data), encoding="utf-8")

    result = validate_profile_file(profile_path, resumes_dir=resumes_dir)
    assert result.valid is True
    assert result.errors == []
    assert result.warnings == []
    assert result.profile is not None

    save_profile_atomic(result.profile, tmp_path / "saved.json")
    assert (tmp_path / "saved.json").is_file()


def test_missing_resume_pdf_produces_warning_not_error(tmp_path: Path) -> None:
    """Verify missing resume files produce warnings rather than hard errors."""
    resumes_dir = tmp_path / "resumes"
    resumes_dir.mkdir(parents=True)

    data = _base_profile()
    data["resumes"] = [
        {
            "id": "backend_v1",
            "label": "backend",
            "version": "v1",
            "local_path": "missing_v1.pdf",
            "skill_tags": ["Python"],
            "active": True,
        }
    ]
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(data), encoding="utf-8")

    result = validate_profile_file(profile_path, resumes_dir=resumes_dir)
    assert result.valid is True
    assert result.errors == []
    assert any("missing local PDF" in w for w in result.warnings)


def test_rejects_bad_pdf_sha_mismatch_and_path_traversal(tmp_path: Path) -> None:
    """Verify invalid PDF headers, wrong hashes, and traversal paths are rejected."""
    resumes_dir = tmp_path / "resumes"
    resumes_dir.mkdir(parents=True)

    not_a_pdf = resumes_dir / "fake.pdf"
    not_a_pdf.write_text("plain text, not a pdf", encoding="utf-8")

    valid_pdf = resumes_dir / "real.pdf"
    valid_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    data = _base_profile()
    data["resumes"] = [
        {
            "id": "bad_header",
            "label": "a",
            "version": "v1",
            "local_path": "fake.pdf",
            "sha256": compute_file_sha256(not_a_pdf),
        },
        {
            "id": "bad_hash",
            "label": "b",
            "version": "v1",
            "local_path": "real.pdf",
            "sha256": "f" * 64,
        },
        {
            "id": "escape",
            "label": "c",
            "version": "v1",
            "local_path": "../outside.pdf",
        },
        {
            "id": "outside_abs",
            "label": "d",
            "version": "v1",
            "local_path": str(outside_pdf),
        },
    ]
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(data), encoding="utf-8")

    result = validate_profile_file(profile_path, resumes_dir=resumes_dir)
    assert result.valid is False
    assert len(result.errors) == 4


def test_rejects_invalid_skill_tier_and_duplicate_entries(tmp_path: Path) -> None:
    """Verify invalid skill levels and duplicate resume label/version pairs fail."""
    data = deepcopy(_base_profile())
    data["skills"] = [{"name": "Python", "level": "expert", "evidence": []}]
    profile_path = tmp_path / "bad_skill.json"
    profile_path.write_text(json.dumps(data), encoding="utf-8")

    result = validate_profile_file(profile_path, resumes_dir=tmp_path / "resumes")
    assert result.valid is False

    dup_data = deepcopy(_base_profile())
    dup_data["resumes"] = [
        {"id": "r1", "label": "backend", "version": "v1", "local_path": "a.pdf"},
        {"id": "r2", "label": "backend", "version": "v1", "local_path": "b.pdf"},
    ]
    dup_path = tmp_path / "dup.json"
    dup_path.write_text(json.dumps(dup_data), encoding="utf-8")
    dup_result = validate_profile_file(dup_path, resumes_dir=tmp_path / "resumes")
    assert dup_result.valid is False


def test_cli_profile_validate_does_not_print_pii(tmp_path: Path, capsys: object) -> None:
    """Verify CLI profile validate returns 0 and omits personal name/email from output."""
    settings = AppSettings(base_dir=tmp_path)
    profile_path = tmp_path / "config" / "profile.json"
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(json.dumps(_base_profile()), encoding="utf-8")

    exit_code = main(["profile", "validate"], settings=settings)
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 0
    assert "Profile valid:" in captured.out
    assert "candidate@example.invalid" not in captured.out
    assert "Example Candidate" not in captured.out
