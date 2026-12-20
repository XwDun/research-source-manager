"""Input discovery, filesystem inventory, hashing and duplicate detection."""
from __future__ import annotations

import os
import re
import stat
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .extract import extract_text, extract_version_tokens, media_type_of, zip_members
from .util import (
    IGNORED_DIR_NAMES,
    MAX_TEXT_BYTES,
    RECOVERY_DIR_NAMES,
    NOTE_NAME_RE,
    iso_from_epoch,
    natural_key,
    nfc,
    now_iso,
    relpath_safe,
    sha256_file,
)

TEMP_NAME_RE = re.compile(r"(^~\$|^\.~|\.tmp$|\.swp$|\.swo$|^\.DS_Store$|^Thumbs\.db$|^desktop\.ini$|^\._|~$)", re.IGNORECASE)
HIDDEN_FILE_RE = re.compile(r"(^\.|^~)")
SAFE_HASH_LIMIT = 4 * 1024 * 1024 * 1024  # 4 GiB: above this we record a warning but still stream-hash


def _walk_files(root: str, exclude_dirs: Sequence[str]) -> List[str]:
    found: List[str] = []
    if os.path.isfile(root):
        return [root]
    if not os.path.isdir(root):
        return found
    excl = {os.path.abspath(d) for d in exclude_dirs if d}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            [d for d in dirnames if d not in IGNORED_DIR_NAMES and os.path.abspath(os.path.join(dirpath, d)) not in excl],
            key=natural_key,
        )
        for fn in sorted(filenames, key=natural_key):
            found.append(os.path.join(dirpath, fn))
    return found


def _zone_of(rel_or_abs_path: str, abs_path: Optional[str] = None) -> str:
    parts = [p.lower() for p in re.split(r"[\\/]+", rel_or_abs_path or "") if p]
    if abs_path:
        parts = [p.lower() for p in re.split(r"[\\/]+", abs_path) if p and not re.match(r"^[a-z]:$", p.lower())]
    for p in parts[:-1]:
        if p in RECOVERY_DIR_NAMES or any(k in p for k in ("trash", "recycle", "quarantine", "回收", "垃圾箱", "已删除", "隔离")):
            return "recovery"
        if p in {"backup", "backups", "bak", "old_version", "old_versions", "备份", "旧版"}:
            return "backup"
    return "main"


def _note_role(rel_path: str, name: str) -> bool:
    if NOTE_NAME_RE.search(name):
        return True
    parts = re.split(r"[\\/]+", rel_path.lower())
    return any(p in {"notes", "meta", "admin", "docs_meta", "说明", "版本说明"} for p in parts[:-1])


def scan(
    roots: Sequence[str],
    exclude_dirs: Sequence[str] = (),
    read_text_content: bool = True,
    max_text_bytes: int = MAX_TEXT_BYTES,
) -> Dict[str, Any]:
    """Return a deterministic inventory of every file under the given roots."""
    seen_paths = set()
    entries: List[str] = []
    root_of: Dict[str, str] = {}
    for root in roots:
        if not root:
            continue
        root_abs = os.path.abspath(root)
        for path in _walk_files(root_abs, exclude_dirs):
            path_abs = os.path.abspath(path)
            if path_abs in seen_paths:
                continue
            seen_paths.add(path_abs)
            entries.append(path_abs)
            root_of[path_abs] = root_abs
    entries.sort(key=lambda p: (natural_key(root_of[p]), natural_key(relpath_safe(p, root_of[p]))))

    files: List[Dict[str, Any]] = []
    dirs: List[Dict[str, Any]] = []
    empty_dirs: List[str] = []
    errors: List[Dict[str, Any]] = []

    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        root_abs = os.path.abspath(root)
        excl = {os.path.abspath(d) for d in exclude_dirs if d}
        for dirpath, dirnames, filenames in os.walk(root_abs, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_DIR_NAMES and os.path.abspath(os.path.join(dirpath, d)) not in excl]
            rel = relpath_safe(dirpath, root_abs)
            if rel == ".":
                rel = ""
            dirs.append({"path": dirpath, "root": root_abs, "rel_path": rel})
            if not filenames and not dirnames:
                empty_dirs.append(dirpath)

    for idx, path in enumerate(entries, start=1):
        root_abs = root_of[path]
        rel_path = relpath_safe(path, root_abs)
        name = os.path.basename(path)
        rec: Dict[str, Any] = {
            "file_id": "f%03d" % idx,
            "path": path,
            "root": root_abs,
            "rel_path": rel_path,
            "name": name,
            "ext": os.path.splitext(name)[1].lower(),
            "size": None,
            "mtime": None,
            "mtime_epoch": None,
            "mode": None,
            "mode_octal": None,
            "is_symlink": False,
            "readable": False,
            "sha256": None,
            "hash_error": None,
            "media_type": "unknown",
            "zone": _zone_of(rel_path, path),
            "role": "document",
            "anomalies": [],
            "text": {"available": False, "extractor": "none", "chars": 0, "truncated": False, "error": "not read"},
            "zip_members": None,
            "error": None,
        }
        try:
            lst = os.lstat(path)
            rec["is_symlink"] = stat.S_ISLNK(lst.st_mode)
            st = os.stat(path) if rec["is_symlink"] else lst
            rec["size"] = st.st_size
            rec["mtime_epoch"] = st.st_mtime
            rec["mtime"] = iso_from_epoch(st.st_mtime)
            rec["mode"] = stat.S_IMODE(st.st_mode)
            rec["mode_octal"] = oct(stat.S_IMODE(st.st_mode))
            if (stat.S_IMODE(st.st_mode) & 0o444) == 0:
                rec["anomalies"].append("mode_no_read_bits")
        except OSError as exc:
            rec["error"] = "stat failed: %s" % exc
            rec["anomalies"].append("stat_error")
            errors.append({"path": path, "stage": "stat", "error": str(exc)})
            files.append(rec)
            continue

        if rec["is_symlink"]:
            rec["anomalies"].append("symlink")
            if not os.path.exists(path):
                rec["anomalies"].append("broken_symlink")
                rec["hash_error"] = "broken symlink"
                rec["text"]["error"] = "broken symlink"
                files.append(rec)
                continue

        if rec["size"] == 0:
            rec["anomalies"].append("empty_file")
        if HIDDEN_FILE_RE.search(name):
            rec["anomalies"].append("hidden_file")
        if TEMP_NAME_RE.search(name):
            rec["anomalies"].append("temp_file")
        if len(name) > 150:
            rec["anomalies"].append("long_filename")
        if re.search(r"[\x00-\x1f\x7f]", name):
            rec["anomalies"].append("control_chars_in_name")
        if len(rel_path.split("/")) > 8:
            rec["anomalies"].append("deep_path")
        ver = extract_version_tokens(name)
        if ver.get("is_copy"):
            rec["anomalies"].append("copy_marker")
        if ver.get("is_old"):
            rec["anomalies"].append("old_marker")

        try:
            if rec["size"] is not None and rec["size"] > SAFE_HASH_LIMIT:
                rec["anomalies"].append("very_large_file")
            rec["sha256"] = sha256_file(path)
            rec["readable"] = True
        except PermissionError as exc:
            rec["hash_error"] = "permission denied: %s" % exc
            rec["anomalies"].append("unreadable")
            errors.append({"path": path, "stage": "hash", "error": rec["hash_error"]})
        except OSError as exc:
            rec["hash_error"] = str(exc)
            rec["anomalies"].append("unreadable")
            errors.append({"path": path, "stage": "hash", "error": str(exc)})

        if rec["readable"]:
            rec["media_type"] = media_type_of(path, rec["size"])
            if rec["media_type"] == "archive" and rec["ext"] == ".zip":
                rec["zip_members"] = zip_members(path)
            if read_text_content:
                try:
                    text_info = extract_text(path, rec["media_type"], max_text_bytes)
                    rec["text"] = {
                        "available": bool(text_info.get("available")),
                        "extractor": text_info.get("extractor"),
                        "chars": text_info.get("chars", 0),
                        "truncated": bool(text_info.get("truncated")),
                        "error": text_info.get("error"),
                        "encoding": text_info.get("encoding"),
                    }
                    if text_info.get("available"):
                        rec["_text"] = text_info.get("text", "")
                except Exception as exc:  # noqa: BLE001
                    rec["text"]["error"] = str(exc)
        else:
            rec["media_type"] = media_type_of(path, rec["size"])

        if rec["zone"] == "recovery":
            rec["role"] = "recovery_candidate"
        elif _note_role(rel_path, name):
            rec["role"] = "note"
        files.append(rec)

    return {
        "scanned_at": now_iso(),
        "roots": [os.path.abspath(r) for r in roots if r],
        "files": files,
        "dirs": dirs,
        "empty_dirs": empty_dirs,
        "errors": errors,
        "stats": {
            "file_count": len(files),
            "readable_count": sum(1 for f in files if f["readable"]),
            "unreadable_count": sum(1 for f in files if not f["readable"]),
            "total_bytes": sum((f["size"] or 0) for f in files),
            "empty_file_count": sum(1 for f in files if "empty_file" in f["anomalies"]),
            "empty_dir_count": len(empty_dirs),
            "by_media": _count(files, lambda f: f["media_type"]),
            "by_role": _count(files, lambda f: f["role"]),
            "by_zone": _count(files, lambda f: f["zone"]),
        },
    }


def _count(items: Iterable[Dict[str, Any]], key_fn) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for item in items:
        k = str(key_fn(item))
        out[k] = out.get(k, 0) + 1
    return out


def _primary_sort_key(f: Dict[str, Any]) -> Tuple[int, int, int, str]:
    """Lower is better for canonical duplicate representative."""
    zone_rank = {"main": 0, "backup": 1, "recovery": 2}.get(f.get("zone", "main"), 3)
    anomaly_rank = 0
    if any(a in f.get("anomalies", []) for a in ("copy_marker", "temp_file", "hidden_file", "old_marker")):
        anomaly_rank = 1
    # fewer path segments preferred, then natural name
    depth = len(f.get("rel_path", "").split("/"))
    return (zone_rank, anomaly_rank, depth, nfc(f.get("rel_path", "")))


def duplicate_groups(files: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group readable files by exact content SHA-256."""
    by_hash: Dict[str, List[Dict[str, Any]]] = {}
    for f in files:
        if not f.get("sha256"):
            continue
        by_hash.setdefault(f["sha256"], []).append(f)
    groups: List[Dict[str, Any]] = []
    for sha, members in by_hash.items():
        if len(members) < 2:
            continue
        parents = {m.get("parent_sha256") for m in members if m.get("parent_sha256")}
        if parents:
            # files explicitly recovered from another file are not independent duplicates
            pass
        members_sorted = sorted(members, key=_primary_sort_key)
        primary = members_sorted[0]
        groups.append(
            {
                "sha256": sha,
                "size": primary.get("size"),
                "count": len(members_sorted),
                "primary_file_id": primary["file_id"],
                "primary_path": primary["path"],
                "primary_rel_path": primary.get("rel_path"),
                "alias_file_ids": [m["file_id"] for m in members_sorted[1:]],
                "alias_paths": [m["path"] for m in members_sorted[1:]],
                "members": [
                    {
                        "file_id": m["file_id"],
                        "path": m["path"],
                        "rel_path": m.get("rel_path"),
                        "zone": m.get("zone"),
                        "anomalies": m.get("anomalies", []),
                    }
                    for m in members_sorted
                ],
                "reason": "identical_sha256",
            }
        )
    groups.sort(key=lambda g: (g["size"] or 0, g["sha256"]))
    return groups