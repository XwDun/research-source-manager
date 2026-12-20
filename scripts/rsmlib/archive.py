"""Deterministic archive package generation and integrity verification."""
from __future__ import annotations

import datetime
import hashlib
import os
import zipfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .util import ensure_dir, natural_key, now_iso, relpath_safe, safe_filename, sha256_file, write_json, write_text

ARCHIVE_EXCLUDE_DIRS = {"archive", "__pycache__", ".git"}
FIXED_DATE = (1980, 1, 1, 0, 0, 0)


def _zip_date_time(mtime_epoch: Optional[float]) -> Tuple[int, int, int, int, int, int]:
    if not mtime_epoch:
        return FIXED_DATE
    try:
        dt = datetime.datetime.fromtimestamp(mtime_epoch, datetime.timezone.utc)
        year = min(max(dt.year, 1980), 2100)
        return (year, dt.month, dt.day, dt.hour, dt.minute, dt.second)
    except Exception:
        return FIXED_DATE


def _collect_members(out_dir: str, extra_exclude: Optional[Sequence[str]] = None) -> List[str]:
    members: List[str] = []
    for dirpath, dirnames, filenames in os.walk(out_dir):
        excl = set(ARCHIVE_EXCLUDE_DIRS) | set(extra_exclude or [])
        dirnames[:] = sorted([d for d in dirnames if d not in excl], key=natural_key)
        for fn in sorted(filenames, key=natural_key):
            full = os.path.join(dirpath, fn)
            rel = relpath_safe(full, out_dir)
            members.append(rel)
    members.sort(key=natural_key)
    return members


def _is_same_or_inside(path: str, parent: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(parent)]) == os.path.abspath(parent)
    except Exception:
        return False


def build_archive(
    out_dir: str,
    case_id: str,
    site_root: str,
    retention: Optional[str] = None,
    access_scope: Optional[str] = None,
    source_map: Optional[Dict[str, str]] = None,
    archive_name: Optional[str] = None,
    archive_subdir: str = "archive",
) -> Dict[str, Any]:
    """Create a deterministic zip of the library and manifests, plus checksums and manifest."""
    archive_dir = os.path.join(out_dir, archive_subdir)
    ensure_dir(archive_dir)
    safe_case = safe_filename(case_id or "case", max_len=60).replace(" ", "_")
    zip_name = archive_name or ("research_archive_%s.zip" % safe_case)
    zip_path = os.path.join(archive_dir, zip_name)
    if os.path.exists(zip_path):
        os.remove(zip_path)

    members = _collect_members(out_dir, {archive_subdir})
    # exclude files inside the archive dir (already excluded by dir name) and temp files
    members = [m for m in members if not m.startswith(archive_subdir + "/")]
    entries: List[Dict[str, Any]] = []
    source_map = source_map or {}

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in members:
            full = os.path.join(out_dir, rel.replace("/", os.sep))
            try:
                st = os.stat(full)
            except OSError:
                continue
            sha = sha256_file(full)
            info = zipfile.ZipInfo(filename=rel, date_time=_zip_date_time(st.st_mtime))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (st.st_mode & 0xFFFF) << 16
            info.create_system = 3  # Unix
            with open(full, "rb") as fh:
                zf.writestr(info, fh.read())
            entries.append(
                {
                    "arcname": rel,
                    "sha256": sha,
                    "size": st.st_size,
                    "mtime": datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "source": source_map.get(rel),
                    "retention": retention if retention is not None else "unspecified",
                    "access_scope": access_scope if access_scope is not None else "unspecified",
                }
            )

    archive_sha = sha256_file(zip_path)
    archive_size = os.path.getsize(zip_path)

    checksum_lines = ["%s  %s" % (e["sha256"], e["arcname"]) for e in entries]
    checksum_path = os.path.join(archive_dir, "checksums.sha256")
    write_text(checksum_path, "\n".join(checksum_lines) + ("\n" if checksum_lines else ""))

    manifest = {
        "schema_version": "rsm-archive/1.0",
        "case_id": case_id,
        "created_at": now_iso(),
        "archive_file": zip_name,
        "archive_path": zip_path,
        "archive_sha256": archive_sha,
        "archive_bytes": archive_size,
        "retention": retention if retention is not None else "unspecified",
        "access_scope": access_scope if access_scope is not None else "unspecified",
        "entry_count": len(entries),
        "total_uncompressed_bytes": sum(e["size"] for e in entries),
        "entries": entries,
        "checksums_file": "checksums.sha256",
        "checksum_algorithm": "sha256",
        "format": "zip (deflate, deterministic order, UTC mtimes)",
    }
    verification = verify_archive(zip_path, expected_entries=entries)
    manifest["verification"] = verification
    manifest_path = os.path.join(archive_dir, "archive_manifest.json")
    write_json(manifest_path, manifest)
    return {
        "archive_path": zip_path,
        "archive_rel_path": relpath_safe(zip_path, out_dir),
        "archive_sha256": archive_sha,
        "archive_bytes": archive_size,
        "checksums_path": checksum_path,
        "checksums_rel_path": relpath_safe(checksum_path, out_dir),
        "manifest_path": manifest_path,
        "manifest_rel_path": relpath_safe(manifest_path, out_dir),
        "entry_count": len(entries),
        "total_uncompressed_bytes": manifest["total_uncompressed_bytes"],
        "retention": manifest["retention"],
        "access_scope": manifest["access_scope"],
        "verification": verification,
    }


def verify_archive(zip_path: str, expected_entries: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Re-open the archive and verify every member's SHA-256."""
    expected = {e["arcname"]: e.get("sha256") for e in (expected_entries or [])}
    checked = 0
    mismatches: List[Dict[str, Any]] = []
    errors: List[str] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                errors.append("zip CRC error in %s" % bad)
            for info in zf.infolist():
                if info.is_dir():
                    continue
                data = zf.read(info.filename)
                sha = hashlib.sha256(data).hexdigest()
                checked += 1
                exp = expected.get(info.filename)
                if exp is not None and exp != sha:
                    mismatches.append({"arcname": info.filename, "expected": exp, "actual": sha})
    except Exception as exc:  # noqa: BLE001
        errors.append(str(exc))
    return {
        "verified": bool(not mismatches and not errors),
        "method": "sha256_rehash_of_zip_members",
        "checked_at": now_iso(),
        "entries_checked": checked,
        "mismatches": mismatches,
        "errors": errors,
    }


def verify_checksums_file(archive_dir: str, zip_path: str) -> Dict[str, Any]:
    """Verify the external checksums.sha256 against the zip contents."""
    path = os.path.join(archive_dir, "checksums.sha256")
    if not os.path.isfile(path):
        return {"verified": False, "error": "checksums.sha256 missing"}
    mismatches = []
    checked = 0
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            for line in open(path, "r", encoding="utf-8"):
                line = line.strip()
                if not line:
                    continue
                parts = line.split("  ", 1)
                if len(parts) != 2:
                    continue
                sha, arcname = parts
                checked += 1
                if arcname not in names:
                    mismatches.append({"arcname": arcname, "error": "missing from zip"})
                    continue
                actual = hashlib.sha256(zf.read(arcname)).hexdigest()
                if actual != sha:
                    mismatches.append({"arcname": arcname, "expected": sha, "actual": actual})
    except Exception as exc:  # noqa: BLE001
        return {"verified": False, "error": str(exc)}
    return {"verified": not mismatches, "entries_checked": checked, "mismatches": mismatches}