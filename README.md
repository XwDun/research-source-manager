# research-source-manager（科研资料入库、版本管理与归档 Skill）

**北大专场学术效率赛参赛作品** · 作者：慧慧（Playground 账号 4767258） · GitHub：[@XwDun/research-source-manager](https://github.com/XwDun/research-source-manager)

| 项目 | 内容 |
|---|---|
| 作品名称 | research-source-manager（科研资料入库、版本管理与归档 Skill） |
| 作品版本 | 1.1.0 |
| Attempt ID | **167494**（v1.1.0，平台状态 pending_review：验证器异常，非评分）；**163003**（v1.0.0，平台已评分 57/100，partial） |
| 运行环境 | Python 3.8+，仅标准库；不联网、不需要账号或 API Key |
| 入口 | `SKILL.md` → `scripts/rsm.py`（`autoplan` → `run` → `verify`） |
| 开源/原创声明 | 作者原创，仅使用 Python 标准库，未包含第三方代码；示例夹具为合成数据，不含真实科研资料或个人隐私 |

## 仓库内容导览

| 路径 | 说明 |
|---|---|
| `SKILL.md` | Skill 主文档：运行契约、9 步规程、命令参考、限制 |
| `scripts/` | `rsm.py` + `rsmlib/`（11 个模块，约 7,700 行，仅标准库） |
| `templates/` `references/` | 默认配置、字段词典、版本说明模式；工作流、字段词典、输出 Schema、失效处置手册、示例 |
| `examples/minimal_case/` | 合成 9 文档示例夹具（输入 + `EXAMPLE_OUTPUT.md`） |
| `tests/` | `self_test.py`（6 组 / 123 断言）与 `baseline_naive.py`（同夹具基线对照） |
| `SUBMISSION.md`、`作品提交说明.md` | 参赛作品说明（好任务 / 好作品 / 好效果） |
| `实测材料/` | 真实运行产物：`demo_run/`（result.json、TREE.txt、manifest、metadata、versions、duplicates、queries、recovery_log、index、rebuilt_index、operations、REPORT.md、archive 校验和）、`selftest_result.txt`、`baseline_comparison.txt`、`attempts.json`、`skill_package_manifest.json` |
| `汇报材料/` | 7 分钟汇报讲稿、提词卡、旁白说明（旁白音频因体积未入库） |

## 快速复现

```bash
python3 tests/self_test.py          # 6 组 / 123 断言，约 14 秒
python3 tests/baseline_naive.py     # 同夹具：朴素脚本基线 vs rsm 对照表
```

---

> 以下为原 Skill 包 README 正文（作品信息、包结构、依赖、维护与变更记录）。
# Research Source Manager (`rsm`) - Skill Package

> **参赛作品信息（北大专场学术效率赛）**
>
> 作品名称：research-source-manager（科研资料入库、版本管理与归档 Skill）
>
> 作品版本：1.1.0
>
> Attempt ID：167494（v1.1.0，平台状态 pending_review：验证器异常，非评分）；163003（v1.0.0，平台已评分 57/100，partial）
>
> 说明：本地自测与基线对照均基于随包提供的合成夹具（`examples/minimal_case/`），不是官方评测分数。

**Version:** 1.1.0
**Skill name:** `research-source-manager`
**Entry point:** `SKILL.md` (this package is the skill directory; scripts live in `scripts/`)

A deterministic toolkit + operating procedure for research file ingestion, metadata
provenance, content-based duplicate and version resolution, index rebuild, recovery from
trash/backup, evidence-backed Q&A and archive verification.

## Package layout

```
SKILL.md                       main skill document (read this first)
README.md                      this file: overview, requirements, maintenance
SUBMISSION.md                  submission notes (好任务 / 好作品 / 好效果)
scripts/
  rsm.py                       CLI entry point (autoplan, run, verify, query, set-answer, set-field, inspect, version)
  rsmlib/
    util.py                    hashing, decoding, safe names, shingles, diffs, verified copy
    extract.py                 text extraction (txt/md/csv/json/yaml/xml/html/docx/pptx/xlsx/pdf/ocr) + Markdown/YAML tables + heuristics + version tokens
    inventory.py               filesystem inventory, zones, anomalies, SHA-256 duplicate groups
    analyze.py                 catalog/note parsing, metadata merge with provenance, identity/version chains, diffs
    organize.py                template-driven placement, collisions, quarantine copies, manifest, tree
    recover.py                 index parsing/comparison/rebuild and hash-based recovery
    search.py                  BM25 index (Latin + CJK), question extraction, evidence-backed answers
    archive.py                 deterministic ZIP archive + checksums + manifest + verification
    contract.py                output_contract extraction, field binding, validation
    pipeline.py                orchestration: autoplan, run, verify, report rendering
templates/
  config.default.json          default configuration (copy to <work>/config.json and override)
  field_dictionary.json        field synonyms, priority, confidence levels, provenance record
  version_note_patterns.json   relation/version-note patterns and examples (EN/ZH)
references/
  WORKFLOW.md                  full method: inventory, metadata, versioning, templates, recovery, index, Q&A, archive, verification
  FIELD_DICTIONARY.md          human-readable field dictionary and provenance/conflict rules
  OUTPUT_SCHEMA.md             every output file and result.json schema
  FAILURE_PLAYBOOK.md          30 failure/edge cases and how each is handled
  EXAMPLES.md                  minimal invocation and illustrative example outputs
examples/
  minimal_case/                synthetic 9-document fixture (EXAMPLE ONLY, not an official case)
tests/
  self_test.py                 5 test groups / 84 assertions on synthetic fixtures
  baseline_naive.py            naive baseline vs rsm comparison on the example fixture
```

## Requirements

- **Python 3.8+** (standard library only for the core pipeline).
- Optional, used when present:
  - PDF text: `pypdf`, `PyPDF2`, `pdfminer.six`, or the `pdftotext` binary.
  - No OCR is performed; images are inventoried and hashed, and the missing OCR step is reported honestly.
- No network access is required. No third-party service, account or credential is used.
- No files outside the skill directory and the standard runtime paths (`/input`, `/app/work`, `/app/output`) are required.

## Quick start (Harbor runtime)

```bash
SKILL_DIR=/skills/weekly-skill
python3 "$SKILL_DIR/scripts/rsm.py" autoplan --case /input/case.json --work /app/work --out /app/output
python3 "$SKILL_DIR/scripts/rsm.py" run --case /input/case.json --config /app/work/config.json --work /app/work --out /app/output
python3 "$SKILL_DIR/scripts/rsm.py" verify --case /input/case.json --out /app/output --work /app/work
```

See `SKILL.md` section 3 for the full agent procedure (including answering synthesis questions
with `set-answer` and binding case-specific contract fields with `set-field`).

## Configuration

All tunables live in `templates/config.default.json`. Copy it to `<work>/config.json` and edit.
The most relevant keys: `directory_template`, `filename_template`, `fallbacks`, `mode` (`copy`/`move`),
`place_duplicates`, `archive`, `retention`, `access_scope`, `questions`, `similarity_threshold`.

## Self-test and baseline comparison

```bash
python3 tests/self_test.py        # 5 groups, 84 assertions, exit 0 on success
python3 tests/baseline_naive.py   # naive baseline vs rsm metrics table on the synthetic example
```

Both scripts only use synthetic fixtures under `examples/` and temporary directories.

## Limits and maintenance

- Text extraction for PDFs depends on an available backend; if none is installed, the failure is recorded, not hidden.
- Version ordering relies on explicit evidence; mtime-only ordering is flagged `order_uncertain`.
- Metadata heuristics never guess missing values; conflicts across sources are recorded with all candidates.
- To extend field synonyms or note patterns, edit `FIELD_SYNONYMS` in `scripts/rsmlib/analyze.py` and mirror it in `templates/field_dictionary.json`; note regexes live at the top of `scripts/rsmlib/analyze.py` and in `templates/version_note_patterns.json`.
- To add a new extractor, extend `extract_text()` in `scripts/rsmlib/extract.py`; keep the return contract `{available, text, extractor, encoding, truncated, error, chars}`.
- Changes should be validated with `python3 tests/self_test.py` and `python3 tests/baseline_naive.py`.

## Changelog

- **1.1.0** - self-completing `run` (extractive `diff` answers, BM25 top-hit answers, synthesis is a non-blocking warning);
  broader Q&A intents (`filter_list`, `metadata_missing`, `find_path`, `summarize`, per-project/year/author/type counts);
  wider contract parsing (`required_keys`, `must_include`, nested `result.json`, token-fuzzy binding);
  YAML and Markdown-table catalogs/indexes, catalog `notes` relation parsing, obsolete-status-aware version ordering,
  trailing numeric version sequences (`report_1/2/10`), filename date ordering;
  PyMuPDF/pdfplumber/mutool PDF backends and optional tesseract OCR; xlsx multi-sheet fallback;
  `task.md` path/template hints (EN/ZH, angle brackets); `TREE.txt` + `library_manifest.json` moved out of `library/` so the organized tree contains only documents.
- **1.0.0** - initial release: inventory, metadata provenance, hash dedup, version chains + diffs,
  template placement with verified copies, index rebuild, hash-based recovery, quarantine,
  BM25+mention Q&A, deterministic archive with checksums, contract binding, verification, tests.