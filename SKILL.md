---
name: research-source-manager
description: Ingest, organize, version, recover, index, search and archive a research file library with hash-verified placement, metadata provenance, content-based duplicate and version resolution, index rebuild, recovery from trash or backup locations, evidence-backed answers and archive integrity verification. Use when a case supplies research documents, metadata catalogs, administrative version notes, an index and/or recovery folders and asks for a structured result.json with honest status, sources, uncertainty and change records.
---

# Research Source Manager (`rsm`)

A deterministic, standard-library-first toolkit plus operating procedure for **research file ingestion, version management and archiving**. The scripts do the mechanical work (hashing, provenance, dedup, version chains, index rebuild, recovery, search, archive, verification); the agent reads the case contract, reviews evidence, writes grounded answers, binds any case-specific output fields and keeps the status honest.

Skill version: **1.1.0** (see `README.md` for dependencies and maintenance).

---

## 1. When to use this skill

Use it when a case involves any combination of:

- a batch of research files (text, Markdown, CSV/TSV, JSON/YAML, XLSX, DOCX, PPTX, PDF, images, archives) with messy names, duplicates, versions, unicode/space characters or deep folders;
- a metadata catalog / spreadsheet / JSON records that must be joined to files **with provenance**;
- administrative or version notes ("X supersedes Y", "Z is the latest", "A is a copy of B", "作废/取代/最新版/副本");
- an index / manifest that is incomplete, stale or has hash mismatches and must be rebuilt;
- files accidentally moved to `trash/`, `backup/`, `quarantine/` that must be recovered **by content hash**;
- questions/searches that must be answered with citations to files, SHA-256 hashes and locators;
- an archive package with checksums, retention/access annotations and integrity verification.

**Do not** use it to invent research data, to fabricate metadata that is not present in the inputs, or to submit prepared answers for official cases. Missing fields stay `null` with a recorded uncertainty; unrecoverable inputs make the run `partial`.

---

## 2. Runtime contract (Harbor evaluator)

- This skill is installed at `/skills/weekly-skill` (the directory containing this `SKILL.md`). Define `SKILL_DIR=/skills/weekly-skill`.
- Original input: `/input/case.json` and `task.md` (materials are under `/input/**` or paths listed in `case.json` / `resources.yaml`).
- Work directory: `/app/work`. Final artifacts: `/app/output`, including **`result.json` with all original `output_contract` fields and `case_id`**.
- Budget: 64 model requests, 900 s. Do not hand-write manifests; run the scripts and review their output.
- Never fabricate benchmark scores, hidden tests or gold answers. Record honest `status`, `sources`, `uncertainties` and `changes`.

---

## 3. Agent procedure (follow in order)

### TL;DR - minimum path (works for most cases)

```bash
SKILL_DIR=/skills/weekly-skill; WORK=/app/work; OUT=/app/output; CASE=/input/case.json
python3 "$SKILL_DIR/scripts/rsm.py" autoplan --case "$CASE" --work "$WORK" --out "$OUT"   # 1. plan
python3 "$SKILL_DIR/scripts/rsm.py" run --case "$CASE" --config "$WORK/config.json" --work "$WORK" --out "$OUT"   # 2. do everything
python3 "$SKILL_DIR/scripts/rsm.py" verify --case "$CASE" --out "$OUT" --work "$WORK"   # 3. verify (exit 0 = ok)
```

`run` is deterministic and self-completing: it answers every question it can from evidence (including an extractive `diff` answer), binds every contract field it can map, writes `result.json` + manifests + rebuilt index + archive, and keeps `status` honest. After `verify`, only act on what it explicitly reports:
- `_contract.unresolved_fields` -> fill each name from the case/evidence with `set-field`;
- questions with `status != "answered"` (rare) or open-ended `needs_agent_synthesis: true` -> refine with `set-answer`;
- if `task.md` states a directory/naming convention, retention or access scope that the planner did not detect, set it in `config.json` and re-run `run` + `verify`.

```bash
SKILL_DIR=/skills/weekly-skill
WORK=/app/work
OUT=/app/output
CASE=/input/case.json
```

> If `python3` is not on `PATH`, use `python` instead (the toolkit is standard-library only and supports Python 3.8+).
> If `/input/case.json` is not at that path, pass `--case <path>` or omit it (the CLI auto-detects `/input/case.json`, `/app/input/case.json`, `./case.json`, and task-like JSON files under `/input`).

### Step 1 - read the case
Read `/input/case.json` and `task.md` completely. Note: the case id, the exact **output_contract** fields, the directory/naming conventions, the questions, retention/access rules and any recovery locations.

### Step 2 - plan
```bash
python3 "$SKILL_DIR/scripts/rsm.py" autoplan --case "$CASE" --work "$WORK" --out "$OUT"
```
This writes `$WORK/plan.json` and `$WORK/config.json` and prints: detected input roots, contract source and required fields, detected questions, detected directory templates, needs-review notes. Read its output.

### Step 3 - adapt the config if the case states conventions the planner could not machine-detect
Edit `$WORK/config.json` (see `templates/config.default.json`). The most useful keys:

| Key | Meaning | Default |
|---|---|---|
| `directory_template` | relative directory template, e.g. `{project}/{year}/{doc_type}` | `{doc_type}/{year}` |
| `filename_template` | file name template, e.g. `{doc_id}__{safe_stem}{version_suffix}{ext}` | `{safe_stem}{version_suffix}{ext}` |
| `fallbacks` | values used when a placeholder has no metadata | `unassigned`, `undated`, `general` |
| `doc_type_map` | map media type -> doc_type | built-in map |
| `mode` | `copy` (default) or `move` (writes `rollback.json`) | `copy` |
| `place_duplicates` | also copy exact-duplicate alias files | `false` |
| `quarantine_on_index_hash_mismatch` | quarantine local copies whose hash differs from the index | `false` |
| `retention`, `access_scope` | annotations written into the archive manifest | `unspecified` |
| `questions` | extra question list (strings or `{question_id, question, type, expected_target}`) | auto-detected |
| `archive` | build the archive package | `true` |

Placeholders available in templates: `{doc_id}`, `{project}`, `{project_id}`, `{year}`, `{doc_type}`, `{version_label}`, `{safe_stem}`, `{ext}`, `{media_type}`, `{sha8}`.

### Step 4 - run the pipeline
```bash
python3 "$SKILL_DIR/scripts/rsm.py" run --case "$CASE" --config "$WORK/config.json" --work "$WORK" --out "$OUT"
```
This performs: inventory (hash, size, permissions, anomalies, text extraction) -> metadata extraction and merging with provenance and conflict records -> duplicate/alias/version resolution by content -> index comparison -> recovery from trash/backup by hash -> template-driven placement with post-copy hash verification -> quarantine -> manifest -> BM25 search index -> evidence-backed answers -> archive package with checksums -> `result.json`.

### Step 5 - review `result.json`
Open `$OUT/result.json` (or `rsm.py inspect --out "$OUT"`). Check:

1. `_contract.unresolved_fields` - contract fields the toolkit could not bind automatically.
2. `queries` - any item with `needs_agent_synthesis: true` or `status != "answered"`.
3. `issues` (`errors`, `conflicts`, `warnings`), `uncertainties`, `recovery.unresolved_missing`.
4. `library.tree_text` and `manifest` - does the organized tree match the convention stated in `task.md`? Is every input file accounted for with a disposition?

### Step 6 - refine answers only where flagged
Every question detected in `case.json` / `task.md` is answered deterministically: `latest`, `versions`, `supersede`, `duplicate`, `count` (incl. per-project/year/author/type breakdowns), `missing`, `hash`, `author`, `author_year`, `year`, `obsolete`, `mention` (full-text + filename scan), `filter_list`, `metadata_missing`, `find_path`, `summarize`, plus an extractive `diff` answer and BM25 top-hit retrieval.

Questions that are inherently open-ended are marked `needs_agent_synthesis: true` with a draft answer and full evidence; `verify` reports them as warnings (not failures). To refine one:

1. Read the `evidence` entries (each has `path`/`rel_path`, `sha256`, `snippet`, `locator`). You may open the cited files under `$OUT/library/...`.
2. Write the answer **strictly grounded in the cited evidence** (no invented facts, numbers or names).
3. Record it:
```bash
python3 "$SKILL_DIR/scripts/rsm.py" set-answer --out "$OUT" --id Q7 \
  --answer "Grounded summary ..." --confidence high
```
If a question has `status: "unresolved"` (no matching target/evidence), either add the missing context (e.g. `config.questions` with `expected_target`) or leave it unresolved with an explanation - never invent an answer.

### Step 7 - bind case-specific contract fields
For every name in `_contract.unresolved_fields`, derive the value from the case + evidence and write it:
```bash
python3 "$SKILL_DIR/scripts/rsm.py" set-field --out "$OUT" --field reviewer_signoff --value '{"reviewer":"..."}'
```
`set-field` accepts dotted paths (`a.b.c`) and JSON values (plain strings are stored as strings). Do not put null/empty placeholders to silence the check.

### Step 8 - verify
```bash
python3 "$SKILL_DIR/scripts/rsm.py" verify --case "$CASE" --out "$OUT" --work "$WORK"
```
`verify` re-checks: contract conformance, honesty of `status`, library file hashes against the manifest, input coverage, version-chain and duplicate consistency, question completeness (`status == "answered"`), archive + `checksums.sha256` integrity, and presence of `status_detail`, `sources`, `uncertainties`, `changes`. Fix every failure and re-run `verify` until `{"ok": true}` (exit code 0). Warnings (e.g. an open-ended answer still in draft form) do not fail verification.

### Step 9 - final honesty check
`status` must be `complete` **only** when there are no unresolved errors, no unanswered questions, no unresolved contract fields and no unresolved missing entries. Otherwise it must stay `partial` with a clear `status_detail` and entries in `uncertainties`/`issues`. Never upgrade `partial` to `complete` by hand.

---

## 4. Command reference

| Command | Purpose |
|---|---|
| `rsm.py autoplan --case C --work W --out O [--input DIR]` | Discover inputs/contract/questions/conventions, write `W/plan.json` and `W/config.json` |
| `rsm.py run --case C --config W/config.json --work W --out O [--mode copy\|move] [--no-archive]` | Run the full pipeline and write all outputs |
| `rsm.py verify --case C --out O --work W [--strict]` | Re-verify integrity, contract, honesty, archive; exit 0 only if ok |
| `rsm.py query --out O --q "author:Li year>=2024 SRM-2244" [--top 5]` | BM25 search over the built index (Latin + CJK tokens, field filters) |
| `rsm.py set-answer --out O --id Q1 --answer "..." [--status answered] [--confidence high]` | Record an agent answer, recompute honest status |
| `rsm.py set-field --out O --field NAME --value JSON` | Set a contract field / any result field, clear it from unresolved |
| `rsm.py inspect --out O` | Print a short summary of `result.json` |
| `rsm.py version` | Print toolkit version |

All commands are read-only on the input roots in `copy` mode. In `move` mode a `rollback.json` records how to undo each move.

---

## 5. What the toolkit produces (`/app/output`)

```
result.json            canonical structured result (all output_contract fields + case_id)
manifest.json          one record per input file with disposition, hash, role, reason
library_manifest.json  same manifest (explicit library-scoped name)
metadata.json          per-document merged metadata + field-level provenance + conflicts
duplicates.json        exact-duplicate (SHA-256) groups with canonical + alias members
versions.json          version chains, supersedes relations, diffs between consecutive versions
queries.json           answers for every detected question with evidence and status
recovery_log.json      recovered / quarantined / unmatched / unresolved_missing records
index.json             original index comparison + rebuilt index
rebuilt_index.json     authoritative index of the organized library
operations.json/.jsonl ordered operation log (every copy/move/quarantine/recovery/archive with hashes)
search_index.json      compact BM25 index (tokens, doc stats, previews)
TREE.txt               ASCII directory tree of the organized library
REPORT.md              human-readable run report
library/               ONLY the organized documents (hash-verified) - no bookkeeping files inside
quarantine/            suspect files copied out with reasons (originals untouched)
archive/               research_archive_<case_id>.zip + checksums.sha256 + archive_manifest.json
```

`result.json` always contains: `case_id`, `status` (`complete|partial|failed`), `status_detail`, `inputs`, `library`, `manifest`, `files`, `metadata`, `duplicates`, `aliases`, `versions`, `recovery`, `index`, `queries`, `archive`, `operations`, `issues`, `uncertainties`, `sources`, `changes`, `stats`, `summary`, `_contract`.

---

## 6. Key rules implemented (why the output is trustworthy)

**Case conventions are auto-detected when possible.**
- Input roots come from `case.json` paths (including bare directory names), `resources.yaml`, `task.md` path mentions and common defaults.
- Directory conventions are read from `case.json` templates and from natural-language hints in `task.md` (EN/ZH, angle-bracket or `{placeholder}` templates, "按 项目、年份、类型 组织", "organize by project, year, type"). When none is found the planner uses `{doc_type}/{year}` and says so in `plan.json` (`needs_agent_review`).
- Metadata catalogs and indexes can be CSV/TSV/XLSX/JSON/JSONL/YAML or Markdown pipe tables; catalog `notes` columns are scanned for supersedes/latest/obsolete relations exactly like standalone admin notes.

**Content, not filenames, decides identity.**
- Exact duplicates = identical SHA-256. One canonical copy is placed; every other path is recorded as an alias (`duplicate_alias` in the manifest, `aliases` list, `duplicates.groups`). Originals are never deleted.
- Logical documents are formed by union of: identical hash, shared explicit `doc_id`, admin-note alias/supersedes links, normalized filename stem (version/copy markers stripped), and text similarity (shingle Jaccard + sequence ratio).
- Version order comes from: explicit supersedes/`is_latest` notes > version labels (`v1 < v2 < v10`, `final` highest) > document date/year > filesystem mtime. Every ordering basis is recorded; mtime-only ordering is flagged `order_uncertain` with an uncertainty record. Cycles are reported as conflicts.
- Diffs between consecutive versions record added/removed lines, similarity, size delta, unified diff excerpt and whether content is identical after whitespace normalization.

**Metadata carries provenance and conflicts.**
- Every field value has `{source, locator, method, confidence}` (catalog row, front matter key, line number, regex match, filename, or explicit note line).
- Source priority: admin note override (50) > catalog (40) > front matter (35) > content regex (30) > filename (20). Disagreements are kept as conflicts with all candidates; tags are merged instead of conflicted.
- Nothing is guessed: a field with no evidence stays absent/null and is listed in `uncertainties`.

**Index rebuild and recovery are hash-based.**
- The original index is compared entry by entry (`ok`, `hash_mismatch`, `size_mismatch`, `missing`, plus `extra` files on disk).
- Files in recovery zones (`trash/`, `recycle/`, `quarantine/`, `backup/`, `回收站/`, ...) are matched by expected SHA-256 first; a verified hash match restores the expected content and logs `recovered_from`. A local copy whose hash contradicts a recovered index expectation is quarantined, not silently kept.
- Name matches with a different hash are never auto-restored; they are quarantined or reported. Unmatched recovery files stay out of the library and appear in `recovery.unmatched`.
- The rebuilt index describes what is actually in the organized library, with `in_original_index` and `original_entry_status` for every entry.

**Every action leaves a receipt.**
- Each copy/move is re-hashed after writing (`verified: true`), logged in `operations.jsonl`, and cross-checked by `verify` against the manifest and disk.
- Archive members are re-opened and re-hashed; `checksums.sha256` is verified against the zip; the archive hash is recorded in `result.json`.

---

## 7. Failure handling (short version)

| Situation | Behaviour |
|---|---|
| Unreadable file / permission error | recorded in `manifest` as `skipped_unreadable` + `issues.errors`; status `partial`; never claimed as ingested |
| Zero-byte file | `skipped_empty_file` | 
| Temp (`~$...`) or hidden file | `skipped_temp_or_hidden` | 
| Corrupt / unsupported binary (e.g. broken PDF) | file still hashed and accounted for; text extraction error recorded honestly (`text.error`); no fabricated text |
| Missing metadata | field absent/null + provenance gap; `uncertainties` entry where it affects placement or ordering |
| Name collision at destination | deterministic `__<sha8>` suffix; recorded in `issues.conflicts`; never overwrite |
| Index hash mismatch | conflict recorded; if expected content is recovered elsewhere the local copy is quarantined, otherwise flagged unresolved |
| Index entry not found anywhere | `recovery.unresolved_missing` + `issues.errors`; `status` stays `partial` |
| Ambiguous version order | ordered by best available evidence, `order_uncertain: true`, uncertainty recorded |
| Metadata conflict | highest-priority source chosen, all candidates preserved in `conflicts` |
| Output contract field unknown | `null` + `_contract.unresolved_fields`; `status` forced `partial` until the agent fills it |
| Storage/copy failure | operation logged as error, file listed in `issues.errors`, excluded from placed files |

Full playbook: `references/FAILURE_PLAYBOOK.md`.

---

## 8. Limits and non-goals

- OCR for images uses the `tesseract` binary when it is installed (eng + chi_sim when available, 12 MB image cap); when no OCR engine is present the image is still inventoried and hashed and the missing text is reported honestly.
- PDF text extraction tries `pypdf`, `PyPDF2`, `pdfminer.six`, `pymupdf`/`fitz`, `pdfplumber`, `pdftotext`/`pdftext`, and `mutool`; if none is present or the PDF yields no text, the PDF is hashed and listed with an explicit extraction error.
- Semantic metadata inference is heuristic (explicit front matter, labelled lines, catalog columns); it is never presented as ground truth - provenance and confidence are always attached.
- Word-level "diff" for binary formats (DOCX/PPTX/XLSX/PDF) compares hash/size only unless text was extracted.
- Version ordering is only as good as the evidence; mtime-only order is explicitly uncertain.
- The skill does not delete, overwrite or silently modify input files.

---

## 9. Self-check (optional, for development or auditing)

```bash
python3 "$SKILL_DIR/tests/self_test.py"       # 5 synthetic test groups, 84 assertions
python3 "$SKILL_DIR/tests/baseline_naive.py"  # naive baseline vs rsm comparison on the example fixture
```
Both run only on synthetic fixtures under `examples/`; they never touch official cases.