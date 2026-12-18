"""SQLite online backup, restore verification, and owned-backup retention."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.profile import compute_file_sha256
from app.settings import AppSettings

_SAFE_CONFIG_FILES = (
    "profile.json",
    "targets.yaml",
    "sources.yaml",
    "scoring.yaml",
    "qa_bank.json",
)
_BACKUP_PREFIX = "backup-"
_BACKUP_SUFFIX = ".zip"


@dataclass(slots=True)
class BackupResult:
    """Summary of a completed backup archive and optional restore verification."""

    archive_path: Path
    created_at: str
    included_files: list[str]
    verified_restore: bool
    integrity_ok: bool
    pruned_count: int


@dataclass(slots=True)
class RestoreResult:
    """Result of restoring a backup archive into an isolated directory."""

    restore_dir: Path
    db_path: Path
    integrity_ok: bool
    verified_files: list[str]


def _backup_sqlite_file(source_db: Path, dest_db: Path) -> None:
    """Copy a SQLite database safely via the SQLite online backup API."""
    source_conn = sqlite3.connect(f"file:{source_db.resolve().as_posix()}?mode=ro", uri=True)
    dest_conn = sqlite3.connect(str(dest_db))
    try:
        with dest_conn:
            source_conn.backup(dest_conn)
    finally:
        dest_conn.close()
        source_conn.close()


def _check_sqlite_integrity(db_path: Path) -> bool:
    """Run SQLite PRAGMA integrity_check on a restored database file."""
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return row is not None and str(row[0]).lower() == "ok"
    finally:
        conn.close()


def _unique_archive_path(backups_dir: Path, timestamp: datetime) -> Path:
    """Return a non-colliding backup archive path inside backups_dir."""
    stamp = timestamp.strftime("%Y%m%dT%H%M%SZ")
    candidate = backups_dir / f"{_BACKUP_PREFIX}{stamp}{_BACKUP_SUFFIX}"
    counter = 1
    while candidate.exists():
        candidate = backups_dir / f"{_BACKUP_PREFIX}{stamp}-{counter}{_BACKUP_SUFFIX}"
        counter += 1
    return candidate


def _safe_extract_member(zip_file: zipfile.ZipFile, member: str, target_dir: Path) -> Path:
    """Extract a single archive member safely, preventing zip-slip path traversal."""
    member_path = Path(member)
    if member_path.is_absolute() or ".." in member_path.parts:
        raise ValueError(f"Unsafe archive member path: {member}")
    dest_path = (target_dir / member_path).resolve()
    resolved_root = target_dir.resolve()
    if not dest_path.is_relative_to(resolved_root):
        raise ValueError(f"Archive member escapes target directory: {member}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with zip_file.open(member, "r") as src, dest_path.open("wb") as dst:
        dst.write(src.read())
    return dest_path


def restore_backup_to_dir(archive_path: Path, restore_dir: Path) -> RestoreResult:
    """Restore a backup archive into a separate directory and verify checksums + SQLite."""
    if not archive_path.is_file():
        raise FileNotFoundError(f"Backup archive not found: {archive_path}")

    restore_dir.mkdir(parents=True, exist_ok=True)
    verified_files: list[str] = []

    with zipfile.ZipFile(archive_path, "r") as zf:
        names = set(zf.namelist())
        if "manifest.json" not in names or "jobs.db" not in names:
            raise ValueError("Backup archive missing required manifest.json or jobs.db")

        manifest_path = _safe_extract_member(zf, "manifest.json", restore_dir)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        checksums: dict[str, str] = manifest.get("checksums", {})

        for member in sorted(names):
            if member == "manifest.json":
                continue
            extracted = _safe_extract_member(zf, member, restore_dir)
            expected_sha = checksums.get(member)
            if expected_sha is None:
                raise ValueError(f"Backup manifest missing checksum for {member}")
            actual_sha = compute_file_sha256(extracted)
            if actual_sha != expected_sha:
                raise ValueError(f"Checksum mismatch during restore for {member}")
            verified_files.append(member)

    restored_db = (restore_dir / "jobs.db").resolve()
    integrity_ok = _check_sqlite_integrity(restored_db)
    if not integrity_ok:
        raise RuntimeError("Restored SQLite database failed PRAGMA integrity_check")

    return RestoreResult(
        restore_dir=restore_dir.resolve(),
        db_path=restored_db,
        integrity_ok=integrity_ok,
        verified_files=verified_files,
    )


def prune_old_backups(backups_dir: Path, keep_count: int) -> int:
    """Remove oldest owned backup archives in backups_dir beyond keep_count."""
    if keep_count < 1 or not backups_dir.is_dir():
        return 0

    resolved_backups = backups_dir.resolve()
    owned_archives = sorted(
        (
            path
            for path in resolved_backups.iterdir()
            if path.is_file()
            and path.name.startswith(_BACKUP_PREFIX)
            and path.name.endswith(_BACKUP_SUFFIX)
        ),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )

    pruned = 0
    for stale_archive in owned_archives[keep_count:]:
        if stale_archive.resolve().parent == resolved_backups:
            stale_archive.unlink()
            pruned += 1
    return pruned


def create_backup(
    settings: AppSettings,
    include_resumes: bool = False,
    verify_restore: bool = True,
) -> BackupResult:
    """Create a local backup archive of SQLite DB and safe configs, then optionally verify."""
    if settings.db_path is None or not settings.db_path.is_file():
        raise FileNotFoundError(f"Database file not found: {settings.db_path}")
    if settings.backups_dir is None:
        raise ValueError("backups_dir is not configured")

    settings.backups_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    archive_path = _unique_archive_path(settings.backups_dir, now)

    files_to_archive: list[tuple[Path, str]] = []
    checksums: dict[str, str] = {}

    with tempfile.TemporaryDirectory(dir=settings.backups_dir) as staging_str:
        staging_dir = Path(staging_str)
        staged_db = staging_dir / "jobs.db"
        _backup_sqlite_file(settings.db_path, staged_db)
        files_to_archive.append((staged_db, "jobs.db"))

        for filename in _SAFE_CONFIG_FILES:
            cfg_file = settings.config_dir / filename
            if cfg_file.is_file():
                files_to_archive.append((cfg_file, f"config/{filename}"))

        if include_resumes and settings.resumes_dir.is_dir():
            for pdf_file in sorted(settings.resumes_dir.glob("*.pdf")):
                if pdf_file.is_file():
                    files_to_archive.append((pdf_file, f"resumes/{pdf_file.name}"))

        for src_path, arc_name in files_to_archive:
            checksums[arc_name] = compute_file_sha256(src_path)

        manifest = {
            "created_at": now.isoformat(),
            "include_resumes": include_resumes,
            "checksums": checksums,
        }
        manifest_path = staging_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for src_path, arc_name in files_to_archive:
                zf.write(src_path, arcname=arc_name)
            zf.write(manifest_path, arcname="manifest.json")

    integrity_ok = False
    if verify_restore:
        with tempfile.TemporaryDirectory() as restore_tmp:
            restore_res = restore_backup_to_dir(archive_path, Path(restore_tmp))
            integrity_ok = restore_res.integrity_ok

    pruned_count = prune_old_backups(settings.backups_dir, keep_count=settings.backup_keep_count)
    return BackupResult(
        archive_path=archive_path,
        created_at=now.isoformat(),
        included_files=sorted(checksums),
        verified_restore=verify_restore,
        integrity_ok=integrity_ok,
        pruned_count=pruned_count,
    )
