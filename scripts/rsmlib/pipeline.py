"""End-to-end orchestration: autoplan, run, verify, and result assembly."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import archive as archive_mod
from . import contract as contract_mod
from . import organize as organize_mod
from . import recover as recover_mod
from . import search as search_mod
from .analyze import analyze
from .inventory import duplicate_groups, scan
from .util import (
    dedupe_preserve,
    ensure_dir,
    natural_key,
    nfc,
    norm_key,
    norm_space,
    now_iso,
    read_json,
    read_text,
    relpath_safe,
    safe_filename,
    sha256_file,
    truncate,
    write_json,
    write_jsonl,
    write_text,
)

SKILL_VERSION = "1.1.0"
SKILL_NAME = "research-source-manager"

DEFAULT_CONFIG = {
    "library_subdir": "library",
    "quarantine_subdir": "quarantine",
    "mode": "copy",
    "directory_template": "{doc_type}/{year}",
    "filename_template": "{safe_stem}{version_suffix}{ext}",
    "fallbacks": {"project": "unassigned", "project_id": "unassigned", "year": "undated", "doc_type": "general", "collection": "general", "authors": "unknown-author"},
    "doc_type_map": {},
    "place_duplicates": False,
    "copy_supporting": False,
    "similarity_threshold": 0.86,
    "similarity_threshold_short": 0.93,
    "quarantine_on_index_hash_mismatch": False,
    "archive": True,
    "max_top_k": 5,
}


# ---------------------------------------------------------------------------
# Case / path discovery
# ---------------------------------------------------------------------------

def _find_first_file(candidates: Sequence[str]) -> Optional[str]:
    for c in candidates:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    return None


def locate_case_files(case_arg: Optional[str] = None, work_dir: str = "/app/work") -> Dict[str, Optional[str]]:
    case_path = None
    if case_arg:
        if os.path.isfile(case_arg):
            case_path = os.path.abspath(case_arg)
        elif os.path.isdir(case_arg):
            case_path = _find_first_file([os.path.join(case_arg, "case.json"), os.path.join(case_arg, "input", "case.json")])
    if case_path is None:
        case_path = _find_first_file([
            "/input/case.json", "/app/input/case.json", "/input/case/case.json",
            os.path.join(os.getcwd(), "case.json"), os.path.join(os.getcwd(), "input", "case.json"),
            os.path.join(work_dir, "case.json"),
        ])
    if case_path is None:
        # content-based fallback: any top-level JSON with task-like keys
        skip_names = {"plan.json", "config.json", "config.default.json", "inventory.json", "data_list.json",
                      "package.json", "package-lock.json", "result.json", "manifest.json", "metadata.json",
                      "queries.json", "versions.json", "duplicates.json", "index.json", "rebuilt_index.json",
                      "operations.json", "search_index.json", "library_manifest.json", "recovery_log.json"}
        for d in ("/input", "/app/input", os.getcwd(), os.path.join(os.getcwd(), "input")):
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if not fn.lower().endswith(".json") or fn.lower() in skip_names:
                    continue
                cand = os.path.join(d, fn)
                if not os.path.isfile(cand):
                    continue
                obj = read_json(cand)
                if isinstance(obj, dict) and any(k in obj for k in ("case_id", "caseId", "output_contract", "questions", "input_roots", "task_id")):
                    case_path = os.path.abspath(cand)
                    break
            if case_path:
                break
    task_path = None
    search_dirs = []
    if case_path:
        search_dirs.append(os.path.dirname(case_path))
    search_dirs += ["/input", "/app", "/app/input", os.getcwd(), work_dir]
    cands = []
    for d in search_dirs:
        for name in ("task.md", "task.txt", "instruction.md", "TASK.md"):
            cands.append(os.path.join(d, name))
    task_path = _find_first_file(cands)
    return {"case_path": case_path, "task_path": task_path}


def _looks_like_path(value: str) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip()
    if not v or len(v) > 400:
        return False
    if v.startswith(("/", "./", ".\\", "~")) or re.match(r"^[A-Za-z]:[\\/]", v):
        return True
    if "/" in v and not v.startswith("http") and not re.search(r"\s", v):
        return True
    return False


def discover_input_roots(case_obj: Any, exclude: Sequence[str], base_dir: Optional[str] = None) -> List[str]:
    """Find input roots from explicit case paths, resources.yaml, and common defaults."""
    candidates: List[str] = []
    exclude_abs = [os.path.abspath(e) for e in exclude if e]

    def add(p: str) -> None:
        if not p:
            return
        p_abs = os.path.abspath(os.path.expanduser(p))
        if not os.path.exists(p_abs) and base_dir and not os.path.isabs(p):
            alt = os.path.abspath(os.path.join(base_dir, p))
            if os.path.exists(alt):
                p_abs = alt
        if not os.path.exists(p_abs):
            return
        for ex in exclude_abs:
            if p_abs == ex or p_abs.startswith(ex + os.sep):
                return
        if p_abs not in [os.path.abspath(c) for c in candidates]:
            candidates.append(p_abs)

    def walk(node: Any, key_hint: str = "") -> None:
        if isinstance(node, str):
            if _looks_like_path(node):
                if not re.search(r"(output|result|skill|log|trace)", key_hint) and not re.search(r"(output|result|skill|trace)", os.path.basename(node).lower()):
                    base = os.path.basename(node.rstrip("/\\"))
                    if base not in {"case.json", "task.md", "task.txt", "result.json"}:
                        add(node)
                return
            # bare directory names such as "library_dir": "library"
            val = node.strip()
            if (
                val and len(val) <= 200 and " " not in val
                and re.search(r"(dir|root|path|folder|library|input|materials|files|documents|data|trash|backup|recovery|archive)", key_hint)
                and not re.search(r"(output|result|skill)", key_hint)
            ):
                for base in [base_dir, os.getcwd()]:
                    if not base:
                        continue
                    cand = os.path.abspath(os.path.join(base, val))
                    if os.path.exists(cand):
                        add(cand)
                        break
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, key_hint + " " + str(k).lower())
        elif isinstance(node, list):
            for x in node:
                walk(x, key_hint)

    walk(case_obj)

    # resources.yaml / resources.yml (Harbor environment manifest)
    res_candidates = [
        "/input/resources.yaml", "/app/environment/resources.yaml", "/app/resources.yaml",
        "/resources.yaml", "environment/resources.yaml", "resources.yaml",
    ]
    if isinstance(case_obj, dict):
        for k in ("resources_yaml", "resources_file"):
            if isinstance(case_obj.get(k), str):
                res_candidates.insert(0, case_obj[k])
    for rp in res_candidates:
        if os.path.isfile(rp):
            text = read_text(rp) or ""
            rp_dir = os.path.dirname(os.path.abspath(rp))
            bases = [rp_dir, os.path.dirname(rp_dir)]
            found_paths: List[str] = []
            for m in re.finditer(r"(?m)^\s*-?\s*path\s*:\s*[\"']?([^\"'\n#]+)", text):
                found_paths.append(m.group(1).strip())
            for m in re.finditer(r"(?m)^\s*-\s*[\"']?(\.[^\"'\n#]+|/[^\"'\n#]+)", text):
                found_paths.append(m.group(1).strip())
            for fp in found_paths:
                add(fp)
                if not os.path.isabs(fp):
                    for b in bases:
                        add(os.path.join(b, fp))
                    if fp.startswith("environment/") or fp.startswith("environment\\"):
                        stripped = fp.split("/", 1)[-1].split("\\", 1)[-1]
                        for b in bases:
                            add(os.path.join(b, stripped))

    for default in (
        "/input", "/app/input", "/app/materials", "/app/data", "/app/documents", "/materials", "/data",
        "/data/input", "/workspace", "/workspace/input", "/home/oai/share", "/mnt/data",
        os.path.join(os.getcwd(), "input"), os.path.join(os.getcwd(), "materials"),
    ):
        if os.path.isdir(default):
            add(default)

    # collapse nested roots: if /input is a root, do not also list /input/library
    roots = sorted(candidates, key=lambda p: (p.count(os.sep), p))
    final: List[str] = []
    for r in roots:
        if any(r == f or r.startswith(f + os.sep) for f in final):
            continue
        final.append(r)
    return final


_ZH_PLACEHOLDER_MAP = [
    ("项目编号", "project_id"), ("课题编号", "project_id"), ("基金编号", "project_id"), ("项目号", "project_id"),
    ("项目名称", "project"), ("课题名称", "project"), ("项目", "project"), ("课题", "project"), ("program", "project"),
    ("年份", "year"), ("年度", "year"), ("year", "year"),
    ("文档类型", "doc_type"), ("资料类型", "doc_type"), ("数据类型", "doc_type"), ("类型", "doc_type"),
    ("类别", "doc_type"), ("doc_type", "doc_type"), ("data_type", "doc_type"), ("type", "doc_type"),
    ("作者", "authors"), ("author", "authors"),
    ("版本", "version_label"), ("version", "version_label"),
    ("机构", "institution"), ("institution", "institution"),
    ("来源", "source"), ("source", "source"),
    ("文档编号", "doc_id"), ("doc_id", "doc_id"),
]


def _map_placeholder_word(word: str) -> Optional[str]:
    w = (word or "").strip().strip("`\"'").lower()
    for zh, en in _ZH_PLACEHOLDER_MAP:
        if w == zh.lower() or w == en.lower():
            return en
    return None


def _normalize_template_str(template: str) -> str:
    """Normalise a directory/naming template candidate to {placeholder}/... form."""
    t = (template or "").strip().strip("`\"'")
    t = t.replace("\\", "/")

    def _angle(m: re.Match) -> str:
        inner = m.group(1).strip()
        mapped = _map_placeholder_word(inner)
        if mapped:
            return "{" + mapped + "}"
        return "{" + re.sub(r"[^A-Za-z0-9_]+", "_", inner.lower()).strip("_") + "}"

    t = re.sub(r"<([^<>/\\]{1,24})>", _angle, t)
    parts = [p.strip() for p in re.split(r"/+", t) if p.strip()]
    out_parts: List[str] = []
    for part in parts:
        if part.startswith("{") and part.endswith("}"):
            inner = part[1:-1].strip()
            mapped = _map_placeholder_word(inner)
            out_parts.append("{" + (mapped or re.sub(r"[^A-Za-z0-9_]+", "_", inner.lower()).strip("_") or "value") + "}")
            continue
        mapped = _map_placeholder_word(part)
        out_parts.append("{" + mapped + "}" if mapped else part)
    return "/".join(out_parts)


def _scan_for_template_strings(case_obj: Any, task_text: str) -> List[str]:
    found: List[str] = []

    def walk(node: Any, key_hint: str = "") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                kk = str(k).lower()
                if isinstance(v, str) and re.search(r"(template|structure|layout|organi[sz]|directory|folder|naming|目录|命名|结构)", kk + " " + key_hint):
                    if 2 <= len(v) <= 300 and ("/" in v or "{" in v or "\\" in v or "<" in v):
                        found.append(_normalize_template_str(v))
                walk(v, kk)
        elif isinstance(node, list):
            for x in node:
                walk(x, key_hint)

    walk(case_obj)

    def _add_candidate(raw: str) -> None:
        raw = raw.strip().strip("`\"'")
        if not raw or len(raw) > 200:
            return
        if not ("/" in raw or "{" in raw or "<" in raw or "\\" in raw):
            return
        # skip URLs and obvious file paths with an extension at the end
        if "://" in raw:
            return
        if re.search(r"\.[A-Za-z0-9]{1,5}$", raw) and "{" not in raw and "<" not in raw:
            return
        norm = _normalize_template_str(raw)
        if norm and norm not in found:
            found.append(norm)

    if task_text:
        # 1) backticked or angle-bracket templates anywhere
        for m in re.finditer(r"`([^`\n]{2,160})`", task_text):
            cand = m.group(1)
            if ("/" in cand or "{" in cand or "<" in cand) and len(cand.split("/")) >= 1:
                _add_candidate(cand)
        for m in re.finditer(r"((?:<[^<>/\n]{1,24}>|[A-Za-z0-9_\-\u4e00-\u9fff{}]+)(?:/(?:<[^<>/\n]{1,24}>|[A-Za-z0-9_\-\u4e00-\u9fff{}]+)){1,5})", task_text):
            cand = m.group(1)
            if "<" in cand or "{" in cand:
                _add_candidate(cand)
        # 2) Chinese natural-language conventions: 按 项目、年份、类型 组织/归档/分类/存放
        for m in re.finditer(r"按(?:照)?\s*([^\n。；;：:]{2,60}?)\s*(?:的)?(?:顺序|方式|进行)?\s*(?:组织|归档|分类|分层|存放|排列|命名|建目录|归位)", task_text):
            seg = m.group(1)
            tokens = [t for t in re.split(r"[、/／,，\s]+|和|与|及|→|->|<|>", seg) if t and len(t) <= 12]
            mapped = [_map_placeholder_word(t) for t in tokens]
            mapped = [x for x in mapped if x]
            if len(mapped) >= 1:
                _add_candidate("/".join("{%s}" % x for x in mapped))
        # 3) English natural-language conventions
        for m in re.finditer(r"(?:organi[sz]e|group|classify|sort|store|file)\s+(?:files\s+|documents\s+)?by\s+([^\n.]{2,80})", task_text, re.IGNORECASE):
            seg = m.group(1)
            tokens = [t for t in re.split(r"[,\s/]+|\band\b|\bthen\b", seg) if t and len(t) <= 16]
            mapped = [_map_placeholder_word(t) for t in tokens]
            mapped = [x for x in mapped if x]
            if mapped:
                _add_candidate("/".join("{%s}" % x for x in mapped))
        # 4) lines explicitly mentioning directory/tree/layout/convention
        for m in re.finditer(r"(?m)^[^\n]{0,140}(目录|结构|directory|tree|layout|organi[sz]e|folder|归档|存放|命名)[^\n]{0,180}$", task_text, re.IGNORECASE):
            line = m.group(0).strip()
            tm = re.search(r"([A-Za-z0-9_{}<>\u4e00-\u9fff\-]+(?:[/\\][A-Za-z0-9_{}<>\u4e00-\u9fff\-]+){1,6})", line)
            if tm:
                _add_candidate(tm.group(1))
    return dedupe_preserve([f for f in found if f])


def _paths_from_task_text(text: str, base_dir: Optional[str], exclude: Sequence[str]) -> List[str]:
    """Find existing directories mentioned in task.md (e.g. /input/library, ./materials)."""
    out: List[str] = []
    if not text:
        return out
    excl = [os.path.abspath(e) for e in exclude if e]
    skip_names = {"app", "input", "usr", "bin", "etc", "var", "tmp", "home", "skills", "work", "output", "logs", "proc", "sys", "dev", "root"}
    pat = re.compile(r"(?<![\w:/])((?:\.{0,2}/)?[A-Za-z0-9_.\-\u4e00-\u9fff]+(?:/[A-Za-z0-9_.\-\u4e00-\u9fff]+)+/?)")
    seen = set()
    for m in pat.finditer(text or ""):
        cand = m.group(1).strip().rstrip(".,;:)]}`\"'")
        if not cand or "://" in cand or cand.startswith("http"):
            continue
        if re.search(r"\.[A-Za-z0-9]{1,5}$", cand) and cand.count("/") == 0:
            continue
        for base in [base_dir, os.getcwd()]:
            p = os.path.abspath(cand if os.path.isabs(cand) else os.path.join(base or "", cand))
            target = p if os.path.isdir(p) else (os.path.dirname(p) if os.path.isfile(p) else None)
            if not target:
                continue
            if any(target == e or target.startswith(e + os.sep) for e in excl):
                continue
            if os.path.basename(target).lower() in skip_names:
                continue
            if target not in seen:
                seen.add(target)
                out.append(target)
            break
    return out


def _find_case_scalar(case_obj: Any, key_pattern: str) -> Optional[str]:
    out: Optional[str] = None

    def walk(node: Any) -> None:
        nonlocal out
        if out is not None:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str) and re.search(key_pattern, k, re.IGNORECASE) and isinstance(v, (str, int)) and str(v).strip():
                    out = str(v).strip()
                    return
                walk(v)
        elif isinstance(node, list):
            for x in node:
                walk(x)

    walk(case_obj)
    return out


def autoplan(case_path: Optional[str], work_dir: str, out_dir: str, skill_dir: str, extra_roots: Sequence[str] = ()) -> Dict[str, Any]:
    ensure_dir(work_dir)
    ensure_dir(out_dir)
    located = locate_case_files(case_path, work_dir)
    case_obj: Any = {}
    if located["case_path"]:
        case_obj = read_json(located["case_path"], {}) or {}
    task_text = read_text(located["task_path"]) if located["task_path"] else ""
    if not task_text and isinstance(case_obj, dict):
        for k in ("task", "task_md", "instruction", "prompt"):
            if isinstance(case_obj.get(k), str) and case_obj[k].strip():
                task_text = case_obj[k]
                break
    case_id = None
    if isinstance(case_obj, dict):
        for k in ("case_id", "caseId", "id", "challenge_id"):
            if isinstance(case_obj.get(k), (str, int)) and str(case_obj[k]).strip():
                case_id = str(case_obj[k]).strip()
                break
    if not case_id:
        if located["case_path"]:
            case_id = os.path.splitext(os.path.basename(os.path.dirname(located["case_path"])) or "case")[0]
        else:
            case_id = "case-unknown"

    cpath = located.get("case_path")
    exclude_skill = skill_dir if not (cpath and os.path.abspath(cpath).startswith(os.path.abspath(skill_dir) + os.sep)) else None
    exclude = [x for x in [out_dir, work_dir, exclude_skill] if x]
    roots = list(extra_roots or [])
    _case_base = os.path.dirname(located["case_path"]) if located["case_path"] else None
    roots += discover_input_roots(case_obj, exclude, base_dir=_case_base)
    if task_text:
        roots += _paths_from_task_text(task_text, _case_base, exclude)
    # de-dup / drop roots equal to excluded dirs
    roots = [r for r in dedupe_preserve([os.path.abspath(r) for r in roots if r and os.path.exists(r)]) if os.path.abspath(r) not in {os.path.abspath(x) for x in exclude}]
    if not roots:
        roots = [os.getcwd()]

    contract = contract_mod.extract_contract(case_obj, task_text or "")
    questions = search_mod.extract_questions(case_obj, task_text or "")
    templates = _scan_for_template_strings(case_obj, task_text or "")
    retention = _find_case_scalar(case_obj, r"(retention|保存期限|保存期|retention_period)")
    access_scope = _find_case_scalar(case_obj, r"(access_scope|permission_scope|权限范围|密级|confidential)")
    recovery_hints = _find_case_scalar(case_obj, r"(recovery_dir|trash_dir|recycle_dir|backup_dir)")

    needs_review: List[str] = []
    if contract.get("used_default"):
        needs_review.append("No explicit output_contract was found in case.json/task.md; default result fields are bound. Re-read task.md and add any extra required fields to result.json before finishing.")
    if not templates:
        needs_review.append("No directory/naming convention was machine-detected. Default template '{doc_type}/{year}' is used. If task.md specifies a convention, set config.directory_template / filename_template and re-run.")
    if questions:
        needs_review.append("%d question(s) detected. Open-ended ones are marked needs_agent_synthesis=true and must be answered by the agent from the cited evidence." % len(questions))
    else:
        needs_review.append("No question/search list was detected in case.json. If task.md contains questions, add them to config.questions (list of strings or {question_id, question}) and re-run.")
    if not located["case_path"]:
        needs_review.append("case.json was not found; running with task.md only / heuristics.")
    if retention is None:
        needs_review.append("Retention period not stated in case.json; archive manifest records retention='unspecified' (honest default).")

    plan = {
        "generated_at": now_iso(),
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
        "case_id": case_id,
        "case_path": located["case_path"],
        "task_path": located["task_path"],
        "input_roots": roots,
        "exclude_dirs": [os.path.abspath(x) for x in exclude],
        "contract": contract,
        "questions": questions,
        "detected": {
            "directory_templates": templates,
            "retention": retention,
            "access_scope": access_scope,
            "recovery_hint": recovery_hints,
        },
        "case_top_keys": sorted(case_obj.keys()) if isinstance(case_obj, dict) else [],
        "needs_agent_review": needs_review,
        "next_steps": [
            "Review plan.json. If the case states a directory template, naming rule, retention or extra output fields, put them in config.json.",
            "Run: python3 rsm.py run --case <case.json> --config <work/config.json> --work <work> --out <out>",
            "Review result.json queries with needs_agent_synthesis=true, answer them from the cited evidence (rsm.py set-answer ...), then run: python3 rsm.py verify --out <out> --case <case.json>",
        ],
    }
    write_json(os.path.join(work_dir, "plan.json"), plan)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if templates:
        # only adopt a template automatically if it contains placeholder braces
        for t in templates:
            if "{" in t and "}" in t:
                cfg["directory_template"] = t.replace("\\", "/").strip("/")
                break
    if questions:
        cfg["questions"] = questions
    if retention:
        cfg["retention"] = retention
    if access_scope:
        cfg["access_scope"] = access_scope
    cfg_path = os.path.join(work_dir, "config.json")
    if not os.path.exists(cfg_path):
        write_json(cfg_path, cfg)
    plan["config_path"] = cfg_path
    write_json(os.path.join(work_dir, "plan.json"), plan)
    return plan


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------

def _strip_private(files: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in files:
        rec = {k: v for k, v in f.items() if not k.startswith("_")}
        out.append(rec)
    return out


def _load_config(config_path: Optional[str], case_path: Optional[str], work_dir: str) -> Dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if config_path and os.path.isfile(config_path):
        data = read_json(config_path, {}) or {}
        cfg.update(data)
    elif os.path.isfile(os.path.join(work_dir, "config.json")):
        data = read_json(os.path.join(work_dir, "config.json"), {}) or {}
        cfg.update(data)
    return cfg


def _merge_questions(config: Dict[str, Any], case_obj: Any, task_text: str) -> List[Dict[str, Any]]:
    qs = search_mod.extract_questions(case_obj, task_text or "")
    extra = config.get("questions") or []
    seen = {norm_space(q.get("question", "")).lower() for q in qs}
    for i, item in enumerate(extra):
        if isinstance(item, str):
            key = norm_space(item).lower()
            if key and key not in seen:
                qs.append({"question_id": "Q%d" % (len(qs) + 1), "question": norm_space(item), "type_hint": None, "expected_target": None, "source": "config"})
                seen.add(key)
        elif isinstance(item, dict) and item.get("question"):
            key = norm_space(item["question"]).lower()
            if key not in seen:
                qs.append(
                    {
                        "question_id": str(item.get("question_id") or item.get("id") or ("Q%d" % (len(qs) + 1))),
                        "question": norm_space(item["question"]),
                        "type_hint": item.get("type"),
                        "expected_target": item.get("expected_target") or item.get("target"),
                        "source": "config",
                    }
                )
                seen.add(key)
    return qs


def _make_summary(result: Dict[str, Any]) -> str:
    stats = result.get("stats", {})
    status = result.get("status")
    parts = [
        "status=%s" % status,
        "documents=%s" % stats.get("documents"),
        "input_files=%s" % stats.get("input_files"),
        "versions=%s" % stats.get("total_versions"),
        "duplicate_groups=%s" % stats.get("duplicate_groups"),
        "recovered=%s" % stats.get("recovered"),
        "quarantined=%s" % stats.get("quarantined"),
        "issues_errors=%s" % len(result.get("issues", {}).get("errors", [])),
        "unanswered_questions=%s" % stats.get("questions_unanswered", 0),
    ]
    return "; ".join(parts)


def run_pipeline(
    case_path: Optional[str],
    config_path: Optional[str],
    work_dir: str,
    out_dir: str,
    skill_dir: str,
    input_roots: Sequence[str] = (),
    mode_override: Optional[str] = None,
) -> Dict[str, Any]:
    ensure_dir(work_dir)
    ensure_dir(out_dir)
    located = locate_case_files(case_path, work_dir)
    case_obj: Any = read_json(located["case_path"], {}) if located["case_path"] else {}
    task_text = read_text(located["task_path"]) if located["task_path"] else ""
    if not task_text and isinstance(case_obj, dict):
        for k in ("task", "task_md", "instruction", "prompt"):
            if isinstance(case_obj.get(k), str):
                task_text = case_obj[k]
                break
    case_id = None
    if isinstance(case_obj, dict):
        for k in ("case_id", "caseId", "id", "challenge_id"):
            if isinstance(case_obj.get(k), (str, int)) and str(case_obj[k]).strip():
                case_id = str(case_obj[k]).strip()
                break
    if not case_id and isinstance(case_obj, dict):
        def _find_case_id(node: Any) -> Optional[str]:
            if isinstance(node, dict):
                for k in ("case_id", "caseId"):
                    if isinstance(node.get(k), (str, int)) and str(node[k]).strip():
                        return str(node[k]).strip()
                for v in node.values():
                    found = _find_case_id(v)
                    if found:
                        return found
            elif isinstance(node, list):
                for x in node:
                    found = _find_case_id(x)
                    if found:
                        return found
            return None

        case_id = _find_case_id(case_obj)
    if not case_id:
        case_id = os.path.splitext(os.path.basename(os.path.dirname(located["case_path"] or "case")))[0] or "case-unknown"

    config = _load_config(config_path, located["case_path"], work_dir)
    if mode_override:
        config["mode"] = mode_override
    questions = _merge_questions(config, case_obj, task_text or "")
    contract = contract_mod.extract_contract(case_obj, task_text or "")

    cpath = located.get("case_path")
    exclude_skill = skill_dir if not (cpath and os.path.abspath(cpath).startswith(os.path.abspath(skill_dir) + os.sep)) else None
    exclude_dirs = [x for x in [out_dir, work_dir, exclude_skill] if x] + list(config.get("exclude_dirs") or [])
    roots = list(input_roots or [])
    if not roots:
        plan_path = os.path.join(work_dir, "plan.json")
        plan = read_json(plan_path, {}) or {}
        roots = list(plan.get("input_roots") or [])
    if not roots:
        roots = discover_input_roots(case_obj, exclude_dirs, base_dir=(os.path.dirname(located["case_path"]) if located["case_path"] else None))
    if task_text:
        for tp in _paths_from_task_text(task_text, os.path.dirname(located["case_path"]) if located["case_path"] else None, exclude_dirs):
            if tp not in roots:
                roots.append(tp)
    if not roots:
        roots = [os.getcwd()]

    operations: List[Dict[str, Any]] = []

    def op(entry: Dict[str, Any]) -> None:
        item = {"seq": len(operations) + 1, "ts": now_iso()}
        item.update(entry)
        operations.append(item)

    # ------------------------------------------------------------------ 1. scan
    exclude_files = {os.path.abspath(p) for p in [located["case_path"], located["task_path"]] if p}
    inv = scan(roots, exclude_dirs=exclude_dirs, read_text_content=True)
    for f in inv["files"]:
        if os.path.basename(f["path"]) in {"resources.yaml", "resources.yml", "case.json", "task.md"}:
            exclude_files.add(os.path.abspath(f["path"]))
    inv["files"] = [f for f in inv["files"] if os.path.abspath(f["path"]) not in exclude_files]
    inv["stats"]["file_count"] = len(inv["files"])
    op({"op": "scan", "status": "ok", "detail": "%d files under %d root(s)" % (len(inv["files"]), len(roots))})

    # recovery-directory hints from case.json / config (handles non-standard folder names)
    recovery_hint_dirs: List[str] = []
    base_dir_for_hints = os.path.dirname(located["case_path"]) if located["case_path"] else None

    def _collect_recovery_hints(node: Any, hint: str = "") -> None:
        if isinstance(node, str):
            if re.search(r"(recover|trash|recycle|quarantine|lost|deleted|backup|回收|恢复|隔离)", hint):
                cand = node.strip()
                if cand:
                    for base in [base_dir_for_hints, os.getcwd()]:
                        if base:
                            pth = os.path.abspath(os.path.join(base, cand)) if not os.path.isabs(cand) else os.path.abspath(cand)
                            if os.path.isdir(pth):
                                recovery_hint_dirs.append(pth)
                                break
            return
        if isinstance(node, dict):
            for k, v in node.items():
                _collect_recovery_hints(v, hint + " " + str(k).lower())
        elif isinstance(node, list):
            for x in node:
                _collect_recovery_hints(x, hint)

    _collect_recovery_hints(case_obj)
    for rd in (config.get("recovery_dirs") or []):
        if isinstance(rd, str) and os.path.isdir(rd):
            recovery_hint_dirs.append(os.path.abspath(rd))
    recovery_hint_dirs = dedupe_preserve(recovery_hint_dirs)
    if recovery_hint_dirs:
        for f in inv["files"]:
            fp = os.path.abspath(f["path"])
            if any(fp == d or fp.startswith(d + os.sep) for d in recovery_hint_dirs):
                if f.get("zone") == "main":
                    f["zone"] = "recovery"
                if f.get("role") == "document":
                    f["role"] = "recovery_candidate"

    text_cache: Dict[str, str] = {}
    for f in inv["files"]:
        if "_text" in f:
            text_cache[f["file_id"]] = f.get("_text") or ""
    inv_public = dict(inv)
    inv_public["files"] = _strip_private(inv["files"])
    write_json(os.path.join(work_dir, "inventory.json"), inv_public)

    # ------------------------------------------ 2. detect index files before analysis
    index_entries, index_sources = recover_mod.find_index_entries(inv["files"])
    for f in inv["files"]:
        if f["file_id"] in index_sources and f.get("role") not in {"catalog", "note"}:
            f["role"] = "index"

    # ------------------------------------------------------- 3. analyze metadata
    analysis = analyze(inv, case_obj, task_text or "", config)
    meta = analysis["metadata"]
    chains = analysis["version_chains"]
    issues = analysis["issues"]
    uncertainties = analysis["uncertainties"]
    for o in analysis.get("operations", []):
        op(o)

    # --------------------------------------------------- 4. index + recovery
    index_info = recover_mod.rebuild_index(inv["files"], index_entries, meta, index_sources)
    recovery = recover_mod.resolve_recovery(inv["files"], index_info, meta, config)
    op({"op": "rebuild_index", "status": "ok", "detail": "%d entries compared, %d missing, %d hash mismatch" % (index_info["summary"]["entries_total"], index_info["summary"]["missing"], index_info["summary"]["hash_mismatch"])})
    op({"op": "resolve_recovery", "status": "ok", "detail": "%d restored, %d quarantined, %d unmatched" % (len(recovery["restored"]), len(recovery["quarantined"]), len(recovery["unmatched"]))})

    # integrity issues from index comparison
    quarantine_sources: List[Dict[str, Any]] = []
    override_entry_ids = set(recovery.get("overrides", {}).keys())
    by_id = {f["file_id"]: f for f in inv["files"]}
    for comp in index_info["comparisons"]:
        if comp["status"] == "missing" and comp["entry_id"] in override_entry_ids:
            continue
        if comp["status"] == "missing":
            issues["errors"].append({"type": "index_entry_missing", "entry_id": comp["entry_id"], "expected_path": comp.get("expected_path"), "expected_sha256": comp.get("expected_sha256"), "detail": comp.get("note")})
        elif comp["status"] in {"hash_mismatch", "size_mismatch"}:
            mfid = comp.get("matched_file_id")
            if comp["entry_id"] in override_entry_ids:
                # expected content recovered elsewhere; the mismatched local copy is quarantined
                if mfid and mfid in by_id:
                    quarantine_sources.append(
                        {
                            "file_id": mfid,
                            "path": by_id[mfid]["path"],
                            "name": by_id[mfid].get("name"),
                            "sha256": by_id[mfid].get("sha256"),
                            "reason": "index expected sha256 %s (%s) but local copy has %s; expected content was recovered from a recovery location" % (comp.get("expected_sha256"), comp["entry_id"], comp.get("actual_sha256")),
                            "expected_sha256": comp.get("expected_sha256"),
                            "actual_sha256": comp.get("actual_sha256"),
                        }
                    )
            else:
                # check whether the expected hash exists anywhere else (rename/move)
                elsewhere = [f for f in inv["files"] if f.get("sha256") == comp.get("expected_sha256") and f["file_id"] != mfid]
                if elsewhere:
                    comp["note"] = "expected hash found at %s (file moved/renamed)" % elsewhere[0].get("rel_path")
                else:
                    issues["conflicts"].append(
                        {
                            "type": "index_integrity_mismatch",
                            "entry_id": comp["entry_id"],
                            "expected_path": comp.get("expected_path"),
                            "expected_sha256": comp.get("expected_sha256"),
                            "actual_path": comp.get("actual_path"),
                            "actual_sha256": comp.get("actual_sha256"),
                            "note": comp.get("note"),
                            "resolution": "flagged; local file kept and marked unverified against the index" if not config.get("quarantine_on_index_hash_mismatch") else "quarantined",
                        }
                    )
                    uncertainties.append(
                        {
                            "type": "index_hash_mismatch_unresolved",
                            "entry_id": comp["entry_id"],
                            "expected_sha256": comp.get("expected_sha256"),
                            "actual_sha256": comp.get("actual_sha256"),
                            "detail": "The index expected different content for %s. It may be a newer version or a corrupted file; no recovery copy matched the expected hash." % (comp.get("expected_path") or comp.get("entry_id")),
                        }
                    )
                    if config.get("quarantine_on_index_hash_mismatch") and mfid in by_id:
                        quarantine_sources.append(
                            {
                                "file_id": mfid,
                                "path": by_id[mfid]["path"],
                                "name": by_id[mfid].get("name"),
                                "sha256": by_id[mfid].get("sha256"),
                                "reason": "index hash mismatch (config quarantine_on_index_hash_mismatch=true)",
                            }
                        )
    for r in recovery.get("quarantined", []):
        if r.get("action") == "quarantine" and r.get("file_id"):
            quarantine_sources.append(
                {
                    "file_id": r["file_id"],
                    "path": by_id[r["file_id"]]["path"],
                    "name": r["file_id"] and by_id[r["file_id"]].get("name"),
                    "sha256": r.get("sha256"),
                    "reason": r.get("reason"),
                    "expected_sha256": None,
                    "actual_sha256": r.get("sha256"),
                }
            )
    reported_missing_ids = {e.get("entry_id") for e in issues["errors"] if e.get("type") == "index_entry_missing"}
    reported_conflict_ids = {e.get("entry_id") for e in issues["conflicts"] if e.get("type") == "index_integrity_mismatch"}
    for m in recovery.get("unresolved_missing", []):
        if m["entry_id"] in reported_missing_ids or m["entry_id"] in reported_conflict_ids:
            continue
        issues["errors"].append({"type": "recovery_unresolved_missing", "entry_id": m["entry_id"], "expected_path": m.get("expected_path"), "expected_sha256": m.get("expected_sha256"), "detail": "index entry unresolved after recovery scan"})
    if recovery.get("unmatched"):
        issues["warnings"].append({"type": "unmatched_recovery_candidates", "count": len(recovery["unmatched"]), "detail": "files in recovery/backup locations did not match any index entry or main file"})
    for r in recovery.get("restored", []):
        if not r.get("verified"):
            uncertainties.append({"type": "recovery_unverified", "path": r.get("rel_path"), "detail": r.get("reason")})
            issues["warnings"].append({"type": "recovery_without_expected_hash", "path": r.get("rel_path"), "detail": r.get("reason")})

    # --------------------------------------------------------- 4. place files
    quarantine_fids = sorted({q["file_id"] for q in quarantine_sources if q.get("file_id")})
    placements = organize_mod.build_placements(chains, by_id, meta, recovery, config, exclude_file_ids=quarantine_fids)
    for c in placements.get("conflicts", []):
        issues["conflicts"].append(dict(c, type="placement_" + c.get("type", "conflict")))
    for sk in placements.get("skipped_recovery_only", []):
        if not any(u.get("file_id") == sk.get("source_file_id") for u in recovery.get("unmatched", [])):
            recovery.setdefault("unmatched", []).append(
                {
                    "file_id": sk.get("source_file_id"),
                    "path": sk.get("source_path"),
                    "rel_path": sk.get("rel_path"),
                    "sha256": sk.get("sha256"),
                    "match_type": "recovery_zone_only",
                    "action": "report_only",
                    "reason": sk.get("reason"),
                    "verified": False,
                }
            )
    lib_subdir = config.get("library_subdir") or "library"
    exec_res = organize_mod.execute_placements(placements["entries"], out_dir, lib_subdir, mode=config.get("mode", "copy"))
    for o in exec_res["operations"]:
        op(dict(o, op=o.get("op", "copy")))
    for fail in exec_res.get("failures", []):
        issues["errors"].append({"type": "placement_failed", **fail})

    # rebuild the authoritative index from what is actually in the organized library
    comp_by_fid = {c["matched_file_id"]: c for c in index_info["comparisons"] if c.get("matched_file_id")}
    rebuilt_entries: List[Dict[str, Any]] = []
    for i, p in enumerate(sorted(exec_res["placed"], key=lambda x: natural_key(x["organized_rel_path"])), start=1):
        comp = comp_by_fid.get(p["source_file_id"])
        merged_idx_fields: Dict[str, Any] = {}
        for afid in p.get("alias_file_ids", []):
            for field, prov in meta.get(afid, {}).items():
                if field not in merged_idx_fields:
                    merged_idx_fields[field] = prov.get("value")
        rebuilt_entries.append(
            {
                "index_id": "idx-%03d" % i,
                "doc_id": p.get("doc_id"),
                "path": p["organized_rel_path"],
                "abs_path": p["organized_path"],
                "name": p["filename"],
                "sha256": p["sha256"],
                "size": p["size"],
                "media_type": p.get("media_type"),
                "version_label": p.get("version_label"),
                "is_latest": p.get("is_latest"),
                "in_original_index": bool(comp),
                "original_entry_status": comp["status"] if comp else "not_listed",
            }
        )
    index_info["rebuilt_entries"] = rebuilt_entries
    index_info["summary"]["rebuilt_entries"] = len(rebuilt_entries)
    write_json(
        os.path.join(out_dir, "rebuilt_index.json"),
        {
            "case_id": case_id,
            "built_at": now_iso(),
            "entries": rebuilt_entries,
            "summary": index_info["summary"],
            "comparisons": index_info["comparisons"],
            "extras": index_info["extras"],
        },
    )

    if (config.get("mode") or "copy") == "move":
        write_json(
            os.path.join(out_dir, "rollback.json"),
            {
                "case_id": case_id,
                "mode": "move",
                "created_at": now_iso(),
                "note": "To undo the move, move each destination back to its source path.",
                "moves": [
                    {"src": p["source_path"], "dst": p["organized_path"], "sha256": p["sha256"]}
                    for p in exec_res["placed"]
                    if not p.get("recovered_from")
                ],
            },
        )

    # ------------------------------------------------------- 5. quarantine copies
    quarantined = organize_mod.quarantine_items(quarantine_sources, out_dir, config.get("quarantine_subdir") or "quarantine")
    for q in quarantined:
        op({"op": "quarantine_copy", "src": q.get("path"), "dst": q.get("quarantined_path"), "status": q.get("status"), "detail": q.get("reason")})

    # ------------------------------------------------------------- 6. manifest
    manifest = organize_mod.build_manifest(inv["files"], analysis, exec_res["placed"], recovery, quarantined, config)
    lib_root = exec_res["library_root"]
    tree = organize_mod.tree_text(lib_root)
    # keep the organized library directory clean: tree + manifest live at the output root
    write_text(os.path.join(out_dir, "TREE.txt"), tree)
    write_json(os.path.join(out_dir, "library_manifest.json"), manifest)

    # -------------------------------------------------------- 7. search + Q&A
    placed_by_content: Dict[str, Dict[str, Any]] = {}
    for p in exec_res["placed"]:
        placed_by_content.setdefault(p["content_id"], p)
    for chain in chains:
        for v in chain["versions"]:
            p = placed_by_content.get(v["content_id"])
            if p:
                v["organized_path"] = p["organized_path"]
                v["organized_rel_path"] = p["organized_rel_path"]
        lv = chain.get("latest_version")
        if lv:
            p = placed_by_content.get(lv.get("content_id"))
            if p:
                lv["organized_path"] = p["organized_path"]
                lv["organized_rel_path"] = p["organized_rel_path"]
    docs_for_search: List[Dict[str, Any]] = []
    for chain in chains:
        for v in chain["versions"]:
            p = placed_by_content.get(v["content_id"])
            if not p:
                continue
            merged_fields: Dict[str, Any] = {}
            for afid in v["alias_file_ids"]:
                for field, prov in meta.get(afid, {}).items():
                    if field not in merged_fields or prov.get("priority", 0) > 0:
                        if field not in merged_fields:
                            merged_fields[field] = prov.get("value")
            primary_fid = v["alias_file_ids"][0]
            text = text_cache.get(primary_fid, "")
            docs_for_search.append(
                {
                    "doc_key": v["content_id"],
                    "content_id": v["content_id"],
                    "path": p["organized_path"],
                    "rel_path": p["organized_rel_path"],
                    "sha256": v["sha256"],
                    "doc_id": chain["doc_id"],
                    "title": chain.get("title") or merged_fields.get("title"),
                    "version_label": v.get("version_label"),
                    "is_latest": v.get("is_latest"),
                    "media_type": v.get("media_type"),
                    "ext": os.path.splitext(p["filename"])[1].lower(),
                    "fields": merged_fields,
                    "text": text,
                    "source_names": " | ".join(
                        [str(m.get("source_rel_path") or m.get("name") or "") for m in manifest if m.get("doc_id") == chain["doc_id"] or m.get("file_id") in v["alias_file_ids"]]
                    ),
                }
            )
    s_index = search_mod.build_search_index(docs_for_search)
    write_json(os.path.join(out_dir, "search_index.json"), s_index)

    dup_groups = duplicate_groups(inv["files"])
    unresolved_missing = recovery.get("unresolved_missing", [])

    total_input_files = len(inv["files"])
    total_docs = len(chains)
    final_stats: Dict[str, Any] = {
        "input_files": total_input_files,
        "input_bytes": inv["stats"].get("total_bytes", 0),
        "unique_contents": len({f["sha256"] for f in inv["files"] if f.get("sha256")}),
        "documents": total_docs,
        "total_versions": sum(c["version_count"] for c in chains),
        "versioned_docs": sum(1 for c in chains if c["version_count"] > 1),
        "duplicate_groups": len(dup_groups),
        "duplicate_alias_files": sum(g["count"] - 1 for g in dup_groups),
        "duplicate_bytes_saved": sum((g["count"] - 1) * (g["size"] or 0) for g in dup_groups),
        "recovered": len(recovery.get("restored", [])),
        "quarantined": len(quarantined),
        "unmatched_recovery": len(recovery.get("unmatched", [])),
        "unresolved_missing": len(unresolved_missing),
        "metadata_fill": analysis.get("stats", {}).get("metadata_fill", {}),
        "questions_total": len(questions),
        "questions_unanswered": 0,
        "placed_files": len(exec_res["placed"]),
        "placed_bytes": sum(p.get("size") or 0 for p in exec_res["placed"]),
    }

    ctx = {
        "chains": chains,
        "files_by_id": by_id,
        "meta": meta,
        "duplicates": dup_groups,
        "aliases": analysis.get("aliases", []),
        "index_info": index_info,
        "recovery": recovery,
        "manifest": manifest,
        "stats": final_stats,
        "metadata_records": analysis.get("metadata_records", []),
        "docs": docs_for_search,
        "diffs": analysis.get("diffs", []),
        "unresolved_missing": unresolved_missing,
    }
    answers = search_mod.answer_questions(questions, ctx, s_index, top_k=int(config.get("max_top_k", 5)))
    for a in answers:
        op({"op": "answer_question", "status": a.get("status"), "detail": "%s: %s" % (a.get("question_id"), a.get("question_type"))})
    final_stats["questions_unanswered"] = sum(1 for a in answers if a.get("status") != "answered")
    final_stats["questions_pending_review"] = sum(1 for a in answers if a.get("needs_agent_synthesis"))

    # ---------------------------------------------------- 8. assemble result
    placed_files = [
        {
            "content_id": p["content_id"],
            "doc_id": p["doc_id"],
            "rel_path": p["organized_rel_path"],
            "path": p["organized_path"],
            "filename": p["filename"],
            "sha256": p["sha256"],
            "size": p["size"],
            "media_type": p.get("media_type"),
            "version_label": p.get("version_label"),
            "is_latest": p.get("is_latest"),
            "source_file_id": p["source_file_id"],
            "source_path": p["source_path"],
            "alias_source_paths": p.get("alias_paths", []),
            "recovered_from": p.get("recovered_from"),
            "copy_verified": p.get("copy_verified"),
        }
        for p in exec_res["placed"]
    ]

    changes = []
    for p in exec_res["placed"]:
        if p.get("recovered_from"):
            changes.append({"type": "recover_and_place", "source": p["recovered_from"], "target": p["organized_rel_path"], "sha256": p["sha256"], "verified": bool(p.get("copy_verified"))})
        else:
            changes.append({"type": "place_" + config.get("mode", "copy"), "source": p["source_path"], "target": p["organized_rel_path"], "sha256": p["sha256"], "verified": bool(p.get("copy_verified"))})
    for q in quarantined:
        changes.append({"type": "quarantine", "source": q.get("path"), "target": q.get("quarantined_rel_path"), "reason": q.get("reason")})
    if index_sources:
        changes.append({"type": "rebuild_index", "sources": [by_id[s].get("rel_path") for s in index_sources if s in by_id], "entries": index_info["summary"]["rebuilt_entries"]})

    sources = []
    for f in inv["files"]:
        sources.append(
            {
                "file_id": f["file_id"],
                "path": f["path"],
                "rel_path": f.get("rel_path"),
                "sha256": f.get("sha256"),
                "size": f.get("size"),
                "media_type": f.get("media_type"),
                "role": f.get("role"),
                "zone": f.get("zone"),
                "readable": f.get("readable"),
            }
        )

    result: Dict[str, Any] = {
        "case_id": case_id,
        "schema_version": "rsm-result/1.0",
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
        "generated_at": now_iso(),
        "status": "complete",
        "status_detail": "",
        "inputs": {
            "roots": inv.get("roots", []),
            "file_count": total_input_files,
            "total_bytes": inv["stats"].get("total_bytes", 0),
            "by_media": inv["stats"].get("by_media", {}),
            "by_role": inv["stats"].get("by_role", {}),
            "empty_dirs": inv.get("empty_dirs", []),
        },
        "library": {
            "root": lib_root,
            "template": config.get("directory_template"),
            "filename_template": config.get("filename_template"),
            "tree": tree.splitlines(),
            "tree_text": tree,
            "file_count": len(placed_files),
            "total_bytes": sum(p.get("size") or 0 for p in exec_res["placed"]),
        },
        "manifest": manifest,
        "files": placed_files,
        "metadata": analysis.get("metadata_records", []),
        "duplicates": {
            "groups": dup_groups,
            "stats": {
                "groups": len(dup_groups),
                "alias_files": sum(g["count"] - 1 for g in dup_groups),
                "bytes_saved": sum((g["count"] - 1) * (g["size"] or 0) for g in dup_groups),
            },
        },
        "aliases": analysis.get("aliases", []),
        "versions": {
            "chains": chains,
            "relations": analysis.get("relations", []),
            "diffs": analysis.get("diffs", []),
            "stats": {
                "chains": len(chains),
                "versioned_docs": sum(1 for c in chains if c["version_count"] > 1),
                "total_versions": sum(c["version_count"] for c in chains),
                "uncertain_chains": sum(1 for c in chains if c.get("order_uncertain")),
            },
        },
        "recovery": {
            "recovered": recovery.get("restored", []),
            "quarantined": quarantined,
            "unmatched": recovery.get("unmatched", []),
            "ignored_duplicates": recovery.get("ignored_duplicates", []),
            "unresolved_missing": unresolved_missing,
            "recovery_dirs": recovery.get("recovery_dirs", []),
        },
        "index": {
            "sources": [by_id[s].get("rel_path") for s in index_sources if s in by_id],
            "summary": index_info["summary"],
            "comparisons": index_info["comparisons"],
            "extras": index_info["extras"],
            "rebuilt": {"entries": index_info["rebuilt_entries"]},
            "built_at": index_info.get("built_at"),
        },
        "queries": answers,
        "operations": operations,
        "issues": issues,
        "uncertainties": uncertainties,
        "sources": sources,
        "changes": changes,
        "stats": final_stats,
        "summary": "",
        "archive": {"enabled": bool(config.get("archive", True)), "status": "pending" if config.get("archive", True) else "disabled"},
    }
    result["summary"] = _make_summary(result)

    # --------------------------------------------- 9. status (honest semantics)
    reasons: List[str] = []
    if issues.get("errors"):
        reasons.append("%d error(s): %s" % (len(issues["errors"]), "; ".join(sorted({str(e.get("type")) for e in issues["errors"]}))))
    if any(a.get("status") != "answered" for a in answers):
        reasons.append("%d question(s) remain unresolved" % final_stats["questions_unanswered"])
    if unresolved_missing:
        reasons.append("%d unresolved missing index entr%s" % (len(unresolved_missing), "y" if len(unresolved_missing) == 1 else "ies"))
    if any(m.get("disposition") == "skipped_unreadable" for m in manifest):
        reasons.append("some input files were unreadable")
    if any(m.get("disposition") in {"recovery_unplaced", "quarantined"} for m in manifest) and quarantined:
        reasons.append("%d file(s) quarantined" % len(quarantined))
    if reasons:
        result["status"] = "partial"
        result["status_detail"] = "PARTIAL: " + " | ".join(dedupe_preserve(reasons))
    else:
        result["status"] = "complete"
        result["status_detail"] = "All input files accounted for; all placed copies hash-verified; no unresolved errors; %d question(s) answered." % len(answers)

    # contract binding + final files
    contract_mod.bind_result(result, contract, case_id=case_id)
    if result.get("_contract", {}).get("unresolved_fields"):
        result["status"] = "partial"
        extra = "unresolved contract fields: %s" % ", ".join(result["_contract"]["unresolved_fields"])
        result["status_detail"] = (result["status_detail"] + " | " + extra) if result["status_detail"].startswith("PARTIAL") else ("PARTIAL: " + extra)

    _write_outputs(out_dir, result)

    # -------------------------------------------------------------- 10. archive
    archive_info: Dict[str, Any] = {"enabled": bool(config.get("archive", True)), "status": "skipped"}
    if config.get("archive", True):
        result["archive"] = {"enabled": True, "status": "pending"}
        _write_outputs(out_dir, result)
        op({"op": "archive", "status": "pending", "detail": "building archive package"})
        source_map = {p["organized_rel_path"]: p["source_path"] for p in exec_res["placed"] if p.get("organized_rel_path")}
        archive_info = archive_mod.build_archive(
            out_dir=out_dir,
            case_id=case_id,
            site_root=out_dir,
            retention=config.get("retention") or (_find_case_scalar(case_obj, r"(retention|保存期限|retention_period)") or "unspecified"),
            access_scope=config.get("access_scope") or (_find_case_scalar(case_obj, r"(access_scope|permission_scope|权限范围|密级|confidential)") or "unspecified"),
            source_map=source_map,
            archive_name=config.get("archive_name"),
        )
        archive_info["enabled"] = True
        archive_info["status"] = "built" if archive_info.get("verification", {}).get("verified") else "verification_failed"
        if not archive_info.get("verification", {}).get("verified"):
            issues["errors"].append({"type": "archive_verification_failed", "detail": archive_info.get("verification")})
            result["status"] = "partial"
            result["status_detail"] = result["status_detail"] + " | archive verification failed"
        # re-write result with archive details, then refresh archive manifest note
        result["archive"] = archive_info
        op({"op": "archive", "status": archive_info["status"], "detail": "archive_sha256=%s entries=%s" % (archive_info.get("archive_sha256"), archive_info.get("entry_count"))})
        result["operations"] = operations
        result["stats"]["operations"] = len(operations)
        _write_outputs(out_dir, result)
        # update archive manifest with the note about the result snapshot
        am_path = archive_info.get("manifest_path")
        if am_path and os.path.isfile(am_path):
            am = read_json(am_path, {}) or {}
            am["result_json_note"] = "result.json inside the archive is a snapshot taken before archive_sha256 was appended to the final result.json (a file cannot contain its own archive hash)."
            write_json(am_path, am)

    write_jsonl(os.path.join(out_dir, "operations.jsonl"), operations)
    # persist analysis internals for verify/audit
    write_json(
        os.path.join(out_dir, "_audit.json"),
        {
            "case_id": case_id,
            "inventory_stats": inv["stats"],
            "input_roots": roots,
            "config": config,
            "questions": questions,
            "contract": contract,
            "generated_at": now_iso(),
        },
    )
    return result


def _write_outputs(out_dir: str, result: Dict[str, Any]) -> None:
    write_json(os.path.join(out_dir, "result.json"), result)
    write_json(os.path.join(out_dir, "manifest.json"), result.get("manifest", []))
    write_json(os.path.join(out_dir, "metadata.json"), result.get("metadata", []))
    write_json(os.path.join(out_dir, "duplicates.json"), result.get("duplicates", {}))
    write_json(os.path.join(out_dir, "versions.json"), result.get("versions", {}))
    write_json(os.path.join(out_dir, "queries.json"), result.get("queries", []))
    write_json(os.path.join(out_dir, "recovery_log.json"), result.get("recovery", {}))
    write_json(os.path.join(out_dir, "index.json"), result.get("index", {}))
    write_json(os.path.join(out_dir, "operations.json"), result.get("operations", []))
    write_text(os.path.join(out_dir, "TREE.txt"), (result.get("library") or {}).get("tree_text") or "")
    write_text(os.path.join(out_dir, "REPORT.md"), render_report(result))


def render_report(result: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("# Research Source Manager - Run Report")
    lines.append("")
    lines.append("- **case_id**: `%s`" % result.get("case_id"))
    lines.append("- **status**: `%s`" % result.get("status"))
    lines.append("- **status_detail**: %s" % result.get("status_detail"))
    lines.append("- **generated_at**: %s" % result.get("generated_at"))
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(result.get("summary") or "")
    lines.append("")
    lines.append("## Library tree")
    lines.append("")
    lines.append("```")
    lines.append((result.get("library", {}).get("tree_text") or "").rstrip())
    lines.append("```")
    lines.append("")
    lines.append("## Version chains")
    lines.append("")
    for ch in result.get("versions", {}).get("chains", []):
        lines.append("- **%s** (%d version(s), latest: %s, order_uncertain=%s)" % (
            ch.get("doc_id"), ch.get("version_count"),
            (ch.get("latest_version") or {}).get("rel_path"),
            ch.get("order_uncertain"),
        ))
        for v in ch.get("versions", []):
            lines.append("  - %d. %s `%s` sha256=%s%s%s" % (
                v.get("order", 0), v.get("version_label") or "unlabelled", v.get("rel_path"),
                (v.get("sha256") or "")[:16],
                " **latest**" if v.get("is_latest") else "",
                " (obsolete)" if v.get("status") == "obsolete" else "",
            ))
    lines.append("")
    lines.append("## Duplicates")
    lines.append("")
    groups = result.get("duplicates", {}).get("groups", [])
    if not groups:
        lines.append("No exact duplicate files (identical SHA-256).")
    for g in groups:
        lines.append("- sha256 `%s` (%d copies): %s" % (g.get("sha256", "")[:16], g.get("count"), ", ".join(m.get("rel_path") or m.get("path") or "" for m in g.get("members", []))))
    lines.append("")
    lines.append("## Questions")
    lines.append("")
    for q in result.get("queries", []):
        lines.append("- **%s** [%s] %s" % (q.get("question_id"), q.get("status"), q.get("question")))
        lines.append("  - answer: %s" % (q.get("answer") if q.get("answer") is not None else "(needs agent synthesis)"))
        lines.append("  - confidence: %s; needs_agent_synthesis=%s" % (q.get("confidence"), q.get("needs_agent_synthesis")))
    lines.append("")
    lines.append("## Recovery & quarantine")
    lines.append("")
    rec = result.get("recovery", {})
    lines.append("- recovered: %d" % len(rec.get("recovered", [])))
    lines.append("- quarantined: %d" % len(rec.get("quarantined", [])))
    lines.append("- unmatched recovery candidates: %d" % len(rec.get("unmatched", [])))
    lines.append("- unresolved missing: %d" % len(rec.get("unresolved_missing", [])))
    for r in rec.get("recovered", []):
        lines.append("  - recovered `%s` -> %s (%s)" % (r.get("rel_path"), r.get("expected_path") or "archive path", "verified" if r.get("verified") else "unverified"))
    for q in rec.get("quarantined", []):
        lines.append("  - quarantined `%s`: %s" % (q.get("rel_path") or q.get("path"), q.get("reason")))
    lines.append("")
    lines.append("## Issues")
    lines.append("")
    for kind in ("errors", "conflicts", "warnings", "skipped"):
        items = result.get("issues", {}).get(kind, [])
        lines.append("- %s: %d" % (kind, len(items)))
        for it in items[:20]:
            lines.append("  - %s" % (json.dumps(it, ensure_ascii=False)[:300]))
    lines.append("")
    lines.append("## Uncertainties")
    lines.append("")
    for u in result.get("uncertainties", [])[:30]:
        lines.append("- %s" % json.dumps(u, ensure_ascii=False)[:300])
    lines.append("")
    lines.append("## Archive")
    lines.append("")
    ar = result.get("archive") or {}
    lines.append("- path: %s" % ar.get("archive_rel_path"))
    lines.append("- sha256: %s" % ar.get("archive_sha256"))
    lines.append("- entries: %s, verified: %s" % (ar.get("entry_count"), (ar.get("verification") or {}).get("verified")))
    lines.append("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def verify_outputs(case_path: Optional[str], out_dir: str, work_dir: str, strict: bool = False) -> Dict[str, Any]:
    failures: List[str] = []
    warnings: List[str] = []
    result_path = os.path.join(out_dir, "result.json")
    if not os.path.isfile(result_path):
        return {"ok": False, "failures": ["result.json not found at %s" % result_path], "warnings": [], "checks": {}}
    result = read_json(result_path)
    if not isinstance(result, dict):
        return {"ok": False, "failures": ["result.json is not a JSON object"], "warnings": [], "checks": {}}

    located = locate_case_files(case_path, work_dir)
    case_obj = read_json(located["case_path"], {}) if located["case_path"] else {}
    task_text = read_text(located["task_path"]) if located["task_path"] else ""
    contract = contract_mod.extract_contract(case_obj, task_text or "")
    expected_case_id = None
    if isinstance(case_obj, dict):
        for k in ("case_id", "caseId", "id"):
            if case_obj.get(k) not in (None, ""):
                expected_case_id = str(case_obj[k])
                break

    checks: Dict[str, Any] = {}
    # 1. contract
    cv = contract_mod.validate_contract(result, contract, expected_case_id)
    checks["contract"] = cv
    failures.extend(cv["problems"])
    warnings.extend(cv["warnings"])
    if result.get("_contract", {}).get("unresolved_fields"):
        failures.append("unresolved contract fields: %s" % ", ".join(result["_contract"]["unresolved_fields"]))

    # 2. honesty of status
    issues = result.get("issues", {})
    answers = result.get("queries", [])
    unanswered = [a for a in answers if a.get("status") != "answered"]
    pending_review = [a for a in answers if a.get("needs_agent_synthesis")]
    blockers = []
    if issues.get("errors"):
        blockers.append("issues.errors non-empty")
    if result.get("_contract", {}).get("unresolved_fields"):
        blockers.append("unresolved contract fields")
    if unanswered:
        blockers.append("%d unanswered questions" % len(unanswered))
    if result.get("recovery", {}).get("unresolved_missing"):
        blockers.append("unresolved missing entries")
    if result.get("status") == "complete" and blockers:
        failures.append("dishonest status: status='complete' but " + ", ".join(blockers))
    checks["honesty"] = {"status": result.get("status"), "blockers": blockers}

    # 3. library integrity
    lib_root = os.path.join(out_dir, "library")
    manifest = result.get("manifest", [])
    placed_from_manifest = {m.get("organized_path"): m for m in manifest if m.get("disposition") in {"placed", "restored", "duplicate_alias"} and m.get("organized_path")}
    lib_files_actual = []
    if os.path.isdir(lib_root):
        for dirpath, _dirs, filenames in os.walk(lib_root):
            for fn in filenames:
                if fn in {"TREE.txt", "MANIFEST.json"}:
                    continue
                lib_files_actual.append(os.path.abspath(os.path.join(dirpath, fn)))
    integrity_errors = []
    for m in manifest:
        if m.get("disposition") in {"placed", "restored", "duplicate_alias"} and m.get("organized_path"):
            p = m["organized_path"]
            if not os.path.isfile(p):
                integrity_errors.append("manifest file missing on disk: %s" % p)
                continue
            actual_sha = sha256_file(p)
            if actual_sha != m.get("sha256"):
                integrity_errors.append("sha256 mismatch for %s: manifest=%s actual=%s" % (p, m.get("sha256"), actual_sha))
    expected_abs = {os.path.abspath(m["organized_path"]) for m in manifest if m.get("disposition") in {"placed", "restored"} and m.get("organized_path")}
    for p in lib_files_actual:
        if os.path.abspath(p) not in expected_abs:
            integrity_errors.append("unexpected file in library not backed by a 'placed' manifest record: %s" % p)
    checks["library_integrity"] = {"files_checked": len([m for m in manifest if m.get("organized_path")]), "errors": integrity_errors}
    failures.extend(integrity_errors)

    # 4. input coverage
    inv_path = os.path.join(work_dir, "inventory.json")
    coverage_missing = []
    if os.path.isfile(inv_path):
        inv = read_json(inv_path, {}) or {}
        manifest_fids = {m.get("file_id") for m in manifest}
        for f in inv.get("files", []):
            if f.get("file_id") not in manifest_fids:
                coverage_missing.append(f.get("path"))
    checks["input_coverage"] = {"missing_from_manifest": coverage_missing}
    if coverage_missing:
        failures.append("%d input file(s) missing from manifest: %s" % (len(coverage_missing), coverage_missing[:5]))

    # 5. version chains / duplicates consistency
    version_errors = []
    for ch in result.get("versions", {}).get("chains", []):
        vs = ch.get("versions", [])
        if not vs:
            version_errors.append("chain %s has no versions" % ch.get("doc_id"))
            continue
        orders = [v.get("order") for v in vs]
        if orders != list(range(1, len(vs) + 1)):
            version_errors.append("chain %s has non-contiguous order: %s" % (ch.get("doc_id"), orders))
        latest = [v for v in vs if v.get("is_latest")]
        if len(latest) != 1:
            version_errors.append("chain %s has %d latest versions (expected 1)" % (ch.get("doc_id"), len(latest)))
        if ch.get("order_uncertain"):
            if not any(u.get("type") == "version_order_uncertain" and u.get("doc_id") == ch.get("doc_id") for u in result.get("uncertainties", [])):
                version_errors.append("chain %s is order_uncertain but has no uncertainty record" % ch.get("doc_id"))
    dup_errors = []
    for g in result.get("duplicates", {}).get("groups", []):
        if g.get("count", 0) < 2:
            dup_errors.append("duplicate group %s has count < 2" % g.get("sha256"))
        for m in g.get("members", []):
            if m.get("sha256") and m["sha256"] != g.get("sha256"):
                dup_errors.append("duplicate group %s member %s has different sha256" % (g.get("sha256"), m.get("file_id")))
    checks["versions"] = {"errors": version_errors}
    checks["duplicates"] = {"errors": dup_errors}
    failures.extend(version_errors)
    failures.extend(dup_errors)

    # 6. questions
    q_errors = []
    for a in answers:
        if a.get("status") != "answered":
            q_errors.append("question %s status=%s" % (a.get("question_id"), a.get("status")))
        elif a.get("needs_agent_synthesis"):
            warnings.append("question %s is answered with a deterministic draft; agent review recommended" % a.get("question_id"))
        elif not a.get("evidence"):
            warnings.append("question %s answered without evidence entries" % a.get("question_id"))
    checks["queries"] = {"total": len(answers), "errors": q_errors, "pending_review": pending_review and len(pending_review) or 0}
    failures.extend(q_errors)

    # 7. archive
    arch = result.get("archive", {})
    archive_check: Dict[str, Any] = {"present": False}
    zip_path = arch.get("archive_path") if isinstance(arch, dict) else None
    if zip_path and os.path.isfile(zip_path):
        am_path = arch.get("manifest_path")
        am = read_json(am_path, {}) if am_path else {}
        v = archive_mod.verify_archive(zip_path, expected_entries=am.get("entries", []))
        cv2 = archive_mod.verify_checksums_file(os.path.dirname(zip_path), zip_path)
        archive_check = {"present": True, "verification": v, "checksums": cv2, "sha256_matches_result": sha256_file(zip_path) == arch.get("archive_sha256")}
        if not v.get("verified"):
            failures.append("archive verification failed: %s" % json.dumps(v)[:300])
        if not cv2.get("verified"):
            failures.append("archive checksums.sha256 verification failed: %s" % json.dumps(cv2)[:300])
        if not archive_check["sha256_matches_result"]:
            failures.append("archive sha256 differs from result.archive.archive_sha256")
    else:
        warnings.append("no archive package found (archive.enabled may be false)")
    checks["archive"] = archive_check

    # 8. honesty fields present
    for field in ("status_detail", "sources", "uncertainties", "changes"):
        if result.get(field) in (None, ""):
            failures.append("honesty field missing or empty: %s" % field)

    ok = not failures
    out = {"ok": ok, "failures": failures, "warnings": warnings, "checks": checks, "result_status": result.get("status")}
    return out