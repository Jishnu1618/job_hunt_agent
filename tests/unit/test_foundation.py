"""Foundation smoke tests for Phase 0 project setup."""

import sys
from pathlib import Path

import app

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_package_import_and_python_version() -> None:
    """Verify the app package imports and runs on supported Python >= 3.12."""
    assert app.__version__ == "0.1.0"
    assert sys.version_info >= (3, 12)


def test_gitignore_excludes_private_directories_and_secrets() -> None:
    """Verify .gitignore excludes private runtime directories and secret files."""
    gitignore_lines = {
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    required_exclusions = {
        ".venv/",
        ".env",
        "!.env.example",
        "data/",
        "resumes/",
        "*.db",
        "config/profile.json",
        "config/targets.yaml",
    }
    missing = required_exclusions - gitignore_lines
    assert not missing, f"Missing required .gitignore entries: {sorted(missing)}"
