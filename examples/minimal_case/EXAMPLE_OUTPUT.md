# Illustrative Example Output - Synthetic Fixture (EXAMPLE ONLY)

> **This file is an illustrative example produced by running the `rsm` skill (v1.1.0) on the synthetic
> fixture in this folder. It is NOT an official case result and contains no real research data.**

Commands used: `rsm.py autoplan` -> `rsm.py run` -> `rsm.py verify` (no manual edits needed).

## Run status

```json
{
  "case_id": "example-9doc-library-001",
  "status": "partial",
  "status_detail": "PARTIAL: 1 error(s): index_entry_missing | 2 unresolved missing index entries"
}
```

`rsm.py verify` result (exit code 0):

```json
{
  "ok": true,
  "failures": [],
  "warnings": []
}
```

The synthetic fixture intentionally contains an unrecoverable index entry (`missing_report.md`) and a hash
mismatch with no matching recovery copy (`analysis_summary.txt`), so the honest status is `partial` even though
verification passes.

## Organized library tree (only documents inside `library/`)

```text
library/
`-- Raman-X/
    |-- 2023/
    |   |-- analysis/
    |   |   `-- Analysis Summary and Peak Fitting.txt
    |   |-- protocol/
    |   |   `-- Thin-film Sample Preparation Protocol.md
    |   `-- report/
    |       `-- Raman Spectroscopy Analysis Report.md
    `-- 2024/
        |-- data/
        |   `-- Raw Raman Spectra 2024.csv
        |-- figure/
        |   `-- Figure Captions for Raman-X Report.txt
        |-- notebook/
        |   `-- 实验记录 Lab Notebook Excerpt.md
        `-- report/
            `-- Raman Spectroscopy Analysis Report.md
```

Output root also contains `TREE.txt`, `library_manifest.json`, `manifest.json`, `metadata.json`, `versions.json`,
`duplicates.json`, `queries.json`, `recovery_log.json`, `index.json`, `rebuilt_index.json`, `operations.jsonl`,
`search_index.json`, `REPORT.md`, `quarantine/` and `archive/`.

## Stats

```json
{
  "input_files": 12,
  "input_bytes": 8068,
  "unique_contents": 10,
  "documents": 6,
  "total_versions": 7,
  "versioned_docs": 1,
  "duplicate_groups": 1,
  "duplicate_alias_files": 2,
  "duplicate_bytes_saved": 1804,
  "recovered": 1,
  "quarantined": 0,
  "unmatched_recovery": 0,
  "unresolved_missing": 2,
  "metadata_fill": {
    "title": {
      "filled": 6,
      "total": 6,
      "rate": 1.0
    },
    "authors": {
      "filled": 6,
      "total": 6,
      "rate": 1.0
    },
    "year": {
      "filled": 6,
      "total": 6,
      "rate": 1.0
    },
    "project": {
      "filled": 6,
      "total": 6,
      "rate": 1.0
    },
    "project_id": {
      "filled": 6,
      "total": 6,
      "rate": 1.0
    },
    "doc_id": {
      "filled": 1,
      "total": 6,
      "rate": 0.167
    },
    "version_label": {
      "filled": 6,
      "total": 6,
      "rate": 1.0
    },
    "tags": {
      "filled": 5,
      "total": 6,
      "rate": 0.833
    },
    "doi": {
      "filled": 2,
      "total": 6,
      "rate": 0.333
    }
  },
  "questions_total": 8,
  "questions_unanswered": 0,
  "placed_files": 7,
  "placed_bytes": 3563,
  "questions_pending_review": 0,
  "operations": 22
}
```

## Duplicates (content SHA-256)

- sha256 `7c35e2ce0de102983397e4ff30213a2c8334bbf341c030cae6ad9c7dbd379b4c` (3 identical copies): Raman-X/raman_report_v2.md, Raman-X/raman_report_v2 - Copy.md, Raman-X/raman_report_v2_copy.md

## Version chains

- **RX-AN-002** - 1 version(s), latest: `library/Raman-X/2023/analysis/Analysis Summary and Peak Fitting.txt` (evidence: `single_version`, order_uncertain=False)
  - 1. v1.0 sha256=`b12f4ca9a6022e5d` organized=`library/Raman-X/2023/analysis/Analysis Summary and Peak Fitting.txt` **latest**
- **raman_report** - 2 version(s), latest: `library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md` (evidence: `explicit_is_latest_flag`, order_uncertain=False)
  - 1. v1 sha256=`8c266329d2975292` organized=`library/Raman-X/2023/report/Raman Spectroscopy Analysis Report.md` (obsolete)
  - 2. v2 sha256=`7c35e2ce0de10298` organized=`library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md` **latest**
- **sample_prep_protocol** - 1 version(s), latest: `library/Raman-X/2023/protocol/Thin-film Sample Preparation Protocol.md` (evidence: `explicit_is_latest_flag`, order_uncertain=False)
  - 1. v1 sha256=`99e75072a4b9316e` organized=`library/Raman-X/2023/protocol/Thin-film Sample Preparation Protocol.md` **latest**
- **图注_figurecaptions** - 1 version(s), latest: `library/Raman-X/2024/figure/Figure Captions for Raman-X Report.txt` (evidence: `single_version`, order_uncertain=False)
  - 1. v1 sha256=`6c833e0618522206` organized=`library/Raman-X/2024/figure/Figure Captions for Raman-X Report.txt` **latest**
- **实验记录_labnotebook最终** - 1 version(s), latest: `library/Raman-X/2024/notebook/实验记录 Lab Notebook Excerpt.md` (evidence: `single_version`, order_uncertain=False)
  - 1. final sha256=`68ca85a6ba8012a9` organized=`library/Raman-X/2024/notebook/实验记录 Lab Notebook Excerpt.md` **latest**
- **raw_spectra_2024_trashed** - 1 version(s), latest: `library/Raman-X/2024/data/Raw Raman Spectra 2024.csv` (evidence: `single_version`, order_uncertain=False)
  - 1. v1 sha256=`0e38079248645f87` organized=`library/Raman-X/2024/data/Raw Raman Spectra 2024.csv` **latest**

## Index comparison and recovery

```json
{
  "source_files": [
    "f002"
  ],
  "entries_total": 6,
  "ok": 3,
  "hash_mismatch": 1,
  "size_mismatch": 0,
  "missing": 2,
  "extra": 5,
  "rebuilt_entries": 7
}
```

- e001 `Raman-X/raman_report_v1.md` -> **ok**
- e002 `Raman-X/raman_report_v2.md` -> **ok**
- e003 `Raman-X/raw_spectra_2024.csv` -> **missing** (expected content found only in recovery location raw_spectra_2024_trashed.csv; pending restore)
- e004 `Raman-X/analysis_summary.txt` -> **hash_mismatch** (expected sha256 e71e2dc078ba3f5d but found b12f4ca9a6022e5d)
- e005 `Raman-X/missing_report.md` -> **missing** (no matching file in the main library)
- e006 `Raman-X/sample_prep_protocol.md` -> **ok**

Recovered:
- from `raw_spectra_2024_trashed.csv` (sha256 `0e38079248645f87`) -> placed after verification (verified)

Unresolved missing:
- e004 (`Raman-X/analysis_summary.txt`, status=hash_mismatch)
- e005 (`Raman-X/missing_report.md`, status=missing)

## Metadata with provenance (excerpt: report)

```json
{
  "doc_id": "raman_report",
  "fields": {
    "authors": [
      "Li Wei",
      "Zhang Min"
    ],
    "date": "2024-05-12",
    "doc_type": "report",
    "doi": "10.5555/example.rx.2024.002",
    "is_latest": true,
    "language": "en",
    "notes": "revised edition",
    "project": "Raman-X",
    "project_id": "RX-2023-014",
    "status": "active",
    "tags": [
      "raman",
      "spectroscopy",
      "thin-film"
    ],
    "title": "Raman Spectroscopy Analysis Report",
    "version_label": "v2",
    "version_number": 2.0,
    "year": 2024
  },
  "provenance": {
    "authors": {
      "source": "metadata_catalog.csv",
      "locator": "row 2 (metadata_catalog.csv)",
      "method": "catalog",
      "confidence": "high"
    },
    "date": {
      "source": "raman_report_v2.md",
      "locator": "front_matter.date",
      "method": "front_matter",
      "confidence": "high"
    },
    "doc_type": {
      "source": "metadata_catalog.csv",
      "locator": "row 2 (metadata_catalog.csv)",
      "method": "catalog",
      "confidence": "high"
    },
    "doi": {
      "source": "metadata_catalog.csv",
      "locator": "row 2 (metadata_catalog.csv)",
      "method": "catalog",
      "confidence": "high"
    },
    "is_latest": {
      "source": "derived",
      "locator": "versions.latest",
      "method": "derived_from_version_chain",
      "confidence": "high"
    },
    "language": {
      "source": "raman_report_v2.md",
      "locator": "char 0-4000",
      "method": "language_heuristic",
      "confidence": "medium"
    },
    "notes": {
      "source": "metadata_catalog.csv",
      "locator": "row 2 (metadata_catalog.csv)",
      "method": "catalog",
      "confidence": "high"
    },
    "project": {
      "source": "metadata_catalog.csv",
      "locator": "row 2 (metadata_catalog.csv)",
      "method": "catalog",
      "confidence": "high"
    },
    "project_id": {
      "source": "metadata_catalog.csv",
      "locator": "row 2 (metadata_catalog.csv)",
      "method": "catalog",
      "confidence": "high"
    },
    "status": {
      "source": "derived",
      "locator": "versions.latest",
      "method": "derived_from_version_chain",
      "confidence": "high"
    },
    "tags": {
      "source": "metadata_catalog.csv",
      "locator": "row 2 (metadata_catalog.csv)",
      "method": "merged_tags:catalog",
      "confidence": "high"
    },
    "title": {
      "source": "metadata_catalog.csv",
      "locator": "row 2 (metadata_catalog.csv)",
      "method": "catalog",
      "confidence": "high"
    },
    "version_label": {
      "source": "ver
```

Recorded metadata conflicts (`issues.conflicts`):

- `year` (Raman-X/analysis_summary.txt): chosen `2023` from `metadata_catalog.csv`; candidates: [{"value": 2024, "source": "analysis_summary.txt", "method": "line_regex:year"}, {"value": 2023, "source": "metadata_catalog.csv", "method": "catalog"}]
- `index_integrity_mismatch` (e004): chosen `flagged; local file kept and marked unverified against the index` from `-`; candidates: "b12f4ca9a6022e5dfd47e2bce9944b43315c1388b0b6887c93c7a2acb288451a"

## Questions and evidence-backed answers (all deterministic, no manual edits)

### Q1 - Which version of the Raman Spectroscopy Analysis Report is the latest and should be cited?
- type: `latest`, status: `answered`, confidence: `high`, needs_agent_synthesis: `False`, method: `deterministic`
- answer: raman_report -> library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md (v2, latest)
  - evidence: `library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md` | `version_chain:raman_report` | version chain: v1(8c266329), v2(7c35e2ce)
  - evidence: `library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md` | `versions[2]` | marked as latest version

### Q2 - Which files are exact duplicates (identical content) of raman_report_v2.md?
- type: `duplicate`, status: `answered`, confidence: `high`, needs_agent_synthesis: `False`, method: `deterministic`
- answer: library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md (sha256 7c35e2ce0de1) is byte-identical to source copies: Raman-X/raman_report_v2 - Copy.md, Raman-X/raman_report_v2_copy.md — they map to the same organized file
  - evidence: `library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md` | `sha256 group 7c35e2ce0de1` | identical source copies: Raman-X/raman_report_v2 - Copy.md, Raman-X/raman_report_v2_copy.md

### Q3 - Who are the authors of the Raman Spectroscopy Analysis Report and in which year was the latest version produced?
- type: `author_year`, status: `answered`, confidence: `high`, needs_agent_synthesis: `False`, method: `deterministic`
- answer: raman_report authors: ['Li Wei', 'Zhang Min']; raman_report year: 2024
  - evidence: `metadata_catalog.csv` | `row 2 (metadata_catalog.csv)` | authors = ['Li Wei', 'Zhang Min']
  - evidence: `metadata_catalog.csv` | `row 2 (metadata_catalog.csv)` | year = 2024

### Q4 - What is the SHA-256 hash of raw_spectra_2024.csv?
- type: `hash`, status: `answered`, confidence: `high`, needs_agent_synthesis: `False`, method: `deterministic`
- answer: library/Raman-X/2024/data/Raw Raman Spectra 2024.csv: 0e38079248645f8765cb9e1cde59565d81f79ea9e4d8a9a6254ff7d08d909fc2
  - evidence: `library/Raman-X/2024/data/Raw Raman Spectra 2024.csv` | `manifest` | sha256 of library/Raman-X/2024/data/Raw Raman Spectra 2024.csv

### Q5 - Which documents mention calibration standard SRM-2244?
- type: `mention`, status: `answered`, confidence: `high`, needs_agent_synthesis: `False`, method: `deterministic_full_text_scan`
- answer: Documents matching the query terms (4): library/Raman-X/2023/analysis/Analysis Summary and Peak Fitting.txt [calibration, standard, SRM-2244]; library/Raman-X/2023/report/Raman Spectroscopy Analysis Report.md [calibration, standard, SRM-2244]; library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md [calibration, standard, SRM-2244]; library/Raman-X/2024/notebook/实验记录 Lab Notebook Excerpt.md [SRM-2244]
  - evidence: `library/Raman-X/2023/analysis/Analysis Summary and Peak Fitting.txt` | `line 10, chars 228-239` | ...N-002 Doc Type: analysis Version: v1.0 Keywords: peak fitting, Lorentzian, calibration, SRM-2244 DOI: 10.5555/example.rx.2024.007 Summary
  - evidence: `library/Raman-X/2023/report/Raman Spectroscopy Analysis Report.md` | `line 19, chars 391-402` | ...Raman spectra of the thin-film samples RX-A to RX-D using a 532 nm laser. Calibration standard SRM-2244 was used for wavenumber calibrati

### Q6 - Which index entries are missing or have a hash mismatch, and were they recovered?
- type: `missing`, status: `answered`, confidence: `high`, needs_agent_synthesis: `False`, method: `deterministic`
- answer: Index entries needing attention (3): e003 (Raman-X/raw_spectra_2024.csv): recovered from raw_spectra_2024_trashed.csv (verified); e004 (Raman-X/analysis_summary.txt): unresolved_hash_mismatch; e005 (Raman-X/missing_report.md): unresolved_missing
  - evidence: `-` | `index.comparisons` | [{"entry_id": "e003", "expected_path": "Raman-X/raw_spectra_2024.csv", "expected_sha256": "0e38079248645f8765cb9e1cde59565d81f79ea9e4d8a9a62

### Q7 - What changed between version 1 and version 2 of the Raman report?
- type: `diff`, status: `answered`, confidence: `medium`, needs_agent_synthesis: `False`, method: `diff_extractive`
- answer: v1 -> v2: +16/-11 lines, similarity 0.740, size delta +179 bytes. Added/updated (extract): year: 2024 | date: 2024-05-12 | version: v2 | doi: 10.5555/example.rx.2024.002 | # Raman Spectroscopy Analysis Report (v2). Removed/replaced (extract): year: 2023 | date: 2023-11-20 | version: v1 | doi: 10.5555/example.rx.2023.001 | # Raman Spectroscopy Analysis Report (v1)
  - evidence: `-` | `diff 8c266329->7c35e2ce` | --- older | +++ newer | @@ -3,4 +3,4 @@ |  authors: [Li Wei, Zhang Min] | -year: 2023 | -date: 2023-11-20 | +year: 2024 | +date: 2024-05-12 

### Q8 - How many logical documents are in this library?
- type: `count`, status: `answered`, confidence: `high`, needs_agent_synthesis: `False`, method: `deterministic`
- answer: logical documents: 6 (breakdown: {"input_files": 12, "unique_contents": 10, "logical_documents": 6, "total_versions": 7, "duplicate_alias_files": 2, "placed_files": 7})
  - evidence: `-` | `result.stats` | stats: logical documents = 6

## Archive

```json
{
  "archive_rel_path": "archive/research_archive_example-9doc-library-001.zip",
  "archive_sha256": "68d58eed3cff0faf4e019cfc217df906eeda6b3c07e7faab9f94bdd7566b5fdb",
  "archive_bytes": 47146,
  "entry_count": 21,
  "retention": "5 years after project close (example)",
  "access_scope": "internal team (example)",
  "verification": {
    "verified": true,
    "method": "sha256_rehash_of_zip_members",
    "checked_at": "2026-12-17T04:42:07Z",
    "entries_checked": 21,
    "mismatches": [],
    "errors": []
  }
}
```

## Notes

- `rsm.py verify` returned `ok: true` immediately after `run` (exit code 0); the status stays `partial` because the fixture genuinely has unresolved missing entries.
- Operations log entries: 22 (see `result.json` -> `operations` or `operations.jsonl`).
- Example only: produced from `examples/minimal_case/` inside the skill package with rsm v1.1.0.
