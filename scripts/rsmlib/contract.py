"""Extraction of the case output_contract, binding of result fields, and validation."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .util import nfc, norm_key, norm_space

CONTRACT_KEYS = {
    "outputcontract", "resultcontract", "expectedoutput", "expectedoutputs", "deliverables",
    "requiredoutputs", "requiredfields", "resultschema", "outputschema", "outputfields",
    "outputspec", "outputspecification", "requiredkeys", "keysrequired", "requiredsections",
    "requiredelements", "mustinclude", "expectedresult", "outputrequirements", "resultfields",
    "resultkeys", "outputkeys", "returnfields",
}

DEFAULT_REQUIRED_FIELDS = [
    "case_id", "status", "summary", "inputs", "library", "manifest", "metadata",
    "duplicates", "versions", "recovery", "index", "queries", "archive", "operations",
    "issues", "uncertainties", "sources", "changes", "stats",
]

ALIASES = {
    # normalized field name -> dot path inside the canonical result
    "caseid": "case_id",
    "id": "case_id",
    "status": "status",
    "overallstatus": "status",
    "completionstatus": "status",
    "summary": "summary",
    "report": "summary",
    "inputs": "inputs",
    "input": "inputs",
    "library": "library",
    "tree": "library.tree",
    "librarytree": "library.tree",
    "directorytree": "library.tree",
    "directorystructure": "library.tree",
    "files": "manifest",
    "documents": "manifest",
    "documentlist": "manifest",
    "items": "manifest",
    "filelist": "manifest",
    "filemanifest": "manifest",
    "manifest": "manifest",
    "inventory": "manifest",
    "metadata": "metadata",
    "metadatarecords": "metadata",
    "fields": "metadata",
    "duplicates": "duplicates",
    "duplicategroups": "duplicates.groups",
    "duplicatefiles": "duplicates.groups",
    "aliases": "aliases",
    "versions": "versions",
    "versionchains": "versions.chains",
    "versionrelations": "versions.relations",
    "revisions": "versions",
    "supersedes": "versions.relations",
    "queries": "queries",
    "questions": "queries",
    "answers": "queries",
    "qa": "queries",
    "searchresults": "queries",
    "recovery": "recovery",
    "recoverylog": "recovery",
    "recovered": "recovery.recovered",
    "recoveredfiles": "recovery.recovered",
    "recovereditems": "recovery.recovered",
    "recoveredlist": "recovery.recovered",
    "unresolvedmissing": "recovery.unresolved_missing",
    "repairs": "recovery",
    "index": "index",
    "rebuiltindex": "index.rebuilt",
    "indexoperations": "index",
    "operations": "operations",
    "log": "operations",
    "oplog": "operations",
    "auditlog": "operations",
    "changelog": "operations",
    "actionlog": "operations",
    "issues": "issues",
    "errors": "issues.errors",
    "skipped": "issues.skipped",
    "failures": "issues.errors",
    "conflicts": "issues.conflicts",
    "warnings": "issues.warnings",
    "uncertainties": "uncertainties",
    "unknowns": "uncertainties",
    "limitations": "uncertainties",
    "sources": "sources",
    "evidence": "sources",
    "provenance": "sources",
    "changes": "changes",
    "changerecords": "changes",
    "archive": "archive",
    "archives": "archive",
    "package": "archive",
    "stats": "stats",
    "statistics": "stats",
    "counts": "stats",
    "answerlist": "queries",
    "answerrecords": "queries",
    "qas": "queries",
    "questionanswers": "queries",
    "searchanswers": "queries",
    "queryanswers": "queries",
    "fileinventory": "manifest",
    "fileinventoryrecords": "manifest",
    "inventoryrecords": "manifest",
    "filedetails": "manifest",
    "filesummary": "manifest",
    "documentmetadata": "metadata",
    "metadatalist": "metadata",
    "metadatatable": "metadata",
    "fieldprovenance": "metadata",
    "duplicatedetection": "duplicates",
    "duplicateanalysis": "duplicates",
    "aliaseslist": "aliases",
    "versionhistory": "versions",
    "versionchain": "versions.chains",
    "versiondiff": "versions.diffs",
    "versiondiffs": "versions.diffs",
    "recoverystatus": "recovery",
    "recoveryreport": "recovery",
    "quarantined": "recovery.quarantined",
    "quarantine": "recovery.quarantined",
    "rebuiltindexentries": "index.rebuilt.entries",
    "indexaudit": "index",
    "indexcomparison": "index.comparisons",
    "indexdiff": "index.comparisons",
    "operationrecords": "operations",
    "operationallog": "operations",
    "changelog": "operations",
    "changelogrecords": "operations",
    "errorlist": "issues.errors",
    "issue list": "issues",
    "problem list": "issues",
    "uncertaintylist": "uncertainties",
    "uncertaintyreport": "uncertainties",
    "caveats": "uncertainties",
    "sourcelist": "sources",
    "sourcefiles": "sources",
    "evidencelist": "sources",
    "provenancerecords": "sources",
    "changerecord": "changes",
    "changelog": "changes",
    "archivemanifest": "archive",
    "archivepackage": "archive",
    "archivestatus": "archive",
    "summarystats": "stats",
    "statistics2": "stats",
}

SUBSTRING_RULES = [
    ("recover", "recovery"),
    ("restore", "recovery.recovered"),
    ("quarantin", "recovery.quarantined"),
    ("repair", "recovery"),
    ("duplicat", "duplicates"),
    ("alias", "aliases"),
    ("version", "versions"),
    ("supersed", "versions"),
    ("revision", "versions"),
    ("quer", "queries"),
    ("question", "queries"),
    ("answer", "queries"),
    ("search", "queries"),
    ("metadata", "metadata"),
    ("provenance", "sources"),
    ("director", "library.tree"),
    ("folder", "library.tree"),
    ("layout", "library.tree"),
    ("structure", "library.tree"),
    ("manifest", "manifest"),
    ("document", "manifest"),
    ("checksum", "manifest"),
    ("hashlist", "manifest"),
    ("filelist", "manifest"),
    ("inventory", "manifest"),
    ("director", "library.tree"),
    ("tree", "library.tree"),
    ("index", "index"),
    ("operat", "operations"),
    ("audit", "operations"),
    ("log", "operations"),
    ("uncertain", "uncertainties"),
    ("unknown", "uncertainties"),
    ("limit", "uncertainties"),
    ("source", "sources"),
    ("evidence", "sources"),
    ("provenance", "sources"),
    ("issue", "issues"),
    ("error", "issues.errors"),
    ("skip", "issues.skipped"),
    ("conflict", "issues.conflicts"),
    ("fail", "issues.errors"),
    ("warn", "issues.warnings"),
    ("archive", "archive"),
    ("stat", "stats"),
    ("change", "changes"),
    ("summary", "summary"),
    ("report", "summary"),
    ("status", "status"),
    ("case", "case_id"),
    ("input", "inputs"),
    ("library", "library"),
]


def _clean_field_name(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    n = norm_space(name)
    n = re.sub(r"^(?:result|results|output|outputs|final)\.?(?=[A-Za-z_])", "", n, flags=re.IGNORECASE)
    n = n.strip(" `\"'")
    if "/" in n:
        n = n.split("/")[-1]
    return n or None


def _field_name(item: Any) -> Optional[str]:
    if isinstance(item, str):
        return _clean_field_name(item)
    if isinstance(item, dict):
        for key in ("name", "field", "key", "id", "path", "title"):
            if isinstance(item.get(key), str) and item[key].strip():
                return _clean_field_name(item[key])
    return None


def _parse_contract_value(value: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"required_fields": [], "field_specs": {}, "result_path": None, "notes": []}
    if value is None:
        return out
    if isinstance(value, str):
        text = value.strip()
        if text.startswith(("{", "[")):
            try:
                return _parse_contract_value(json.loads(text))
            except Exception:
                pass
        out["notes"].append(text[:1000])
        return out
    if isinstance(value, list):
        for item in value:
            name = _field_name(item)
            if name and name not in out["required_fields"]:
                out["required_fields"].append(name)
            if isinstance(item, dict) and name:
                out["field_specs"][name] = {k: v for k, v in item.items() if k not in {"name"}}
        return out
    if isinstance(value, dict):
        # contract keyed by output file name(s), e.g. {"result.json": {"required_fields": [...]}}
        file_like = [k for k in value.keys() if isinstance(k, str) and re.search(r"\.(json|jsonl|csv|md|txt)$", k, re.IGNORECASE)]
        if file_like and not any(k in value for k in ("required_fields", "requiredFields", "fields", "outputs", "properties", "required")):
            out_files: List[str] = []
            for fk in file_like:
                v = value[fk]
                if isinstance(v, dict):
                    sub = _parse_contract_value(v)
                    if re.search(r"(result|answer|final)", fk, re.IGNORECASE) or not out_files:
                        for n in sub["required_fields"]:
                            if n not in out["required_fields"]:
                                out["required_fields"].append(n)
                        out["field_specs"].update(sub["field_specs"])
                    if not re.search(r"(result|answer|final)", fk, re.IGNORECASE):
                        out_files.append(fk)
            out["output_files"] = out_files
            return out
        # JSON-schema-ish
        if isinstance(value.get("properties"), dict):
            props = value["properties"]
            required = value.get("required")
            names = list(required) if isinstance(required, list) else list(props.keys())
            for n in names:
                if isinstance(n, str) and n not in out["required_fields"]:
                    out["required_fields"].append(n)
                    if isinstance(props.get(n), dict):
                        out["field_specs"][n] = props[n]
            if isinstance(value.get("required"), list):
                for n in props.keys():
                    if isinstance(n, str) and n not in out["required_fields"]:
                        out.setdefault("optional_fields", []).append(n)
            return out
        for key in ("result_path", "resultPath", "path", "file", "filename", "output_path", "outputPath", "result_file"):
            if isinstance(value.get(key), str):
                out["result_path"] = value[key]
                break
        for key in ("required_fields", "requiredFields", "fields", "outputs", "deliverables", "required_outputs", "requiredOutputs", "items", "keys", "must_include", "mustInclude", "schema", "required_output_fields"):
            if key in value:
                sub = _parse_contract_value(value[key])
                for n in sub["required_fields"]:
                    if n not in out["required_fields"]:
                        out["required_fields"].append(n)
                out["field_specs"].update(sub["field_specs"])
        if isinstance(value.get("required"), list):
            for item in value["required"]:
                name = _field_name(item)
                if name and name not in out["required_fields"]:
                    out["required_fields"].append(name)
        if isinstance(value.get("properties"), dict):
            for n in value["properties"].keys():
                if n not in out["required_fields"]:
                    out["required_fields"].append(n)
        for key in ("notes", "description", "instructions", "note"):
            if isinstance(value.get(key), str) and value[key].strip():
                out["notes"].append(value[key].strip()[:1000])
        return out
    return out


def extract_contract(case_obj: Any, task_text: str = "") -> Dict[str, Any]:
    """Find the output_contract in case.json (fallback: task.md / defaults)."""
    required: List[str] = []
    specs: Dict[str, Any] = {}
    result_path: Optional[str] = None
    notes: List[str] = []
    sources: List[str] = []
    output_files: List[str] = []

    def merge(sub: Dict[str, Any], where: str) -> None:
        nonlocal result_path
        if sub.get("required_fields"):
            sources.append(where)
        for n in sub.get("required_fields", []):
            if n not in required:
                required.append(n)
        specs.update(sub.get("field_specs") or {})
        if sub.get("result_path") and not result_path:
            result_path = sub["result_path"]
        for of in sub.get("output_files") or []:
            if of not in output_files:
                output_files.append(of)
        notes.extend(sub.get("notes") or [])

    def walk(node: Any, path: str = "case") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str) and norm_key(k) in CONTRACT_KEYS:
                    merge(_parse_contract_value(v), "%s.%s" % (path, k))
                walk(v, "%s.%s" % (path, k) if isinstance(k, str) else path)
        elif isinstance(node, list):
            for i, x in enumerate(node):
                walk(x, "%s[%d]" % (path, i))

    walk(case_obj)

    # fallback: scan task.md for a fenced contract block or a bulleted field list
    if not required and task_text:
        for m in re.finditer(r"```(?:json|yaml|yml)?\s*\n(.*?)```", task_text, re.DOTALL):
            block = m.group(1).strip()
            if "output_contract" in block or "required_fields" in block or '"case_id"' in block:
                try:
                    obj = json.loads(block)
                    merge(_parse_contract_value(obj.get("output_contract", obj)), "task.md:fenced_block")
                except Exception:
                    continue
        for m in re.finditer(r"(?im)^#{1,6}\s*(output\s+contract|输出契约|输出要求|输出字段|结果字段|result\s+fields?|required\s+outputs?|交付字段).*$", task_text):
            tail = task_text[m.end(): m.end() + 3500]
            stop = re.search(r"(?m)^#{1,4}\s+", tail)
            if stop:
                tail = tail[:stop.start()]
            before = len(required)
            for fm in re.finditer(r"`([A-Za-z_][A-Za-z0-9_\-]{1,40})`", tail):
                name = _clean_field_name(fm.group(1))
                if name and name not in required and name not in {"result.json", "json", "true", "false", "string", "object", "array", "list"}:
                    required.append(name)
            # markdown table first column or bullet "field: ..." entries
            for line in tail.splitlines():
                sline = line.strip()
                mt = re.match(r"^\|\s*`?([A-Za-z_][A-Za-z0-9_\-]{1,40})`?\s*\|", sline)
                if mt:
                    name = _clean_field_name(mt.group(1))
                    if name and name not in required and name.lower() not in {"field", "key", "name", "字段", "名称"}:
                        required.append(name)
                    continue
                mb = re.match(r"^(?:[-*•]|\d+[.)、])\s*`?([A-Za-z_][A-Za-z0-9_\-]{1,40})`?\s*[:：]", sline)
                if mb:
                    name = _clean_field_name(mb.group(1))
                    if name and name not in required:
                        required.append(name)
            if len(required) > before:
                sources.append("task.md:heading")

    used_default = False
    if not required:
        required = list(DEFAULT_REQUIRED_FIELDS)
        used_default = True
        sources.append("rsm-default-contract")

    return {
        "source": sources,
        "used_default": used_default,
        "required_fields": required,
        "optional_fields": [],
        "field_specs": specs,
        "result_path": result_path or "/app/output/result.json",
        "output_files": output_files,
        "notes": notes,
    }


def get_path(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def set_path(obj: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    cur = obj
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


def _resolve_alias(field: str, result: Dict[str, Any]) -> Optional[str]:
    nk = norm_key(field)
    if not nk:
        return None
    if "recover" in nk and any(x in nk for x in ("file", "item", "list", "path", "record")):
        if "recovery" in result:
            return "recovery.recovered"
    if nk in ALIASES:
        path = ALIASES[nk]
        if path in result or get_path(result, path) is not None:
            return path
    # try plural / suffix variants of exact aliases
    for suffix in ("list", "records", "record", "s", "entries", "entry", "table", "data", "info", "report", "summary"):
        if nk.endswith(suffix):
            stem = nk[: -len(suffix)]
            if stem in ALIASES:
                path = ALIASES[stem]
                if path in result or get_path(result, path) is not None:
                    return path
    for needle, path in SUBSTRING_RULES:
        if needle in nk and (path in result or get_path(result, path) is not None):
            return path
    # token-level fuzzy match against alias keys
    tokens = [t for t in re.split(r"[^a-z0-9]+", nfc(field).lower()) if len(t) >= 3]
    if tokens:
        best = None
        for alias_key, path in ALIASES.items():
            if len(alias_key) < 4:
                continue
            hits = sum(1 for t in tokens if t in alias_key or alias_key in t)
            if hits and (best is None or hits > best[0]):
                best = (hits, path)
        if best and (best[1] in result or get_path(result, best[1]) is not None):
            return best[1]
    return None


def bind_result(result: Dict[str, Any], contract: Dict[str, Any], case_id: Optional[str] = None) -> Dict[str, Any]:
    """Ensure every contract-required field exists on the result; track unresolved fields."""
    bound: Dict[str, str] = {}
    unresolved: List[str] = []
    already_present: List[str] = []
    for field in contract.get("required_fields", []):
        if field in result and result[field] is not None:
            already_present.append(field)
            continue
        path = _resolve_alias(field, result)
        if path:
            set_path(result, field, get_path(result, path))
            bound[field] = path
        else:
            # make the gap explicit and machine-detectable; agents fill it from evidence
            result[field] = None
            unresolved.append(field)
    if case_id:
        result["case_id"] = case_id
    result["_contract"] = {
        "source": contract.get("source", []),
        "used_default": bool(contract.get("used_default")),
        "result_path": contract.get("result_path"),
        "required_fields": contract.get("required_fields", []),
        "already_present": already_present,
        "auto_bound": bound,
        "unresolved_fields": unresolved,
        "notes": contract.get("notes", []),
    }
    return result


def validate_contract(result: Dict[str, Any], contract: Dict[str, Any], expected_case_id: Optional[str] = None) -> Dict[str, Any]:
    problems: List[str] = []
    warnings: List[str] = []
    for field in contract.get("required_fields", []):
        if field not in result:
            problems.append("missing contract field: %s" % field)
        elif result[field] is None:
            problems.append("contract field is null/unresolved: %s" % field)
    if expected_case_id:
        if not result.get("case_id"):
            problems.append("case_id is missing")
        elif str(result["case_id"]) != str(expected_case_id):
            problems.append("case_id mismatch: result=%r expected=%r" % (result.get("case_id"), expected_case_id))
    if result.get("status") not in {"complete", "partial", "failed"}:
        problems.append("invalid status: %r" % result.get("status"))
    for field in ("sources", "uncertainties", "changes"):
        if field not in result:
            warnings.append("recommended honesty field missing: %s" % field)
    return {"ok": not problems, "problems": problems, "warnings": warnings}