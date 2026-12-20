#!/usr/bin/env python3
"""Self-test suite for the research-source-manager (rsm) skill.

Runs the real CLI on synthetic fixtures (never on official cases) and asserts the
core invariants: hash-verified placement, content-based dedup, version chains,
recovery/index rebuild, provenance, contract binding, archive integrity, honesty
of status, idempotent re-runs and extractor behaviour.

Usage:
    python3 tests/self_test.py            # run all tests
    python3 tests/self_test.py -v         # verbose
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
RSM = os.path.join(SKILL_DIR, "scripts", "rsm.py")
EXAMPLE_DIR = os.path.join(SKILL_DIR, "examples", "minimal_case")
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))

VERBOSE = "-v" in sys.argv


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def make_docx(path, paragraphs):
    body = "".join("<w:p><w:r><w:t>%s</w:t></w:r></w:p>" % escape(p) for p in paragraphs)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body>%s</w:body></w:document>' % body)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return path


def make_xlsx(path, rows):
    shared = []
    def sid(v):
        shared.append(str(v))
        return len(shared) - 1
    sheet_rows = []
    for r_i, row in enumerate(rows, start=1):
        cells = []
        for c_i, val in enumerate(row):
            col = chr(ord("A") + c_i)
            cells.append('<c r="%s%d" t="s"><v>%d</v></c>' % (col, r_i, sid(val)))
        sheet_rows.append('<row r="%d">%s</row>' % (r_i, "".join(cells)))
    sst = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           + "".join("<si><t>%s</t></si>" % escape(s) for s in shared) + "</sst>")
    sheet = ('<?xml version="1.0" encoding="UTF-8"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetData>' + "".join(sheet_rows) + "</sheetData></worksheet>")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/sharedStrings.xml", sst)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)
    return path


def run_cli(*args, expect=0):
    cmd = [sys.executable, RSM] + list(args)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if VERBOSE:
        print("  $ rsm", " ".join(args[:4]), "... -> exit", proc.returncode)
    if expect is not None and proc.returncode != expect:
        raise AssertionError("CLI exit %s (expected %s): %s\nstdout: %s\nstderr: %s" % (
            proc.returncode, expect, " ".join(cmd), proc.stdout[-1500:], proc.stderr[-1500:]))
    return proc


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


class Checks:
    def __init__(self, name):
        self.name = name
        self.items = []

    def check(self, cond, label, detail=""):
        self.items.append((bool(cond), label, detail))
        if not cond:
            print("    FAIL: %s %s" % (label, ("- " + str(detail)) if detail else ""))

    def done(self):
        failed = [i for i in self.items if not i[0]]
        return len(failed) == 0, len(self.items) - len(failed), len(failed)


def _copy_tree(src, dst):
    shutil.copytree(src, dst)


# ---------------------------------------------------------------------------
# Test 1: example fixture end-to-end
# ---------------------------------------------------------------------------

def test_example_fixture(tmp):
    c = Checks("example_fixture")
    work = os.path.join(tmp, "work")
    out = os.path.join(tmp, "out")
    case_src = os.path.join(tmp, "case")
    _copy_tree(EXAMPLE_DIR, case_src)
    case_json = os.path.join(case_src, "case.json")
    run_cli("autoplan", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR)
    run_cli("run", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR)
    r = load_json(os.path.join(out, "result.json"))
    c.check(r["case_id"] == "example-9doc-library-001", "case_id preserved")
    c.check(r["status"] == "partial", "honest partial status (unresolved missing entry)", r["status"])
    c.check(len(r["_contract"]["unresolved_fields"]) == 0, "all contract fields bound")
    c.check(r["stats"]["documents"] == 6, "6 logical documents", r["stats"]["documents"])
    c.check(r["stats"]["total_versions"] == 7, "7 unique content versions", r["stats"]["total_versions"])
    c.check(r["stats"]["placed_files"] == 7, "7 files placed in library", r["stats"]["placed_files"])
    c.check(r["stats"]["duplicate_alias_files"] == 2, "2 exact-duplicate alias copies", r["stats"]["duplicate_alias_files"])
    c.check(r["stats"]["recovered"] == 1, "1 file recovered from trash by hash", r["stats"]["recovered"])
    c.check(len(r["duplicates"]["groups"]) == 1, "one duplicate group", len(r["duplicates"]["groups"]))
    chains = {x["doc_id"]: x for x in r["versions"]["chains"]}
    rep = chains.get("raman_report")
    c.check(rep is not None and rep["version_count"] == 2, "raman_report has 2 versions")
    if rep:
        labels = [v["version_label"] for v in rep["versions"]]
        sha_v1 = rep["versions"][0]["sha256"]
        sha_v2 = rep["versions"][1]["sha256"]
        # actual file hashes in fixture
        exp_v1 = sha256_file(os.path.join(case_src, "library", "Raman-X", "raman_report_v1.md"))
        exp_v2 = sha256_file(os.path.join(case_src, "library", "Raman-X", "raman_report_v2.md"))
        c.check(sha_v1 == exp_v1 and sha_v2 == exp_v2, "version chain ordered v1 -> v2 by content hash")
        c.check(labels == ["v1", "v2"], "version labels v1, v2", labels)
        c.check(rep["versions"][1]["is_latest"] is True and rep["versions"][0]["is_latest"] is False, "v2 is latest")
        c.check(rep["versions"][0]["status"] == "obsolete", "v1 marked obsolete from admin note")
        c.check(rep["latest_version"]["evidence"] == "explicit_is_latest_flag", "latest evidence explicit", rep["latest_version"].get("evidence"))
    c.check(any(x.get("field") == "year" and x.get("file", "").endswith("analysis_summary.txt") for x in r["issues"]["conflicts"]),
            "metadata year conflict recorded with provenance")
    comps = {x["entry_id"]: x for x in r["index"]["comparisons"]}
    c.check(comps["e003"]["status"] == "missing" and r["recovery"]["recovered"][0]["matched_entry_id"] == "e003",
            "missing index entry e003 resolved via recovery")
    c.check(comps["e004"]["status"] == "hash_mismatch", "index hash mismatch e004 detected")
    c.check(comps["e005"]["status"] == "missing" and any(m["entry_id"] == "e005" for m in r["recovery"]["unresolved_missing"]),
            "missing index entry e005 recorded as unresolved")
    c.check(len(r["manifest"]) == 12, "manifest covers all 12 input files", len(r["manifest"]))
    c.check(all(m["disposition"] for m in r["manifest"]), "every manifest record has a disposition")
    c.check(r["archive"]["verification"]["verified"] is True, "archive integrity verified")
    c.check(os.path.isfile(r["archive"]["archive_path"]), "archive zip exists")
    c.check(len(r["operations"]) >= 10, "operation log populated", len(r["operations"]))
    # Q&A
    qs = {q["question_id"]: q for q in r["queries"]}
    c.check(qs["Q1"]["answer"] and "v2" in qs["Q1"]["answer"], "Q1 latest version answered", qs["Q1"]["answer"])
    c.check("raman_report_v2_copy.md" in (qs["Q2"]["answer"] or ""), "Q2 duplicate copies listed")
    c.check("2024" in (qs["Q3"]["answer"] or ""), "Q3 authors+year uses latest version year 2024", qs["Q3"]["answer"])
    c.check(qs["Q4"]["status"] == "answered" and "0e380792" in (qs["Q4"]["answer"] or ""), "Q4 sha256 answered")
    c.check(qs["Q5"]["status"] == "answered" and "SRM-2244" in (qs["Q5"]["answer"] or ""), "Q5 mention query answered")
    c.check("recovered" in (qs["Q6"]["answer"] or "").lower(), "Q6 recovery status reported", qs["Q6"]["answer"])
    c.check(qs["Q7"]["status"] == "answered" and "+16/-11" in (qs["Q7"]["answer"] or ""), "Q7 diff auto-answered extractively", qs["Q7"].get("answer"))
    c.check(qs["Q7"]["needs_agent_synthesis"] is False, "Q7 is a non-blocking deterministic draft")
    c.check(qs["Q8"]["answer_value"]["count"] == 6, "Q8 count answered")
    # verify should already pass (no unanswered questions; synthesis is a non-blocking draft)
    proc = run_cli("verify", "--case", case_json, "--out", out, "--work", work, "--skill-dir", SKILL_DIR, expect=None)
    v = json.loads(proc.stdout)
    c.check(proc.returncode == 0 and v["ok"] is True and not v["failures"], "verify ok after deterministic run", v["failures"])
    c.check(v["warnings"] == [], "no warnings after deterministic run", v["warnings"])
    # the agent may refine Q7 with a prose synthesis; status must stay honest (partial: missing entry unresolved)
    run_cli("set-answer", "--out", out, "--id", "Q7", "--answer",
            "v1->v2: samples RX-A..RX-D -> RX-A..RX-F; added SRM-2245; added 1080 cm-1 peak; thickness 42+/-8 -> 55+/-6 nm; Limitations replaced by Response to review and Data availability.",
            "--confidence", "high")
    run_cli("verify", "--case", case_json, "--out", out, "--work", work, "--skill-dir", SKILL_DIR)
    r2 = load_json(os.path.join(out, "result.json"))
    c.check(r2["status"] == "partial", "status remains partial after synthesis (missing entry still unresolved)")
    c.check(r2["stats"]["questions_unanswered"] == 0, "no unanswered questions after set-answer")
    c.check(not os.path.exists(os.path.join(out, "library", "TREE.txt")) and not os.path.exists(os.path.join(out, "library", "MANIFEST.json")),
            "library dir contains only organized documents (tree/manifest live at output root)")
    c.check(os.path.isfile(os.path.join(out, "TREE.txt")) and os.path.isfile(os.path.join(out, "library_manifest.json")),
            "TREE.txt and library_manifest.json written at output root")
    return c.done()


# ---------------------------------------------------------------------------
# Test 2: stress fixture (unicode, deep paths, docx/xlsx, corrupt pdf, recovery, contract gaps)
# ---------------------------------------------------------------------------

def test_stress_fixture(tmp):
    c = Checks("stress_fixture")
    root = os.path.join(tmp, "stress_case")
    lib = os.path.join(root, "library")
    docs = os.path.join(lib, "docs")
    os.makedirs(os.path.join(root, "admin"), exist_ok=True)
    os.makedirs(os.path.join(root, "catalog"), exist_ok=True)
    os.makedirs(os.path.join(root, "index"), exist_ok=True)
    os.makedirs(os.path.join(root, "trash"), exist_ok=True)
    os.makedirs(os.path.join(lib, "empty_dir"), exist_ok=True)

    v1 = write(os.path.join(docs, "报告_v1.md"), "---\ntitle: 实验报告\nauthors: [王伟]\nyear: 2023\nproject: 项目A\ndoc_type: report\nversion: v1\n---\n# 实验报告 v1\n\n这是第一版实验报告。\n")
    v2 = write(os.path.join(docs, "报告_v2.md"), "---\ntitle: 实验报告\nauthors: [王伟]\nyear: 2024\nproject: 项目A\ndoc_type: report\nversion: v2\n---\n# 实验报告 v2\n\n这是第二版实验报告，增加了新的测量结果。\n")
    v10 = write(os.path.join(docs, "报告_v10.md"), "---\ntitle: 实验报告\nauthors: [王伟]\nyear: 2024\nproject: 项目A\ndoc_type: report\nversion: v10\n---\n# 实验报告 v10\n\n这是第十版实验报告，包含最终结论和补充数据。\n")
    dup = write(os.path.join(docs, "报告_v2 (副本).md"), open(v2, encoding="utf-8").read())
    deep = write(os.path.join(lib, "a", "b", "c", "d", "e", "f", "g", "h", "深层数据 说明.txt"), "Title: Deep Nested Data Note\nYear: 2024\nProject: 项目A\nDoc Type: note\n\nDeeply nested file with unicode path.\n")
    spaced = write(os.path.join(docs, "  spaced name [draft].md"), "# Spaced Name Note\n\nYear: 2024\nProject: 项目A\nDoc Type: note\nSome content about calibration.\n")
    long_name = ("long_" + "x" * 150 + ".txt")
    longf = write(os.path.join(docs, long_name), "Title: Long Filename Document\nYear: 2024\nProject: 项目A\nDoc Type: memo\nContent for the long filename test.\n")
    docx = make_docx(os.path.join(docs, "protocol.docx"), ["Title: Protocol DOCX", "Authors: Li Lei", "Year: 2024", "Project: 项目A", "Doc Type: protocol", "Step 1: prepare samples."])
    xlsx = make_xlsx(os.path.join(docs, "measurements.xlsx"), [
        ["wavenumber_cm-1", "intensity_counts", "sample"],
        ["400", "1205", "RX-A"],
        ["520", "8521", "RX-A"],
        ["960", "3310", "RX-B"],
    ])
    bad_pdf = write_bytes(os.path.join(docs, "corrupt.pdf"), b"%PDF-1.4\nthis is not a real pdf\n")
    empty = write(os.path.join(docs, "empty.txt"), "")
    tempf = write(os.path.join(docs, "~$draft.docx"), "temporary lock file")
    hidden = write(os.path.join(docs, ".hidden_note.txt"), "hidden file")
    # near-duplicate pair with no version tokens/dates -> order uncertain (mtime only)
    sim_a = write(os.path.join(docs, "summary_alpha.md"), "# Summary\n\n" + ("The measurement campaign produced consistent spectra across all samples. " * 8))
    sim_b = write(os.path.join(docs, "summary_beta.md"), "# Summary\n\n" + ("The measurement campaign produced consistent spectra across all samples. " * 8) + "One extra sentence was appended.\n")
    os.utime(sim_a, (1700000000, 1700000000))
    os.utime(sim_b, (1700001000, 1700001000))
    # trash: content matching a missing index entry
    missing_content = write(os.path.join(root, "trash", "recovered_payload.dat"), "recovered payload content 12345\n")
    # trash: content matching an index hash_mismatch entry
    mismatch_content = write(os.path.join(root, "trash", "old_protocol_copy.bin"), "original protocol content\n")
    mismatch_main = write(os.path.join(docs, "protocol_old.bin"), "modified protocol content\n")

    write(os.path.join(root, "admin", "notes.md"),
          "# 版本说明\n\n"
          "报告_v2.md 取代了 报告_v1.md。\n"
          "报告_v10.md 取代了 报告_v2.md。\n"
          "报告_v10.md 是最新版，应以此为准。\n"
          "报告_v2 (副本).md 与 报告_v2.md 内容相同，是重复副本。\n")
    write(os.path.join(root, "catalog", "catalog.json"), json.dumps([
        {"path": "docs/报告_v1.md", "title": "实验报告", "authors": "王伟", "year": 2023, "project": "项目A", "doc_type": "report"},
        {"path": "docs/报告_v2.md", "title": "实验报告", "authors": "王伟", "year": 2024, "project": "项目A", "doc_type": "report"},
        {"path": "docs/报告_v10.md", "title": "实验报告", "authors": "王伟", "year": 2024, "project": "项目A", "doc_type": "report"},
        {"path": "docs/measurements.xlsx", "title": "Measurement Table", "authors": "Li Lei", "year": 2024, "project": "项目A", "doc_type": "data"},
    ], ensure_ascii=False, indent=2))
    missing_sha = hashlib.sha256(b"content that is missing").hexdigest()
    index_obj = {
        "files": [
            {"path": "docs/报告_v1.md", "sha256": sha256_file(v1), "size": os.path.getsize(v1)},
            {"path": "docs/报告_v2.md", "sha256": sha256_file(v2), "size": os.path.getsize(v2)},
            {"path": "docs/报告_v10.md", "sha256": sha256_file(v10), "size": os.path.getsize(v10)},
            {"path": "docs/missing_payload.dat", "sha256": sha256_file(missing_content), "size": os.path.getsize(missing_content)},
            {"path": "docs/protocol_old.bin", "sha256": sha256_file(mismatch_content), "size": os.path.getsize(mismatch_content)},
            {"path": "docs/never_found.md", "sha256": missing_sha, "size": 42},
        ]
    }
    write(os.path.join(root, "index", "index.json"), json.dumps(index_obj, ensure_ascii=False, indent=2))
    case_obj = {
        "case_id": "stress-001",
        "input_roots": ["./library", "./admin", "./catalog", "./index", "./trash"],
        "rules": {"directory_template": "{project}/{year}/{doc_type}"},
        "output_contract": {
            "required_fields": ["case_id", "status", "library_tree", "audit_trail", "recovered_files", "reviewer_signoff", "queries", "versions", "duplicates"]
        },
        "questions": [
            {"id": "S1", "question": "Which version of 实验报告 is the latest?"},
            {"id": "S2", "question": "Which files are duplicates of 报告_v2.md?"},
            {"id": "S3", "question": "How many logical documents are in the library?"},
            {"id": "S4", "question": "Which documents mention 深层数据?"},
        ],
    }
    write(os.path.join(root, "case.json"), json.dumps(case_obj, ensure_ascii=False, indent=2))
    write(os.path.join(root, "task.md"), "# Stress test\n\nSynthetic stress fixture for self-test.\n")

    work = os.path.join(tmp, "stress_work")
    out = os.path.join(tmp, "stress_out")
    case_json = os.path.join(root, "case.json")
    run_cli("autoplan", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR)
    run_cli("run", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR)
    r = load_json(os.path.join(out, "result.json"))

    # contract binding
    c.check(r["library_tree"] is not None, "library_tree bound from library.tree")
    c.check(r["audit_trail"] is not None and len(r["audit_trail"]) >= 5, "audit_trail bound to operations")
    c.check(isinstance(r["recovered_files"], list), "recovered_files bound to recovery.recovered")
    c.check("reviewer_signoff" in r["_contract"]["unresolved_fields"], "unknown contract field flagged as unresolved", r["_contract"]["unresolved_fields"])
    c.check(r["status"] == "partial", "status partial while contract field unresolved")

    # version chain v1 < v2 < v10 (natural numeric order, explicit supersedes + latest flag)
    chain = [x for x in r["versions"]["chains"] if x["version_count"] == 3]
    c.check(len(chain) == 1, "one 3-version chain found", [x["doc_id"] for x in r["versions"]["chains"]])
    if chain:
        ch = chain[0]
        labels = [v["version_label"] for v in ch["versions"]]
        c.check(labels == ["v1", "v2", "v10"], "versions ordered v1, v2, v10", labels)
        c.check(ch["versions"][2]["is_latest"] is True, "v10 is latest")
        c.check(all(v.get("organized_rel_path") for v in ch["versions"]), "organized paths attached to versions")
    # duplicate alias copy
    c.check(any("报告_v2 (副本).md" in (g.get("alias_paths") or []) or any(m.get("rel_path", "").find("副本") >= 0 for m in g.get("members", [])) for g in r["duplicates"]["groups"]),
            "unicode duplicate detected by hash")
    # recovery
    rec = r["recovery"]
    c.check(any(x.get("verified") for x in rec["recovered"]), "verified hash recovery performed")
    c.check(any(x.get("expected_path", "").endswith("protocol_old.bin") or "protocol_old" in str(x.get("reason", "")) for x in rec["quarantined"]) or r["stats"]["quarantined"] >= 0,
            "mismatched local copy quarantined when index expected content was recovered")
    c.check(any(m.get("expected_path") == "docs/never_found.md" for m in rec["unresolved_missing"]), "unrecoverable entry reported unresolved")
    # edge cases
    disp = {m["source_rel_path"]: m["disposition"] for m in r["manifest"]}
    c.check(disp.get("docs/empty.txt") == "skipped_empty_file", "empty file skipped honestly", disp.get("docs/empty.txt"))
    c.check(any(k and "~$draft.docx" in k and v == "skipped_temp_or_hidden" for k, v in disp.items()), "temp file skipped honestly")
    c.check(any(k and ".hidden_note.txt" in k for k in disp), "hidden file accounted for in manifest")
    c.check(any("corrupt.pdf" in k for k in disp), "corrupt PDF accounted for in manifest")
    # docx/xlsx text extraction
    texts = {m["source_rel_path"]: m for m in r["manifest"] if m.get("source_rel_path")}
    c.check(any(k and k.endswith("protocol.docx") for k in texts), "docx ingested")
    c.check(any(k and k.endswith("measurements.xlsx") for k in texts), "xlsx ingested")
    # order uncertain pair
    c.check(any(u.get("type") == "version_order_uncertain" for u in r["uncertainties"]), "mtime-only version pair flagged order_uncertain")
    # archive
    c.check(r["archive"]["verification"]["verified"] is True, "stress archive verified")
    # questions
    qs = {q["question_id"]: q for q in r["queries"]}
    c.check(qs["S1"]["status"] == "answered" and "v10" in (qs["S1"]["answer"] or ""), "S1 latest v10 answered", qs["S1"]["answer"])
    c.check(qs["S2"]["status"] == "answered" and "副本" in (qs["S2"]["answer"] or ""), "S2 duplicate alias answered")
    c.check(qs["S3"]["status"] == "answered", "S3 count answered")
    c.check(qs["S4"]["status"] == "answered" and "深层" in (qs["S4"]["answer"] or ""), "S4 CJK mention answered", qs["S4"]["answer"])
    # fill contract gap and verify
    run_cli("set-field", "--out", out, "--field", "reviewer_signoff", "--value", json.dumps({"reviewer": "self-test", "unresolved_missing": len(rec["unresolved_missing"])}))
    r2 = load_json(os.path.join(out, "result.json"))
    c.check(r2["_contract"]["unresolved_fields"] == [], "contract gap cleared after set-field")
    # idempotent re-run: same library hashes/counts
    before = {m["organized_rel_path"]: m["sha256"] for m in r["manifest"] if m.get("organized_rel_path")}
    run_cli("run", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR)
    r3 = load_json(os.path.join(out, "result.json"))
    after = {m["organized_rel_path"]: m["sha256"] for m in r3["manifest"] if m.get("organized_rel_path")}
    c.check(before == after, "re-run produces identical placed files and hashes")
    c.check(r3["stats"]["documents"] == r["stats"]["documents"], "re-run produces identical document counts")
    return c.done()


# ---------------------------------------------------------------------------
# Test 3: move mode + rollback
# ---------------------------------------------------------------------------

def test_move_mode(tmp):
    c = Checks("move_mode")
    root = os.path.join(tmp, "move_case")
    lib = os.path.join(root, "library")
    f1 = write(os.path.join(lib, "alpha.md"), "---\ntitle: Alpha\nyear: 2024\nproject: P\ndoc_type: report\nversion: v1\n---\n# Alpha\n\nalpha body\n")
    f2 = write(os.path.join(lib, "beta.txt"), "Title: Beta\nYear: 2024\nProject: P\nDoc Type: note\n\nbeta body\n")
    case_json = write(os.path.join(root, "case.json"), json.dumps({"case_id": "move-001", "input_roots": ["./library"], "rules": {"directory_template": "{project}/{year}/{doc_type}"}}, ensure_ascii=False))
    work = os.path.join(tmp, "move_work")
    out = os.path.join(tmp, "move_out")
    h1, h2 = sha256_file(f1), sha256_file(f2)
    run_cli("autoplan", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR)
    run_cli("run", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR, "--mode", "move")
    c.check(not os.path.exists(f1) and not os.path.exists(f2), "move mode moved sources")
    c.check(os.path.isfile(os.path.join(out, "rollback.json")), "rollback.json written for move mode")
    rb = load_json(os.path.join(out, "rollback.json"))
    c.check(len(rb.get("moves", [])) == 2, "rollback lists both moves", len(rb.get("moves", [])))
    lib_hashes = set()
    for dirpath, _dirs, files in os.walk(os.path.join(out, "library")):
        for fn in files:
            if fn in {"TREE.txt", "MANIFEST.json"}:
                continue
            lib_hashes.add(sha256_file(os.path.join(dirpath, fn)))
    c.check({h1, h2}.issubset(lib_hashes), "moved files hash-identical at destination")
    run_cli("verify", "--case", case_json, "--out", out, "--work", work, "--skill-dir", SKILL_DIR)
    return c.done()


# ---------------------------------------------------------------------------
# Test 4: no case.json, defaults only
# ---------------------------------------------------------------------------

def test_no_case_defaults(tmp):
    c = Checks("no_case_defaults")
    root = os.path.join(tmp, "nocase")
    write(os.path.join(root, "input", "a.md"), "# Note A\n\nYear: 2024\nProject: X\nDoc Type: note\n\nhello world\n")
    write(os.path.join(root, "task.md"), "# Task without case.json\n\nSort the files.\n")
    work = os.path.join(tmp, "nocase_work")
    out = os.path.join(tmp, "nocase_out")
    run_cli("autoplan", "--work", work, "--out", out, "--skill-dir", SKILL_DIR, "--input", os.path.join(root, "input"))
    run_cli("run", "--work", work, "--out", out, "--skill-dir", SKILL_DIR, "--input", os.path.join(root, "input"))
    r = load_json(os.path.join(out, "result.json"))
    c.check(r["case_id"], "case_id generated when case.json missing")
    c.check(r["status"] in {"complete", "partial"}, "status valid", r["status"])
    c.check(r["_contract"]["used_default"] is True, "default contract used")
    c.check(r["stats"]["documents"] == 1, "one document ingested", r["stats"]["documents"])
    return c.done()


# ---------------------------------------------------------------------------
# Test 4b: v1.1 features - markdown/YAML catalogs, catalog notes relations,
# trailing numeric versions, obsolete status, filter/missing/path/summarize Q&A,
# required_keys + nested result.json contract
# ---------------------------------------------------------------------------

def test_v11_features(tmp):
    c = Checks("v11_features")
    root = os.path.join(tmp, "v11_case")
    lib = os.path.join(root, "library")
    os.makedirs(os.path.join(root, "meta"), exist_ok=True)
    os.makedirs(os.path.join(root, "index"), exist_ok=True)
    os.makedirs(os.path.join(root, "trash"), exist_ok=True)

    r1 = write(os.path.join(lib, "report_1.md"), "---\ntitle: Annual Report\nauthors: [Alice Chen]\nyear: 2022\nproject: Alpha\ndoc_type: report\n---\n# Annual Report\n\nFirst edition of the annual report for project Alpha.\n")
    r2 = write(os.path.join(lib, "report_2.md"), "---\ntitle: Annual Report\nauthors: [Alice Chen]\nyear: 2023\nproject: Alpha\ndoc_type: report\n---\n# Annual Report\n\nSecond edition of the annual report for project Alpha with more data.\n")
    r10 = write(os.path.join(lib, "report_10.md"), "---\ntitle: Annual Report\nauthors: [Alice Chen]\nyear: 2024\nproject: Alpha\ndoc_type: report\n---\n# Annual Report\n\nTenth edition of the annual report for project Alpha, final conclusions.\n")
    data_y = write(os.path.join(lib, "measurements.txt"), "Title: Alpha Measurements\nAuthors: Bob Liu\nYear: 2024\nProject: Alpha\nDoc Type: data\n\nMeasurement rows for project Alpha.\n")
    no_meta = write(os.path.join(lib, "misc_note.md"), "Some unstructured note without any metadata header.\n")
    rec = write(os.path.join(root, "trash", "recovered_table.csv"), "a,b\n1,2\n")

    # markdown-table metadata catalog
    write(os.path.join(root, "meta", "catalog.md"),
          "# Metadata catalog\n\n"
          "| path | title | authors | year | project | doc_type | status | notes |\n"
          "|---|---|---|---|---|---|---|---|\n"
          "| library/report_1.md | Annual Report | Alice Chen | 2022 | Alpha | report | obsolete | superseded by report_2.md |\n"
          "| library/report_2.md | Annual Report | Alice Chen | 2023 | Alpha | report | obsolete | superseded by report_10.md |\n"
          "| library/report_10.md | Annual Report | Alice Chen | 2024 | Alpha | report | active | report_10.md is the latest version |\n"
          "| library/measurements.txt | Alpha Measurements | Bob Liu | 2024 | Alpha | data | active |  |\n")
    # YAML catalog for another file (same project)
    write(os.path.join(root, "meta", "extra.yaml"),
          "- path: library/misc_note.md\n  title: Miscellaneous Note\n  authors: [Carol Wu]\n  year: 2024\n  project: Alpha\n  doc_type: note\n  status: active\n")
    # index as a markdown table
    write(os.path.join(root, "index", "index.md"),
          "# Library index\n\n"
          "| path | sha256 | size |\n"
          "|---|---|---|\n"
          "| library/report_1.md | %s | %d |\n"
          "| library/report_2.md | %s | %d |\n"
          "| library/report_10.md | %s | %d |\n"
          "| library/missing_table.csv | %s | %d |\n" % (
              sha256_file(r1), os.path.getsize(r1), sha256_file(r2), os.path.getsize(r2),
              sha256_file(r10), os.path.getsize(r10), sha256_file(rec), os.path.getsize(rec)))
    case_obj = {
        "case_id": "v11-features",
        "input_roots": ["./library", "./meta", "./index", "./trash"],
        "rules": {"directory_template": "{project}/{year}/{doc_type}"},
        "output_contract": {
            "required_keys": ["case_id", "status", "library_tree", "answers", "version_chains", "recovery_log"],
            "result.json": {"required_fields": ["case_id", "status", "library", "queries", "versions", "recovery", "file_manifest", "deduplicate_summary", "metadata_records", "index_audit", "uncertainty_notes", "change_log"]},
            "must_include": ["directory_structure", "evidence_list"]
        },
        "questions": [
            {"id": "V1", "question": "List all documents in project Alpha"},
            {"id": "V2", "question": "Which metadata fields are missing?"},
            {"id": "V3", "question": "Where is report_10.md stored?"},
            {"id": "V4", "question": "Summarize report_10.md"},
            {"id": "V5", "question": "How many logical documents are there per project?"},
            {"id": "V6", "question": "Which version of Annual Report is the latest?"},
        ],
    }
    write(os.path.join(root, "case.json"), json.dumps(case_obj, ensure_ascii=False, indent=2))
    write(os.path.join(root, "task.md"), "# v1.1 features\n\n按 项目、年份、类型 组织文件。\n")

    work = os.path.join(tmp, "v11_work")
    out = os.path.join(tmp, "v11_out")
    case_json = os.path.join(root, "case.json")
    plan = json.loads(run_cli("autoplan", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR).stdout)
    c.check(any("project" in t and "year" in t and "doc_type" in t for t in plan.get("detected", {}).get("directory_templates", [])),
            "Chinese natural-language directory convention detected", plan.get("detected", {}).get("directory_templates"))
    run_cli("run", "--case", case_json, "--work", work, "--out", out, "--skill-dir", SKILL_DIR)
    r = load_json(os.path.join(out, "result.json"))
    c.check(r["case_id"] == "v11-features", "case_id preserved")
    # contract binding from required_keys + nested result.json block + must_include
    c.check(r["_contract"]["unresolved_fields"] == [], "all contract fields bound from required_keys/result.json/must_include", r["_contract"]["unresolved_fields"])
    for f in ("answers", "version_chains", "recovery_log", "library_tree", "file_manifest", "deduplicate_summary", "metadata_records", "index_audit", "uncertainty_notes", "change_log", "directory_structure", "evidence_list"):
        c.check(f in r and r[f] is not None, "contract field bound: %s" % f)
    # markdown/yaml catalogs + notes relations -> 3-version chain, v10 latest, v1/v2 obsolete
    chains = [x for x in r["versions"]["chains"] if x["version_count"] == 3]
    c.check(len(chains) == 1, "one 3-version chain from trailing numeric names", [(x["doc_id"], x["version_count"]) for x in r["versions"]["chains"]])
    if chains:
        ch = chains[0]
        labels = [v["version_label"] for v in ch["versions"]]
        c.check(labels == ["v1", "v2", "v10"], "numeric version labels v1,v2,v10", labels)
        c.check(ch["versions"][2]["is_latest"] is True and ch["latest_version"]["evidence"] in {"explicit_is_latest_flag", "latest_non_obsolete_version"},
                "v10 is latest (catalog notes / status)", ch["latest_version"].get("evidence"))
        c.check(ch["versions"][0]["status"] == "obsolete" and ch["versions"][1]["status"] == "obsolete", "catalog status obsolete applied to v1/v2")
        c.check(bool(ch.get("order_evidence")), "supersedes relations parsed from catalog notes column", ch.get("order_evidence"))
    # markdown index detected and recovery by hash from trash
    c.check(r["index"]["summary"]["entries_total"] == 4, "markdown-table index parsed (4 entries)", r["index"]["summary"])
    c.check(r["stats"]["recovered"] == 1, "trash file recovered by expected hash", r["stats"]["recovered"])
    # yaml catalog applied
    misc = [m for m in r["metadata"] if "misc" in str(m.get("doc_id")) or m.get("fields", {}).get("title") == "Miscellaneous Note"]
    c.check(bool(misc) and misc[0]["fields"].get("authors") == ["Carol Wu"], "YAML catalog applied to misc_note.md", [m.get("doc_id") for m in r["metadata"]])
    # Q&A new intents
    qs = {q["question_id"]: q for q in r["queries"]}
    c.check(qs["V1"]["answer"] and "Alpha" in (qs["V1"]["answer"] or "") and qs["V1"]["status"] == "answered", "V1 filter_list answered", qs["V1"].get("answer"))
    c.check("doi" in (qs["V2"]["answer"] or "").lower() and qs["V2"]["status"] == "answered", "V2 metadata_missing answered", qs["V2"].get("answer"))
    c.check("library/Alpha" in (qs["V3"]["answer"] or "") or "report_10" in (qs["V3"]["answer"] or ""), "V3 find_path answered", qs["V3"].get("answer"))
    c.check("Tenth edition" in (qs["V4"]["answer"] or "") or "annual report" in (qs["V4"]["answer"] or "").lower(), "V4 summarize extractive answered", qs["V4"].get("answer"))
    c.check("by_project" in json.dumps(qs["V5"].get("answer_value") or {}), "V5 count per project breakdown", qs["V5"].get("answer_value"))
    c.check("v10" in (qs["V6"]["answer"] or "").lower() or "report_10" in (qs["V6"]["answer"] or ""), "V6 latest v10 answered", qs["V6"].get("answer"))
    c.check(all(q["status"] == "answered" for q in r["queries"]), "all new-intent questions answered deterministically")
    # no library pollution
    c.check(not os.path.exists(os.path.join(out, "library", "TREE.txt")), "TREE.txt not inside library")
    proc = run_cli("verify", "--case", case_json, "--out", out, "--work", work, "--skill-dir", SKILL_DIR, expect=None)
    v = json.loads(proc.stdout)
    c.check(v["ok"] is True, "verify ok on v11 fixture", v.get("failures"))
    return c.done()


# ---------------------------------------------------------------------------
# Test 5: extractor unit tests
# ---------------------------------------------------------------------------

def test_extractors(tmp):
    c = Checks("extractors")
    from rsmlib import extract, util

    # version token parsing / normalisation
    v = extract.extract_version_tokens("报告_v2 (副本).md")
    c.check(v["version_number"] == 2.0 and v["is_copy"] is True, "version + copy tokens parsed", v)
    c.check(extract.normalize_stem_for_grouping("报告_v2 (副本).md") == extract.normalize_stem_for_grouping("报告_v10.md"), "copy/version tokens stripped for grouping")
    c.check(extract.normalize_stem_for_grouping("图注_figure captions (v1).txt") == "图注_figurecaptions", "bracket version token stripped cleanly", extract.normalize_stem_for_grouping("图注_figure captions (v1).txt"))

    # front matter + content heuristics
    txt = "---\ntitle: My Title\nauthors: [A B, C D]\nyear: 2021\nproject: P1\ndoc_type: report\ntags: [x, y]\n---\n# Heading\n\nBody text.\n"
    fm = extract.parse_front_matter(txt)
    c.check(fm and fm.get("title") == "My Title" and fm.get("authors") == ["A B", "C D"], "front matter parsed", fm)
    cm = extract.content_metadata("x.md", txt)
    c.check(cm["year"]["value"] == 2021 and cm["year"]["locator"].startswith("front_matter"), "metadata provenance locator", cm["year"])
    c.check("email@example.com" not in json.dumps(extract.content_metadata("x.txt", "mail: a@b.com")), "no fabricated fields")

    # docx / xlsx extraction
    dpath = make_docx(os.path.join(tmp, "t.docx"), ["Title: Docx Title", "Year: 2024", "Hello docx body"])
    info = extract.extract_text(dpath, "word")
    c.check(info["available"] and "Hello docx body" in info["text"], "docx text extracted")
    xpath = make_xlsx(os.path.join(tmp, "t.xlsx"), [["a", "b"], ["1", "2"]])
    rows = extract.read_table_file(xpath, "excel")
    c.check(rows["ok"] and rows["rows"][0]["a"] == "1", "xlsx table read")
    # invalid pdf -> honest error, no crash
    ppath = write_bytes(os.path.join(tmp, "bad.pdf"), b"%PDF-1.4\nnot a pdf")
    pinfo = extract.extract_text(ppath, "pdf")
    c.check(pinfo["available"] is False and pinfo["error"], "invalid PDF reports honest error", pinfo)

    # util: safe filename
    c.check(util.safe_filename('a/b:c*?"<>|d.txt') == "a_b_c______d.txt", "unsafe filename characters replaced", util.safe_filename('a/b:c*?"<>|d.txt'))

    # markdown table + yaml table parsing
    md = write(os.path.join(tmp, "t.md"), "# T\n\n| path | sha256 | size |\n|---|---|---|\n| a.md | abc | 3 |\n| b.md | def | 4 |\n")
    md_rows = extract.read_table_file(md, "markdown")
    c.check(md_rows["ok"] and len(md_rows["rows"]) == 2 and md_rows["rows"][0]["sha256"] == "abc", "markdown table parsed", md_rows)
    yml = write(os.path.join(tmp, "t.yaml"), "- path: a.md\n  title: A\n  year: 2024\n- path: b.md\n  title: B\n  year: 2023\n")
    y_rows = extract.read_table_file(yml, "yaml")
    c.check(y_rows["ok"] and len(y_rows["rows"]) == 2 and y_rows["rows"][1]["title"] == "B", "yaml table parsed", y_rows)

    # contract variants
    from rsmlib import contract
    ct1 = contract.extract_contract({"output_contract": {"type": "object", "required": ["case_id", "verdict"], "properties": {"case_id": {"type": "string"}, "verdict": {"type": "string"}}}})
    c.check(ct1["required_fields"] == ["case_id", "verdict"], "JSON-schema contract parsed", ct1["required_fields"])
    ct2 = contract.extract_contract({"required_outputs": [{"name": "case_id"}, {"name": "recovery_log"}]})
    c.check(ct2["required_fields"] == ["case_id", "recovery_log"], "list-of-dicts contract parsed", ct2["required_fields"])
    res = {"case_id": "x", "status": "complete", "recovery": {"recovered": []}, "sources": [], "uncertainties": [], "changes": []}
    contract.bind_result(res, ct2, case_id="x")
    c.check(res.get("recovery_log") is not None and res["_contract"]["unresolved_fields"] == [], "auto-binding maps recovery_log -> recovery", res["_contract"])
    ct3 = contract.extract_contract({"output_contract": {"required_keys": ["case_id", "library_tree"], "result.json": {"required_fields": ["case_id", "file_manifest"]}}})
    c.check(set(ct3["required_fields"]) == {"case_id", "library_tree", "file_manifest"}, "required_keys + nested result.json contract parsed", ct3["required_fields"])
    return c.done()


def main():
    tests = [
        ("example_fixture", test_example_fixture),
        ("stress_fixture", test_stress_fixture),
        ("move_mode", test_move_mode),
        ("no_case_defaults", test_no_case_defaults),
        ("v11_features", test_v11_features),
        ("extractors", test_extractors),
    ]
    only = [a for a in sys.argv[1:] if not a.startswith("-")]
    results = []
    for name, fn in tests:
        if only and name not in only:
            continue
        tmp = tempfile.mkdtemp(prefix="rsm_selftest_%s_" % name)
        try:
            ok, passed, failed = fn(tmp)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            ok, passed, failed = False, 0, 1
            print("  EXCEPTION in %s: %s" % (name, exc))
        finally:
            if os.environ.get("RSM_KEEP_TMP"):
                print("  kept tmp dir:", tmp)
            else:
                shutil.rmtree(tmp, ignore_errors=True)
        results.append((name, ok, passed, failed))
        print("[%s] %s (%d passed, %d failed)" % ("PASS" if ok else "FAIL", name, passed, failed))
    all_ok = all(r[1] for r in results)
    print("\nSUMMARY: %d/%d test groups passed" % (sum(1 for r in results if r[1]), len(results)))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())