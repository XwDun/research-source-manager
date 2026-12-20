# Failure Playbook

How `rsm` detects and handles the messy situations that break ordinary file sorting.
Each row states what is detected, what the toolkit does, and where it is recorded.

| # | Situation | Detection | Handling | Where it is recorded |
|---|---|---|---|---|
| 1 | Permission denied / unreadable file | `open()` raises `PermissionError`/`OSError` during hashing or extraction | file kept in manifest as not readable, hashed skipped, never claimed as ingested | `manifest[].disposition = skipped_unreadable`, `issues.errors`, `status = partial` |
| 2 | Mode bits deny read (`chmod 000`) | `st_mode & 0o444 == 0` | anomaly recorded; read attempted (may still succeed as root) | `manifest[].anomalies += mode_no_read_bits` |
| 3 | Empty file (0 bytes) | `size == 0` | not treated as a document | `disposition = skipped_empty_file`, `issues`/stats |
| 4 | Temporary or hidden file | name matches `~$*`, `*.tmp`, `*.swp`, `.DS_Store`, `Thumbs.db`, leading dot | excluded from document grouping | `disposition = skipped_temp_or_hidden` |
| 5 | Deep directory (> 8 levels) | relative path depth | anomaly recorded, file still ingested | `manifest[].anomalies += deep_path` |
| 6 | Unicode / spaces / brackets / odd characters in names | NFC normalisation + regex sanitisation; `control_chars_in_name`, `long_filename` | sanitised destination name; version/copy tokens stripped only for grouping, original name preserved in manifest | `manifest[].source_rel_path`, `organized_rel_path` |
| 7 | Destination name collision | two content instances map to the same path | deterministic `__<sha8>` suffix appended; nothing overwritten | `issues.conflicts[type=placement_destination_collision]` |
| 8 | Exact duplicate content under different names | identical SHA-256 | one canonical copy placed; others recorded as aliases; bytes saved counted | `duplicates.groups`, `aliases`, `manifest[].disposition = duplicate_alias` |
| 9 | Same filename, different content (different folders/dates) | different SHA-256 | treated as distinct content; if stems match they become versions of one doc, otherwise separate docs; no overwrite | `versions.chains`, `issues.conflicts` if a metadata conflict exists |
| 10 | Corrupt / unsupported binary (e.g. truncated PDF) | text extractor fails | file still hashed and accounted for; extraction failure recorded | `manifest[].text.error`, `metadata` shows missing fields, no fabricated text |
| 11 | Missing metadata | no catalog/front-matter/labelled-line/regex evidence | field absent/null; fallback used for directory placeholders | `metadata[].provenance` gap, `fallbacks` in tree, `uncertainties` when it affects ordering/answers |
| 12 | Conflicting metadata across sources | catalog vs front matter vs content | higher priority wins; all candidates preserved | `issues.conflicts[type=metadata_conflict]`, `metadata[].conflicts` |
| 13 | Admin note conflicts with filename/mtime | explicit relation overrides heuristics | note wins; rationale preserved | `versions.chains[].order_evidence`, `order_basis` |
| 14 | Version order cycle in notes | topological sort leaves nodes | cycle reported, heuristic order used | `issues.conflicts[type=version_order_cycle]`, `order_uncertain = true` |
| 15 | Version order only from mtime | no supersedes note, version label or date | order computed but flagged uncertain | `versions.chains[].order_uncertain = true`, `uncertainties[type=version_order_uncertain]` |
| 16 | Index file missing / corrupted | empty or unparseable index | not treated as index; warning in `issues`; a fresh index is built from actual files | `index.sources`, `rebuilt_index.json` |
| 17 | Index entry missing on disk | no main-zone match by hash/name | searched in recovery zones by expected hash | `index.comparisons[status=missing]`, `recovery.unresolved_missing` if not found, `issues.errors`, `status = partial` |
| 18 | File recovered from trash with matching hash | expected SHA-256 match in a recovery zone | restored into the planned library path, re-hashed, `recovered_from` recorded | `recovery.recovered`, `manifest[].disposition = restored`, `changes` |
| 19 | Recovery candidate matches by name but not hash | name match, SHA-256 differs | **not** restored; copied to quarantine with reason | `recovery.quarantined`, `manifest[].disposition = quarantined` |
| 20 | Index hash mismatch, expected content recovered elsewhere | `hash_mismatch` entry + recovery override | expected content placed; mismatched local copy quarantined (not placed) | `index.comparisons`, `recovery.quarantined`, `changes` |
| 21 | Index hash mismatch, nothing matches expected hash | `hash_mismatch` without recovery | local file kept and flagged unverified; conflict + uncertainty recorded (optionally quarantined via `quarantine_on_index_hash_mismatch`) | `issues.conflicts[type=index_integrity_mismatch]`, `uncertainties[type=index_hash_mismatch_unresolved]` |
| 22 | Recovery file that matches no entry and no main file | unmatched after hash + name checks | kept out of the library; reported only | `recovery.unmatched`, `manifest[].disposition = unmatched_recovery` |
| 23 | Copy verification failure (post-write hash mismatch) | destination re-hash differs | file excluded from placed set; error recorded; destination removed from manifest expectations | `issues.errors[type=placement_failed]`, `operations` |
| 24 | Storage / I/O error during copy | exception from `copy2` | logged and reported; run continues with remaining files | `operations` (status `error`), `issues.errors` |
| 25 | Unknown output contract field | not bound by alias rules | set to `null`, listed as unresolved, status forced `partial` | `_contract.unresolved_fields`, `status_detail` |
| 26 | Open-ended question needing prose | question type `diff` or general `lookup` | evidence returned, `needs_agent_synthesis: true` | `queries[].needs_agent_synthesis`, agent must `set-answer` |
| 27 | Archive verification failure | ZIP CRC error or member hash mismatch | archive marked failed; error recorded; status `partial` | `archive.verification`, `issues.errors[type=archive_verification_failed]` |
| 28 | Oversized input file (> 4 GiB) | size check | warning recorded; file still stream-hashed (chunked) | `manifest[].anomalies += very_large_file` |
| 29 | Broken symlink | `lstat` + `exists` check | recorded, not hashed | `manifest[].anomalies`, hash_error |
| 30 | Re-run over existing output | files already present | outputs overwritten deterministically; placed hashes/counts stable; no duplicate entries | idempotent `run` |

## Honesty rules

- `status = complete` is only produced when no blocker exists; `verify` rejects a dishonest `complete`.
- Skipped, unmatched, quarantined and unresolved items are always listed; the run never reports "all done" while something is unresolved.
- Missing metadata is never replaced by a guess without provenance; uncertainties are listed explicitly.
- No credential, token or API key is ever written to any output or document.