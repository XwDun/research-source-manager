"""Template-driven placement of documents into the organized library."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import extract as extract_mod
from .util import (
    copy_file_verified,
    ensure_dir,
    natural_key,
    nfc,
    norm_space,
    now_iso,
    relpath_safe,
    safe_dirname,
    safe_filename,
    sha256_file,
    slugify,
)

MEDIA_TO_DOCTYPE = {
    "text": "text",
    "markdown": "text",
    "pdf": "pdf",
    "word": "word",
    "excel": "spreadsheet",
    "csv": "spreadsheet",
    "slide": "slide",
    "image": "image",
    "json": "data",
    "yaml": "data",
    "xml": "data",
    "html": "web",
    "archive": "archive",
    "code": "code",
    "binary": "binary",
}


def _clean_stem(name: str) -> str:
    stem = os.path.splitext(os.path.basename(name or ""))[0]
    s = nfc(stem)
    prev = None
    while prev != s:
        prev = s
        s = extract_mod._STRIP_TOKEN_RE.sub("", s)  # type: ignore[attr-defined]
    s = re.sub(r"[_\-\s]{2,}", " ", s).strip(" _-.")
    s = re.sub(r"[()（）\[\]【】]+$", "", s).strip(" _-.")
    s = re.sub(r"^[()（）\[\]【】]+", "", s).strip(" _-.")
    return s or stem or "document"


def _render_template(template: str, values: Dict[str, str], fallbacks: Dict[str, str]) -> str:
    rendered = template or ""
    for key, val in values.items():
        rendered = rendered.replace("{%s}" % key, val)
    for key, fb in fallbacks.items():
        rendered = rendered.replace("{%s}" % key, fb)
    # any remaining placeholder -> fallback or drop
    rendered = re.sub(r"\{[^{}]+\}", "", rendered)
    parts = [p for p in re.split(r"[\\/]+", rendered) if p and p not in {".", ".."}]
    return "/".join(parts)


def _lookup_field(fields: Dict[str, Any], *names: str) -> Any:
    for n in names:
        if fields.get(n) not in (None, "", []):
            return fields[n]
    return None


def _as_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, list):
        joined = ", ".join(str(v) for v in value if str(v).strip())
        return joined or None
    if isinstance(value, bool):
        return "true" if value else "false"
    s = norm_space(value)
    return s or None


def build_placements(
    chains: Sequence[Dict[str, Any]],
    files_by_id: Dict[str, Dict[str, Any]],
    meta: Dict[str, Dict[str, Dict[str, Any]]],
    recovery: Dict[str, Any],
    config: Dict[str, Any],
    exclude_file_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Decide the destination path for every unique content instance."""
    directory_template = config.get("directory_template") or "{doc_type}/{year}"
    filename_template = config.get("filename_template") or "{safe_stem}{version_suffix}{ext}"
    fallbacks = {
        "project": "unassigned",
        "project_id": "unassigned",
        "year": "undated",
        "doc_type": "general",
        "collection": "general",
        "authors": "unknown-author",
    }
    fallbacks.update(config.get("fallbacks") or {})
    doc_type_map = dict(MEDIA_TO_DOCTYPE)
    doc_type_map.update(config.get("doc_type_map") or {})
    place_duplicates = bool(config.get("place_duplicates", False))

    overrides = recovery.get("overrides") or {}
    entries: List[Dict[str, Any]] = []
    used_paths: Dict[str, str] = {}
    placement_conflicts: List[Dict[str, Any]] = []
    skipped_recovery_only: List[Dict[str, Any]] = []
    skipped_excluded: List[Dict[str, Any]] = []
    exclude_set = set(exclude_file_ids or [])

    for chain in chains:
        for v in chain["versions"]:
            content_id = v["content_id"]
            fid = v["alias_file_ids"][0]
            rec = files_by_id[fid]
            merged_fields: Dict[str, Any] = {}
            prov_map: Dict[str, Dict[str, Any]] = {}
            for afid in v["alias_file_ids"]:
                for field, prov in meta.get(afid, {}).items():
                    if field not in prov_map or prov.get("priority", 0) > prov_map[field].get("priority", 0):
                        prov_map[field] = prov
                        merged_fields[field] = prov.get("value")
            # recovery override (replaces primary path if the index expected another content)
            src_path = rec["path"]
            recovered_from = None
            for entry_id, ov_fid in overrides.items():
                if ov_fid in v["alias_file_ids"]:
                    src_path = files_by_id[ov_fid]["path"]
                    recovered_from = files_by_id[ov_fid]["path"]
                    rec = files_by_id[ov_fid]
                    break
            if recovered_from is None and exclude_set and any(af in exclude_set for af in v["alias_file_ids"]):
                skipped_excluded.append(
                    {
                        "content_id": content_id,
                        "doc_id": chain["doc_id"],
                        "source_file_id": rec["file_id"],
                        "source_path": rec["path"],
                        "rel_path": rec.get("rel_path"),
                        "sha256": v.get("sha256"),
                        "reason": "local copy failed index integrity check and the expected content was recovered elsewhere; not placed",
                    }
                )
                continue
            # A content instance that exists only in recovery/backup zones is not placed
            # unless it was matched to an index expectation (recovery override) or belongs to
            # a chain that also has a main-zone version.
            zones = {files_by_id[fid2].get("zone") for fid2 in v["alias_file_ids"]}
            chain_zones = set()
            for vv in chain["versions"]:
                for fid2 in vv.get("alias_file_ids", []):
                    chain_zones.add(files_by_id[fid2].get("zone"))
            if recovered_from is None and "main" not in zones and "main" not in chain_zones:
                skipped_recovery_only.append(
                    {
                        "content_id": content_id,
                        "doc_id": chain["doc_id"],
                        "source_file_id": rec["file_id"],
                        "source_path": rec["path"],
                        "rel_path": rec.get("rel_path"),
                        "sha256": v.get("sha256"),
                        "reason": "content exists only in a recovery/backup location and did not match any index expectation; not placed in the library",
                    }
                )
                continue

            meta_project = _as_str(_lookup_field(merged_fields, "project"))
            meta_year = _lookup_field(merged_fields, "year")
            meta_date = _as_str(_lookup_field(merged_fields, "date"))
            if meta_year is None and meta_date:
                m = re.search(r"((?:19|20)\d{2})", meta_date)
                meta_year = int(m.group(1)) if m else None
            meta_doc_type = _as_str(_lookup_field(merged_fields, "doc_type", "data_type"))
            doc_type = meta_doc_type or doc_type_map.get(rec.get("media_type", ""), "general")
            display_title = _as_str(_lookup_field(merged_fields, "title"))
            base_stem_src = display_title or _clean_stem(rec.get("name", ""))
            stem = safe_filename(base_stem_src, max_len=90)
            stem = os.path.splitext(stem)[0] if os.path.splitext(stem)[1].lower() == os.path.splitext(rec.get("name", ""))[1].lower() else stem
            stem = safe_filename(stem, max_len=80).strip(" .") or "document"
            ext = rec.get("ext") or os.path.splitext(rec.get("name", ""))[1].lower()
            version_label = _as_str(_lookup_field(merged_fields, "version_label")) or v.get("version_label")
            version_number = _lookup_field(merged_fields, "version_number")
            if version_label is None and version_number is not None:
                version_label = "v%s" % (("%g" % float(version_number)))
            multi_version = int(chain.get("version_count") or 1) > 1
            version_suffix = ""
            if version_label:
                vs = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", str(version_label)).strip("_")
                version_suffix = "__" + vs if vs else ""
            elif multi_version:
                version_suffix = "__order%02d" % int(v.get("order") or 1)

            values = {
                "doc_id": safe_dirname(str(chain["doc_id"]), 60),
                "project": safe_dirname(meta_project or fallbacks["project"], 60),
                "project_id": safe_dirname(_as_str(_lookup_field(merged_fields, "project_id")) or fallbacks["project_id"], 60),
                "year": str(meta_year) if meta_year else fallbacks["year"],
                "doc_type": safe_dirname(doc_type, 40),
                "version_label": version_label or "v1",
                "safe_stem": stem,
                "stem": stem,
                "ext": ext,
                "media_type": rec.get("media_type", "unknown"),
                "document_id": chain["doc_id"],
                "sha8": (v.get("sha256") or "")[:8],
            }
            rel_dir = _render_template(directory_template, values, fallbacks)
            filename = _render_template(filename_template, values, fallbacks)
            filename = os.path.basename(filename) if filename else (stem + version_suffix + ext)
            filename = safe_filename(filename, max_len=180)
            if not os.path.splitext(filename)[1] and ext:
                filename += ext
            rel_path = "/".join([p for p in [rel_dir, filename] if p])
            # collision handling
            key = rel_path.lower()
            if key in used_paths and used_paths[key] != content_id:
                placement_conflicts.append(
                    {
                        "type": "destination_collision",
                        "desired_path": rel_path,
                        "existing_content_id": used_paths[key],
                        "new_content_id": content_id,
                        "resolution": "appended sha256 prefix",
                    }
                )
                stem2, ext2 = os.path.splitext(filename)
                candidate = "%s__%s%s" % (stem2, (v.get("sha256") or content_id)[:8], ext2)
                rel_path = "/".join([p for p in [rel_dir, candidate] if p])
                key = rel_path.lower()
                n = 2
                while key in used_paths and used_paths[key] != content_id:
                    candidate = "%s__%s%d%s" % (stem2, (v.get("sha256") or content_id)[:8], n, ext2)
                    rel_path = "/".join([p for p in [rel_dir, candidate] if p])
                    key = rel_path.lower()
                    n += 1
            used_paths[key] = content_id
            entries.append(
                {
                    "content_id": content_id,
                    "doc_id": chain["doc_id"],
                    "order": v.get("order"),
                    "is_latest": v.get("is_latest"),
                    "version_label": version_label,
                    "source_file_id": rec["file_id"],
                    "source_path": src_path,
                    "source_rel_path": rec.get("rel_path"),
                    "recovered_from": recovered_from,
                    "sha256": v.get("sha256"),
                    "size": v.get("size"),
                    "media_type": rec.get("media_type"),
                    "doc_type": doc_type,
                    "rel_dir": rel_dir,
                    "filename": filename,
                    "rel_path": rel_path,
                    "alias_file_ids": v["alias_file_ids"],
                    "alias_paths": [
                        files_by_id[fid2].get("rel_path") for fid2 in v["alias_file_ids"] if fid2 != rec["file_id"]
                    ],
                }
            )

    # optional: place exact duplicate alias files as separate copies
    if place_duplicates:
        for entry in list(entries):
            for afid in entry["alias_file_ids"]:
                if afid == entry["source_file_id"]:
                    continue
                arec = files_by_id[afid]
                stem2, ext2 = os.path.splitext(entry["filename"])
                rel_path = "/".join([p for p in [entry["rel_dir"], "%s__alias_%s%s" % (stem2, afid, ext2)] if p])
                entries.append(
                    {
                        "content_id": entry["content_id"],
                        "doc_id": entry["doc_id"],
                        "order": entry["order"],
                        "is_latest": entry["is_latest"],
                        "version_label": entry["version_label"],
                        "source_file_id": afid,
                        "source_path": arec["path"],
                        "source_rel_path": arec.get("rel_path"),
                        "recovered_from": None,
                        "sha256": entry["sha256"],
                        "size": entry["size"],
                        "media_type": arec.get("media_type"),
                        "doc_type": entry["doc_type"],
                        "rel_dir": entry["rel_dir"],
                        "filename": os.path.basename(rel_path),
                        "rel_path": rel_path,
                        "alias_file_ids": [afid],
                        "alias_paths": [],
                    }
                )

    return {"entries": entries, "conflicts": placement_conflicts, "skipped_recovery_only": skipped_recovery_only, "skipped_excluded": skipped_excluded}


def execute_placements(
    placements: Sequence[Dict[str, Any]],
    out_dir: str,
    library_subdir: str,
    mode: str = "copy",
) -> Dict[str, Any]:
    """Copy/move planned files into the organized library, verifying SHA-256."""
    lib_root = os.path.join(out_dir, library_subdir)
    ensure_dir(lib_root)
    operations: List[Dict[str, Any]] = []
    placed: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []
    used = set()
    for p in placements:
        dst = os.path.join(lib_root, p["rel_path"].replace("/", os.sep))
        if os.path.abspath(dst) in used:
            failures.append({"source": p["source_path"], "dest": dst, "error": "duplicate destination in plan"})
            continue
        used.add(os.path.abspath(dst))
        try:
            res = copy_file_verified(p["source_path"], dst, move=(mode == "move"))
            op = {
                "op": "move" if mode == "move" else "copy",
                "src": p["source_path"],
                "dst": dst,
                "sha256_src": res["sha256_src"],
                "sha256_dst": res["sha256_dst"],
                "status": "ok" if res["verified"] else "hash_mismatch",
                "verified": res["verified"],
            }
            operations.append(op)
            if not res["verified"]:
                failures.append({"source": p["source_path"], "dest": dst, "error": "sha256 mismatch after copy", "sha256_src": res["sha256_src"], "sha256_dst": res["sha256_dst"]})
                continue
            placed.append(dict(p, organized_path=dst, organized_rel_path=relpath_safe(dst, out_dir), copy_verified=True))
        except Exception as exc:  # noqa: BLE001
            operations.append({"op": mode, "src": p["source_path"], "dst": dst, "status": "error", "error": str(exc), "verified": False})
            failures.append({"source": p["source_path"], "dest": dst, "error": str(exc)})
    return {"library_root": lib_root, "placed": placed, "failures": failures, "operations": operations}


def quarantine_items(
    items: Sequence[Dict[str, Any]],
    out_dir: str,
    quarantine_subdir: str = "quarantine",
) -> List[Dict[str, Any]]:
    """Copy suspect files into a quarantine folder with a report; originals untouched."""
    qroot = os.path.join(out_dir, quarantine_subdir)
    out: List[Dict[str, Any]] = []
    for item in items:
        src = item.get("path") or item.get("source_path")
        if not src or not os.path.isfile(src):
            out.append(dict(item, quarantined_path=None, status="source_missing"))
            continue
        base = safe_filename(item.get("name") or os.path.basename(src), max_len=140)
        dst = os.path.join(qroot, "%s__%s" % ((item.get("sha256") or "")[:8] or "nohash", base))
        try:
            ensure_dir(qroot)
            res = copy_file_verified(src, dst, move=False)
            out.append(
                dict(
                    item,
                    quarantined_path=dst,
                    quarantined_rel_path=relpath_safe(dst, out_dir),
                    sha256_dst=res["sha256_dst"],
                    status="quarantined" if res["verified"] else "quarantine_hash_mismatch",
                )
            )
        except Exception as exc:  # noqa: BLE001
            out.append(dict(item, quarantined_path=None, status="error", error=str(exc)))
    return out


def tree_text(lib_root: str, max_entries: int = 2000) -> str:
    """Render an ASCII directory tree of the organized library."""
    if not os.path.isdir(lib_root):
        return "(library directory not found)"
    lines = [os.path.basename(os.path.abspath(lib_root)) + "/"]
    count = 0

    def walk(path: str, prefix: str) -> None:
        nonlocal count
        try:
            names = sorted(os.listdir(path), key=natural_key)
        except OSError:
            return
        dirs = [n for n in names if os.path.isdir(os.path.join(path, n))]
        files = [n for n in names if not os.path.isdir(os.path.join(path, n))]
        entries = [(d, True) for d in dirs] + [(f, False) for f in files]
        for i, (name, is_dir) in enumerate(entries):
            if count >= max_entries:
                return
            count += 1
            last = i == len(entries) - 1
            branch = "`-- " if last else "|-- "
            lines.append(prefix + branch + name + ("/" if is_dir else ""))
            if is_dir:
                walk(os.path.join(path, name), prefix + ("    " if last else "|   "))

    walk(lib_root, "")
    if count >= max_entries:
        lines.append("... (truncated)")
    return "\n".join(lines) + "\n"


def build_manifest(
    files: Sequence[Dict[str, Any]],
    analyze_result: Dict[str, Any],
    placed: Sequence[Dict[str, Any]],
    recovery: Dict[str, Any],
    quarantined: Sequence[Dict[str, Any]],
    config: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """One manifest record per input file with disposition and evidence."""
    meta = analyze_result.get("metadata", {})
    records: List[Dict[str, Any]] = []
    placed_by_fid: Dict[str, Dict[str, Any]] = {}
    for p in placed:
        for fid in p.get("alias_file_ids", []):
            placed_by_fid[fid] = p
        placed_by_fid[p["source_file_id"]] = p
    q_by_fid = {}
    for q in quarantined:
        if q.get("file_id"):
            q_by_fid[q["file_id"]] = q
    restored_fids = {}
    for r in recovery.get("restored", []):
        restored_fids[r["file_id"]] = r
    unmatched_fids = {r["file_id"]: r for r in recovery.get("unmatched", [])}
    ignored_dup_fids = {r["file_id"]: r for r in recovery.get("ignored_duplicates", [])}

    catalog_fids = set(analyze_result.get("catalog_files", []))
    note_fids = set(analyze_result.get("note_files", []))

    for f in files:
        fid = f["file_id"]
        rec: Dict[str, Any] = {
            "file_id": fid,
            "source_path": f["path"],
            "source_rel_path": f.get("rel_path"),
            "source_root": f.get("root"),
            "name": f.get("name"),
            "sha256": f.get("sha256"),
            "hash_verified": bool(f.get("readable") and f.get("sha256")),
            "size": f.get("size"),
            "mtime": f.get("mtime"),
            "mode": f.get("mode_octal"),
            "is_symlink": bool(f.get("is_symlink")),
            "readable": bool(f.get("readable")),
            "media_type": f.get("media_type"),
            "role": f.get("role"),
            "zone": f.get("zone"),
            "anomalies": f.get("anomalies", []),
            "doc_id": None,
            "version_label": None,
            "is_latest": None,
            "disposition": None,
            "organized_path": None,
            "organized_rel_path": None,
            "duplicate_of": None,
            "recovered_from": None,
            "quarantine_path": None,
            "reason": None,
            "metadata": None,
        }
        m = meta.get(fid, {})
        if m:
            rec["doc_id"] = (m.get("doc_id") or {}).get("value")
            rec["version_label"] = (m.get("version_label") or {}).get("value")
            rec["is_latest"] = (m.get("is_latest") or {}).get("value")
            rec["metadata"] = {k: v.get("value") for k, v in m.items() if k not in {"catalog_extra"}}

        p = placed_by_fid.get(fid)
        if p is not None:
            rec["organized_path"] = p["organized_path"]
            rec["organized_rel_path"] = p["organized_rel_path"]
            rec["doc_id"] = p.get("doc_id") or rec["doc_id"]
            rec["version_label"] = p.get("version_label") or rec["version_label"]
            rec["is_latest"] = p.get("is_latest")
            if p.get("recovered_from"):
                rec["recovered_from"] = p["recovered_from"]
            if fid != p["source_file_id"]:
                rec["disposition"] = "duplicate_alias"
                rec["duplicate_of"] = {"content_id": p["content_id"], "sha256": p.get("sha256"), "canonical_source_path": p["source_path"]}
                rec["reason"] = "identical sha256 to canonical copy; alias recorded, not duplicated in library"
            elif p.get("recovered_from"):
                rec["disposition"] = "restored"
                rec["reason"] = "recovered from recovery zone and placed after hash verification"
            else:
                rec["disposition"] = "placed"
                rec["reason"] = "copied to library and sha256 verified"
        elif fid in restored_fids and fid not in placed_by_fid:
            r = restored_fids[fid]
            rec["disposition"] = "recovery_unplaced"
            rec["reason"] = r.get("reason")
        elif fid in q_by_fid:
            q = q_by_fid[fid]
            rec["disposition"] = "quarantined"
            rec["quarantine_path"] = q.get("quarantined_path")
            rec["reason"] = q.get("reason") or q.get("action")
        elif fid in ignored_dup_fids:
            rec["disposition"] = "ignored_duplicate_recovery"
            rec["reason"] = ignored_dup_fids[fid].get("reason")
        elif fid in unmatched_fids:
            rec["disposition"] = "unmatched_recovery"
            rec["reason"] = unmatched_fids[fid].get("reason")
        elif not f.get("readable"):
            rec["disposition"] = "skipped_unreadable"
            rec["reason"] = f.get("hash_error") or f.get("error") or "file could not be read"
        elif "empty_file" in f.get("anomalies", []):
            rec["disposition"] = "skipped_empty_file"
            rec["reason"] = "zero-byte file; not treated as a research document"
        elif fid in catalog_fids:
            rec["disposition"] = "supporting"
            rec["reason"] = "metadata catalog used as metadata source"
        elif fid in note_fids:
            rec["disposition"] = "supporting"
            rec["reason"] = "administrative / version note used as evidence"
        elif f.get("role") == "index":
            rec["disposition"] = "supporting"
            rec["reason"] = "index file used for index rebuild"
        elif any(a in f.get("anomalies", []) for a in ("temp_file", "hidden_file")):
            rec["disposition"] = "skipped_temp_or_hidden"
            rec["reason"] = "temporary or hidden file; not ingested"
        else:
            rec["disposition"] = "supporting"
            rec["reason"] = "not part of the document grouping (supporting file or ungrouped item)"
        records.append(rec)
    return records