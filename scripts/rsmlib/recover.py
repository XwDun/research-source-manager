"""Index reconstruction and recovery of missing / quarantined library files."""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .analyze import FIELD_SYNONYMS, _norm_catalog_row, _parse_int, _match_path_to_file
from .extract import normalize_stem_for_grouping, read_table_file
from .util import natural_key, nfc, norm_key, norm_space, now_iso, relpath_safe, truncate

INDEX_NAME_RE = re.compile(r"(index|manifest|registry|inventory|ledger|state|索引|清单|台账|目录索引)", re.IGNORECASE)


def _rows_from_file(rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    media = rec.get("media_type")
    if media in {"csv", "excel"}:
        table = read_table_file(rec["path"], media)
        if table.get("ok"):
            return table.get("rows", [])
        return []
    if media in {"markdown", "text", "yaml"}:
        table = read_table_file(rec["path"], media)
        if table.get("ok"):
            return table.get("rows", [])
        return []
    if media == "json":
        raw = rec.get("_text") or ""
        try:
            obj = json.loads(raw)
        except Exception:
            objs = []
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    objs.append(json.loads(line))
                except Exception:
                    continue
            obj = objs if objs else None
        if obj is None:
            return []
        candidates: Any = None
        if isinstance(obj, list):
            candidates = obj
        elif isinstance(obj, dict):
            for key in ("files", "entries", "items", "records", "documents", "library", "index", "data", "results"):
                if isinstance(obj.get(key), list):
                    candidates = obj[key]
                    break
            if candidates is None:
                # dict keyed by path/id -> record
                vals = list(obj.values())
                if vals and all(isinstance(v, dict) for v in vals):
                    rows = []
                    for k, v in obj.items():
                        row = dict(v)
                        row.setdefault("path", k)
                        rows.append(row)
                    candidates = rows
        if isinstance(candidates, list) and candidates and all(isinstance(x, dict) for x in candidates):
            return [dict(x) for x in candidates]
        return []
    return []


def _has_index_shape(rows: List[Dict[str, Any]]) -> bool:
    if not rows:
        return False
    keys = set()
    for row in rows[:5]:
        for k in row.keys():
            keys.add(norm_key(k))
    path_key = any(k in keys for k in ("path", "filepath", "file", "filename", "name", "relpath", "basename"))
    integrity_key = any(k in keys for k in ("sha256", "hash", "checksum", "md5", "size", "bytes", "status", "expectedsha256"))
    return path_key and integrity_key


def find_index_entries(files: Sequence[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Detect index-like inputs and normalise their entries."""
    entries: List[Dict[str, Any]] = []
    sources: List[str] = []
    seq = 0
    for f in files:
        if f.get("zone") == "recovery" or not f.get("readable"):
            continue
        if f.get("media_type") not in {"csv", "excel", "json", "yaml", "markdown", "text"}:
            continue
        if f.get("role") in {"note"}:
            continue
        rows = _rows_from_file(f)
        if not rows or not _has_index_shape(rows):
            continue
        # only treat as an index when the name suggests it OR the rows carry hashes/sizes
        name_hit = bool(INDEX_NAME_RE.search(f.get("name", ""))) or bool(INDEX_NAME_RE.search(f.get("rel_path", "")))
        hash_rows = sum(1 for r in rows if any(k in {norm_key(x) for x in r.keys()} for k in ("sha256", "hash", "checksum", "md5")))
        if not (name_hit or hash_rows >= max(1, len(rows) // 2)):
            continue
        sources.append(f["file_id"])
        for row_idx, raw in enumerate(rows, start=1):
            norm = _norm_catalog_row(raw)
            seq += 1
            entry = {
                "entry_id": "e%03d" % seq,
                "source_file_id": f["file_id"],
                "source_file": f.get("rel_path") or f.get("name"),
                "row": row_idx,
                "path": norm.get("path") or norm.get("rel_path"),
                "rel_path": norm.get("rel_path"),
                "name": norm.get("name"),
                "sha256": (str(norm.get("sha256") or norm.get("expected_sha256") or "").strip().lower() or None),
                "md5": (str(norm.get("md5") or "").strip().lower() or None),
                "size": _parse_size(norm.get("size")),
                "doc_id": norm.get("doc_id"),
                "title": norm.get("title"),
                "version_label": norm.get("version_label"),
                "status": norm.get("status"),
                "extra": norm.get("_extra") or {},
            }
            entries.append(entry)
    return entries, sources


def _parse_size(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    s = str(value).strip().lower().replace(",", "")
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(b|kb|mb|gb|k|m|g)?$", s)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2) or "b"
    mult = {"b": 1, "k": 1024, "kb": 1024, "m": 1024 ** 2, "mb": 1024 ** 2, "g": 1024 ** 3, "gb": 1024 ** 3}[unit]
    return int(num * mult)


def rebuild_index(
    files: Sequence[Dict[str, Any]],
    entries: Sequence[Dict[str, Any]],
    meta: Dict[str, Dict[str, Dict[str, Any]]],
    index_sources: Sequence[str],
) -> Dict[str, Any]:
    """Compare declared index entries with what is actually on disk and rebuild."""
    by_id = {f["file_id"]: f for f in files}
    main_files = [f for f in files if f.get("zone") == "main" and f.get("readable")]
    by_sha: Dict[str, List[Dict[str, Any]]] = {}
    for f in main_files:
        if f.get("sha256"):
            by_sha.setdefault(f["sha256"], []).append(f)
    recovery_by_sha: Dict[str, List[Dict[str, Any]]] = {}
    for f in files:
        if f.get("zone") != "main" and f.get("sha256"):
            recovery_by_sha.setdefault(f["sha256"], []).append(f)

    matched_fids = set()
    comparisons: List[Dict[str, Any]] = []
    for entry in entries:
        expected_sha = entry.get("sha256")
        target: Optional[Dict[str, Any]] = None
        via = None
        recovery_candidate: Optional[Dict[str, Any]] = None
        if expected_sha and expected_sha in by_sha:
            exp_base = os.path.basename(str(entry.get("rel_path") or entry.get("path") or entry.get("name") or "")).lower()
            exp_stem = os.path.splitext(exp_base)[0]

            def _sha_rank(f: Dict[str, Any]) -> Tuple[Any, ...]:
                name_l = (f.get("name") or "").lower()
                stem_l = os.path.splitext(name_l)[0]
                rank = 0
                if exp_base and name_l == exp_base:
                    rank -= 4
                elif exp_stem and stem_l == exp_stem:
                    rank -= 2
                if "copy_marker" in f.get("anomalies", []):
                    rank += 1
                return (rank, natural_key(f.get("rel_path", "")))

            target = sorted(by_sha[expected_sha], key=_sha_rank)[0]
            via = "sha256"
        if target is None:
            for key in ("rel_path", "path", "name"):
                val = entry.get(key)
                if val:
                    cand = _match_path_to_file(str(val), main_files)
                    if cand:
                        target = cand
                        via = key
                        break
        if target is None and entry.get("doc_id"):
            did = str(entry["doc_id"]).strip().lower()
            cands = [f for f in main_files if did and did in f.get("name", "").lower()]
            if not cands:
                cands = [f for f in main_files if isinstance((meta.get(f["file_id"], {}).get("doc_id") or {}).get("value"), str) and (meta[f["file_id"]]["doc_id"]["value"]).strip().lower() == did]
            if cands:
                target = sorted(cands, key=lambda f: natural_key(f.get("rel_path", "")))[0]
                via = "doc_id"
        if target is None and expected_sha and expected_sha in recovery_by_sha:
            recovery_candidate = sorted(recovery_by_sha[expected_sha], key=lambda f: natural_key(f.get("rel_path", "")))[0]
        status = "missing"
        note = None
        matched_fid = None
        actual_sha = None
        actual_size = None
        actual_path = None
        if target is not None:
            matched_fid = target["file_id"]
            actual_sha = target.get("sha256")
            actual_size = target.get("size")
            actual_path = target.get("rel_path") or target.get("path")
            if expected_sha and actual_sha and expected_sha != actual_sha:
                status = "hash_mismatch"
                note = "expected sha256 %s but found %s" % (expected_sha[:16], (actual_sha or "")[:16])
            elif entry.get("size") is not None and actual_size is not None and entry["size"] != actual_size:
                status = "size_mismatch"
                note = "expected size %s but found %s" % (entry["size"], actual_size)
            else:
                status = "ok"
            exp_rel = entry.get("rel_path") or entry.get("path")
            if status == "ok" and exp_rel and actual_path and os.path.basename(str(exp_rel)) != os.path.basename(str(actual_path)):
                note = "matched_by_%s; filename/path differs from index entry" % (via or "lookup")
            matched_fids.add(target["file_id"])
        else:
            note = "no matching file in the main library"
            if recovery_candidate is not None:
                note = "expected content found only in recovery location %s; pending restore" % recovery_candidate.get("rel_path")
        comparisons.append(
            {
                "entry_id": entry["entry_id"],
                "source_file": entry["source_file"],
                "row": entry["row"],
                "expected_path": entry.get("rel_path") or entry.get("path") or entry.get("name"),
                "expected_sha256": expected_sha,
                "expected_size": entry.get("size"),
                "expected_doc_id": entry.get("doc_id"),
                "matched_file_id": matched_fid,
                "matched_via": via,
                "actual_path": actual_path,
                "actual_sha256": actual_sha,
                "actual_size": actual_size,
                "status": status,
                "note": note,
                "recovery_candidate_file_id": recovery_candidate["file_id"] if recovery_candidate else None,
            }
        )

    # extra files on disk that no index entry mentions
    extras: List[Dict[str, Any]] = []
    for f in files:
        if f.get("role") in {"catalog", "note"}:
            continue
        if f.get("file_id") in matched_fids:
            continue
        if f.get("zone") == "recovery":
            continue
        extras.append(
            {
                "file_id": f["file_id"],
                "path": f.get("rel_path") or f["path"],
                "sha256": f.get("sha256"),
                "size": f.get("size"),
                "media_type": f.get("media_type"),
                "status": "extra",
            }
        )

    rebuilt_entries: List[Dict[str, Any]] = []
    comp_by_fid = {c["matched_file_id"]: c for c in comparisons if c.get("matched_file_id")}
    docs = [f for f in files if f.get("zone") != "recovery" and f.get("role") not in {"catalog", "note", "index"}]
    docs.sort(key=lambda f: natural_key(f.get("rel_path", "")))
    for i, f in enumerate(docs, start=1):
        m = meta.get(f["file_id"], {})
        comp = comp_by_fid.get(f["file_id"])
        rebuilt_entries.append(
            {
                "index_id": "idx-%03d" % i,
                "file_id": f["file_id"],
                "path": f.get("rel_path") or f["path"],
                "abs_path": f["path"],
                "name": f.get("name"),
                "sha256": f.get("sha256"),
                "size": f.get("size"),
                "media_type": f.get("media_type"),
                "doc_id": (m.get("doc_id") or {}).get("value"),
                "title": (m.get("title") or {}).get("value"),
                "version_label": (m.get("version_label") or {}).get("value"),
                "in_original_index": bool(comp),
                "original_entry_status": comp["status"] if comp else "not_listed",
            }
        )

    summary = {
        "source_files": list(index_sources),
        "entries_total": len(entries),
        "ok": sum(1 for c in comparisons if c["status"] == "ok"),
        "hash_mismatch": sum(1 for c in comparisons if c["status"] == "hash_mismatch"),
        "size_mismatch": sum(1 for c in comparisons if c["status"] == "size_mismatch"),
        "missing": sum(1 for c in comparisons if c["status"] == "missing"),
        "extra": len(extras),
        "rebuilt_entries": len(rebuilt_entries),
    }
    return {
        "built_at": now_iso(),
        "sources": list(index_sources),
        "comparisons": comparisons,
        "extras": extras,
        "rebuilt_entries": rebuilt_entries,
        "summary": summary,
    }


def resolve_recovery(
    files: Sequence[Dict[str, Any]],
    index_info: Dict[str, Any],
    meta: Dict[str, Dict[str, Dict[str, Any]]],
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Match recovery-zone files against index expectations and main library files."""
    config = config or {}
    by_id = {f["file_id"]: f for f in files}
    main_files = [f for f in files if f.get("zone") == "main" and f.get("readable") and f.get("role") not in {"catalog", "note"}]
    recovery_files = [f for f in files if f.get("zone") in {"recovery", "backup"} and f.get("readable")]
    recovery_files.sort(key=lambda f: natural_key(f.get("rel_path", "")))

    comps = index_info.get("comparisons", [])
    missing_entries = [c for c in comps if c["status"] in {"missing", "hash_mismatch", "size_mismatch"}]

    main_by_sha: Dict[str, List[Dict[str, Any]]] = {}
    main_by_stem: Dict[str, List[Dict[str, Any]]] = {}
    main_by_name: Dict[str, List[Dict[str, Any]]] = {}
    for f in main_files:
        if f.get("sha256"):
            main_by_sha.setdefault(f["sha256"], []).append(f)
        main_by_name.setdefault(f.get("name", "").lower(), []).append(f)
        ns = normalize_stem_for_grouping(f.get("name", ""))
        if ns:
            main_by_stem.setdefault(ns, []).append(f)

    candidates: List[Dict[str, Any]] = []
    restored: List[Dict[str, Any]] = []
    quarantined: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    ignore_dups: List[Dict[str, Any]] = []
    overrides: Dict[str, str] = {}

    for f in recovery_files:
        sha = f.get("sha256")
        ns = normalize_stem_for_grouping(f.get("name", ""))
        name_l = (f.get("name") or "").lower()
        rec: Dict[str, Any] = {
            "file_id": f["file_id"],
            "path": f["path"],
            "rel_path": f.get("rel_path"),
            "name": f.get("name"),
            "sha256": sha,
            "size": f.get("size"),
            "zone": f.get("zone"),
            "match_type": None,
            "matched_entry_id": None,
            "matched_file_id": None,
            "action": None,
            "reason": None,
            "verified": False,
        }
        # 1. exact hash match to an index entry that is missing / mismatched
        hit_entry = None
        if sha:
            for c in missing_entries:
                if c.get("expected_sha256") and c["expected_sha256"] == sha:
                    hit_entry = c
                    break
        if hit_entry is not None:
            rec.update(
                match_type="expected_hash_match",
                matched_entry_id=hit_entry["entry_id"],
                action="restore",
                reason="sha256 matches index entry %s that was %s on disk" % (hit_entry["entry_id"], hit_entry["status"]),
                verified=True,
                expected_path=hit_entry.get("expected_path"),
            )
            overrides[hit_entry["entry_id"]] = f["file_id"]
            restored.append(dict(rec))
            candidates.append(rec)
            continue
        # 2. exact hash match to a main library file -> redundant backup copy
        if sha and sha in main_by_sha:
            mf = main_by_sha[sha][0]
            rec.update(
                match_type="duplicate_of_main_file",
                matched_file_id=mf["file_id"],
                action="ignore_duplicate",
                reason="identical sha256 to main library file %s" % (mf.get("rel_path")),
                verified=True,
            )
            ignore_dups.append(dict(rec))
            candidates.append(rec)
            continue
        # 3. name/stem match to an index entry that is missing / mismatched
        hit_entry = None
        for c in missing_entries:
            exp = c.get("expected_path") or ""
            if exp and (os.path.basename(exp).lower() == name_l or normalize_stem_for_grouping(exp) == ns):
                hit_entry = c
                break
            if c.get("expected_doc_id") and c["expected_doc_id"].lower() in name_l:
                hit_entry = c
                break
        if hit_entry is not None:
            expected_sha = hit_entry.get("expected_sha256")
            if expected_sha and sha and expected_sha != sha:
                rec.update(
                    match_type="name_match_hash_mismatch",
                    matched_entry_id=hit_entry["entry_id"],
                    action="quarantine",
                    reason="filename matches missing index entry %s but sha256 differs (expected %s, got %s)" % (
                        hit_entry["entry_id"],
                        expected_sha[:16],
                        (sha or "")[:16],
                    ),
                    verified=False,
                )
                quarantined.append(dict(rec))
            else:
                rec.update(
                    match_type="name_match_unverified_hash",
                    matched_entry_id=hit_entry["entry_id"],
                    action="restore_unverified",
                    reason="filename matches index entry %s; index has no expected sha256 to verify" % hit_entry["entry_id"],
                    verified=False,
                )
                overrides[hit_entry["entry_id"]] = f["file_id"]
                restored.append(dict(rec))
            candidates.append(rec)
            continue
        # 4. name/stem match to a main library file with different content -> possible version or unrelated
        hit_main = None
        for mf in main_by_name.get(name_l, []) + main_by_stem.get(ns, []):
            if mf.get("sha256") != sha:
                hit_main = mf
                break
        if hit_main is not None:
            rec.update(
                match_type="name_match_main_different_content",
                matched_file_id=hit_main["file_id"],
                action="report_only",
                reason="same filename/stem as main library file %s but different content; treated as a candidate version, not auto-restored" % hit_main.get("rel_path"),
                verified=False,
            )
            unmatched.append(dict(rec))
            candidates.append(rec)
            continue
        rec.update(
            match_type="unmatched",
            action="report_only",
            reason="no index entry or main library file matched by hash or filename",
            verified=False,
        )
        unmatched.append(dict(rec))
        candidates.append(rec)

    unresolved_missing = []
    for c in comps:
        if c["status"] in {"missing", "hash_mismatch", "size_mismatch"} and c["entry_id"] not in overrides:
            unresolved_missing.append(
                {
                    "entry_id": c["entry_id"],
                    "expected_path": c.get("expected_path"),
                    "expected_sha256": c.get("expected_sha256"),
                    "status": c["status"],
                    "matched_file_id": c.get("matched_file_id"),
                    "note": c.get("note"),
                }
            )

    return {
        "recovery_dirs": sorted({os.path.dirname(f["path"]) for f in recovery_files}),
        "candidates": candidates,
        "restored": restored,
        "quarantined": quarantined,
        "unmatched": unmatched,
        "ignored_duplicates": ignore_dups,
        "unresolved_missing": unresolved_missing,
        "overrides": overrides,
    }