# Examples - Minimal Invocation and Illustrative Output

> **All outputs in this file are illustrative examples produced from the synthetic fixture
> under `examples/minimal_case/`. They are NOT official case results and contain no real
> research data.**

## 1. Minimal invocation

```bash
# 0) variables (Harbor runtime defaults shown)
SKILL_DIR=/skills/weekly-skill
WORK=/app/work
OUT=/app/output
CASE=/input/case.json

# 1) plan: discover inputs, contract, questions, conventions
python3 "$SKILL_DIR/scripts/rsm.py" autoplan --case "$CASE" --work "$WORK" --out "$OUT"

# 2) optional: adapt conventions stated in task.md
#    edit "$WORK/config.json" (see templates/config.default.json)

# 3) run the full pipeline
python3 "$SKILL_DIR/scripts/rsm.py" run --case "$CASE" --config "$WORK/config.json" --work "$WORK" --out "$OUT"

# 4) review open questions and contract gaps
python3 "$SKILL_DIR/scripts/rsm.py" inspect --out "$OUT"

# 5) OPTIONAL: refine an open-ended answer. Q7 (what changed between v1 and v2) is already answered
#    deterministically with an extractive diff summary; set-answer upgrades it to a prose synthesis.
python3 "$SKILL_DIR/scripts/rsm.py" set-answer --out "$OUT" --id Q7 \
  --answer "v1 -> v2: samples expanded RX-A..RX-D to RX-A..RX-F; calibration adds SRM-2245; 1080 cm-1 peak added; thickness 42+/-8 nm -> 55+/-6 nm; Limitations replaced by Response to review and Data availability." \
  --confidence high

# 6) fill a case-specific contract field if any (example name)
python3 "$SKILL_DIR/scripts/rsm.py" set-field --out "$OUT" --field reviewer_signoff --value '{"reviewer":"example"}'

# 7) verify
python3 "$SKILL_DIR/scripts/rsm.py" verify --case "$CASE" --out "$OUT" --work "$WORK"
```

## 2. Example output of `autoplan` (illustrative, from the synthetic fixture)

```json
{
  "status": "planned",
  "case_id": "example-9doc-library-001",
  "input_roots": [".../minimal_case/admin", ".../minimal_case/index", ".../minimal_case/library", ".../minimal_case/metadata", ".../minimal_case/trash"],
  "contract_source": ["case.output_contract", "case.output_contract.required_fields"],
  "required_fields": ["case_id", "status", "library", "manifest", "metadata", "duplicates", "versions", "queries", "recovery", "index", "issues", "uncertainties", "sources", "changes", "summary"],
  "questions_detected": 8,
  "question_ids": ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "Q7", "Q8"],
  "detected": {"directory_templates": ["{project}/{year}/{doc_type}", "{safe_stem}{version_suffix}{ext}"], "retention": "5 years after project close (example)", "access_scope": "internal team (example)"}
}
```

## 3. Example organized tree (illustrative, synthetic fixture)

```text
library/
`-- Raman-X/
    |-- 2023/
    |   |-- analysis/
    |   |   `-- Analysis Summary and Peak Fitting.txt
    |   |-- protocol/
    |   |   `-- Thin-film Sample Preparation Protocol.md
    |   `-- report/
    |       `-- Raman Spectroscopy Analysis Report.md          <- v1 (sha 8c266329...)
    `-- 2024/
        |-- data/
        |   `-- Raw Raman Spectra 2024.csv                    <- recovered from trash by hash
        |-- figure/
        |   `-- Figure Captions for Raman-X Report.txt
        |-- notebook/
        |   `-- 实验记录 Lab Notebook Excerpt.md
        `-- report/
            `-- Raman Spectroscopy Analysis Report.md          <- v2 (sha 7c35e2ce...), latest
```

Exact duplicate copies `raman_report_v2_copy.md` and `raman_report_v2 - Copy.md` are **not** duplicated in
the tree; they are recorded as aliases of the v2 content in `manifest.json` / `duplicates.json`.

## 4. Example `queries` excerpt (illustrative)

```json
[
  {
    "question_id": "Q1",
    "question_type": "latest",
    "status": "answered",
    "answer": "raman_report -> library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md (v2, latest)",
    "confidence": "high",
    "needs_agent_synthesis": false,
    "evidence": [
      {"doc_id": "raman_report", "rel_path": "library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md",
       "sha256": "7c35e2ce0de10298...", "version_label": "v2",
       "snippet": "version chain: v1(8c266329), v2(7c35e2ce)", "locator": "version_chain:raman_report", "source": "versions"}
    ]
  },
  {
    "question_id": "Q6",
    "question_type": "missing",
    "status": "answered",
    "answer": "Index entries needing attention (3): e003 (Raman-X/raw_spectra_2024.csv): recovered from raw_spectra_2024_trashed.csv (verified); e004 (Raman-X/analysis_summary.txt): unresolved_hash_mismatch; e005 (Raman-X/missing_report.md): unresolved_missing",
    "confidence": "high",
    "evidence": [{"snippet": "...", "locator": "index.comparisons", "source": "index"}]
  },
  {
    "question_id": "Q7",
    "question_type": "diff",
    "status": "answered",
    "answer": "v1 -> v2: +16/-11 lines, similarity 0.740, size delta +179 bytes. Added/updated (extract): version: v2 | year: 2024 | ... Removed/replaced (extract): version: v1 | year: 2023 | ...",
    "needs_agent_synthesis": false,
    "method": "diff_extractive",
    "evidence": [{"snippet": "--- older | +++ newer | @@ -3,4 +3,4 @@ | ...", "locator": "diff 8c266329->7c35e2ce", "source": "version_diff"}]
  }
]
```

## 5. Example `status` (illustrative)

```json
{
  "status": "partial",
  "status_detail": "PARTIAL: 1 error(s): index_entry_missing | 2 unresolved missing index entries"
}
```

The synthetic fixture intentionally contains one index entry (`missing_report.md`) that exists
nowhere, plus one hash mismatch (`analysis_summary.txt`) with no matching recovery copy, so an
honest run must end `partial`. After the agent answers Q7, `rsm.py verify` returns `{"ok": true}`
while the status stays `partial`.

## 6. Example `query` command

```bash
python3 "$SKILL_DIR/scripts/rsm.py" query --out "$OUT" --q "SRM-2244" --top 5
python3 "$SKILL_DIR/scripts/rsm.py" query --out "$OUT" --q "author:Li year>=2024 calibration"
```