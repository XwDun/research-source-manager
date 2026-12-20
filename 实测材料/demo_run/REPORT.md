# Research Source Manager - Run Report

- **case_id**: `example-9doc-library-001`
- **status**: `partial`
- **status_detail**: PARTIAL: 1 error(s): index_entry_missing | 2 unresolved missing index entries
- **generated_at**: 2026-12-17T04:42:07Z

## Summary

status=complete; documents=6; input_files=12; versions=7; duplicate_groups=1; recovered=1; quarantined=0; issues_errors=1; unanswered_questions=0

## Library tree

```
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

## Version chains

- **RX-AN-002** (1 version(s), latest: Raman-X/analysis_summary.txt, order_uncertain=False)
  - 1. v1.0 `Raman-X/analysis_summary.txt` sha256=b12f4ca9a6022e5d **latest**
- **raman_report** (2 version(s), latest: Raman-X/raman_report_v2.md, order_uncertain=False)
  - 1. v1 `Raman-X/raman_report_v1.md` sha256=8c266329d2975292 (obsolete)
  - 2. v2 `Raman-X/raman_report_v2.md` sha256=7c35e2ce0de10298 **latest**
- **sample_prep_protocol** (1 version(s), latest: Raman-X/sample_prep_protocol.md, order_uncertain=False)
  - 1. v1 `Raman-X/sample_prep_protocol.md` sha256=99e75072a4b9316e **latest**
- **图注_figurecaptions** (1 version(s), latest: Raman-X/图注_figure captions (v1).txt, order_uncertain=False)
  - 1. v1 `Raman-X/图注_figure captions (v1).txt` sha256=6c833e0618522206 **latest**
- **实验记录_labnotebook最终** (1 version(s), latest: Raman-X/实验记录_lab notebook [最终].md, order_uncertain=False)
  - 1. final `Raman-X/实验记录_lab notebook [最终].md` sha256=68ca85a6ba8012a9 **latest**
- **raw_spectra_2024_trashed** (1 version(s), latest: raw_spectra_2024_trashed.csv, order_uncertain=False)
  - 1. v1 `raw_spectra_2024_trashed.csv` sha256=0e38079248645f87 **latest**

## Duplicates

- sha256 `7c35e2ce0de10298` (3 copies): Raman-X/raman_report_v2.md, Raman-X/raman_report_v2 - Copy.md, Raman-X/raman_report_v2_copy.md

## Questions

- **Q1** [answered] Which version of the Raman Spectroscopy Analysis Report is the latest and should be cited?
  - answer: raman_report -> library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md (v2, latest)
  - confidence: high; needs_agent_synthesis=False
- **Q2** [answered] Which files are exact duplicates (identical content) of raman_report_v2.md?
  - answer: library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md (sha256 7c35e2ce0de1) is byte-identical to source copies: Raman-X/raman_report_v2 - Copy.md, Raman-X/raman_report_v2_copy.md — they map to the same organized file
  - confidence: high; needs_agent_synthesis=False
- **Q3** [answered] Who are the authors of the Raman Spectroscopy Analysis Report and in which year was the latest version produced?
  - answer: raman_report authors: ['Li Wei', 'Zhang Min']; raman_report year: 2024
  - confidence: high; needs_agent_synthesis=False
- **Q4** [answered] What is the SHA-256 hash of raw_spectra_2024.csv?
  - answer: library/Raman-X/2024/data/Raw Raman Spectra 2024.csv: 0e38079248645f8765cb9e1cde59565d81f79ea9e4d8a9a6254ff7d08d909fc2
  - confidence: high; needs_agent_synthesis=False
- **Q5** [answered] Which documents mention calibration standard SRM-2244?
  - answer: Documents matching the query terms (4): library/Raman-X/2023/analysis/Analysis Summary and Peak Fitting.txt [calibration, standard, SRM-2244]; library/Raman-X/2023/report/Raman Spectroscopy Analysis Report.md [calibration, standard, SRM-2244]; library/Raman-X/2024/report/Raman Spectroscopy Analysis Report.md [calibration, standard, SRM-2244]; library/Raman-X/2024/notebook/实验记录 Lab Notebook Excerpt.md [SRM-2244]
  - confidence: high; needs_agent_synthesis=False
- **Q6** [answered] Which index entries are missing or have a hash mismatch, and were they recovered?
  - answer: Index entries needing attention (3): e003 (Raman-X/raw_spectra_2024.csv): recovered from raw_spectra_2024_trashed.csv (verified); e004 (Raman-X/analysis_summary.txt): unresolved_hash_mismatch; e005 (Raman-X/missing_report.md): unresolved_missing
  - confidence: high; needs_agent_synthesis=False
- **Q7** [answered] What changed between version 1 and version 2 of the Raman report?
  - answer: v1 -> v2: +16/-11 lines, similarity 0.740, size delta +179 bytes. Added/updated (extract): year: 2024 | date: 2024-05-12 | version: v2 | doi: 10.5555/example.rx.2024.002 | # Raman Spectroscopy Analysis Report (v2). Removed/replaced (extract): year: 2023 | date: 2023-11-20 | version: v1 | doi: 10.5555/example.rx.2023.001 | # Raman Spectroscopy Analysis Report (v1)
  - confidence: medium; needs_agent_synthesis=False
- **Q8** [answered] How many logical documents are in this library?
  - answer: logical documents: 6 (breakdown: {"input_files": 12, "unique_contents": 10, "logical_documents": 6, "total_versions": 7, "duplicate_alias_files": 2, "placed_files": 7})
  - confidence: high; needs_agent_synthesis=False

## Recovery & quarantine

- recovered: 1
- quarantined: 0
- unmatched recovery candidates: 0
- unresolved missing: 2
  - recovered `raw_spectra_2024_trashed.csv` -> Raman-X/raw_spectra_2024.csv (verified)

## Issues

- errors: 1
  - {"type": "index_entry_missing", "entry_id": "e005", "expected_path": "Raman-X/missing_report.md", "expected_sha256": "d0f60b96a7f685195114bb489e6039d888639a28fccddf43fc24bfe0186d98b9", "detail": "no matching file in the main library"}
- conflicts: 2
  - {"type": "metadata_conflict", "file_id": "f003", "file": "Raman-X/analysis_summary.txt", "field": "year", "chosen": 2023, "chosen_source": "metadata_catalog.csv", "candidates": [{"value": 2024, "source": "analysis_summary.txt", "method": "line_regex:year"}, {"value": 2023, "source": "metadata_catalo
  - {"type": "index_integrity_mismatch", "entry_id": "e004", "expected_path": "Raman-X/analysis_summary.txt", "expected_sha256": "e71e2dc078ba3f5ddcb83e9c06ae36f1500ac9574519df686dad351749fb9823", "actual_path": "Raman-X/analysis_summary.txt", "actual_sha256": "b12f4ca9a6022e5dfd47e2bce9944b43315c1388b0
- warnings: 0
- skipped: 0

## Uncertainties

- {"type": "index_hash_mismatch_unresolved", "entry_id": "e004", "expected_sha256": "e71e2dc078ba3f5ddcb83e9c06ae36f1500ac9574519df686dad351749fb9823", "actual_sha256": "b12f4ca9a6022e5dfd47e2bce9944b43315c1388b0b6887c93c7a2acb288451a", "detail": "The index expected different content for Raman-X/analy

## Archive

- path: archive/research_archive_example-9doc-library-001.zip
- sha256: 68d58eed3cff0faf4e019cfc217df906eeda6b3c07e7faab9f94bdd7566b5fdb
- entries: 21, verified: True

