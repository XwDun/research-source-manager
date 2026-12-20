# Output Schema

All outputs are written under the `--out` directory (default `/app/output`).

## 1. Files

| File | Content |
|---|---|
| `result.json` | canonical structured result (see below) |
| `manifest.json` | list of per-input-file records with disposition |
| `metadata.json` | list of per-document metadata records with provenance |
| `duplicates.json` | `{groups, stats}` - exact-duplicate SHA-256 groups |
| `versions.json` | `{chains, relations, diffs, stats}` |
| `queries.json` | list of question answers with evidence |
| `recovery_log.json` | `{recovered, quarantined, unmatched, ignored_duplicates, unresolved_missing, recovery_dirs}` |
| `index.json` | `{sources, summary, comparisons, extras, rebuilt}` |
| `rebuilt_index.json` | authoritative index of the organized library |
| `operations.json` / `operations.jsonl` | ordered operation log |
| `search_index.json` | compact BM25 index with previews |
| `REPORT.md` | human-readable run report |
| `rollback.json` | only in `move` mode: how to undo each move |
| `library_manifest.json` | same manifest under an explicit library-scoped name |
| `TREE.txt` | ASCII directory tree of the organized library |
| `library/` | **only** the organized documents (hash-verified); bookkeeping files live at the output root |
| `quarantine/` | copies of suspect files (originals untouched) |
| `archive/research_archive_<case_id>.zip` | deterministic archive package |
| `archive/checksums.sha256` | `sha256sum`-compatible member checksums |
| `archive/archive_manifest.json` | archive metadata, per-member hashes, retention/access, verification |
| `_audit.json` | run audit data (inventory stats, config, contract, questions) |

## 2. `result.json` top-level fields

| Field | Type | Description |
|---|---|---|
| `case_id` | string | case identifier (echoed from `case.json`, required) |
| `schema_version` | string | `rsm-result/1.0` |
| `skill` | object | `{name, version}` |
| `generated_at` | string | UTC ISO-8601 |
| `status` | string | `complete` \| `partial` \| `failed` |
| `status_detail` | string | human explanation of the status |
| `inputs` | object | roots, file_count, total_bytes, by_media, by_role, empty_dirs |
| `library` | object | root, template, filename_template, tree (list), tree_text, file_count, total_bytes |
| `manifest` | list | one record per **input file** (see 2.1) |
| `files` | list | one record per **placed file** (organized path, hash, doc_id, version_label, is_latest, copy_verified, recovered_from, alias_source_paths) |
| `metadata` | list | one record per **logical document** (fields, provenance, conflicts, instances, files) |
| `duplicates` | object | `{groups, stats}` |
| `aliases` | list | alias records `{alias_path, canonical_path, sha256, relation, evidence}` |
| `versions` | object | `{chains, relations, diffs, stats}` (see 2.2) |
| `recovery` | object | `{recovered, quarantined, unmatched, ignored_duplicates, unresolved_missing, recovery_dirs}` |
| `index` | object | `{sources, summary, comparisons, extras, rebuilt, built_at}` |
| `queries` | list | answers with evidence (see 2.3) |
| `archive` | object | `{enabled, status, archive_path, archive_rel_path, archive_sha256, archive_bytes, checksums_path, manifest_path, entry_count, total_uncompressed_bytes, retention, access_scope, verification}` |
| `operations` | list | ordered `{seq, ts, op, src, dst, sha256_src, sha256_dst, status, verified, detail}` |
| `issues` | object | `{errors, conflicts, warnings, skipped}` |
| `uncertainties` | list | explicit uncertainty records |
| `sources` | list | one entry per input file (path, sha256, size, media_type, role, zone, readable) |
| `changes` | list | change records (place, recover, quarantine, index rebuild) with hashes |
| `stats` | object | counts and metadata fill rates |
| `summary` | string | one-line summary |
| `_contract` | object | `{source, used_default, result_path, required_fields, already_present, auto_bound, unresolved_fields, notes}` |

### 2.1 Manifest record

```json
{
  "file_id": "f006",
  "source_path": "/input/library/Raman-X/raman_report_v2.md",
  "source_rel_path": "Raman-X/raman_report_v2.md",
  "sha256": "7c35e2ce...",
  "hash_verified": true,
  "size": 902,
  "mtime": "2024-05-12T00:00:00Z",
  "mode": "0o644",
  "is_symlink": false,
  "readable": true,
  "media_type": "markdown",
  "role": "document",
  "zone": "main",
  "anomalies": [],
  "doc_id": "raman_report",
  "version_label": "v2",
  "is_latest": true,
  "disposition": "placed",
  "organized_path": "/app/output/library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md",
  "organized_rel_path": "library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md",
  "duplicate_of": null,
  "recovered_from": null,
  "quarantine_path": null,
  "reason": "copied to library and sha256 verified",
  "metadata": {"title": "...", "authors": ["..."], "year": 2024, "...": "..."}
}
```

Dispositions: `placed`, `restored`, `duplicate_alias`, `supporting`, `quarantined`, `unmatched_recovery`, `ignored_duplicate_recovery`, `recovery_unplaced`, `skipped_unreadable`, `skipped_empty_file`, `skipped_temp_or_hidden`.

### 2.2 Version chain

```json
{
  "doc_id": "raman_report",
  "title": "Raman Spectroscopy Analysis Report",
  "version_count": 2,
  "versions": [
    {"order": 1, "content_id": "c-8c266329d297", "sha256": "...", "size": 723,
     "rel_path": "Raman-X/raman_report_v1.md",
     "organized_rel_path": "library/Raman-X/2023/report/Raman Spectroscopy Analysis Report.md",
     "version_label": "v1", "version_number": 1.0, "date": "2023-11-20", "year": 2023,
     "status": "obsolete", "is_latest": false,
     "supersedes": null, "superseded_by": "c-7c35e2ce0de1",
     "alias_paths": [], "alias_file_ids": ["f004"]},
    {"order": 2, "content_id": "c-7c35e2ce0de1", "sha256": "...", "size": 902,
     "rel_path": "Raman-X/raman_report_v2.md",
     "organized_rel_path": "library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md",
     "version_label": "v2", "version_number": 2.0, "date": "2024-05-12", "year": 2024,
     "status": "active", "is_latest": true,
     "supersedes": "c-8c266329d297", "superseded_by": null,
     "alias_paths": ["Raman-X/raman_report_v2 - Copy.md", "Raman-X/raman_report_v2_copy.md"],
     "alias_file_ids": ["f006", "f005", "f007"]}
  ],
  "latest_version": {"content_id": "c-7c35e2ce0de1", "sha256": "...", "rel_path": "...", "organized_rel_path": "...", "version_label": "v2", "evidence": "explicit_is_latest_flag"},
  "order_evidence": [{"older": "c-8c266329d297", "newer": "c-7c35e2ce0de1", "relation": "supersedes", "evidence": {"source_file": "admin/version_notes.md", "line": 3, "quote": "..."}, "method": "admin_note"}],
  "order_basis": ["explicit_supersedes_relations", "version_label:v1<v2"],
  "order_uncertain": false,
  "obsolete_version_ids": ["c-8c266329d297"],
  "files": ["f004", "f005", "f006", "f007"]
}
```

`diffs[]` entries: `{doc_id, from_content_id, to_content_id, from_version_label, to_version_label, from_sha256, to_sha256, size_delta, diff_type, lines_added, lines_removed, similarity, diff_lines, diff_truncated, chars_older, chars_newer, content_identical_after_whitespace_normalization, changed, note}`.

### 2.3 Query answer

```json
{
  "question_id": "Q1",
  "question": "Which version of the report is the latest?",
  "question_type": "latest",
  "status": "answered",
  "answer": "raman_report -> library/.../Raman Spectroscopy Analysis Report.md (v2, latest)",
  "answer_value": {"doc_id": "raman_report", "latest": {"sha256": "...", "version_label": "v2"}},
  "confidence": "high",
  "method": "deterministic",
  "needs_agent_synthesis": false,
  "evidence": [
    {"doc_id": "raman_report", "path": "...", "rel_path": "...", "sha256": "...",
     "version_label": "v2", "snippet": "version chain: v1(8c266329), v2(7c35e2ce)",
     "locator": "version_chain:raman_report", "source": "versions"}
  ],
  "notes": []
}
```

`status`: `answered` | `partial` | `unresolved`. Every question type is answered deterministically when evidence exists (including an extractive `diff` answer and a BM25 top-hit draft). `needs_agent_synthesis: true` marks an inherently open-ended question whose draft the agent may refine with `set-answer`; `verify` reports it as a warning, not a failure.

Question types produced by the planner: `latest`, `versions`, `supersede`, `duplicate`, `count` (plus per-project / per-year / per-author / per-doc_type breakdowns), `missing`, `hash`, `author`, `author_year`, `year`, `obsolete`, `diff`, `mention`, `filter_list`, `metadata_missing`, `find_path`, `summarize`, `lookup`.

## 3. Status semantics

- `complete`: every input file is accounted for with a disposition, every placed copy is hash-verified, no `issues.errors`, no unresolved contract fields, all questions answered without pending synthesis, no unresolved missing entries, archive verified.
- `partial`: any of the above is not satisfied. `status_detail` lists the blocking reasons; `issues` and `uncertainties` give details. A partial result is a valid, honest deliverable.
- `failed`: the pipeline could not run (e.g. unreadable `case.json` / fatal I/O error).

## 4. Output contract binding

`extract_contract` looks in `case.json` (recursively) for `output_contract`, `outputContract`, `result_contract`, `expected_output`, `deliverables`, `required_outputs`, `required_fields`, `result_schema`, `output_schema`, `output_fields`, `output_spec`, ... and in `task.md` for fenced contract blocks or field lists under a contract heading. It accepts JSON-schema style (`required` + `properties`), dicts with `required_fields`/`fields`/`outputs`, lists of strings, or lists of `{name|field|key, ...}` objects.

Binding rules (`contract.bind_result`):

1. if the required field already exists in `result.json`, keep it;
2. otherwise map by exact alias (`case_id`, `status`, `manifest`, `metadata`, `duplicates`, `versions`, `queries`, `recovery`, `index`, `operations`, `issues`, `uncertainties`, `sources`, `changes`, `archive`, `stats`, `summary`, `library`, `inputs`, ...) or by substring rules (`recover*` -> `recovery`, `*version*` -> `versions`, `*quer*`/`*answer*` -> `queries`, `*duplicat*` -> `duplicates`, ...);
3. fields that cannot be mapped are set to `null`, listed in `_contract.unresolved_fields`, and force `status = partial` until the agent fills them with `set-field`.

If no contract is declared, a default contract with the standard fields is used (`_contract.used_default = true`).