# Field Dictionary and Provenance Model

The machine-readable version lives in `templates/field_dictionary.json`.
This document explains how fields are extracted, merged, prioritised and traced.

## 1. Fields

| Field | Type | Meaning | Where it comes from |
|---|---|---|---|
| `doc_id` | string | stable logical document id | catalog `doc_id`/`id`, labelled line (`Document ID:` / `文档编号:`), or derived from the normalised stem |
| `title` | string | document title | front matter, `Title:`/`标题:` line, Markdown `#` heading, first content line (table headers skipped), catalog |
| `authors` | list | author names | front matter, `Authors:`/`作者:` line, catalog; split on `; , 、 and` |
| `year` | int | document year | front matter, `Year:`/`年份:` line, `Date:` line, explicit date in first 2 KB (low confidence), catalog |
| `date` | string | document date | front matter, `Date:`/`日期:` line, catalog |
| `project` | string | project / programme | front matter, `Project:`/`项目:` line, catalog |
| `project_id` | string | grant / project number | front matter, `Project ID:`/`项目编号:` line, catalog |
| `instrument` | string | instrument / model | front matter, `Instrument:`/`仪器:`/`型号:` line, catalog |
| `doc_type` | string | type used in directory templates | front matter, `Doc Type:`/`资料类型:` line, catalog, or media-type fallback |
| `version_label` | string | `v1`, `v2`, `final`, `draft`, `revised`, ... | front matter, `Version:` line, admin note, filename token, catalog |
| `version_number` | number | numeric version for ordering | catalog, admin note, parsed from label |
| `status` | string | `active` / `obsolete` / `superseded` | admin note (`obsolete`, `do not use`), catalog, or derived (`active` for the latest version) |
| `is_latest` | bool | latest version of the logical doc | admin note (`latest`, `current`, `最新版`), catalog, or derived from the supersedes DAG |
| `tags` | list | keywords | front matter, `Keywords:`/`关键词:` line, catalog; **merged** across sources |
| `doi` | string | DOI | front matter, DOI regex |
| `language` | string | `zh` / `en` | character-ratio heuristic (medium confidence) |
| `notes` | string | free text note | catalog `notes` column |
| `retention` | string | archive retention | case rules / catalog |
| `access_scope` | string | archive access scope | case rules / catalog |
| `media_type` | string | detected media class | extension inspection (not a metadata guess) |

Unknown catalog columns are preserved under `catalog_extra` so no source information is lost.

## 2. Provenance record

Every merged field carries:

```json
{
  "value": "2024",
  "source": "metadata_catalog.csv",
  "locator": "row 2 (metadata_catalog.csv)",
  "method": "catalog",
  "confidence": "high",
  "priority": 40
}
```

- `source`: the file name (or note file) the value came from.
- `locator`: `row N`, `line N`, `front_matter.<key>`, `filename`, `char N`, `versions[i]`, `index.comparisons`, ...
- `method`: one of `catalog`, `catalog:name_as_title`, `front_matter`, `line_regex:<field>`, `markdown_heading`, `first_content_line`, `content_year_regex`, `regex:doi`, `filename_*`, `admin_note`, `derived_from_version_chain`, `merged_tags:<method>`.
- `confidence`: `high` (explicit structured statement), `medium` (heuristic over explicit text), `low` (weak inference).
- `priority`: numeric ordering used to resolve conflicts.

In `metadata.json` each record has `fields` (resolved values) and `provenance` (field -> `{source, locator, method, confidence}`), plus `conflicts`.

## 3. Merging and conflict resolution

1. Content-level extraction runs first for every file (front matter + labelled lines + heuristics).
2. Catalog rows override content heuristics.
3. Admin-note overrides (`is_latest`, `obsolete`, version labels) have the highest priority.
4. If two sources disagree on the same field:
   - the candidate with higher priority wins;
   - **all** candidates are kept in `conflicts[].candidates` with their source and method;
   - a `metadata_conflict` entry is added to `issues.conflicts`;
   - for `tags`, values are unioned and marked `merged_tags` instead of conflicted.
5. Document-level metadata describes the **latest version**: version-specific fields (`status`, `is_latest`, `version_label`, `version_number`, `copy_marker`) are taken only from the latest version's files and never inherited from older versions. Per-version labels/dates stay in `versions.chains[].versions[]`.

## 4. What is never done

- `year` is never derived from file mtime (mtime is only used as a last-resort version-order hint, flagged uncertain).
- `title` is never fabricated from a missing value; if no evidence exists the field is absent and the document's `display_name` is just the file stem.
- Author names, project numbers, DOIs and instrument models are only emitted when matched by an explicit pattern; they are never guessed from context.
- Catalog values are not silently accepted when they conflict with explicit document content - the conflict is always recorded.