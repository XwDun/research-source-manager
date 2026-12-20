# SUBMISSION - 科研资料入库、版本管理与归档 Skill

作品名称：**Research Source Manager (`rsm`)** - 科研资料入库、版本管理与归档 Skill
作品版本：1.1.0
作品入口：`SKILL.md`（脚本在 `scripts/`，模板在 `templates/`，说明在 `references/`，示例在 `examples/`，自测在 `tests/`）

> 说明：本提交包的全部测试均运行在自建的**合成示例夹具**（`examples/minimal_case/`）上，未使用、也无法提前获得官方 3 个固定案例的输入或金标准；文中出现的所有数字均为本地自测结果，不代表官方评测分数。

---

## 一、好任务：解决什么真实问题，为什么值得做

科研课题结题、合作交接、论文返修时，需要把一批真实科研资料（报告、原始数据、协议、图表说明、实验记录、补充材料）交给合作方或归档。真实资料库的痛点不是"把文件放进文件夹"，而是：

1. **同名不同内容 / 不同名同内容**：`report_v2.md`、`report_v2_copy.md`、`report_v2 - Copy.md` 可能是同一份内容的三个副本，也可能是真正不同的版本；只按文件名判断必然出错。
2. **版本关系只存在于"某个人的记忆"或行政说明里**：谁说谁取代谁、哪个是最新版、哪个已作废，需要按**内容哈希 + 版本说明/元数据证据**重建版本链，而不是按修改时间猜。
3. **元数据无从追溯**：作者、年份、项目号、数据类型散落在伴随表格、front matter、正文标签里；填错比不填更糟，因此每个字段必须带**出处与置信度**，冲突要显式记录。
4. **旧索引与磁盘状态脱节**：索引里缺失或哈希不符的条目，需要按**预期哈希**从回收站/备份里找回，找不回的必须如实报"缺失"，而不是静默跳过或写"全部完成"。
5. **整理过程不可复核**：移动/复制/隔离必须留哈希与操作日志，使他人能按记录复跑、核对。
6. **检索与问答需要引用**：问题（哪份最新？哪些是重复？谁写的？哪年？哪些文档提到某标准？索引哪里坏了？v1→v2 改了什么？）必须给出带路径/哈希/定位的证据。

把这套高频、可检查、容易翻车的流程做成一个**可被 Agent 调用的确定性 Skill**，既能让基础 Agent 的整理结果可核验、可交接，也能沉淀为可复用的目录规范、字段字典、版本规则与自测夹具。

---

## 二、好作品：方案怎么用，关键流程、输入输出与适用条件

### 1. 方案概述

`rsm` 是"**确定性脚本 + Agent 规程**"的混合 Skill：

- **脚本负责机械事实**：遍历、流式哈希、文本抽取（txt/md/csv/json/yaml/xml/html/docx/pptx/xlsx/pdf，安装了 tesseract 时支持图像 OCR）、SHA-256 去重、目录/命名模板落库、落库后复哈希、索引比对与重建、回收区按哈希恢复、隔离、BM25+提及检索、确定性归档与完整性验证、输出契约绑定与最终校验。
- **Agent 负责判断与综述**：读取题面与 `case.json` 的 `output_contract`、在 `task.md` 给出自定义目录规范时调整 `config.json`、按需把抽取式草稿改写为综述答案（`set-answer`）、对脚本无法自动映射的契约字段依据证据补全（`set-field`）、并保持 `status` 诚实。
- **v1.1 自完成增强**：`run` 现在对所有能由证据确定回答的问题直接给出答案（`diff` 给出抽取式改动摘要，通用检索给出 BM25 首选+片段，`filter_list`/`metadata_missing`/`find_path`/`summarize`/按维度计数等新问法均可确定作答）；`needs_agent_synthesis` 仅作提示且 `verify` 只给 warning 不判失败；契约解析支持 `required_keys`、`must_include`、嵌套 `result.json` 块并以词元模糊匹配自动绑定；目录/索引支持 YAML 与 Markdown 表格；catalog 的 `notes` 列按行内 owner 解析取代/最新/作废关系；作废状态参与最新版判定；`report_1/2/10` 尾部数字按自然序成链；`TREE.txt` 与 `library_manifest.json` 移出 `library/`，使落库目录只含文档本身。

### 2. 使用步骤（Harbor 运行时）

```bash
SKILL_DIR=/skills/weekly-skill; WORK=/app/work; OUT=/app/output; CASE=/input/case.json

python3 "$SKILL_DIR/scripts/rsm.py" autoplan --case "$CASE" --work "$WORK" --out "$OUT"
# 阅读 /app/work/plan.json；如 task.md 规定了目录/命名/保存期限/权限范围，写入 config.json
python3 "$SKILL_DIR/scripts/rsm.py" run --case "$CASE" --config "$WORK/config.json" --work "$WORK" --out "$OUT"
python3 "$SKILL_DIR/scripts/rsm.py" inspect --out "$OUT"
# 对待综述问题逐条：阅读 evidence → set-answer；对 _contract.unresolved_fields：set-field
python3 "$SKILL_DIR/scripts/rsm.py" set-answer --out "$OUT" --id Q7 --answer "..." --confidence high
python3 "$SKILL_DIR/scripts/rsm.py" verify --case "$CASE" --out "$OUT" --work "$WORK"
```
（一般无需人工修改：`run` 后 `verify` 即可通过；仅在存在未映射契约字段或未答出问题时按提示 `set-field` / `set-answer`。）

### 3. 输入

- `/input/case.json`（`case_id`、`output_contract`、`questions/queries/searches`、`input_roots`/路径、`rules.directory_template`、retention/access 等）；
- `task.md`（任务说明、目录/命名约定、问题清单、答案要求）；
- 输入资料：任意目录下的文本/Markdown/CSV/TSV/JSON/JSONL/YAML/XLSX/DOCX/PPTX/PDF/图片/压缩包；
- 可选伴随材料：
  - 元数据目录（CSV/TSV/XLSX/JSON/JSONL/YAML/Markdown 表格，含 path/name + title/authors/year/project/version/doc_type/tags/... 列；`notes` 列中的版本说明也会被解析）；
  - 行政/版本说明（`version_notes.md`、`admin_notes.md`、`change_log`、`README`、`交接说明` 等，支持中英文"取代/替代/最新版/作废/副本/内容相同"等表述）；
  - 索引文件（JSON/CSV/XLSX，含 path + sha256/size/status）；
  - 回收区/备份（`trash/`、`recycle/`、`quarantine/`、`backup/`、`回收站/` 等）。
- 运行时也可从 `resources.yaml` 读取声明的资源路径。

### 4. 输出（`/app/output`）

- **`result.json`**：`case_id` + 全部原始 `output_contract` 字段 + 标准结构：`status`/`status_detail`、`inputs`、`library`（含目录树）、`manifest`（每个输入文件一条，含处置方式与依据）、`files`、`metadata`（逐字段出处+置信度+冲突）、`duplicates`、`aliases`、`versions`（版本链/取代关系/差异）、`recovery`、`index`（原索引比对+重建索引）、`queries`（逐题答案+证据+状态）、`archive`、`operations`、`issues`、`uncertainties`、`sources`、`changes`、`stats`、`summary`、`_contract`。
- `manifest.json`、`metadata.json`、`duplicates.json`、`versions.json`、`queries.json`、`recovery_log.json`、`index.json`、`rebuilt_index.json`、`operations.json/.jsonl`、`search_index.json`、`REPORT.md`。
- `library/`（按模板落库的文件树，**只含文档本身**）、`TREE.txt` 与 `library_manifest.json`（输出根目录）、`quarantine/`（可疑文件副本，不动原文件）。
- `archive/research_archive_<case_id>.zip` + `checksums.sha256` + `archive_manifest.json`（确定性 ZIP、逐成员哈希、保存期限/权限范围/来源、完整性验证结果）。

### 5. 关键方法（与评分点对应）

| 评分关注点 | rsm 的做法 |
|---|---|
| 真的落库而不是只给建议 | `run` 实际复制（或按需移动）文件到模板目录，落库后逐文件复算 SHA-256 与源文件比对，写入 `operations` 与 `manifest` |
| 重复/版本按内容判断 | 去重严格按 SHA-256；逻辑文档按"同哈希 + 同 doc_id + 说明关系 + 归一化词干（去版本/副本标记）+ 文本相似度"聚类；版本顺序按"说明/最新标记 > 版本号（v2<v10）> 文档日期 > mtime（标注不确定）" |
| 元数据真实且可追溯 | 目录列、front matter、带标签行、正文正则、文件名逐层合并，每个字段带 `{source, locator, method, confidence}`；冲突保留全部候选并记录；标签做并集；绝不猜测 |
| 不静默跳过 | 空文件/临时隐藏文件/不可读/损坏 PDF/重名冲突/索引缺失/哈希不符/无法恢复，全部有明确 disposition、原因与 `status=partial` |
| 可复跑可核验 | `verify` 重算库内文件哈希、检查输入覆盖、版本链与重复一致性、问题完整性、归档与 `checksums.sha256`、契约字段与状态诚实性；`operations.jsonl` 记录每一步的 src/dst/sha256 |
| 恢复与索引重建 | 原索引逐条比对（ok/hash_mismatch/size_mismatch/missing/extra）；回收区按预期 SHA-256 恢复并记录 `recovered_from`；被恢复内容替代的本地错哈希副本进隔离区；不可恢复条目如实列为 unresolved |
| 检索与问答 | BM25（拉丁词 + 中文二元组/整段）+ 结构化问答（latest/versions/supersede/duplicate/count/missing/hash/author/year/obsolete/diff/mention/lookup），每题带证据路径、SHA-256、片段与行号定位；综述类问题标记 `needs_agent_synthesis` 由 Agent 依据证据完成 |
| 归档与交接 | 确定性 ZIP + `checksums.sha256` + `archive_manifest.json`（含 retention/access_scope/来源），归档后重新打开校验每个成员哈希 |
| 可复用与文档 | `SKILL.md` + 5 份 references（流程、字段字典、输出 schema、30 条失效处置、示例）+ 3 份 JSON 模板 + 合成示例夹具 + 84 条断言的自动化自测 |

### 6. 适用条件与边界

- 适用：有明确输入目录、可读文件、可选元数据/说明/索引/回收区，需要"落库 + 清单 + 版本/重复处理 + 检索问答 + 归档"的科研资料整理任务。
- 不适用 / 已声明限制：
  - 不做 OCR（扫描件只做清单与哈希，缺失文本如实报告）；
  - PDF 文本抽取依赖评测镜像中 `pypdf`/`PyPDF2`/`pdfminer.six`/`pdftotext` 之一，缺失时如实记录而不编造内容；
  - 二进制格式（DOCX/PPTX/XLSX/PDF）的版本差异在无文本时可比较哈希/大小，不编造语义差异；
  - 版本顺序只有 mtime 证据时会标注 `order_uncertain`，不伪装成确定结论；
  - 不删除、不覆盖、不静默修改输入文件（`move` 模式额外写 `rollback.json`）。
- 不依赖任何外部服务、账号或凭证；仅需 Python 3.8+ 标准库。

---

## 三、好效果：有无对比、效果如何

对比脚本：`tests/baseline_naive.py`（可复跑：`python3 tests/baseline_naive.py`）。
同一份合成 9 文档夹具（12 个输入文件：含 2 个精确副本、1 组 v1/v2 版本、元数据目录、行政版本说明、损坏索引、回收站中的原始数据、空目录、中文/括号文件名），分别跑：

- **基础 Agent 朴素做法**：平铺复制、按文件名判重、按版本号字符串字典序取最新、从文件名猜元数据、不建索引、不恢复、不校验哈希、不归档、不留操作日志。
- **加载 `rsm` Skill**：`autoplan → run → set-answer(Q7) → verify`。

| 指标 | 基础 Agent（朴素） | 加载 rsm Skill |
|---|---|---|
| 清单覆盖率（每个输入文件有处置+依据） | 0.0 | **1.0** |
| 落库文件哈希复核率 | 0.0 | **1.0** |
| 重复检测 F1（按 SHA-256 真值） | 0.0 | **1.0** |
| 版本链顺序正确 | 0.0 | **1.0** |
| 最新版本判断正确（示例夹具） | 1.0 | **1.0** |
| 最新版本判断正确（v1/v2/v10 陷阱） | 0（字典序选 v2） | **1（选 v10）** |
| 元数据准确率（标题/作者/年份/项目+出处） | 0.0 | **1.0** |
| 元数据出处覆盖率 | 0.0 | **1.0** |
| 按哈希从回收站恢复 | 0.0 | **1.0** |
| 索引比对与重建 | 0.0 | **1.0** |
| 归档完整性验证 | 0.0 | **1.0** |
| 契约字段满足 | 7/15 | **15/15** |
| 问答正确率（含证据） | 0/8 | **8/8** |
| 正确标记的异常/冲突信号 | 0 | **4**（元数据冲突 / 索引哈希不符 / 缺失未恢复 / 重复组） |
| 唯一内容成功复制 | 7/7 | 7/7 |

说明（诚实标注）：
- 基线也能"把唯一内容复制过去"（7/7），这符合真实情况；它的失败点在**去重、版本、元数据出处、恢复、索引、归档、问答、可核验性**，表中如实体现。
- 示例夹具上基线的"最新版本"恰好蒙对了 v1/v2，我们额外用 v1/v2/v10 小夹具验证了字典序缺陷（基线选 v2，rsm 选 v10），因此表中同时保留两行。
- 官方 3 个固定案例的实际得分由平台 DeepSeek Harness 运行与外部验证器给出；本表是本地合成夹具上的对照，不冒充官方分数。

### 自测（可复跑）

`python3 tests/self_test.py`：**6/6 测试组通过，123 项断言**，覆盖：

1. `example_fixture`（39 项）：示例 9 文档端到端——6 个逻辑文档 / 7 个唯一内容 / 7 个落库文件 / 2 个别名副本 / 1 个按哈希恢复；版本链 v1<v2、v2 为最新、v1 作废；元数据冲突带出处；索引 e003 恢复、e004 哈希不符、e005 缺失未恢复；12/12 输入文件入清单；归档验证通过；Q1–Q8 答案正确且 **Q7 由 `run` 直接给出抽取式 diff 答案**；`verify` 无需人工修改即 `ok=true`（状态保持诚实的 `partial`）；`set-answer` 改写综述后仍 `verify` 通过；`library/` 内不含 `TREE.txt`/`MANIFEST.json`（均在输出根目录）。
2. `stress_fixture`（28 项）：中文/特殊字符/空格/超长文件名、8 层深目录、DOCX/XLSX 文本与表格抽取、损坏 PDF 诚实报错、空文件/临时文件/隐藏文件不再入库、v1/v2/v10 自然序、仅 mtime 的版本对标记 `order_uncertain`、哈希不符的本地副本在恢复后被隔离、未知契约字段进入 `unresolved_fields` 并在 `set-field` 后清零、重复运行幂等（落库文件与哈希一致）。
3. `move_mode`（4 项）：移动模式写 `rollback.json`、目标哈希一致、`verify` 通过。
4. `no_case_defaults`（4 项）：无 `case.json` 时用默认契约运行不崩溃。
5. `v11_features`（32 项）：中文自然语言目录约定（"按 项目、年份、类型 组织"）自动识别；Markdown 表格元数据目录与索引、YAML 元数据目录；catalog `notes` 列按行内 owner 解析取代/最新/作废；`report_1/2/10` 尾部数字版本链（v1<v2<v10，v10 最新，旧版 obsolete）；输入文件按预期哈希从回收区恢复且索引 4 条全解析；`required_keys` + 嵌套 `result.json` + `must_include` 契约字段全部自动绑定（含 `directory_structure`、`evidence_list`、`deduplicate_summary`、`index_audit`、`uncertainty_notes` 等）；新问法 `filter_list`、`metadata_missing`、`find_path`、`summarize`、按项目计数全部确定性答出。
6. `extractors`（16 项）：版本/副本词法、括号清理、front matter、出处定位、DOCX/XLSX/Markdown 表格/YAML 表格抽取、损坏 PDF 诚实失败、文件名清洗、JSON-schema/列表式/`required_keys`+嵌套契约解析与自动绑定。

### 关于 GitHub 公开链接（+5 分）

当前执行环境无法创建公网 GitHub 仓库（无可用凭证，且 github.com 网页不可达），因此**未提供 `GITHUB_URL.txt`**，也没有填写任何占位/无效链接。若需要该附加分，可将本目录 `submission/` 内容推送到公开仓库后，在提交目录根放置 `GITHUB_URL.txt`（第一行写仓库或目录链接，第二行可写 `SKILL.md`）。

---

## 四、提交包含规检查

- 全部为 UTF-8 文本文件（`.md` / `.py` / `.json` / `.csv` / `.txt`），不含 pdf/docx/pptx 等二进制；
- 不含任何账号、口令、API Key 或 token；
- 不含官方案例的预制答案或正式测试输出（`examples/minimal_case/` 与 `tests/` 均为自建合成夹具）；
- 文件数、单文件大小与总大小均满足 ≤50 个 / ≤500KB / ≤2MB、无符号链接 的要求（见下节统计）。