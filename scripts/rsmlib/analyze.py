"""Metadata merging, alias/duplicate/version resolution and version diffing."""
from __future__ import annotations

import heapq
import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .extract import content_metadata, extract_version_tokens, normalize_stem_for_grouping, read_table_file
from .util import (
    dedupe_preserve,
    diff_summary,
    is_note_filename,
    jaccard,
    natural_key,
    nfc,
    norm_key,
    norm_space,
    now_iso,
    relpath_safe,
    shingles,
    slugify,
    truncate,
)

# Canonical field -> accepted catalog column names (normalised with norm_key).
FIELD_SYNONYMS: Dict[str, List[str]] = {
    "path": ["path", "filepath", "fullpath", "absolutepath", "sourcepath", "src", "file", "文件路径", "路径"],
    "rel_path": ["relpath", "relativepath", "folder", "directory", "subdir"],
    "name": ["name", "filename", "basename", "文件名"],
    "sha256": ["sha256", "hash", "hashsha256", "sha256sum", "checksum", "contenthash", "digest", "哈希", "校验值"],
    "md5": ["md5", "md5sum"],
    "size": ["size", "bytes", "sizebytes", "filesize", "大小"],
    "doc_id": ["docid", "documentid", "docno", "docnumber", "identifier", "id", "编号", "文档编号", "文件编号"],
    "title": ["title", "标题", "题目", "名称"],
    "authors": ["authors", "author", "作者", "creators", "by", "撰写人", "编写人"],
    "year": ["year", "年份", "年度"],
    "date": ["date", "日期", "published", "created", "publicationdate", "发布日期", "成文日期"],
    "project": ["project", "projectname", "项目", "课题", "program", "项目名称"],
    "project_id": ["projectid", "grant", "grantid", "项目编号", "课题编号", "基金编号"],
    "instrument": ["instrument", "device", "仪器", "设备", "model", "型号"],
    "version_label": ["version", "versionlabel", "ver", "revision", "版本", "版次"],
    "version_number": ["versionnumber", "versionnum", "versionno", "vnum"],
    "status": ["status", "state", "状态"],
    "tags": ["tags", "keywords", "keyword", "标签", "关键词"],
    "doi": ["doi"],
    "language": ["language", "lang", "语言"],
    "notes": ["notes", "note", "remark", "remarks", "comment", "comments", "备注", "说明"],
    "media_type": ["mediatype", "mimetype", "mime", "type", "filetype", "kind", "格式", "类型"],
    "is_latest": ["islatest", "latest", "current", "是否最新"],
    "supersedes": ["supersedes", "replaces", "previous", "previousversion", "superseded", "supersedesid", "取代"],
    "alias_of": ["aliasof", "sameas", "duplicateof", "canonical", "copyof", "别名", "同义"],
    "group": ["group", "docgroup", "cluster", "samedoc", "logicalid", "分组"],
    "expected_sha256": ["expectedsha256", "expectedhash", "expected"],
    "retention": ["retention", "retentionperiod", "保存期限"],
    "access_scope": ["accessscope", "permission", "permissions", "access", "权限范围", "密级"],
    "source": ["source", "origin", "provenance", "来源"],
    "doc_type": ["doctype", "documenttype", "datatype", "数据类型", "资料类型", "类别"],
    "data_type": ["data_type", "datatype", "数据类型"],
}

_SYNONYM_LOOKUP: Dict[str, str] = {}
for _canon, _names in FIELD_SYNONYMS.items():
    for _n in _names:
        _SYNONYM_LOOKUP.setdefault(norm_key(_n), _canon)

FIELD_PRIORITY = {
    "note_override": 50,
    "catalog": 40,
    "front_matter": 35,
    "content_regex": 30,
    "filename": 20,
    "mtime": 10,
}

CATALOG_NAME_RE = re.compile(r"(catalog|metadata|meta[_-]?data|records|registry|inventory|ledger|台账|元数据|目录清单|清单)", re.IGNORECASE)
NOTE_FILE_RE = re.compile(
    r"(version[\s_-]*notes?|admin[\s_-]*(note|memo|record)s?|change[\s_-]*log|changelog|readme|memo|errata|handover|"
    r"版本说明|版本记录|变更记录|变更说明|行政|交接说明|目录说明|整理说明|备注说明|说明)",
    re.IGNORECASE,
)
ALIAS_FILE_RE = re.compile(r"(alias(es)?|别名|同义)", re.IGNORECASE)

SUPERSEDE_FWD_RE = re.compile(
    r"(supersedes?|replaces?|obsoletes?|takes?\s+over|取代了?|替代了?|替换了?|覆盖了?|废止了?)", re.IGNORECASE
)
SUPERSEDE_BWD_RE = re.compile(
    r"(superseded\s+by|replaced\s+by|obsoleted\s+by|被.{0,24}取代|由.{0,24}替代|已由.{0,24}替代|让位于)", re.IGNORECASE
)
ALIAS_RE = re.compile(
    r"(a\.?k\.?a\.?|also\s+known\s+as|alias(?:es)?\s+of|same\s+as|identical\s+to|duplicate\s+of|copy\s+of|is\s+a\s+copy|"
    r"别名|又名|同一份|是.{0,8}副本|完全一致|重复文件|内容相同)",
    re.IGNORECASE,
)
LATEST_RE = re.compile(
    r"(\blatest\b|\bcurrent\b|\bfinal\b|\bauthoritative\b|\bmaster\b|\bdefinitive\b|最新|当前版本|最终版|定稿|正式版|以此为准|应采用)",
    re.IGNORECASE,
)
OBSOLETE_RE = re.compile(
    r"(\bobsolete\b|\bdeprecated\b|\boutdated\b|do\s+not\s+use|do\s+not\s+cite|\bsuperseded\b|作废|已过时|勿用|不要使用|停用|已废止|旧版本)",
    re.IGNORECASE,
)
RECOVERY_NOTE_RE = re.compile(
    r"(\brecover(?:ed|y)?\b|\brestore(?:d)?\b|\bdeleted\b|\bcorrupt(?:ed)?\b|\bmissing\b|恢复|找回|损坏|丢失|误删)",
    re.IGNORECASE,
)
RELATION_ANY_RE = re.compile(
    SUPERSEDE_FWD_RE.pattern + "|" + SUPERSEDE_BWD_RE.pattern + "|" + ALIAS_RE.pattern + "|" + LATEST_RE.pattern + "|" + OBSOLETE_RE.pattern,
    re.IGNORECASE,
)
VERSION_TOKEN_IN_NOTE_RE = re.compile(
    r"(?:version|ver\.?|v)\s*(\d+(?:\.\d+)*)|版本\s*[:：]?\s*(\d+(?:\.\d+)*)|第\s*(\d+(?:\.\d+)*)\s*版",
    re.IGNORECASE,
)


class DSU:
    def __init__(self) -> None:
        self.parent: Dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if natural_key(ra) <= natural_key(rb):
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def _norm_catalog_row(row: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"_extra": {}}
    for k, v in row.items():
        if k is None:
            continue
        canon = _SYNONYM_LOOKUP.get(norm_key(k))
        val = v
        if isinstance(val, str):
            val = norm_space(val)
        if canon and canon not in out:
            out[canon] = val
        elif canon:
            if isinstance(out[canon], list):
                out[canon].append(val)
            else:
                out[canon] = [out[canon], val]
        else:
            out["_extra"][k] = val
    return out


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [norm_space(v) for v in value if norm_space(v)]
    s = norm_space(value)
    if not s:
        return []
    return [p.strip() for p in re.split(r"[;；、]|(?:\s*,\s*)", s) if p.strip()]


def _parse_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    m = re.search(r"(?:19|20)\d{2}", str(value))
    return int(m.group(0)) if m else None


def _parse_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value).strip().lstrip("vV"))
    except Exception:
        return None


OBSOLETE_STATUSES = {"obsolete", "superseded", "deprecated", "outdated", "archived", "retired", "replaced", "old", "作废", "已废止", "已过时", "停用", "失效", "被取代"}


def _is_obsolete_status(value: Any) -> bool:
    return str(value or "").strip().lower() in OBSOLETE_STATUSES


def _trailing_version_number(name: str) -> Optional[int]:
    stem = os.path.splitext(os.path.basename(name or ""))[0]
    m = re.search(r"[_\-\s]+(\d{1,3})$", stem)
    if m:
        try:
            n = int(m.group(1))
            if 0 < n < 1000:
                return n
        except Exception:
            return None
    return None


def _version_rank(inst: Dict[str, Any]) -> Optional[float]:
    if inst.get("version_number") is not None:
        return float(inst["version_number"])
    label = (inst.get("version_label") or "").lower().strip()
    if not label:
        return None
    m = re.search(r"(\d+(?:\.\d+)*)", label)
    if m:
        try:
            return float(m.group(1))
        except Exception:
            pass
    mapping = {"draft": -1.0, "old": -2.0, "revised": 0.5, "new": 1.0, "final": 1000.0, "定稿": 1000.0, "终稿": 1000.0}
    return mapping.get(label)


def _is_probable_catalog(rec: Dict[str, Any], explicit_names: Set[str]) -> Optional[Dict[str, Any]]:
    media = rec.get("media_type")
    name = rec.get("name", "")
    rel = rec.get("rel_path", "")
    if rec.get("role") in {"note", "index"}:
        return None
    if media not in {"csv", "excel", "json", "yaml", "markdown", "text"}:
        return None
    table = read_table_file(rec["path"], media)
    if not table.get("ok") or not table.get("rows"):
        return None
    columns = [norm_key(c) for c in table.get("columns", [])]
    has_path = any(k in columns for k in ("path", "filepath", "filename", "file", "name", "basename", "relpath"))
    has_meta = any(
        k in columns
        for k in ("docid", "documentid", "title", "author", "authors", "year", "date", "version", "versionlabel", "project", "tags", "doi", "doctype")
    )
    has_hash = any(k in columns for k in ("sha256", "hash", "checksum", "md5"))
    if not (has_path and (has_meta or has_hash)):
        return None
    if not (has_meta or CATALOG_NAME_RE.search(name) or CATALOG_NAME_RE.search(rel) or name in explicit_names):
        return None
    return {"table": table, "columns": table.get("columns", [])}


def _collect_explicit_paths(case_obj: Any, key_pattern: str) -> List[str]:
    found: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str) and re.search(key_pattern, k, re.IGNORECASE):
                    if isinstance(v, str) and v.strip():
                        found.append(v.strip())
                    elif isinstance(v, list):
                        found.extend([x.strip() for x in v if isinstance(x, str) and x.strip()])
                walk(v)
        elif isinstance(node, list):
            for x in node:
                walk(x)

    walk(case_obj)
    return dedupe_preserve(found)


def _match_path_to_file(ref: str, files: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not ref:
        return None
    ref_n = nfc(ref).replace("\\", "/").strip().lstrip("./")
    ref_l = ref_n.lower()
    ref_base = os.path.basename(ref_l)
    ref_stem = os.path.splitext(ref_base)[0]
    exact: List[Dict[str, Any]] = []
    suffix: List[Dict[str, Any]] = []
    base: List[Dict[str, Any]] = []
    stem: List[Dict[str, Any]] = []
    partial: List[Dict[str, Any]] = []
    ref_ns = normalize_stem_for_grouping(ref_base)
    for f in files:
        rel_l = nfc(f.get("rel_path", "")).lower()
        path_l = nfc(f.get("path", "")).lower().replace("\\", "/")
        name_l = nfc(f.get("name", "")).lower()
        stem_l = os.path.splitext(name_l)[0]
        if ref_l in (rel_l, path_l) or path_l.endswith("/" + ref_l):
            exact.append(f)
        elif ref_l and (rel_l.endswith("/" + ref_l) or rel_l == ref_l):
            suffix.append(f)
        elif ref_base and name_l == ref_base:
            base.append(f)
        elif ref_stem and stem_l == ref_stem:
            stem.append(f)
        elif len(ref_ns) >= 4:
            f_ns = normalize_stem_for_grouping(name_l)
            if f_ns and (f_ns.startswith(ref_ns) or ref_ns.startswith(f_ns)):
                partial.append(f)
    for bucket in (exact, suffix, base, stem, partial):
        if bucket:
            if bucket is partial:
                # prefer main-zone files and the shortest matching name
                bucket = sorted(bucket, key=lambda f: (0 if f.get("zone") == "main" else 1, len(f.get("name", "")), natural_key(f.get("rel_path", ""))))
            else:
                bucket = sorted(bucket, key=lambda f: natural_key(f.get("rel_path", "")))
            return bucket[0]
    return None


def _build_ref_index(files: Sequence[Dict[str, Any]], merged_meta: Dict[str, Dict[str, Any]]) -> List[Tuple[str, str, str]]:
    """Return list of (alias_text_lower, file_id, alias_type) sorted longest first."""
    entries: List[Tuple[str, str, str]] = []
    for f in files:
        fid = f["file_id"]
        name = nfc(f.get("name", ""))
        stem = os.path.splitext(name)[0]
        rel = nfc(f.get("rel_path", ""))
        candidates = [
            (name.lower(), "basename"),
            (rel.lower(), "rel_path"),
        ]
        if len(stem) >= 3:
            candidates.append((stem.lower(), "stem"))
        ns = normalize_stem_for_grouping(name)
        if len(ns) >= 4:
            candidates.append((ns, "normalized_stem"))
        meta = merged_meta.get(fid, {})
        doc_id = meta.get("doc_id", {}).get("value")
        if isinstance(doc_id, str) and len(doc_id.strip()) >= 3:
            candidates.append((doc_id.strip().lower(), "doc_id"))
        title = meta.get("title", {}).get("value")
        if isinstance(title, str) and len(title.strip()) >= 6:
            candidates.append((title.strip().lower(), "title"))
        for alias, atype in candidates:
            alias = alias.strip()
            if alias and alias not in {".", ".."}:
                entries.append((alias, fid, atype))
    # longest alias first so 'report_v2.pdf' wins over 'report'
    entries.sort(key=lambda e: (-len(e[0]), e[1], e[2]))
    return entries


def _find_refs_in_text(text: str, ref_index: Sequence[Tuple[str, str, str]], max_refs: int = 6) -> List[str]:
    low = nfc(text).lower()
    hits: List[Tuple[int, str]] = []
    seen: Set[str] = set()
    for alias, fid, atype in ref_index:
        if fid in seen:
            continue
        if not alias or len(alias) < 2:
            continue
        # avoid matching very short generic tokens inside words
        if alias.isascii() and re.match(r"^[a-z0-9_\-\.]+$", alias):
            pattern = r"(?<![a-z0-9_])" + re.escape(alias) + r"(?![a-z0-9_])"
            m = re.search(pattern, low)
        else:
            m = re.search(re.escape(alias), low)
        if m:
            hits.append((m.start(), fid))
            seen.add(fid)
    hits.sort(key=lambda x: x[0])
    return [fid for _, fid in hits[:max_refs]]


def _split_clauses(line: str) -> List[str]:
    parts = re.split(r"[,，;；]\s*|(?<=[。.!?！？])\s+", line)
    return [p.strip() for p in parts if p and p.strip()]


def parse_note_file(rec: Dict[str, Any], ref_index: Sequence[Tuple[str, str, str]]) -> Dict[str, Any]:
    """Parse administrative / version notes into explicit relations and flags."""
    text = rec.get("_text") or ""
    relations: List[Dict[str, Any]] = []
    flags: List[Dict[str, Any]] = []
    if rec.get("media_type") == "json" and text.strip():
        try:
            obj = json.loads(text)
            strings: List[str] = []

            def _collect(node: Any) -> None:
                if isinstance(node, str):
                    if node.strip():
                        strings.append(node.strip())
                elif isinstance(node, list):
                    for x in node:
                        _collect(x)
                elif isinstance(node, dict):
                    for v in node.values():
                        _collect(v)

            _collect(obj)
            if strings:
                text = "\n".join(strings)
        except Exception:
            pass
    if not text.strip():
        return {"relations": relations, "flags": flags}
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = norm_space(raw_line)
        if not line or not RELATION_ANY_RE.search(line):
            continue
        clauses = _split_clauses(line) or [line]
        for clause in clauses:
            refs = _find_refs_in_text(clause, ref_index)
            if not refs:
                refs = _find_refs_in_text(line, ref_index)
            if len(refs) >= 2:
                evidence = {"source_file": rec.get("rel_path") or rec.get("name"), "source_path": rec.get("path"), "line": lineno, "quote": truncate(line, 300)}
                newer = older = None
                if SUPERSEDE_BWD_RE.search(clause):
                    older, newer = refs[0], refs[1]
                    relations.append({"type": "supersedes", "newer": newer, "older": older, "evidence": evidence, "method": "admin_note"})
                elif SUPERSEDE_FWD_RE.search(clause):
                    newer, older = refs[0], refs[1]
                    relations.append({"type": "supersedes", "newer": newer, "older": older, "evidence": evidence, "method": "admin_note"})
                if ALIAS_RE.search(clause):
                    relations.append({"type": "alias", "a": refs[0], "b": refs[1], "evidence": evidence, "method": "admin_note"})
                vm = VERSION_TOKEN_IN_NOTE_RE.search(clause)
                if vm:
                    token = next((g for g in vm.groups() if g), None)
                    if token:
                        flags.append({"type": "version_label", "file_id": refs[0], "version_number": _parse_float(token), "version_label": "v" + token, "evidence": evidence})
            elif len(refs) == 1:
                fid = refs[0]
                evidence = {"source_file": rec.get("rel_path") or rec.get("name"), "source_path": rec.get("path"), "line": lineno, "quote": truncate(line, 300)}
                is_bwd = bool(SUPERSEDE_BWD_RE.search(clause))
                if LATEST_RE.search(clause) and not is_bwd:
                    flags.append({"type": "is_latest", "file_id": fid, "evidence": evidence})
                if OBSOLETE_RE.search(clause) and not is_bwd:
                    flags.append({"type": "obsolete", "file_id": fid, "evidence": evidence})
            elif len(refs) >= 2 and LATEST_RE.search(clause):
                for fid in refs[:2]:
                    evidence = {"source_file": rec.get("rel_path") or rec.get("name"), "source_path": rec.get("path"), "line": lineno, "quote": truncate(line, 300)}
                    flags.append({"type": "is_latest", "file_id": fid, "evidence": evidence})
        # whole-line two-ref fallback (for clauses split mid-sentence)
        line_refs = _find_refs_in_text(line, ref_index)
        if len(line_refs) >= 2:
            evidence = {"source_file": rec.get("rel_path") or rec.get("name"), "source_path": rec.get("path"), "line": lineno, "quote": truncate(line, 300)}
            if SUPERSEDE_BWD_RE.search(line) and not any(r["evidence"]["line"] == lineno for r in relations):
                relations.append({"type": "supersedes", "newer": line_refs[1], "older": line_refs[0], "evidence": evidence, "method": "admin_note_line"})
            elif SUPERSEDE_FWD_RE.search(line) and not any(r["evidence"]["line"] == lineno for r in relations):
                relations.append({"type": "supersedes", "newer": line_refs[0], "older": line_refs[1], "evidence": evidence, "method": "admin_note_line"})
            elif ALIAS_RE.search(line) and not any(r["evidence"]["line"] == lineno for r in relations):
                relations.append({"type": "alias", "a": line_refs[0], "b": line_refs[1], "evidence": evidence, "method": "admin_note_line"})
    return {"relations": relations, "flags": flags}


def _text_similarity(rec_a: Dict[str, Any], rec_b: Dict[str, Any]) -> Optional[float]:
    import difflib

    ta = rec_a.get("_text") or ""
    tb = rec_b.get("_text") or ""
    if len(ta.strip()) < 80 or len(tb.strip()) < 80:
        return None
    la, lb = len(ta), len(tb)
    if min(la, lb) > 0 and max(la, lb) / float(min(la, lb)) > 4.0:
        return None
    sa = shingles(ta)
    sb = shingles(tb)
    if not sa or not sb:
        return None
    j = jaccard(sa, sb)
    if max(la, lb) <= 20000:
        # SequenceMatcher catches small edits that dilute fixed-size shingles
        r = difflib.SequenceMatcher(None, ta, tb).ratio()
        return max(j, r)
    return j


def _group_candidates(files: Sequence[Dict[str, Any]], meta: Dict[str, Dict[str, Any]], config: Dict[str, Any]) -> Dict[str, Any]:
    """Union files that represent the same logical document."""
    dsu = DSU()
    pair_evidence: Dict[Tuple[str, str], List[str]] = {}
    sim_threshold = float(config.get("similarity_threshold", 0.86))
    sim_threshold_short = float(config.get("similarity_threshold_short", 0.93))

    def link(a: str, b: str, why: str) -> None:
        dsu.union(a, b)
        key = tuple(sorted((a, b)))
        pair_evidence.setdefault(key, []).append(why)

    doc_files = [f for f in files if f.get("role") not in {"note", "catalog", "index"} and f.get("readable") and not any(a in f.get("anomalies", []) for a in ("empty_file", "temp_file", "hidden_file"))]
    # 1. identical content
    by_sha: Dict[str, List[str]] = {}
    for f in doc_files:
        if f.get("sha256"):
            by_sha.setdefault(f["sha256"], []).append(f["file_id"])
    for sha, fids in by_sha.items():
        for other in fids[1:]:
            link(fids[0], other, "identical_sha256")

    # 2. shared explicit doc_id
    by_docid: Dict[str, List[str]] = {}
    for f in doc_files:
        did = meta.get(f["file_id"], {}).get("doc_id", {}).get("value")
        if isinstance(did, str) and did.strip():
            by_docid.setdefault(did.strip().lower(), []).append(f["file_id"])
    for did, fids in by_docid.items():
        for other in fids[1:]:
            link(fids[0], other, "shared_doc_id:%s" % did)

    # 3. shared normalised stem (version/copy markers stripped), compatible types
    by_stem: Dict[str, List[Dict[str, Any]]] = {}
    for f in doc_files:
        stem_key = normalize_stem_for_grouping(f.get("name", ""))
        if len(stem_key) >= 2:
            by_stem.setdefault(stem_key, []).append(f)
    for stem_key, group in by_stem.items():
        if len(group) < 2:
            continue
        group = sorted(group, key=lambda f: natural_key(f.get("rel_path", "")))
        base = group[0]
        for other in group[1:]:
            sb, so = base.get("size") or 0, other.get("size") or 0
            if sb and so and (so > sb * 8 or sb > so * 8) and min(sb, so) > 0:
                continue
            same_family = base.get("ext") == other.get("ext") or (
                base.get("media_type") in {"text", "markdown", "pdf", "word"} and other.get("media_type") in {"text", "markdown", "pdf", "word"}
            )
            if same_family:
                link(base["file_id"], other["file_id"], "same_normalized_stem:%s" % stem_key)

    # 3b. same base stem with trailing short number sequence (report_1, report_2, report_10)
    by_num_seq: Dict[str, List[Dict[str, Any]]] = {}
    for f in doc_files:
        stem = os.path.splitext(f.get("name", ""))[0]
        if _trailing_version_number(stem) is None:
            continue
        base = re.sub(r"[_\-\s]+\d{1,3}$", "", stem).strip()
        if len(base) >= 3:
            by_num_seq.setdefault(normalize_stem_for_grouping(base), []).append(f)
    for key, group in by_num_seq.items():
        if len(group) >= 2:
            group = sorted(group, key=lambda f: natural_key(f.get("rel_path", "")))
            for other in group[1:]:
                link(group[0]["file_id"], other["file_id"], "same_stem_numeric_sequence:%s" % key)

    # 4. content similarity
    text_docs = [f for f in doc_files if f.get("_text") and len(f["_text"].strip()) >= 80]
    text_docs.sort(key=lambda f: natural_key(f.get("rel_path", "")))
    for i in range(len(text_docs)):
        for j in range(i + 1, len(text_docs)):
            a, b = text_docs[i], text_docs[j]
            if dsu.find(a["file_id"]) == dsu.find(b["file_id"]):
                continue
            sim = _text_similarity(a, b)
            if sim is None:
                continue
            min_len = min(len(a["_text"]), len(b["_text"]))
            threshold = sim_threshold if min_len >= 250 else sim_threshold_short
            if sim >= threshold:
                link(a["file_id"], b["file_id"], "text_similarity:%.3f" % sim)

    components: Dict[str, List[str]] = {}
    for f in doc_files:
        root = dsu.find(f["file_id"])
        components.setdefault(root, []).append(f["file_id"])
    return {"components": list(components.values()), "pair_evidence": {"%s|%s" % k: v for k, v in pair_evidence.items()}}


def _topo_order(
    insts: List[Dict[str, Any]],
    supersedes_edges: List[Tuple[str, str, str]],
    issues: Dict[str, List[Any]],
) -> Tuple[List[str], bool, bool]:
    """Order instance content-ids oldest -> newest.

    Returns (ordered_ids, used_supersedes_edges, order_conflict).
    """
    ids = [inst["content_id"] for inst in insts]
    by_id = {inst["content_id"]: inst for inst in insts}
    adj: Dict[str, Set[str]] = {i: set() for i in ids}
    indeg: Dict[str, int] = {i: 0 for i in ids}
    for older, newer, _ev in supersedes_edges:
        if older in by_id and newer in by_id and older != newer:
            if newer not in adj[older]:
                adj[older].add(newer)
                indeg[newer] += 1

    def heuristic(cid: str) -> Tuple[Any, ...]:
        inst = by_id[cid]
        vr = _version_rank(inst)
        date = inst.get("date") or ""
        year = inst.get("year") or 0
        mtime = inst.get("mtime_epoch") or 0
        return (
            1 if _is_obsolete_status(inst.get("status")) else 0,
            vr if vr is not None else 0.0,
            str(date),
            int(year or 0),
            float(mtime or 0.0),
            natural_key(inst.get("primary_rel_path", "")),
        )

    heap: List[Tuple[Any, str]] = []
    for cid in ids:
        if indeg[cid] == 0:
            heapq.heappush(heap, (heuristic(cid), cid))
    ordered: List[str] = []
    while heap:
        _, cid = heapq.heappop(heap)
        ordered.append(cid)
        for nxt in sorted(adj[cid], key=lambda x: heuristic(x)):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                heapq.heappush(heap, (heuristic(nxt), nxt))
    conflict = False
    if len(ordered) != len(ids):
        conflict = True
        remaining = [cid for cid in ids if cid not in set(ordered)]
        remaining.sort(key=heuristic)
        ordered.extend(remaining)
        issues["conflicts"].append(
            {
                "type": "version_order_cycle",
                "detail": "Supersedes relations form a cycle; remaining versions ordered by heuristic: %s" % ", ".join(remaining),
            }
        )
    used_edges = any(adj[k] for k in adj)
    return ordered, used_edges, conflict


def analyze(
    inventory: Dict[str, Any],
    case_obj: Any,
    task_text: str,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    config = config or {}
    files: List[Dict[str, Any]] = inventory.get("files", [])
    by_id = {f["file_id"]: f for f in files}
    issues: Dict[str, List[Any]] = {"conflicts": [], "warnings": [], "errors": []}
    uncertainties: List[Dict[str, Any]] = []
    operations: List[Dict[str, Any]] = []

    explicit_catalogs = set(os.path.basename(p) for p in _collect_explicit_paths(case_obj, r"(catalog|metadata|meta[_-]?file|records|ledger)"))
    explicit_notes = set(os.path.basename(p) for p in _collect_explicit_paths(case_obj, r"(notes?|memo|说明|备注)"))
    explicit_aliases = set(os.path.basename(p) for p in _collect_explicit_paths(case_obj, r"(alias|别名)"))

    # ------------------------------------------------------------------ catalogs
    catalog_records: List[Dict[str, Any]] = []
    catalog_file_ids: List[str] = []
    for f in files:
        if f.get("zone") == "recovery":
            continue
        cat = _is_probable_catalog(f, explicit_catalogs)
        if not cat:
            continue
        f["role"] = "catalog"
        catalog_file_ids.append(f["file_id"])
        for row_idx, raw in enumerate(cat["table"]["rows"], start=1):
            norm = _norm_catalog_row(raw)
            norm["_row"] = row_idx
            norm["_source_file"] = f.get("rel_path") or f.get("name")
            norm["_source_file_id"] = f["file_id"]
            norm["_source_path"] = f["path"]
            catalog_records.append(norm)
        operations.append({"op": "parse_catalog", "src": f["path"], "status": "ok", "detail": "%d rows" % len(cat["table"]["rows"])})

    # ------------------------------------------------------------ per-file metadata
    meta: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for f in files:
        if f.get("role") in {"catalog"}:
            continue
        cm = content_metadata(f["path"], f.get("_text") or "")
        for field, prov in cm.items():
            meta.setdefault(f["file_id"], {})[field] = prov

    def put_meta(fid: str, field: str, value: Any, source: str, locator: str, method: str, confidence: str, priority: int) -> None:
        if value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, list) and not value):
            return
        bucket = meta.setdefault(fid, {})
        new_prov = {
            "value": value,
            "source": source,
            "locator": locator,
            "method": method,
            "confidence": confidence,
            "priority": priority,
        }
        existing = bucket.get(field)
        if existing is None:
            bucket[field] = new_prov
            return
        if field == "tags":
            a = existing.get("value") if isinstance(existing.get("value"), list) else [existing.get("value")]
            b = value if isinstance(value, list) else [value]
            merged_tags = dedupe_preserve([str(x).strip() for x in (a + b) if str(x).strip()])
            chosen = dict(existing if existing.get("priority", 0) >= priority else new_prov)
            chosen["value"] = merged_tags
            chosen["candidates"] = (existing.get("candidates") or [existing]) + [new_prov]
            chosen["method"] = "merged_tags:" + str(chosen.get("method") or "")
            bucket[field] = chosen
            return
        if norm_key(existing.get("value")) == norm_key(value) or existing.get("value") == value:
            if priority > existing.get("priority", 0):
                bucket[field] = new_prov
            return
        # conflict: keep both candidates, choose by priority
        cands = existing.get("candidates") or [
            {
                "value": existing.get("value"),
                "source": existing.get("source"),
                "locator": existing.get("locator"),
                "method": existing.get("method"),
                "confidence": existing.get("confidence"),
                "priority": existing.get("priority", 0),
            }
        ]
        cands.append(
            {
                "value": value,
                "source": source,
                "locator": locator,
                "method": method,
                "confidence": confidence,
                "priority": priority,
            }
        )
        chosen = max(cands, key=lambda c: c.get("priority", 0))
        new_prov = dict(chosen)
        new_prov["candidates"] = cands
        bucket[field] = new_prov
        issues["conflicts"].append(
            {
                "type": "metadata_conflict",
                "file_id": fid,
                "file": f_by_id_name(by_id, fid),
                "field": field,
                "chosen": chosen.get("value"),
                "chosen_source": chosen.get("source"),
                "candidates": [{"value": c.get("value"), "source": c.get("source"), "method": c.get("method")} for c in cands],
            }
        )

    def f_by_id_name(bucket: Dict[str, Any], fid: str) -> str:
        rec = bucket.get(fid) or {}
        return rec.get("rel_path") or rec.get("name") or fid

    # match catalog rows to files
    for row in catalog_records:
        target: Optional[Dict[str, Any]] = None
        if row.get("sha256"):
            sha = str(row["sha256"]).strip().lower()
            for f in files:
                if (f.get("sha256") or "").lower() == sha:
                    target = f
                    break
        if target is None:
            for key in ("path", "rel_path", "name"):
                if row.get(key):
                    target = _match_path_to_file(str(row[key]), files)
                    if target:
                        break
        if target is None and row.get("doc_id"):
            did = str(row["doc_id"]).strip().lower()
            for f in files:
                if did and did in f.get("name", "").lower():
                    target = f
                    break
            if target is None:
                for f in files:
                    fmeta = meta.get(f["file_id"], {})
                    fdid = (fmeta.get("doc_id") or {}).get("value")
                    if isinstance(fdid, str) and fdid.strip().lower() == did:
                        target = f
                        break
        if target is None:
            continue
        fid = target["file_id"]
        locator = "row %d (%s)" % (row["_row"], row["_source_file"])
        for field, val in row.items():
            if field.startswith("_"):
                continue
            if field == "name":
                # 'name' is a filename unless it clearly has no extension and matches nothing
                sval = str(val)
                if os.path.splitext(sval)[1] and not norm_key(sval) == norm_key(row.get("title", "")):
                    continue
                if norm_key(sval) == norm_key(target.get("name", "")):
                    continue
                put_meta(fid, "title", val, row["_source_file"], locator, "catalog:name_as_title", "medium", FIELD_PRIORITY["catalog"])
                continue
            if field in {"sha256", "md5", "size", "path", "rel_path", "expected_sha256"}:
                if field == "expected_sha256":
                    put_meta(fid, "expected_sha256", val, row["_source_file"], locator, "catalog", "high", FIELD_PRIORITY["catalog"])
                continue
            if field == "authors":
                put_meta(fid, field, _as_list(val), row["_source_file"], locator, "catalog", "high", FIELD_PRIORITY["catalog"])
            elif field == "tags":
                put_meta(fid, field, _as_list(val), row["_source_file"], locator, "catalog", "high", FIELD_PRIORITY["catalog"])
            elif field == "year":
                put_meta(fid, field, _parse_int(val), row["_source_file"], locator, "catalog", "high", FIELD_PRIORITY["catalog"])
            elif field == "version_number":
                put_meta(fid, field, _parse_float(val), row["_source_file"], locator, "catalog", "high", FIELD_PRIORITY["catalog"])
            elif field == "is_latest":
                bval = str(val).strip().lower() in {"1", "true", "yes", "y", "是", "最新"}
                put_meta(fid, field, bval, row["_source_file"], locator, "catalog", "medium", FIELD_PRIORITY["catalog"])
            elif field == "status":
                sval = str(val).strip()
                put_meta(fid, field, sval, row["_source_file"], locator, "catalog", "high", FIELD_PRIORITY["catalog"])
                if _is_obsolete_status(sval):
                    put_meta(fid, "is_latest", False, row["_source_file"], locator, "catalog", "medium", FIELD_PRIORITY["catalog"])
            elif field == "media_type":
                continue
            else:
                put_meta(fid, field, val, row["_source_file"], locator, "catalog", "high", FIELD_PRIORITY["catalog"])
        if row.get("_extra"):
            put_meta(fid, "catalog_extra", row["_extra"], row["_source_file"], locator, "catalog", "medium", FIELD_PRIORITY["catalog"])

    for fid, fields in meta.items():
        for field, prov in list(fields.items()):
            if field in {"title", "doc_id", "version_label", "project", "project_id", "year"}:
                continue
            if prov.get("confidence") == "high" and prov.get("method", "").startswith(("line_regex", "front_matter")):
                pass

    # fill doc_id from filename if absent? Only when catalog uses doc_id and filename starts with an ID-like token
    for f in files:
        bucket = meta.get(f["file_id"], {})
        if "doc_id" not in bucket:
            m = re.match(r"^([A-Za-z]{2,6}[-_]?\d{2,6}(?:[-_][A-Za-z0-9]{1,8})?)[_\-\s]", os.path.splitext(f.get("name", ""))[0])
            if m:
                put_meta(f["file_id"], "doc_id", m.group(1), f.get("name"), "filename", "filename_docid_regex", "low", FIELD_PRIORITY["filename"])

    # --------------------------------------------------------------- note parsing
    ref_index = _build_ref_index(files, meta)
    note_results: List[Dict[str, Any]] = []
    relations: List[Dict[str, Any]] = []
    flags: List[Dict[str, Any]] = []
    for f in files:
        if f.get("zone") == "recovery":
            continue
        is_explicit = f.get("name") in explicit_notes
        looks_note = is_note_filename(f.get("name", "")) or f.get("role") == "note"
        text = f.get("_text") or ""
        head = text[:600].lower()
        noteish_head = any(k in head for k in (
            "version note", "version history", "admin note", "administrative", "change log", "changelog",
            "revision history", "repair log", "library note", "handover", "版本说明", "版本记录", "变更记录",
            "修订记录", "修订历史", "修改记录", "交接", "整理说明", "整理记录", "修复记录", "维护记录", "备注说明",
        ))
        strong_content = (
            f.get("media_type") in {"text", "markdown"}
            and 0 < len(text) <= 12000
            and noteish_head
            and len(RELATION_ANY_RE.findall(text)) >= 2
            and len(_find_refs_in_text(text, ref_index, max_refs=10)) >= 2
            and f.get("role") not in {"catalog", "index"}
        )
        if not (is_explicit or looks_note or strong_content):
            continue
        if f.get("role") not in {"catalog"}:
            f["role"] = "note"
        parsed = parse_note_file(f, ref_index)
        if parsed["relations"] or parsed["flags"]:
            note_results.append({"file_id": f["file_id"], "path": f["path"], "rel_path": f.get("rel_path"), "relations": len(parsed["relations"]), "flags": len(parsed["flags"])})
            relations.extend(parsed["relations"])
            flags.extend(parsed["flags"])
            operations.append({"op": "parse_admin_notes", "src": f["path"], "status": "ok", "detail": "%d relation(s), %d flag(s)" % (len(parsed["relations"]), len(parsed["flags"]))})

    # whole-file scan for short notes whose sentences span lines (e.g. bullet style)
    # (line-level parsing already covers bullets; keep this as a safety net for single-line refs)

    # explicit alias map files (JSON)
    alias_entries: List[Dict[str, Any]] = []
    for f in files:
        if f.get("name") in explicit_aliases or ALIAS_FILE_RE.search(f.get("name", "")):
            if f.get("media_type") == "json":
                obj = None
                try:
                    obj = json.loads(f.get("_text") or "")
                except Exception:
                    obj = None
                pairs: List[Tuple[str, str]] = []
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        if isinstance(v, str):
                            pairs.append((k, v))
                        elif isinstance(v, list):
                            for x in v:
                                if isinstance(x, str):
                                    pairs.append((k, x))
                elif isinstance(obj, list):
                    for item in obj:
                        if isinstance(item, dict):
                            a = item.get("alias") or item.get("from") or item.get("name")
                            b = item.get("target") or item.get("to") or item.get("canonical") or item.get("of")
                            if isinstance(a, str) and isinstance(b, str):
                                pairs.append((a, b))
                        elif isinstance(item, list) and len(item) >= 2 and all(isinstance(x, str) for x in item[:2]):
                            pairs.append((item[0], item[1]))
                for a, b in pairs:
                    fa = _match_path_to_file(a, files)
                    fb = _match_path_to_file(b, files)
                    if fa and fb:
                        relations.append({"type": "alias", "a": fa["file_id"], "b": fb["file_id"], "evidence": {"source_file": f.get("rel_path"), "line": None, "quote": "%s <-> %s" % (a, b)}, "method": "alias_file"})
                        alias_entries.append({"alias": a, "canonical": b, "file_id": fa["file_id"], "canonical_file_id": fb["file_id"]})

    # CSV / TSV / Excel alias tables (two columns: alias, canonical)
    for f in files:
        if f.get("name") in explicit_aliases or ALIAS_FILE_RE.search(f.get("name", "")):
            if f.get("media_type") in {"csv", "excel"}:
                table = read_table_file(f["path"], f["media_type"])
                if table.get("ok"):
                    for row in table.get("rows", []):
                        vals = [str(v).strip() for v in row.values() if str(v).strip()]
                        if len(vals) >= 2:
                            fa = _match_path_to_file(vals[0], files)
                            fb = _match_path_to_file(vals[1], files)
                            if fa and fb:
                                relations.append({"type": "alias", "a": fa["file_id"], "b": fb["file_id"], "evidence": {"source_file": f.get("rel_path"), "line": None, "quote": "%s <-> %s" % (vals[0], vals[1])}, "method": "alias_file"})
                                alias_entries.append({"alias": vals[0], "canonical": vals[1], "file_id": fa["file_id"], "canonical_file_id": fb["file_id"]})

    # catalog relations
    for row in catalog_records:
        target = None
        if row.get("sha256"):
            sha = str(row["sha256"]).strip().lower()
            target = next((f for f in files if (f.get("sha256") or "").lower() == sha), None)
        if target is None:
            for key in ("path", "rel_path", "name"):
                if row.get(key):
                    target = _match_path_to_file(str(row[key]), files)
                    if target:
                        break
        if target is None:
            continue
        locator = "row %d (%s)" % (row["_row"], row["_source_file"])
        ev = {"source_file": row["_source_file"], "line": row["_row"], "quote": json.dumps({k: row.get(k) for k in ("supersedes", "previous_version", "alias_of", "group") if row.get(k)}, ensure_ascii=False)}
        notes_text = row.get("notes")
        if isinstance(notes_text, str) and notes_text.strip():
            owner = target["file_id"]
            n_ev = {"source_file": row["_source_file"], "source_path": row.get("_path"), "line": row["_row"], "quote": truncate(notes_text, 300)}
            for clause in _split_clauses(notes_text):
                refs = [r for r in _find_refs_in_text(clause, ref_index) if r != owner]
                is_bwd = bool(SUPERSEDE_BWD_RE.search(clause))
                is_fwd = bool(SUPERSEDE_FWD_RE.search(clause))
                if is_bwd and refs:
                    relations.append({"type": "supersedes", "newer": refs[0], "older": owner, "evidence": n_ev, "method": "catalog_notes"})
                elif is_fwd and refs:
                    relations.append({"type": "supersedes", "newer": owner, "older": refs[0], "evidence": n_ev, "method": "catalog_notes"})
                elif ALIAS_RE.search(clause) and refs:
                    relations.append({"type": "alias", "a": owner, "b": refs[0], "evidence": n_ev, "method": "catalog_notes"})
                if LATEST_RE.search(clause) and not is_bwd:
                    flags.append({"type": "is_latest", "file_id": owner, "evidence": n_ev})
                if OBSOLETE_RE.search(clause) and not is_bwd:
                    flags.append({"type": "obsolete", "file_id": owner, "evidence": n_ev})
                vm = VERSION_TOKEN_IN_NOTE_RE.search(clause)
                if vm:
                    token = next((g for g in vm.groups() if g), None)
                    if token:
                        flags.append({"type": "version_label", "file_id": owner, "version_number": _parse_float(token), "version_label": "v" + token, "evidence": n_ev})
        for key, rtype in (("supersedes", "supersedes"), ("alias_of", "alias")):
            if row.get(key):
                for ref in _as_list(row[key]):
                    other = _match_path_to_file(ref, files)
                    if other and other["file_id"] != target["file_id"]:
                        if rtype == "supersedes":
                            relations.append({"type": "supersedes", "newer": target["file_id"], "older": other["file_id"], "evidence": ev, "method": "catalog"})
                        else:
                            relations.append({"type": "alias", "a": target["file_id"], "b": other["file_id"], "evidence": ev, "method": "catalog"})
        if str(row.get("is_latest", "")).strip().lower() in {"1", "true", "yes", "y", "是"}:
            flags.append({"type": "is_latest", "file_id": target["file_id"], "evidence": ev})

    # apply note flags as metadata overrides
    for fl in flags:
        fid = fl.get("file_id")
        if fid not in by_id:
            continue
        ev = fl.get("evidence", {})
        locator = "line %s (%s)" % (ev.get("line"), ev.get("source_file"))
        if fl["type"] == "version_label":
            put_meta(fid, "version_label", fl.get("version_label"), ev.get("source_file") or "note", locator, "admin_note", "high", FIELD_PRIORITY["note_override"])
            if fl.get("version_number") is not None:
                put_meta(fid, "version_number", fl.get("version_number"), ev.get("source_file") or "note", locator, "admin_note", "high", FIELD_PRIORITY["note_override"])
        elif fl["type"] == "is_latest":
            put_meta(fid, "is_latest", True, ev.get("source_file") or "note", locator, "admin_note", "high", FIELD_PRIORITY["note_override"])
        elif fl["type"] == "obsolete":
            put_meta(fid, "status", "obsolete", ev.get("source_file") or "note", locator, "admin_note", "high", FIELD_PRIORITY["note_override"])
            put_meta(fid, "is_latest", False, ev.get("source_file") or "note", locator, "admin_note", "high", FIELD_PRIORITY["note_override"])

    # --------------------------------------------------------- grouping into docs
    grouping = _group_candidates(files, meta, config)
    # explicit relations union components
    dsu = DSU()
    for comp in grouping["components"]:
        for other in comp[1:]:
            dsu.union(comp[0], other)
    for rel in relations:
        if rel["type"] == "alias":
            dsu.union(rel["a"], rel["b"])
        elif rel["type"] == "supersedes":
            dsu.union(rel["newer"], rel["older"])
    comp_map: Dict[str, List[str]] = {}
    doc_files = [f for f in files if f.get("role") not in {"note", "catalog", "index"} and f.get("readable") and not any(a in f.get("anomalies", []) for a in ("empty_file", "temp_file", "hidden_file"))]
    for f in doc_files:
        comp_map.setdefault(dsu.find(f["file_id"]), []).append(f["file_id"])

    # ------------------------------------------------------- build version chains
    version_chains: List[Dict[str, Any]] = []
    aliases: List[Dict[str, Any]] = []
    used_doc_ids: Set[str] = set()
    for root, fids in sorted(comp_map.items(), key=lambda kv: natural_key(min((by_id[x].get("rel_path", "") for x in kv[1])))):
        fids = sorted(fids, key=lambda x: natural_key(by_id[x].get("rel_path", "")))
        # group by content hash
        by_sha: Dict[str, List[str]] = {}
        for fid in fids:
            sha = by_id[fid].get("sha256") or ("nohash-" + fid)
            by_sha.setdefault(sha, []).append(fid)
        instances: List[Dict[str, Any]] = []
        for sha, members in by_sha.items():
            members_sorted = sorted(
                members,
                key=lambda fid: (
                    0 if by_id[fid].get("zone") == "main" else 1,
                    1 if any(a in by_id[fid].get("anomalies", []) for a in ("copy_marker", "temp_file", "hidden_file")) else 0,
                    len(by_id[fid].get("rel_path", "").split("/")),
                    natural_key(by_id[fid].get("rel_path", "")),
                ),
            )
            primary = by_id[members_sorted[0]]
            merged: Dict[str, Any] = {}
            for fid in members_sorted:
                for field, prov in meta.get(fid, {}).items():
                    if field not in merged or prov.get("priority", 0) > merged[field].get("priority", 0):
                        merged[field] = prov
            version_label = (merged.get("version_label") or {}).get("value")
            version_number = (merged.get("version_number") or {}).get("value")
            ver_tok = extract_version_tokens(primary.get("name", ""))
            if version_number is None:
                version_number = ver_tok.get("version_number")
                if version_number is None:
                    tn = _trailing_version_number(primary.get("name", ""))
                    if tn is not None:
                        version_number = float(tn)
                if not version_label:
                    version_label = ver_tok.get("version_label")
                    if not version_label and version_number is not None:
                        version_label = "v%s" % (("%g" % version_number))
            elif not version_label:
                version_label = "v%s" % (("%g" % version_number))
            year_val = (merged.get("year") or {}).get("value")
            date_val = (merged.get("date") or {}).get("value")
            if date_val is None and ver_tok.get("date_hint"):
                date_val = ver_tok.get("date_hint")
            if year_val is None and ver_tok.get("date_hint"):
                ym = re.search(r"((?:19|20)\d{2})", str(ver_tok.get("date_hint")))
                if ym:
                    year_val = int(ym.group(1))
            status_val = (merged.get("status") or {}).get("value")
            if _is_obsolete_status(status_val):
                status_val = "obsolete"
            elif status_val is None:
                status_val = "obsolete" if (merged.get("is_latest", {}).get("value") is False and (merged.get("copy_marker") or {}).get("value") is not True) else "active"
            is_latest_flag = merged.get("is_latest", {}).get("value")
            inst = {
                "content_id": "c-" + sha[:12],
                "sha256": sha,
                "size": primary.get("size"),
                "mtime": primary.get("mtime"),
                "mtime_epoch": primary.get("mtime_epoch"),
                "media_type": primary.get("media_type"),
                "primary_file_id": primary["file_id"],
                "primary_path": primary["path"],
                "primary_rel_path": primary.get("rel_path"),
                "aliases": [
                    {"file_id": fid, "path": by_id[fid]["path"], "rel_path": by_id[fid].get("rel_path"), "name": by_id[fid].get("name"), "zone": by_id[fid].get("zone")}
                    for fid in members_sorted
                ],
                "alias_file_ids": members_sorted,
                "version_label": version_label,
                "version_number": version_number,
                "year": year_val if isinstance(year_val, int) else _parse_int(year_val),
                "date": date_val,
                "status": status_val,
                "is_latest_flag": is_latest_flag if isinstance(is_latest_flag, bool) else None,
                "title": (merged.get("title") or {}).get("value"),
                "doc_id": (merged.get("doc_id") or {}).get("value"),
                "fields": {k: v.get("value") for k, v in merged.items()},
                "provenance": merged,
            }
            instances.append(inst)
            if len(members_sorted) > 1:
                for fid in members_sorted[1:]:
                    aliases.append(
                        {
                            "alias_file_id": fid,
                            "alias_path": by_id[fid]["path"],
                            "alias_rel_path": by_id[fid].get("rel_path"),
                            "canonical_file_id": primary["file_id"],
                            "canonical_path": primary["path"],
                            "sha256": sha,
                            "relation": "exact_duplicate",
                            "evidence": "identical_sha256",
                        }
                    )

        # doc id
        explicit_ids = [inst["doc_id"] for inst in instances if isinstance(inst.get("doc_id"), str) and inst["doc_id"].strip()]
        base_doc_id = None
        if explicit_ids:
            base_doc_id = sorted(explicit_ids, key=lambda s: (-len(s), s))[0].strip()
        else:
            seed = normalize_stem_for_grouping(instances[0].get("primary_rel_path", "")) or "doc"
            base_doc_id = seed[:40]
        doc_id = base_doc_id
        suffix = 2
        while doc_id.lower() in used_doc_ids:
            doc_id = "%s-%d" % (base_doc_id, suffix)
            suffix += 1
        used_doc_ids.add(doc_id.lower())

        content_to_inst = {inst["content_id"]: inst for inst in instances}
        fid_to_inst: Dict[str, Dict[str, Any]] = {}
        for inst in instances:
            for fid in inst["alias_file_ids"]:
                fid_to_inst[fid] = inst

        # supersedes edges among instances in this component
        edges: List[Tuple[str, str, Dict[str, Any]]] = []
        edge_evidence: List[Dict[str, Any]] = []
        for rel in relations:
            if rel["type"] != "supersedes":
                continue
            newer_inst = fid_to_inst.get(rel["newer"])
            older_inst = fid_to_inst.get(rel["older"])
            if not newer_inst or not older_inst or newer_inst is older_inst:
                continue
            edges.append((older_inst["content_id"], newer_inst["content_id"], rel.get("evidence", {})))
            edge_evidence.append(
                {
                    "older": older_inst["content_id"],
                    "newer": newer_inst["content_id"],
                    "relation": "supersedes",
                    "evidence": rel.get("evidence", {}),
                    "method": rel.get("method"),
                }
            )

        order_ids, used_edges, order_conflict = _topo_order(instances, edges, issues)
        ordered = [content_to_inst[cid] for cid in order_ids]
        order_uncertain = False
        order_basis: List[str] = []
        if len(ordered) > 1:
            if used_edges:
                order_basis.append("explicit_supersedes_relations")
            for a, b in zip(ordered, ordered[1:]):
                ra, rb = _version_rank(a), _version_rank(b)
                if ra is not None and rb is not None and ra < rb:
                    order_basis.append("version_label:%s<%s" % (a.get("version_label"), b.get("version_label")))
                    continue
                if (a.get("date") or a.get("year")) and (b.get("date") or b.get("year")):
                    ka = (str(a.get("date") or ""), a.get("year") or 0)
                    kb = (str(b.get("date") or ""), b.get("year") or 0)
                    if ka != kb:
                        order_basis.append("document_date")
                        continue
                if not used_edges and a.get("mtime_epoch") != b.get("mtime_epoch"):
                    order_basis.append("mtime_only")
            order_basis = dedupe_preserve(order_basis)
            strong = any(x.startswith(("explicit_supersedes", "version_label", "document_date")) for x in order_basis)
            if not strong:
                order_uncertain = True
                uncertainties.append(
                    {
                        "type": "version_order_uncertain",
                        "doc_id": doc_id,
                        "detail": "Version order is based only on filesystem mtime / filename tokens; no explicit supersedes note, version label or document date was found.",
                        "candidates": [inst["content_id"] for inst in ordered],
                    }
                )
            if order_conflict:
                order_uncertain = True
        # latest selection
        latest = None
        latest_evidence = None
        flagged_latest = [inst for inst in ordered if inst.get("is_latest_flag") is True]
        non_obsolete = [inst for inst in ordered if not _is_obsolete_status(inst.get("status"))]
        if len(flagged_latest) > 1:
            issues["conflicts"].append({"type": "multiple_latest_flags", "doc_id": doc_id, "detail": "%d versions are flagged as latest; the last non-obsolete one is used" % len(flagged_latest)})
        if flagged_latest:
            active_flagged = [inst for inst in flagged_latest if not _is_obsolete_status(inst.get("status"))]
            latest = (active_flagged or flagged_latest)[-1]
            latest_evidence = "explicit_is_latest_flag"
        elif used_edges:
            latest = ordered[-1]
            latest_evidence = "supersedes_relation_sink"
        elif len(ordered) == 1:
            latest = ordered[0]
            latest_evidence = "single_version"
        elif non_obsolete:
            latest = non_obsolete[-1]
            latest_evidence = "latest_non_obsolete_version"
        else:
            latest = ordered[-1]
            latest_evidence = "order_heuristic" if not order_uncertain else "order_heuristic_uncertain"
        for i, inst in enumerate(ordered):
            inst["is_latest"] = bool(latest and inst["content_id"] == latest["content_id"])
            inst["superseded_by"] = ordered[i + 1]["content_id"] if i + 1 < len(ordered) else None
            inst["supersedes"] = ordered[i - 1]["content_id"] if i > 0 else None
            inst["version_index"] = i + 1

        chain = {
            "doc_id": doc_id,
            "title": next((inst.get("title") for inst in ordered if inst.get("title")), None),
            "version_count": len(ordered),
            "versions": [
                {
                    "order": i + 1,
                    "content_id": inst["content_id"],
                    "sha256": inst["sha256"],
                    "size": inst["size"],
                    "path": inst["primary_path"],
                    "rel_path": inst["primary_rel_path"],
                    "version_label": inst.get("version_label"),
                    "version_number": inst.get("version_number"),
                    "date": inst.get("date"),
                    "year": inst.get("year"),
                    "mtime": inst.get("mtime"),
                    "media_type": inst.get("media_type"),
                    "status": inst.get("status"),
                    "is_latest": inst.get("is_latest"),
                    "supersedes": inst.get("supersedes"),
                    "superseded_by": inst.get("superseded_by"),
                    "alias_paths": [a["rel_path"] for a in inst["aliases"] if a["file_id"] != inst["primary_file_id"]],
                    "alias_file_ids": inst["alias_file_ids"],
                }
                for i, inst in enumerate(ordered)
            ],
            "latest_version": {
                "content_id": latest["content_id"],
                "sha256": latest["sha256"],
                "path": latest["primary_path"],
                "rel_path": latest["primary_rel_path"],
                "version_label": latest.get("version_label"),
                "evidence": latest_evidence,
            }
            if latest
            else None,
            "order_evidence": edge_evidence,
            "order_basis": order_basis,
            "order_uncertain": bool(order_uncertain),
            "obsolete_version_ids": [inst["content_id"] for inst in ordered if inst.get("status") == "obsolete"],
            "files": fids,
        }
        version_chains.append(chain)

    # ------------------------------------------------------------------ diffs
    diffs: List[Dict[str, Any]] = []
    for chain in version_chains:
        vs = chain["versions"]
        for a, b in zip(vs, vs[1:]):
            fa = by_id[a["alias_file_ids"][0]]
            fb = by_id[b["alias_file_ids"][0]]
            ta = fa.get("_text") or ""
            tb = fb.get("_text") or ""
            d: Dict[str, Any] = {
                "doc_id": chain["doc_id"],
                "from_content_id": a["content_id"],
                "to_content_id": b["content_id"],
                "from_version_label": a.get("version_label"),
                "to_version_label": b.get("version_label"),
                "from_sha256": a["sha256"],
                "to_sha256": b["sha256"],
                "size_delta": (b.get("size") or 0) - (a.get("size") or 0),
                "diff_type": "text" if (ta.strip() and tb.strip()) else "binary_or_no_text",
            }
            if ta.strip() and tb.strip():
                ds = diff_summary(ta, tb)
                d.update(ds)
                na = re.sub(r"\s+", "", ta).lower()
                nb = re.sub(r"\s+", "", tb).lower()
                d["content_identical_after_whitespace_normalization"] = bool(na == nb)
                d["changed"] = bool(na != nb)
            else:
                if fa.get("media_type") != fb.get("media_type"):
                    d["note"] = "different media types: %s -> %s" % (fa.get("media_type"), fb.get("media_type"))
                else:
                    d["note"] = "text not available; compare sha256/size only"
                d["changed"] = a["sha256"] != b["sha256"]
            diffs.append(d)

    # ------------------------------------------- metadata records per logical doc
    metadata_records: List[Dict[str, Any]] = []
    for chain in version_chains:
        latest = None
        for v in chain["versions"]:
            if v["is_latest"]:
                latest = v
        if latest is None:
            latest = chain["versions"][-1]
        latest_inst_fid = latest["alias_file_ids"][0]
        merged: Dict[str, Dict[str, Any]] = {}
        # doc-level fields describe the latest version: version-specific flags only come
        # from the latest version's files and are never inherited from older versions.
        latest_fids: List[str] = []
        older_fids: List[str] = []
        for v in reversed(chain["versions"]):
            target = latest_fids if v.get("is_latest") else older_fids
            for afid in v.get("alias_file_ids", []):
                if afid not in latest_fids and afid not in older_fids:
                    target.append(afid)
        latest_only_fields = {"status", "is_latest", "copy_marker", "version_label", "version_number"}
        skip_doc_fields = {"copy_marker"}
        for fid in latest_fids + older_fids:
            is_latest_fid = fid in latest_fids
            for field, prov in meta.get(fid, {}).items():
                if field in skip_doc_fields:
                    continue
                if field in latest_only_fields and not is_latest_fid:
                    continue
                if field not in merged or prov.get("priority", 0) > merged[field].get("priority", 0):
                    merged[field] = prov
        if "status" not in merged:
            merged["status"] = {"value": "active", "source": "derived", "locator": "versions.latest", "method": "derived_from_version_chain", "confidence": "high", "priority": 0}
        merged["is_latest"] = {"value": True, "source": "derived", "locator": "versions.latest", "method": "derived_from_version_chain", "confidence": "high", "priority": 0}
        fields = {}
        provenance = {}
        conflicts_for_doc = []
        for field, prov in sorted(merged.items()):
            fields[field] = prov.get("value")
            provenance[field] = {
                "source": prov.get("source"),
                "locator": prov.get("locator"),
                "method": prov.get("method"),
                "confidence": prov.get("confidence"),
            }
            if prov.get("candidates") and field != "tags":
                conflicts_for_doc.append({"field": field, "chosen": prov.get("value"), "candidates": prov["candidates"]})
        metadata_records.append(
            {
                "doc_id": chain["doc_id"],
                "title": chain.get("title"),
                "display_name": os.path.splitext(by_id[latest_inst_fid].get("name", ""))[0],
                "fields": fields,
                "provenance": provenance,
                "conflicts": conflicts_for_doc,
                "instances": [
                    {
                        "content_id": v["content_id"],
                        "sha256": v["sha256"],
                        "version_label": v.get("version_label"),
                        "is_latest": v.get("is_latest"),
                        "path": v["path"],
                        "rel_path": v["rel_path"],
                    }
                    for v in chain["versions"]
                ],
                "version_count": chain["version_count"],
                "latest_content_id": latest["content_id"],
                "latest_sha256": latest["sha256"],
                "files": [
                    {
                        "file_id": fid,
                        "path": by_id[fid]["path"],
                        "rel_path": by_id[fid].get("rel_path"),
                        "sha256": by_id[fid].get("sha256"),
                    }
                    for fid in chain["files"]
                ],
            }
        )

    # ------------------------------------------------------------------ stats
    total_docs = len(version_chains)
    tracked_fields = ["title", "authors", "year", "project", "project_id", "doc_id", "version_label", "tags", "doi"]
    fill = {}
    for field in tracked_fields:
        n = sum(1 for rec in metadata_records if rec["fields"].get(field) not in (None, "", []))
        fill[field] = {"filled": n, "total": total_docs, "rate": round(n / total_docs, 3) if total_docs else 0.0}
    dup_files_saved = sum(max(0, g["count"] - 1) for g in inventory.get("_dup_groups", [])) if inventory.get("_dup_groups") else 0
    stats = {
        "documents": total_docs,
        "input_files": len(files),
        "unique_contents": len({f["sha256"] for f in files if f.get("sha256")}),
        "duplicate_groups": 0,
        "versioned_docs": sum(1 for c in version_chains if c["version_count"] > 1),
        "total_versions": sum(c["version_count"] for c in version_chains),
        "relations": len(relations),
        "metadata_fill": fill,
        "operations": len(operations),
    }

    return {
        "analyzed_at": now_iso(),
        "catalog_files": catalog_file_ids,
        "note_files": [n["file_id"] for n in note_results],
        "note_results": note_results,
        "relations": [
            {k: v for k, v in r.items()} for r in relations
        ],
        "flags": flags,
        "metadata": meta,
        "metadata_records": metadata_records,
        "version_chains": version_chains,
        "diffs": diffs,
        "aliases": aliases,
        "stats": stats,
        "issues": issues,
        "uncertainties": uncertainties,
        "operations": operations,
    }