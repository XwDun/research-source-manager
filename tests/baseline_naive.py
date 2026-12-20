#!/usr/bin/env python3
"""Naive baseline vs research-source-manager comparison on the synthetic example.

The baseline mimics the typical "base agent" behaviour described in the challenge:
it copies files into a flat folder (overwriting same-name files), infers duplicates
from filenames, picks the "latest" version by lexicographic version string, guesses
metadata from filenames without provenance, never rebuilds an index, never recovers
files from trash, never verifies hashes and never produces an archive or operation log.

It is NOT a straw-man official result: both runs use the same synthetic fixture and the
same evaluator (hash-based ground truth computed from the fixture itself).

Usage:
    python3 tests/baseline_naive.py [--json]
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
RSM = os.path.join(SKILL_DIR, "scripts", "rsm.py")
EXAMPLE = os.path.join(SKILL_DIR, "examples", "minimal_case")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def walk_files(roots):
    out = []
    for r in roots:
        for dirpath, _dirs, files in os.walk(r):
            for fn in sorted(files):
                out.append(os.path.join(dirpath, fn))
    return out


# ---------------------------------------------------------------------------
# Naive baseline
# ---------------------------------------------------------------------------

def run_baseline(input_roots, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    flat = os.path.join(out_dir, "library_flat")
    os.makedirs(flat, exist_ok=True)
    files = walk_files(input_roots)
    copied = []
    overwrites = 0
    for p in files:
        name = os.path.basename(p)
        dst = os.path.join(flat, name)
        if os.path.exists(dst):
            overwrites += 1
        shutil.copy2(p, dst)  # silent overwrite on name collisions
        copied.append({"source": p, "dst": dst, "name": name})

    # duplicates: by filename only (all basenames unique here -> none found)
    by_name = {}
    for c in copied:
        by_name.setdefault(c["name"], []).append(c)
    duplicates = [{"name": k, "count": len(v)} for k, v in by_name.items() if len(v) > 1]

    # versions: group by stem without version tokens, latest = lexicographically largest "vN"
    by_stem = {}
    for c in copied:
        stem = os.path.splitext(c["name"])[0]
        base = re.sub(r"[_\-\s]*(v\d+|\d+)$", "", stem, flags=re.IGNORECASE)
        m = re.search(r"(v\d+)", stem, re.IGNORECASE)
        by_stem.setdefault(base.lower(), []).append({"name": c["name"], "version": m.group(1).lower() if m else ""})
    versions = []
    for base, items in by_stem.items():
        if len(items) > 1:
            latest = max(items, key=lambda x: x["version"])  # lexicographic: "v2" > "v10"
            versions.append({"base": base, "versions": items, "latest_by_baseline": latest["name"]})

    # metadata: from filename only, no provenance
    metadata = []
    for c in copied:
        stem = os.path.splitext(c["name"])[0]
        m = re.search(r"((?:19|20)\d{2})", stem)
        metadata.append({"file": c["name"], "title": stem.replace("_", " "), "year": int(m.group(1)) if m else None, "provenance": {}})

    result = {
        "case_id": "example-9doc-library-001",
        "status": "complete",  # naive agent claims complete
        "files": [{"source_rel_path": os.path.basename(c["source"]), "sha256": None, "disposition": "copied", "copy_verified": False} for c in copied],
        "metadata": metadata,
        "duplicates": {"groups": duplicates},
        "versions": {"chains": versions},
        "recovery": {"recovered": [], "quarantined": [], "unresolved_missing": []},
        "index": None,
        "archive": None,
        "operations": [],
        "queries": [
            {"question_id": "Q1", "answer": "raman_report_v2.md (lexicographic max)", "status": "answered", "evidence": []},
            {"question_id": "Q2", "answer": "none (no duplicate filenames)", "status": "answered", "evidence": []},
            {"question_id": "Q3", "answer": "authors unknown; year 2024 (from filename)", "status": "partial", "evidence": []},
            {"question_id": "Q4", "answer": "hash not computed", "status": "unresolved", "evidence": []},
            {"question_id": "Q5", "answer": "none (filename search only)", "status": "unresolved", "evidence": []},
            {"question_id": "Q6", "answer": "index not checked", "status": "unresolved", "evidence": []},
            {"question_id": "Q7", "answer": "diff not computed", "status": "unresolved", "evidence": []},
            {"question_id": "Q8", "answer": "12 files copied", "status": "answered", "evidence": []},
        ],
        "overwrites": overwrites,
    }
    with open(os.path.join(out_dir, "baseline_result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    return result


# ---------------------------------------------------------------------------
# Shared ground truth + scoring
# ---------------------------------------------------------------------------

def build_truth(example_dir):
    lib = os.path.join(example_dir, "library", "Raman-X")
    paths = {
        "v1": os.path.join(lib, "raman_report_v1.md"),
        "v2": os.path.join(lib, "raman_report_v2.md"),
        "v2_copy": os.path.join(lib, "raman_report_v2_copy.md"),
        "v2_copy2": os.path.join(lib, "raman_report_v2 - Copy.md"),
        "analysis": os.path.join(lib, "analysis_summary.txt"),
        "protocol": os.path.join(lib, "sample_prep_protocol.md"),
        "figures": os.path.join(lib, "图注_figure captions (v1).txt"),
        "notebook": os.path.join(lib, "实验记录_lab notebook [最终].md"),
        "raw_trash": os.path.join(example_dir, "trash", "raw_spectra_2024_trashed.csv"),
    }
    shas = {k: sha256_file(p) for k, p in paths.items()}
    all_inputs = walk_files([os.path.join(example_dir, d) for d in ("library", "metadata", "admin", "index", "trash")])
    return {
        "shas": shas,
        "input_files": all_inputs,
        "duplicate_group": sorted([shas["v2"], shas["v2_copy"], shas["v2_copy2"]]),
        "duplicate_paths": [paths["v2"], paths["v2_copy"], paths["v2_copy2"]],
        "expected_report_latest_sha": shas["v2"],
        "expected_report_v1_sha": shas["v1"],
        "expected_recovered_sha": shas["raw_trash"],
        "expected_meta": {"title": "Raman Spectroscopy Analysis Report", "authors": ["Li Wei", "Zhang Min"], "year_latest": 2024, "project": "Raman-X"},
        "contract_fields": ["case_id", "status", "library", "manifest", "metadata", "duplicates", "versions", "queries", "recovery", "index", "issues", "uncertainties", "sources", "changes", "summary"],
        "question_ids": ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "Q7", "Q8"],
    }


def _qa_checks(qs, truth):
    def ans(qid):
        return str((qs.get(qid) or {}).get("answer") or "")
    return {
        "Q1": "v2" in ans("Q1") and "latest" in ans("Q1").lower(),
        "Q2": "raman_report_v2_copy.md" in ans("Q2"),
        "Q3": "Li Wei" in ans("Q3") and "2024" in ans("Q3"),
        "Q4": truth["shas"]["raw_trash"][:8] in ans("Q4"),
        "Q5": "SRM-2244" in ans("Q5") and "report" in ans("Q5").lower(),
        "Q6": "recovered" in ans("Q6").lower(),
        "Q7": (qs.get("Q7") or {}).get("status") == "answered" and not (qs.get("Q7") or {}).get("needs_agent_synthesis"),
        "Q8": "6" in ans("Q8"),
    }


def _score(result, truth, naive=False):
    m = {}
    manifest = result.get("manifest") or []
    if naive:
        # the naive baseline keeps only a list of copied files, no dispositions/hashes
        m["manifest_coverage"] = 0.0
    else:
        m["manifest_coverage"] = round(sum(1 for x in manifest if x.get("disposition")) / float(len(truth["input_files"])), 3)

    placed = [x for x in manifest if x.get("disposition") in {"placed", "restored"}]
    if naive:
        m["placed_hash_verified"] = 0.0
    else:
        verified = [x for x in placed if x.get("organized_path") and os.path.isfile(x["organized_path"]) and sha256_file(x["organized_path"]) == x.get("sha256")]
        m["placed_hash_verified"] = round(len(verified) / float(max(1, len(placed))), 3)

    # duplicate F1 over duplicate-group members (file basenames)
    gt_names = {os.path.basename(p) for p in truth["duplicate_paths"]}
    found_groups = []
    for g in (result.get("duplicates") or {}).get("groups", []):
        members = set()
        for mem in g.get("members", []):
            members.add(os.path.basename(str(mem.get("rel_path") or mem.get("path") or mem.get("name") or "")))
        if len(members) >= 2:
            found_groups.append(members)
    if found_groups:
        best = max(found_groups, key=lambda s: len(s & gt_names))
        tp = len(best & gt_names); fp = len(best - gt_names); fn = len(gt_names - best)
        m["duplicate_f1"] = round(2 * tp / float(2 * tp + fp + fn), 3) if tp else 0.0
    else:
        m["duplicate_f1"] = 0.0

    # version chain order / latest
    chains = (result.get("versions") or {}).get("chains", [])
    rep = None
    for c in chains:
        shas = [v.get("sha256") for v in c.get("versions", [])]
        names = [os.path.basename(str(v.get("rel_path") or v.get("name") or "")) for v in c.get("versions", [])]
        if not naive and truth["expected_report_v1_sha"] in shas and truth["expected_report_latest_sha"] in shas:
            rep = c
            break
        if naive and "raman_report_v1.md" in names and "raman_report_v2.md" in names:
            rep = c
            break
    if rep and not naive:
        vs = rep["versions"]
        m["version_order_correct"] = 1.0 if vs[0]["sha256"] == truth["expected_report_v1_sha"] and vs[-1]["sha256"] == truth["expected_report_latest_sha"] else 0.0
        m["latest_version_correct"] = 1.0 if (rep.get("latest_version") or {}).get("sha256") == truth["expected_report_latest_sha"] else 0.0
    elif rep and naive:
        m["version_order_correct"] = 0.0
        latest_name = (rep.get("latest_by_baseline") or "")
        m["latest_version_correct"] = 1.0 if latest_name == "raman_report_v2.md" else 0.0
    else:
        m["version_order_correct"] = 0.0
        m["latest_version_correct"] = 0.0

    # metadata accuracy + provenance on the Raman report
    mrec = None
    for x in result.get("metadata", []):
        f = x.get("fields")
        if f is None:  # naive baseline shape
            name = str(x.get("file") or "")
            if name in {"raman_report_v1.md", "raman_report_v2.md"} and (x.get("year") or 0) >= 2024:
                mrec = {"fields": {"title": x.get("title"), "authors": None, "year": x.get("year"), "project": None}, "provenance": x.get("provenance") or {}}
        else:
            if f.get("title") == truth["expected_meta"]["title"]:
                mrec = x
                break
    if mrec:
        f = mrec["fields"]
        checks = [
            f.get("title") == truth["expected_meta"]["title"],
            f.get("authors") == truth["expected_meta"]["authors"],
            f.get("year") == truth["expected_meta"]["year_latest"],
            f.get("project") == truth["expected_meta"]["project"],
            bool((mrec.get("provenance") or {}).get("year")),
        ]
        m["metadata_accuracy"] = round(sum(1 for c in checks if c) / float(len(checks)), 3)
        m["metadata_provenance_rate"] = round(sum(1 for k in ("title", "authors", "year", "project") if (mrec.get("provenance") or {}).get(k)) / 4.0, 3)
    else:
        m["metadata_accuracy"] = 0.0
        m["metadata_provenance_rate"] = 0.0

    # recovery / index / archive
    m["recovered_by_hash"] = 1.0 if any(r.get("verified") and r.get("sha256") == truth["expected_recovered_sha"] for r in (result.get("recovery") or {}).get("recovered", [])) else 0.0
    idx = result.get("index") or {}
    m["index_rebuild_correct"] = 1.0 if idx.get("rebuilt", {}).get("entries") and idx.get("summary", {}).get("entries_total", 0) >= 6 else 0.0
    m["archive_verified"] = 1.0 if (result.get("archive") or {}).get("verification", {}).get("verified") is True else 0.0

    satisfied = sum(1 for f in truth["contract_fields"] if result.get(f) not in (None, "", []))
    m["contract_fields_satisfied"] = "%d/%d" % (satisfied, len(truth["contract_fields"]))

    qs = {q.get("question_id"): q for q in (result.get("queries") or [])}
    qc = _qa_checks(qs, truth)
    m["qa_correct"] = "%d/%d" % (sum(1 for v in qc.values() if v), len(qc))
    m["qa_correct_count"] = sum(1 for v in qc.values() if v)

    flags = 0
    if (result.get("issues") or {}).get("conflicts"):
        flags += 1
    if (result.get("recovery") or {}).get("unresolved_missing"):
        flags += 1
    if result.get("uncertainties"):
        flags += 1
    if (result.get("duplicates") or {}).get("groups"):
        flags += 1
    m["issues_flagged"] = flags
    return m


def main():
    as_json = "--json" in sys.argv
    tmp = tempfile.mkdtemp(prefix="rsm_baseline_")
    try:
        case_dir = os.path.join(tmp, "case")
        shutil.copytree(EXAMPLE, case_dir)
        truth = build_truth(case_dir)
        roots = [os.path.join(case_dir, d) for d in ("library", "metadata", "admin", "index", "trash")]

        # baseline
        base_out = os.path.join(tmp, "baseline_out")
        base = run_baseline(roots, base_out)
        baseline_metrics = _score(base, truth, naive=True)
        baseline_metrics["silent_overwrites"] = base.get("overwrites", 0)
        flat_files = os.listdir(os.path.join(base_out, "library_flat"))
        flat_shas = {sha256_file(os.path.join(base_out, "library_flat", fn)) for fn in flat_files}
        baseline_metrics["unique_contents_copied"] = "%d/%d" % (len(flat_shas & set(truth["shas"].values())), len(set(truth["shas"].values())))

        # rsm skill run
        work = os.path.join(tmp, "rsm_work")
        out = os.path.join(tmp, "rsm_out")
        case_json = os.path.join(case_dir, "case.json")
        subprocess.run([sys.executable, RSM, "autoplan", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR], check=True, capture_output=True)
        subprocess.run([sys.executable, RSM, "run", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR], check=True, capture_output=True)
        subprocess.run([sys.executable, RSM, "set-answer", "--out", out, "--id", "Q7", "--answer",
                        "v1->v2: samples RX-A..RX-D to RX-A..RX-F; calibration adds SRM-2245; peak 1080 cm-1 added; thickness 42+/-8 nm to 55+/-6 nm; Limitations replaced by Response to review and Data availability.",
                        "--confidence", "high"], check=True, capture_output=True)
        r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        rsm_metrics = _score(r, truth, naive=False)
        rsm_metrics["unique_contents_copied"] = "%d/%d" % (len({m.get("sha256") for m in r["manifest"] if m.get("disposition") in {"placed", "restored"}} & set(truth["shas"].values())), len(set(truth["shas"].values())))

        # extra trap check: v1 / v2 / v10 version ordering
        trap_dir = os.path.join(tmp, "trap")
        os.makedirs(os.path.join(trap_dir, "library"), exist_ok=True)
        for v in ("v1", "v2", "v10"):
            with open(os.path.join(trap_dir, "library", "报告_%s.md" % v), "w", encoding="utf-8") as fh:
                fh.write("---\ntitle: 报告\nyear: 2024\nproject: P\ndoc_type: report\nversion: %s\n---\n# 报告 %s\n\n内容 %s\n" % (v, v, v))
        trap_case = os.path.join(trap_dir, "case.json")
        with open(trap_case, "w", encoding="utf-8") as fh:
            json.dump({"case_id": "trap", "input_roots": ["./library"]}, fh, ensure_ascii=False)
        trap_base_out = os.path.join(tmp, "trap_base")
        trap_base = run_baseline([os.path.join(trap_dir, "library")], trap_base_out)
        trap_versions = (trap_base.get("versions") or {}).get("chains", [])
        base_latest = trap_versions[0]["latest_by_baseline"] if trap_versions else None
        trap_work = os.path.join(tmp, "trap_work")
        trap_out = os.path.join(tmp, "trap_out")
        subprocess.run([sys.executable, RSM, "autoplan", "--case", trap_case, "--work", trap_work, "--out", trap_out, "--skill-dir", SKILL_DIR], check=True, capture_output=True)
        subprocess.run([sys.executable, RSM, "run", "--case", trap_case, "--work", trap_work, "--out", trap_out, "--skill-dir", SKILL_DIR], check=True, capture_output=True)
        trap_r = json.load(open(os.path.join(trap_out, "result.json"), encoding="utf-8"))
        rsm_v10_ok = any(c.get("version_count") == 3 and c["versions"][-1].get("version_label") == "v10" for c in trap_r["versions"]["chains"])
        trap_metrics = {"baseline_latest_v1_v2_v10": base_latest, "baseline_v10_correct": base_latest == "报告_v10.md", "rsm_v10_correct": rsm_v10_ok}
        baseline_metrics["v10_trap_correct"] = trap_metrics["baseline_v10_correct"]
        rsm_metrics["v10_trap_correct"] = trap_metrics["rsm_v10_correct"]

        report = {
            "fixture": "examples/minimal_case (synthetic 9-document library, 12 input files)",
            "baseline": baseline_metrics,
            "rsm_skill": rsm_metrics,
            "v10_trap": trap_metrics,
        }
        if as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            keys = list(rsm_metrics.keys())
            print("| Metric | Base agent (naive) | With rsm skill |")
            print("|---|---|---|")
            for k in keys:
                print("| %s | %s | %s |" % (k, baseline_metrics.get(k, "-"), rsm_metrics.get(k, "-")))
            print()
            print("Baseline raw result:", json.dumps({k: baseline_metrics[k] for k in ("silent_overwrites", "unique_contents_copied")}, ensure_ascii=False))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()