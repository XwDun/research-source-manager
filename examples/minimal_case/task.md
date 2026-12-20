# Synthetic example task (EXAMPLE ONLY - not an official case)

This is a synthetic 9-document research library used to demonstrate and self-test the
`research-source-manager` skill. It contains no real research data.

## What to do

1. Inventory every file under the input roots (library, metadata catalog, admin notes, index, trash).
2. Extract metadata with provenance and resolve conflicts.
3. Detect exact duplicates by SHA-256 and rebuild version chains from the administrative notes.
4. Rebuild the library index, recover the file that was accidentally moved to trash by matching
   the expected SHA-256, and quarantine anything that cannot be verified.
5. Organize the documents into `{project}/{year}/{doc_type}` and write manifests, logs and an archive.
6. Answer questions Q1-Q8 with evidence.
7. Write `/app/output/result.json` containing all output_contract fields and `case_id`.

## Intentional defects in this synthetic fixture

- `Raman-X/raw_spectra_2024.csv` is listed in the index but missing from the library; its content
  sits in `trash/raw_spectra_2024_trashed.csv` and must be recovered by expected SHA-256.
- `Raman-X/analysis_summary.txt` has a different SHA-256 than the index expects (no recovery copy
  matches the expected hash), so the mismatch must be recorded as an unresolved conflict.
- `Raman-X/missing_report.md` is listed in the index but exists nowhere, so the honest final status
  for this example is `partial` with an unresolved missing index entry.
- `metadata_catalog.csv` lists year 2023 for `analysis_summary.txt` while the document says 2024:
  the conflict must be recorded with both candidates.