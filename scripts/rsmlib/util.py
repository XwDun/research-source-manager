"""Shared utilities for the Research Source Manager (rsm) toolkit.

Standard library only; Python 3.8+ compatible.
"""
from __future__ import annotations

import datetime
import difflib
import hashlib
import json
import os
import re
import shutil
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

CHUNK_SIZE = 1024 * 1024
MAX_TEXT_BYTES = 2_000_000
MAX_DIFF_LINES = 80

TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".conf", ".py", ".r", ".tex", ".bib", ".csv", ".tsv", ".json", ".jsonl",
    ".xml", ".html", ".htm", ".srt", ".vtt", ".sql", ".sh", ".ps1", ".bat", ".js",
    ".ts", ".css", ".c", ".h", ".cpp", ".java", ".go", ".rs", ".f90", ".m",
}

NOTE_NAME_RE = re.compile(
    r"(version[\s_-]*notes?|version[\s_-]*history|revision[\s_-]*history|change[\s_-]*(log|record)s?|"
    r"modification[\s_-]*log|repair[\s_-]*log|admin(istrative)?[\s_-]*(note|memo|record)s?|"
    r"changelog|readme|errata|handover|memo|"
    r"交接说明|交接记录|交接文档|版本说明|版本记录|变更记录|变更说明|修改记录|修订记录|修订历史|"
    r"行政说明|行政备注|目录说明|整理说明|整理记录|工作说明|迁移说明|迁移记录|修复记录|维护记录)",
    re.IGNORECASE,
)


def is_note_filename(name: str) -> bool:
    """True for administrative/version-note style filenames (not ordinary documents)."""
    stem = os.path.splitext(os.path.basename(name or ""))[0].strip().lower()
    if NOTE_NAME_RE.search(name or ""):
        return True
    return stem in {"notes", "note", "说明", "备注", "readme", "memo", "changelog"}

RECOVERY_DIR_NAMES = {
    "trash", "recycle", "recyclebin", "recycle_bin", "trashbin", "deleted", "quarantine",
    "lost+found", "lost_and_found", "recover", "recovery", "回收站", "垃圾箱", "已删除",
    "待恢复", "隔离区",
}

IGNORED_DIR_NAMES = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_from_epoch(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    try:
        return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def nfc(value: Any) -> str:
    if value is None:
        return ""
    return unicodedata.normalize("NFC", str(value))


def norm_space(value: Any) -> str:
    return re.sub(r"\s+", " ", nfc(value)).strip()


def norm_key(value: Any) -> str:
    """Normalise a field / identifier name for comparison (lowercase alnum only)."""
    return re.sub(r"[^a-z0-9]+", "", nfc(value).lower())


def natural_key(value: Any) -> List[Any]:
    s = nfc(value)
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", s)]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def md5_file(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def write_text(path: str, text: str) -> None:
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    tmp = path + ".tmp_rsm"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def write_json(path: str, obj: Any) -> None:
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n")


def write_jsonl(path: str, rows: Iterable[Any]) -> None:
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    tmp = path + ".tmp_rsm"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n")
    os.replace(tmp, path)


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return default


def read_jsonl(path: str) -> List[Any]:
    rows: List[Any] = []
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    rows.append({"_raw": line})
    except Exception:
        return []
    return rows


def read_text(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except Exception:
        return None


def decode_bytes(data: bytes) -> Tuple[str, str]:
    """Best-effort decode of raw bytes. Returns (text, encoding)."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace"), "utf-8-sig"
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16"), "utf-16"
        except Exception:
            pass
    for enc in ("utf-8", "gb18030", "big5", "shift_jis", "latin-1"):
        try:
            return data.decode(enc), enc
        except Exception:
            continue
    return data.decode("utf-8", errors="replace"), "utf-8-replace"


def looks_binary(data: bytes) -> bool:
    if not data:
        return False
    if data.startswith(b"\xef\xbb\xbf") or data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return False
    sample = data[:8192]
    if b"\x00" in sample:
        return True
    # high ratio of non-text control bytes
    ctrl = sum(1 for b in sample if b < 9 or (13 < b < 32))
    return (ctrl / max(1, len(sample))) > 0.10


def safe_filename(name: str, max_len: int = 160) -> str:
    s = nfc(name or "").strip()
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    if not s:
        s = "unnamed"
    stem, ext = os.path.splitext(s)
    if len(ext) > 16 or not re.match(r"^\.[A-Za-z0-9._-]+$", ext):
        stem, ext = s, ""
    if len(stem) + len(ext) > max_len:
        stem = stem[: max(1, max_len - len(ext))].rstrip(" .")
    return (stem or "unnamed") + ext


def safe_dirname(name: str, max_len: int = 80) -> str:
    s = nfc(name or "").strip()
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    if not s or s in {".", ".."}:
        return "unknown"
    return s[:max_len].strip(" .") or "unknown"


def slugify(value: Any, max_len: int = 48, fallback: str = "doc") -> str:
    s = nfc(value).strip().lower()
    out_chars = []
    for ch in s:
        if ch.isalnum() or ("\u4e00" <= ch <= "\u9fff"):
            out_chars.append(ch)
        else:
            out_chars.append("-")
    slug = re.sub(r"-+", "-", "".join(out_chars)).strip("-")
    if not slug:
        return fallback
    return slug[:max_len].strip("-") or fallback


def truncate(text: str, limit: int) -> str:
    if text is None:
        return ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "\u2026"


def dedupe_preserve(items: Iterable[Any]) -> List[Any]:
    seen = set()
    out = []
    for item in items:
        key = item if isinstance(item, (str, int, float, bool, tuple)) else json.dumps(item, sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def count_by(items: Iterable[Any], key) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for item in items:
        k = key(item)
        out[k] = out.get(k, 0) + 1
    return out


def human_bytes(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(n or 0)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return "%.1f %s" % (size, unit)
        size /= 1024.0
    return "%d B" % (n or 0)


def is_subpath(path: str, root: str) -> bool:
    try:
        path_abs = os.path.abspath(path)
        root_abs = os.path.abspath(root)
        return os.path.commonpath([path_abs, root_abs]) == root_abs
    except Exception:
        return False


def relpath_safe(path: str, root: str) -> str:
    try:
        return os.path.relpath(path, root).replace("\\", "/")
    except Exception:
        return path.replace("\\", "/")


def shingles(text: str, k: int = 5, max_chars: int = 40000) -> set:
    """Return a set of k-character shingles over normalised text for similarity."""
    if not text:
        return set()
    norm = re.sub(r"\s+", " ", nfc(text).lower()).strip()
    if len(norm) > max_chars:
        norm = norm[:max_chars]
    if len(norm) < k:
        return {norm} if norm else set()
    return {norm[i : i + k] for i in range(0, len(norm) - k + 1, max(1, k // 2))}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return float(inter) / float(union) if union else 0.0


def diff_summary(old_text: str, new_text: str, max_lines: int = MAX_DIFF_LINES) -> Dict[str, Any]:
    """Summarise the difference between two text versions."""
    old_lines = (old_text or "").splitlines()
    new_lines = (new_text or "").splitlines()
    added = 0
    removed = 0
    diff_lines: List[str] = []
    truncated = False
    for line in difflib.unified_diff(old_lines, new_lines, fromfile="older", tofile="newer", lineterm="", n=1):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
        if len(diff_lines) < max_lines:
            diff_lines.append(line)
        else:
            truncated = True
    ratio = round(difflib.SequenceMatcher(None, old_text or "", new_text or "").ratio(), 4)
    return {
        "lines_added": added,
        "lines_removed": removed,
        "similarity": ratio,
        "diff_lines": diff_lines,
        "diff_truncated": truncated,
        "chars_older": len(old_text or ""),
        "chars_newer": len(new_text or ""),
    }


def copy_file_verified(src: str, dst: str, move: bool = False) -> Dict[str, Any]:
    """Copy (or move) a file and verify SHA-256 equality on the destination."""
    ensure_dir(os.path.dirname(os.path.abspath(dst)))
    src_hash = sha256_file(src)
    src_size = os.path.getsize(src)
    if move:
        shutil.move(src, dst)
    else:
        shutil.copy2(src, dst)
    dst_hash = sha256_file(dst)
    dst_size = os.path.getsize(dst)
    return {
        "src": src,
        "dst": dst,
        "sha256_src": src_hash,
        "sha256_dst": dst_hash,
        "size_src": src_size,
        "size_dst": dst_size,
        "verified": bool(src_hash == dst_hash and src_size == dst_size),
    }