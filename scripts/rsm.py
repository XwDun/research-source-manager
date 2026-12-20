#!/usr/bin/env python3
"""Research Source Manager (rsm) command-line interface.

Subcommands
-----------
autoplan    Discover case inputs, contract, questions and conventions -> work/plan.json
run         Execute the full ingest / metadata / dedup / version / recover / index / Q&A / archive pipeline
verify      Re-check integrity, contract conformance, honesty of status and archive checksums
query       Search the built search index (BM25 over Latin + CJK tokens)
set-answer  Record an evidence-grounded answer for a question in result.json
set-field   Set a (possibly contract-required) field in result.json
inspect     Print a short summary of an existing result.json
version     Print toolkit version
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR_DEFAULT = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from rsmlib import contract as contract_mod  # noqa: E402
from rsmlib import pipeline as pipeline_mod  # noqa: E402
from rsmlib import search as search_mod  # noqa: E402
from rsmlib.util import now_iso, read_json, write_json, write_text  # noqa: E402

VERSION = "1.1.0"


def _default_work() -> str:
    if os.path.isdir("/app"):
        return "/app/work"
    return os.path.abspath(os.path.join(os.getcwd(), "work"))


def _default_out() -> str:
    if os.path.isdir("/app"):
        return "/app/output"
    return os.path.abspath(os.path.join(os.getcwd(), "output"))


def _print(obj: Any) -> None:
    if isinstance(obj, str):
        print(obj)
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_autoplan(args: argparse.Namespace) -> int:
    plan = pipeline_mod.autoplan(
        case_path=args.case,
        work_dir=args.work,
        out_dir=args.out,
        skill_dir=args.skill_dir or SKILL_DIR_DEFAULT,
        extra_roots=args.input or [],
    )
    summary = {
        "status": "planned",
        "case_id": plan.get("case_id"),
        "case_path": plan.get("case_path"),
        "task_path": plan.get("task_path"),
        "input_roots": plan.get("input_roots"),
        "contract_source": plan.get("contract", {}).get("source"),
        "required_fields": plan.get("contract", {}).get("required_fields"),
        "questions_detected": len(plan.get("questions", [])),
        "question_ids": [q.get("question_id") for q in plan.get("questions", [])],
        "detected": plan.get("detected"),
        "needs_agent_review": plan.get("needs_agent_review"),
        "config_path": plan.get("config_path"),
        "plan_path": os.path.join(args.work, "plan.json"),
        "next_steps": plan.get("next_steps"),
    }
    _print(summary)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    try:
        result = pipeline_mod.run_pipeline(
            case_path=args.case,
            config_path=args.config,
            work_dir=args.work,
            out_dir=args.out,
            skill_dir=args.skill_dir or SKILL_DIR_DEFAULT,
            input_roots=args.input or [],
            mode_override=args.mode,
        )
        if args.no_archive:
            # handled by config; note for the caller
            pass
    except Exception as exc:  # noqa: BLE001
        import traceback

        _print({"status": "failed", "error": str(exc), "traceback": traceback.format_exc()[-2000:]})
        return 2
    summary = {
        "status": result.get("status"),
        "status_detail": result.get("status_detail"),
        "case_id": result.get("case_id"),
        "stats": result.get("stats"),
        "library_root": result.get("library", {}).get("root"),
        "library_tree": result.get("library", {}).get("tree_text"),
        "issues": {k: len(v) for k, v in result.get("issues", {}).items()},
        "uncertainties": len(result.get("uncertainties", [])),
        "queries": [
            {
                "question_id": q.get("question_id"),
                "question": q.get("question"),
                "status": q.get("status"),
                "needs_agent_synthesis": q.get("needs_agent_synthesis"),
                "answer_preview": (str(q.get("answer"))[:160] if q.get("answer") is not None else None),
            }
            for q in result.get("queries", [])
        ],
        "unresolved_contract_fields": result.get("_contract", {}).get("unresolved_fields", []),
        "archive": {
            "path": result.get("archive", {}).get("archive_rel_path"),
            "verified": (result.get("archive", {}).get("verification") or {}).get("verified"),
        },
        "outputs": sorted(os.listdir(args.out)) if os.path.isdir(args.out) else [],
        "next_steps": [
            "Review result.json queries where needs_agent_synthesis=true or status!='answered'; answer them from the cited evidence using: python3 rsm.py set-answer --out <out> --id <QID> --answer \"...\" --confidence high",
            "Fill any unresolved contract fields from evidence using: python3 rsm.py set-field --out <out> --field <name> --value '<json>'",
            "Run: python3 rsm.py verify --case <case.json> --out <out> --work <work>",
        ],
    }
    _print(summary)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    report = pipeline_mod.verify_outputs(args.case, args.out, args.work, strict=args.strict)
    _print(report)
    if report.get("ok"):
        return 0
    return 1


def cmd_query(args: argparse.Namespace) -> int:
    idx_path = os.path.join(args.out, "search_index.json")
    if not os.path.isfile(idx_path):
        _print({"error": "search_index.json not found in %s; run 'rsm.py run' first" % args.out})
        return 2
    index = read_json(idx_path, {}) or {}
    hits = search_mod.search_index(index, args.q, top_k=args.top)
    _print({"query": args.q, "hits": hits})
    return 0


def _recompute_status(result: Dict[str, Any]) -> None:
    issues = result.get("issues", {})
    answers = result.get("queries", [])
    unanswered = [a for a in answers if a.get("status") != "answered" or a.get("needs_agent_synthesis")]
    unresolved_contract = result.get("_contract", {}).get("unresolved_fields") or []
    blockers: List[str] = []
    if issues.get("errors"):
        blockers.append("%d error(s): %s" % (len(issues["errors"]), "; ".join(sorted({str(e.get("type")) for e in issues["errors"]}))))
    if unanswered:
        blockers.append("%d question(s) need agent synthesis or remain unresolved" % len(unanswered))
    if unresolved_contract:
        blockers.append("unresolved contract fields: %s" % ", ".join(unresolved_contract))
    if result.get("recovery", {}).get("unresolved_missing"):
        blockers.append("%d unresolved missing index entr%s" % (len(result["recovery"]["unresolved_missing"]), "y" if len(result["recovery"]["unresolved_missing"]) == 1 else "ies"))
    if any(m.get("disposition") == "skipped_unreadable" for m in result.get("manifest", [])):
        blockers.append("some input files were unreadable")
    if result.get("archive", {}).get("status") == "verification_failed":
        blockers.append("archive verification failed")
    stats = result.setdefault("stats", {})
    stats["questions_unanswered"] = len(unanswered)
    if blockers:
        result["status"] = "partial"
        result["status_detail"] = "PARTIAL: " + " | ".join(blockers)
    else:
        result["status"] = "complete"
        result["status_detail"] = "All input files accounted for; all placed copies hash-verified; no unresolved errors; %d question(s) answered." % len(answers)
    result["summary"] = pipeline_mod._make_summary(result)


def _save_result(out_dir: str, result: Dict[str, Any]) -> None:
    write_json(os.path.join(out_dir, "result.json"), result)
    write_json(os.path.join(out_dir, "queries.json"), result.get("queries", []))
    write_text(os.path.join(out_dir, "REPORT.md"), pipeline_mod.render_report(result))


def cmd_set_answer(args: argparse.Namespace) -> int:
    rp = os.path.join(args.out, "result.json")
    if not os.path.isfile(rp):
        _print({"error": "result.json not found"})
        return 2
    result = read_json(rp, {}) or {}
    queries = result.get("queries", [])
    target = None
    for q in queries:
        if str(q.get("question_id")) == str(args.id):
            target = q
            break
    if target is None:
        _print({"error": "question id not found: %s" % args.id, "available": [q.get("question_id") for q in queries]})
        return 2
    target["answer"] = args.answer
    target["status"] = args.status
    target["confidence"] = args.confidence
    target["needs_agent_synthesis"] = False
    target["method"] = "agent_synthesis_from_evidence"
    notes = target.setdefault("notes", [])
    notes.append("Answer written by the agent at %s from the cited evidence." % now_iso())
    if args.evidence_snippet:
        target.setdefault("evidence", []).append({"snippet": args.evidence_snippet, "source": "agent_review", "locator": "agent"})
    _recompute_status(result)
    _save_result(args.out, result)
    _print({"updated": args.id, "status": target["status"], "result_status": result["status"], "status_detail": result["status_detail"]})
    return 0


def cmd_set_field(args: argparse.Namespace) -> int:
    rp = os.path.join(args.out, "result.json")
    if not os.path.isfile(rp):
        _print({"error": "result.json not found"})
        return 2
    result = read_json(rp, {}) or {}
    try:
        value = json.loads(args.value)
    except Exception:
        value = args.value
    contract_mod.set_path(result, args.field, value)
    unresolved = result.get("_contract", {}).get("unresolved_fields") or []
    if args.field in unresolved:
        unresolved = [f for f in unresolved if f != args.field]
        result["_contract"]["unresolved_fields"] = unresolved
    _recompute_status(result)
    _save_result(args.out, result)
    _print({"field": args.field, "result_status": result["status"], "status_detail": result["status_detail"]})
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    rp = os.path.join(args.out, "result.json")
    if not os.path.isfile(rp):
        _print({"error": "result.json not found in %s" % args.out})
        return 2
    r = read_json(rp, {}) or {}
    summary = {
        "case_id": r.get("case_id"),
        "status": r.get("status"),
        "status_detail": r.get("status_detail"),
        "stats": r.get("stats"),
        "library_tree": r.get("library", {}).get("tree_text"),
        "versions": [
            {"doc_id": c.get("doc_id"), "version_count": c.get("version_count"), "latest": (c.get("latest_version") or {}).get("rel_path"), "order_uncertain": c.get("order_uncertain")}
            for c in r.get("versions", {}).get("chains", [])
        ],
        "duplicates": r.get("duplicates", {}).get("stats"),
        "queries": [{"id": q.get("question_id"), "status": q.get("status"), "needs_synthesis": q.get("needs_agent_synthesis"), "question": q.get("question")} for q in r.get("queries", [])],
        "issues": {k: len(v) for k, v in r.get("issues", {}).items()},
        "uncertainties": len(r.get("uncertainties", [])),
        "unresolved_contract_fields": r.get("_contract", {}).get("unresolved_fields", []),
        "archive": {"path": r.get("archive", {}).get("archive_rel_path"), "verified": (r.get("archive", {}).get("verification") or {}).get("verified")},
    }
    _print(summary)
    return 0


def cmd_version(_args: argparse.Namespace) -> int:
    _print({"name": "research-source-manager", "version": VERSION, "python": sys.version.split()[0]})
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rsm", description="Research Source Manager: ingest, version, recover, index, archive and verify research file libraries.")
    p.add_argument("--version", action="version", version="rsm %s" % VERSION)
    sub = p.add_subparsers(dest="command")

    def add_common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--case", default=None, help="Path to case.json (default: auto-detect /input/case.json)")
        sp.add_argument("--work", default=_default_work(), help="Work directory (default: /app/work)")
        sp.add_argument("--out", default=_default_out(), help="Output directory (default: /app/output)")
        sp.add_argument("--skill-dir", default=SKILL_DIR_DEFAULT, help="Skill directory (excluded from input scan)")

    sp = sub.add_parser("autoplan", help="Discover inputs, contract and conventions; write work/plan.json")
    add_common(sp)
    sp.add_argument("--input", action="append", help="Extra input root (repeatable)")
    sp.set_defaults(func=cmd_autoplan)

    sp = sub.add_parser("run", help="Run the full pipeline")
    add_common(sp)
    sp.add_argument("--config", default=None, help="Path to config.json (default: <work>/config.json)")
    sp.add_argument("--input", action="append", help="Extra input root (repeatable)")
    sp.add_argument("--mode", choices=["copy", "move"], default=None, help="Override placement mode")
    sp.add_argument("--no-archive", action="store_true", help="Skip archive package generation")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("verify", help="Verify outputs, contract, honesty, integrity, archive")
    add_common(sp)
    sp.add_argument("--strict", action="store_true")
    sp.set_defaults(func=cmd_verify)

    sp = sub.add_parser("query", help="Search the built index")
    sp.add_argument("--out", default=_default_out())
    sp.add_argument("--q", required=True)
    sp.add_argument("--top", type=int, default=5)
    sp.set_defaults(func=cmd_query)

    sp = sub.add_parser("set-answer", help="Record an evidence-grounded answer for a question")
    sp.add_argument("--out", default=_default_out())
    sp.add_argument("--id", required=True, help="question_id")
    sp.add_argument("--answer", required=True)
    sp.add_argument("--status", default="answered", choices=["answered", "partial", "unresolved"])
    sp.add_argument("--confidence", default="medium", choices=["high", "medium", "low"])
    sp.add_argument("--evidence-snippet", default=None)
    sp.set_defaults(func=cmd_set_answer)

    sp = sub.add_parser("set-field", help="Set a result.json field (dotted path allowed)")
    sp.add_argument("--out", default=_default_out())
    sp.add_argument("--field", required=True)
    sp.add_argument("--value", required=True, help="JSON value or plain string")
    sp.set_defaults(func=cmd_set_field)

    sp = sub.add_parser("inspect", help="Summarise an existing result.json")
    sp.add_argument("--out", default=_default_out())
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("version", help="Print version")
    sp.set_defaults(func=cmd_version)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    no_archive = getattr(args, "no_archive", False)
    if no_archive and args.command == "run":
        cfg_path = args.config or os.path.join(args.work, "config.json")
        cfg = read_json(cfg_path, {}) or {}
        if not os.path.isfile(cfg_path):
            cfg = {}
        cfg["archive"] = False
        os.makedirs(args.work, exist_ok=True)
        write_json(cfg_path, cfg)
        args.config = cfg_path
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())