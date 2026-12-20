# rsm Workflow - Method and Rules

This document explains how `scripts/rsm.py` works and how to adapt it to a case.
It is the detailed companion to `SKILL.md`.

## 1. Pipeline overview

```
case.json + task.md
        |
        v
[1] discover inputs & contract            (rsm.py autoplan)
        |
        v
[2] inventory: walk, hash, stat, extract text/anomalies
        |
        v
[3] index & recovery detection (before document grouping)
        |
        v
[4] metadata extraction, catalog join, note parsing, provenance, conflicts
        |
        v
[5] identity resolution: duplicates (SHA-256), aliases, logical docs, version chains, diffs
        |
        v
[6] index comparison + recovery from trash/backup by expected hash
        |
        v
[7] placement plan: directory/filename templates, collision handling
        |
        v
[8] copy/move with post-write hash verification; quarantine suspect files
        |
        v
[9] manifest, TREE.txt, rebuilt index, BM25 search index, evidence-backed Q&A
        |
        v
[10] result.json (contract bound), archive zip + checksums + archive manifest
        |
        v
[11] verify: contract, honesty, library integrity, coverage, chains, Q&A, archive
```

## 2. Input discovery

`autoplan` and `run` collect input roots from, in order:

1. explicit `--input DIR` flags;
2. any existing path-like string in `case.json` (keys such as `input_roots`, `input_dir`, `library_dir`, `materials`, `files`, ...), resolved relative to the `case.json` directory if needed;
3. paths declared in `resources.yaml` (`/input/resources.yaml`, `/app/environment/resources.yaml`, `/app/resources.yaml`, `./environment/resources.yaml`), resolved relative to the YAML file and its parent;
4. defaults: `/input`, `/app/input`, `/app/materials`, `/app/data`, `/materials`, `/data`, `./input`, `./materials`.

Excluded from scanning: the output directory, the work directory, the skill directory (unless the case itself lives inside it), `.git`, `node_modules`, `__pycache__`, `.venv`, `venv`, and metadata files `case.json`, `task.md`, `resources.yaml`.

Nested roots are collapsed (if `/input` is a root, `/input/library` is not duplicated).

## 3. Inventory and anomaly taxonomy

For every file the scanner records: `file_id` (deterministic `fNNN` in sorted order), absolute `path`, `rel_path`, `size`, `mtime`, mode bits, symlink flag, `sha256` (streamed in 1 MiB chunks), readability, `media_type`, `zone`, `role`, text-extraction summary and `anomalies`.

Zones: `main`, `recovery` (path contains trash/recycle/quarantine/回收站/垃圾箱/已删除/隔离), `backup` (backup/备份/旧版 folder names).

Anomalies: `empty_file`, `hidden_file`, `temp_file` (`~$...`, `*.tmp`, `*.swp`, `.DS_Store`, `Thumbs.db`, ...), `copy_marker`, `old_marker`, `long_filename` (>150 chars), `control_chars_in_name`, `deep_path` (>8 levels), `symlink`, `broken_symlink`, `unreadable`, `mode_no_read_bits`, `very_large_file` (>4 GiB).

Files with `empty_file`, `temp_file` or `hidden_file` are never grouped as research documents; they are recorded in the manifest with an explicit skip disposition.

Text extraction by type:

| Type | Extractor |
|---|---|
| txt/md/rst/log/yaml/toml/ini/code | byte-capped decode, encoding auto-detected (utf-8-sig, utf-8, gb18030, big5, shift_jis, latin-1) |
| csv/tsv/json/xml/html | decode (+ HTML tag stripping) and tabular parsing for catalog/index detection |
| docx | ZIP + `word/document.xml` (`w:p`/`w:t`) |
| pptx | ZIP + `ppt/slides/slideN.xml` (`a:t`) |
| xlsx | ZIP + `xl/sharedStrings.xml` + first worksheet -> rows of dicts |
| pdf | `pypdf` -> `PyPDF2` -> `pdfminer.six` -> `pymupdf`/`fitz` -> `pdfplumber` -> `pdftotext`/`pdftext` -> `mutool`, whichever is available; otherwise honest error |
| images | optional OCR via `tesseract` (eng + chi_sim when installed, 12 MB cap); otherwise inventoried + honest error |
| archives / legacy binary | no text; archives list zip members; honest `text.error` |

Text extraction is capped (2 MB) and never blocks hashing or placement.

## 4. Catalogs, indexes and notes

**Catalog** = csv/tsv/xlsx/json/yaml or Markdown pipe table whose rows have a path/name column plus at least one metadata column (`doc_id`, `title`, `author(s)`, `year`, `version`, `project`, `tags`, `doi`, `doc_type`) - or a hash column with a catalog-like filename. Catalog `notes` cells are parsed for supersedes / latest / obsolete / alias statements with the row's file as the owner. Catalog columns are normalised through the field-synonym table (`templates/field_dictionary.json`). Rows are matched to files by SHA-256 (if present), then path/rel_path, then filename, then stem, then normalised-stem prefix (this catches files moved to `trash/` whose name gained a suffix).

**Index** = csv/tsv/xlsx/json/jsonl/yaml or Markdown pipe-table rows with a path/name column plus integrity columns (`sha256`/`hash`/`checksum`/`md5`/`size`/`status`). Index detection runs *before* document grouping so index files are never ingested as documents.

**Administrative / version notes** = files matched by name (`version_notes`, `admin_note`, `change_log`, `readme`, `memo`, `errata`, `handover`, `版本说明`, `变更记录`, `交接说明`, ...), files declared in `case.json`, or small text files (<30 KB) that contain a relation keyword and reference at least two known files.

Note parsing (line -> clause level):

- `SUPERSEDE_FWD`: `X supersedes/replaces/obsoletes Y`, `X 取代/替代 Y` -> `X` newer, `Y` older.
- `SUPERSEDE_BWD`: `X was superseded/replaced by Y`, `X 被 Y 取代` -> `Y` newer, `X` older.
- `ALIAS`: `X is an exact duplicate/copy/alias of Y`, `X 与 Y 内容相同/是副本` -> union.
- `LATEST` (single reference in a clause): marks `is_latest = true`.
- `OBSOLETE` (single reference): marks `status = obsolete` and `is_latest = false`.
- `VERSION_TOKEN_IN_NOTE`: assigns a version label/number to the first reference.

Every relation/flag stores `{source_file, line, quote}`. References are matched against basenames, paths, stems, version-stripped stems, doc_ids and titles, longest alias first.

## 5. Identity, duplicates, aliases and version chains

Union-find links files when any of these hold:

1. identical SHA-256 (exact duplicate);
2. same explicit `doc_id`;
3. admin note / catalog alias or supersedes relation;
4. same normalised stem after stripping version/copy/status markers (`v1`, `rev2`, `final`, `draft`, `(1)`, `copy`, `副本`, `备份`, `旧版`, ...) and compatible type/size;
5. high text similarity: `max(shingle Jaccard, SequenceMatcher ratio) >= 0.86` for texts >= 250 chars, `>= 0.93` for shorter texts (length ratio <= 4).

Each component is one **logical document**:

- Content instances = distinct SHA-256 values inside the component.
- Exact duplicates become `aliases` of the canonical content instance; only one copy is placed.
- Version order:
  1. explicit `supersedes` relations (topological sort; cycles -> conflict + heuristic fallback);
  2. obsolete/deprecated status sorts before active versions;
  3. version label/number (`v1 < v2 < v10`, trailing numeric sequences `report_1/2/10`, `draft < revised < new < final`);
  4. document date/year (including dates embedded in filenames);
  5. filesystem mtime (flagged `order_uncertain` with an uncertainty record).
- `latest` = explicit `is_latest` flag (non-obsolete preferred) > sink of the supersedes DAG > last non-obsolete version > heuristic last version. `latest_version.evidence` records which rule was used.
- Diffs between consecutive versions: added/removed lines, unified diff excerpt (bounded 80 lines), similarity, character counts, size delta, `content_identical_after_whitespace_normalization`.

## 6. Directory template and naming

Templates are plain strings with `{placeholder}` substitution. Unknown placeholders are removed; empty path segments are dropped; path separators are normalised to `/` and re-joined with the OS separator on write.

Default: `directory_template = "{doc_type}/{year}"`, `filename_template = "{safe_stem}{version_suffix}{ext}"`.

Placeholders: `doc_id`, `project`, `project_id`, `year`, `doc_type`, `version_label`, `safe_stem`, `stem`, `ext`, `media_type`, `document_id`, `sha8`.

Rules:

- Values are sanitised with `safe_filename`/`safe_dirname` (Unicode NFC, illegal characters `\ / : * ? " < > |` and control chars replaced with `_`, trailing dots/spaces removed, length bounded).
- Missing metadata falls back to `fallbacks` (default `unassigned`, `undated`, `general`) and is visible in the tree, never silently hidden.
- `version_suffix` is `__<version_label>` when a label exists (e.g. `__v2`), otherwise empty for single-version docs and `__orderNN` for unlabelled multi-version docs.
- Collisions: if two different content instances map to the same destination, a deterministic `__<sha8>` suffix is appended and a conflict is recorded. Existing files are never overwritten.
- Exact duplicates are placed once; alias source paths are recorded in the manifest and `duplicates.json`.
- `mode = "move"` moves instead of copying and writes `rollback.json`.
- After each copy the destination is re-hashed; a mismatch is recorded as an error and the file is not reported as placed.

## 7. Index rebuild and recovery

`rebuild_index` compares each original index entry against **main-zone** files only:

- SHA-256 match to a main file (preferring the exact basename then non-copy files) -> `ok` (with a note if the name differs);
- path/name/stem/doc_id match with a different hash -> `hash_mismatch`; different size -> `size_mismatch`;
- no match -> `missing` (with a note if the expected content exists in a recovery zone);
- main files not referenced by any entry -> `extra`.

`resolve_recovery` scans recovery/backup-zone files:

1. expected-hash match to a `missing`/`hash_mismatch` entry -> **restore** (verified);
2. hash match to an existing main file -> ignore as redundant duplicate;
3. name match to a missing entry with a different hash -> **quarantine** (conflict);
4. name match to a missing entry without an expected hash -> restore unverified + uncertainty;
5. name match to a main file with different content -> report only (possible version);
6. otherwise -> unmatched (report only, not placed).

When the expected content of a mismatched entry is recovered, the local copy with the wrong hash is quarantined and not placed. Unrecoverable entries become `recovery.unresolved_missing` and `issues.errors`, which keep `status = partial`.

The authoritative rebuilt index (`rebuilt_index.json`, `index.rebuilt`) lists what is actually in the organized library with `in_original_index` and `original_entry_status`.

## 8. Search and Q&A

`search_index.json` stores a compact BM25 index: Unicode-aware tokenizer (Latin words + CJK bigrams and full runs), stopword filtering, title boost, document lengths and 6 KB previews. Query syntax supports field filters: `author:li year>=2024 type:pdf tag:srm project:Raman-X doc_id:RX-AN-002` plus free text.

Question detection looks for `questions`, `queries`, `searches`, `search_tasks`, `asks`, `faq`, `questions_to_answer`, ... anywhere in `case.json`, falling back to numbered lists under question-like headings in `task.md`. Extra questions can be added in `config.questions`.

Question types: `latest`, `versions`, `supersede`, `duplicate`, `count`, `missing`, `hash`, `author`, `author_year`, `year`, `obsolete`, `diff`, `mention`, `lookup`. Each answer carries `answer`, `answer_value`, `status`, `confidence`, `method`, `needs_agent_synthesis`, `evidence[]` and `notes[]`.

- Structured questions are answered deterministically from the version chains, duplicate groups, index comparisons, recovery log and metadata provenance.
- `mention` questions ("which documents mention X") scan full text, titles, metadata, file paths and doc ids, selecting the most specific query terms by document frequency.
- `diff` and open-ended `lookup` questions return ranked evidence and set `needs_agent_synthesis: true`; the agent must write the final prose from that evidence with `set-answer`.

## 9. Archive

`archive/research_archive_<case_id>.zip` is a deterministic ZIP (sorted members, UTC timestamps from source mtimes, deflate). It contains everything under the output directory except the archive directory itself (library files, manifests, metadata, versions, duplicates, queries, recovery log, indexes, operations, result.json snapshot).

Alongside it:

- `checksums.sha256` - `sha256sum`-compatible list of every archive member;
- `archive_manifest.json` - archive hash/size, per-member sha256/size/mtime/source, retention, access scope, verification result and a note that the archived `result.json` predates the archive hash.

The archive is re-opened and every member re-hashed (`verify_archive`), and `checksums.sha256` is verified against the ZIP (`verify_checksums_file`).

## 10. Verification (`rsm.py verify`)

Checks performed:

1. contract fields present and non-null; `case_id` matches the case; `status` valid;
2. honesty: `status = complete` is rejected if `issues.errors`, unresolved contract fields, unanswered/synthesis-pending questions, unresolved missing entries, unreadable inputs or archive failure exist;
3. library integrity: every `placed`/`restored` manifest file exists and its SHA-256 matches the manifest; no unexpected files in `library/`;
4. input coverage: every file in `inventory.json` appears in the manifest;
5. version chains: contiguous order numbers, exactly one latest version per chain, uncertainty recorded when `order_uncertain`;
6. duplicates: group count >= 2 and all members share the group hash;
7. questions: all answered, no pending synthesis, evidence present (warning if missing);
8. archive: ZIP members match the archive manifest, `checksums.sha256` verifies, archive hash equals `result.archive.archive_sha256`;
9. honesty fields present: `status_detail`, `sources`, `uncertainties`, `changes`.

Exit code 0 only when there are no failures.

## 11. Adapting to a new case - checklist

- [ ] Read `case.json` + `task.md`; note the exact `output_contract` and directory convention.
- [ ] Run `autoplan`; confirm `input_roots` include every material directory.
- [ ] If `task.md` states a convention or retention/access rule, set it in `config.json`.
- [ ] Run `run`; inspect `library.tree_text` against the stated convention.
- [ ] Check `manifest` dispositions: no unexpected `supporting` for real documents, no silent skips.
- [ ] Answer every `needs_agent_synthesis` question from evidence with `set-answer`.
- [ ] Fill every `_contract.unresolved_fields` entry with `set-field`.
- [ ] Run `verify` until `ok: true`; keep `status` honest.