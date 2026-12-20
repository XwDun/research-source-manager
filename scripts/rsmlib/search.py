"""Search index (BM25 over Unicode/CJK-aware tokens) and evidence-backed Q&A."""
from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .extract import normalize_stem_for_grouping
from .util import dedupe_preserve, nfc, norm_key, norm_space, now_iso, relpath_safe, truncate

LATIN_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[_\-\.][a-z0-9]+)*")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "is", "are", "was", "were",
    "which", "what", "who", "whom", "whose", "where", "when", "why", "how", "does", "do", "did",
    "file", "files", "document", "documents", "please", "list", "give", "show", "me", "all",
    "的", "了", "是", "在", "和", "与", "及", "哪", "哪个", "哪些", "什么", "请", "列出", "有",
}

QUESTION_KEYS = [
    "questions", "queries", "searches", "search_tasks", "asks", "faq", "questions_to_answer",
    "queries_to_answer", "user_questions", "search_questions", "tasks", "检索问题", "问题",
    "search_requests", "search_queries", "question_list", "qa_questions", "queries_list",
    "tasks_to_answer", "prompts",
]

FILTER_KEYS = {
    "author", "authors", "year", "type", "media", "media_type", "project", "project_id",
    "tag", "tags", "doc_id", "version", "status", "ext", "language", "instrument",
}


def tokenize(text: str) -> List[str]:
    if not text:
        return []
    s = nfc(text).lower()
    tokens: List[str] = []
    for m in LATIN_TOKEN_RE.finditer(s):
        tok = m.group(0)
        if tok and tok not in STOPWORDS:
            tokens.append(tok)
    for m in CJK_RUN_RE.finditer(s):
        run = m.group(0)
        if len(run) == 1:
            if run not in STOPWORDS:
                tokens.append(run)
        else:
            for i in range(0, len(run) - 1):
                bg = run[i : i + 2]
                tokens.append(bg)
            if run not in STOPWORDS:
                tokens.append(run)
    return tokens


def _doc_text(doc: Dict[str, Any]) -> str:
    parts = [doc.get("title") or "", doc.get("text") or ""]
    fields = doc.get("fields") or {}
    for key in ("authors", "tags", "project", "instrument", "doc_id", "version_label"):
        val = fields.get(key)
        if isinstance(val, list):
            parts.append(" ".join(str(v) for v in val))
        elif val:
            parts.append(str(val))
    return "\n".join(p for p in parts if p)


def build_search_index(docs: Sequence[Dict[str, Any]], preview_chars: int = 6000) -> Dict[str, Any]:
    """Build a compact BM25 index. `docs` items need: doc_key/rel_path/path/sha256/title/text/fields."""
    index_docs: List[Dict[str, Any]] = []
    postings: Dict[str, List[List[int]]] = {}
    doc_len: List[int] = []
    for i, d in enumerate(docs):
        text = d.get("text") or ""
        toks = tokenize(_doc_text(d))
        tf: Dict[str, int] = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        title_toks = tokenize(d.get("title") or "")
        for t in title_toks:
            tf[t] = tf.get(t, 0) + 1  # title boost
        for term, count in tf.items():
            postings.setdefault(term, []).append([i, count])
        doc_len.append(max(1, len(toks)))
        index_docs.append(
            {
                "doc_index": i,
                "doc_key": d.get("doc_key") or (d.get("sha256") or "")[:16],
                "path": d.get("path"),
                "rel_path": d.get("rel_path"),
                "sha256": d.get("sha256"),
                "doc_id": d.get("doc_id"),
                "title": d.get("title"),
                "version_label": d.get("version_label"),
                "is_latest": d.get("is_latest"),
                "fields": d.get("fields") or {},
                "text_len": len(text),
                "text_preview": truncate(text, preview_chars),
            }
        )
    avgdl = sum(doc_len) / float(len(doc_len)) if doc_len else 0.0
    return {
        "version": "rsm-search/1.0",
        "built_at": now_iso(),
        "doc_count": len(index_docs),
        "avgdl": avgdl,
        "doc_len": doc_len,
        "docs": index_docs,
        "postings": postings,
    }


def parse_query(query: str) -> Dict[str, Any]:
    """Split 'author:zhang year>=2022 neural network' into filters + free text."""
    filters: List[Dict[str, str]] = []
    remaining = query or ""

    def repl(m: re.Match) -> str:
        key = m.group(1).lower()
        op = m.group(2) or "="
        val = m.group(3).strip().strip('"').strip("'")
        if key in FILTER_KEYS:
            filters.append({"key": key, "op": op or "=", "value": val})
            return " "
        return m.group(0)

    remaining = re.sub(r"\b([A-Za-z_]+)\s*(>=|<=|>|<|=|:)\s*(\"[^\"]+\"|'[^']+'|[^\s]+)", repl, remaining)
    return {"filters": filters, "text": norm_space(remaining)}


def _field_matches(doc: Dict[str, Any], f: Dict[str, str]) -> bool:
    key = f["key"]
    op = f["op"]
    val = f["value"].lower()
    fields = doc.get("fields") or {}
    candidates: List[str] = []
    if key in {"author", "authors"}:
        a = fields.get("authors")
        candidates = [str(x).lower() for x in a] if isinstance(a, list) else ([str(a).lower()] if a else [])
    elif key == "tag" or key == "tags":
        a = fields.get("tags")
        candidates = [str(x).lower() for x in a] if isinstance(a, list) else ([str(a).lower()] if a else [])
    elif key == "year":
        y = fields.get("year")
        if y is None:
            return False
        try:
            yi, vi = int(y), int(val)
        except Exception:
            return False
        return {">=": yi >= vi, "<=": yi <= vi, ">": yi > vi, "<": yi < vi, "=": yi == vi, ":": yi == vi}.get(op, False)
    elif key == "doc_id":
        candidates = [str(doc.get("doc_id") or "").lower()]
    elif key == "version":
        candidates = [str(doc.get("version_label") or "").lower()]
    elif key in {"type", "media", "media_type", "ext"}:
        candidates = [str(doc.get("ext") or doc.get("media_type") or "").lower()]
        fields["media_type"] = fields.get("media_type") or doc.get("media_type")
        candidates.append(str(fields.get("media_type") or "").lower())
    else:
        v = fields.get(key)
        if isinstance(v, list):
            candidates = [str(x).lower() for x in v]
        elif v is not None:
            candidates = [str(v).lower()]
    if op in {">=", "<=", ">", "<"}:
        return False
    if op in {":", "="}:
        return any(val in c or c in val for c in candidates if c) if op == ":" else any(val == c for c in candidates)
    return False


def search_index(index: Dict[str, Any], query: str, top_k: int = 5) -> List[Dict[str, Any]]:
    parsed = parse_query(query)
    docs = index.get("docs", [])
    postings = index.get("postings", {})
    doc_len = index.get("doc_len", [])
    avgdl = index.get("avgdl") or 1.0
    n_docs = len(docs)
    q_tokens = tokenize(parsed["text"])
    scores: Dict[int, float] = {}
    matched_terms: Dict[int, List[str]] = {}
    k1, b = 1.5, 0.75
    for term in q_tokens:
        plist = postings.get(term)
        if not plist:
            continue
        df = len(plist)
        idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
        for doc_idx, tf in plist:
            dl = doc_len[doc_idx] if doc_idx < len(doc_len) else 1
            denom = tf + k1 * (1.0 - b + b * dl / max(1e-9, avgdl))
            scores[doc_idx] = scores.get(doc_idx, 0.0) + idf * (tf * (k1 + 1.0)) / max(1e-9, denom)
            matched_terms.setdefault(doc_idx, []).append(term)
    # filter-only queries: include all docs passing filters
    candidate_idxs = set(scores.keys())
    if parsed["filters"]:
        filter_pass = [i for i, d in enumerate(docs) if all(_field_matches(d, f) for f in parsed["filters"])]
        if not q_tokens:
            candidate_idxs = set(filter_pass)
        else:
            candidate_idxs &= set(filter_pass)
    hits: List[Dict[str, Any]] = []
    for doc_idx in candidate_idxs:
        d = docs[doc_idx]
        hits.append(
            {
                "doc_index": doc_idx,
                "doc_key": d.get("doc_key"),
                "path": d.get("path"),
                "rel_path": d.get("rel_path"),
                "sha256": d.get("sha256"),
                "doc_id": d.get("doc_id"),
                "title": d.get("title"),
                "version_label": d.get("version_label"),
                "is_latest": d.get("is_latest"),
                "score": round(scores.get(doc_idx, 0.0), 4),
                "matched_terms": sorted(set(matched_terms.get(doc_idx, []))),
                "snippet": _snippet(d.get("text") or d.get("text_preview") or "", parsed["text"]),
                "locator": _locator(d.get("text") or d.get("text_preview") or "", parsed["text"]),
            }
        )
    hits.sort(key=lambda h: (-h["score"], str(h.get("rel_path") or "")))
    return hits[: max(1, top_k)]


def _find_anchor(text: str, query: str) -> Tuple[int, int]:
    """Return (start, end) of the first matching query term in text (0,0 if none)."""
    if not text:
        return 0, 0
    low = text.lower()
    for term in re.findall(r"[A-Za-z0-9_]{3,}|[\u4e00-\u9fff]{2,}", query or ""):
        t = term.lower()
        idx = low.find(t)
        if idx >= 0:
            return idx, idx + len(t)
    return 0, 0


def _snippet(text: str, query: str, width: int = 160) -> str:
    if not text:
        return ""
    start, end = _find_anchor(text, query)
    if start == 0 and end == 0:
        return norm_space(text[: width * 2])
    lo = max(0, start - width // 2)
    hi = min(len(text), end + width)
    snip = norm_space(text[lo:hi])
    return ("..." if lo > 0 else "") + snip + ("..." if hi < len(text) else "")


def _locator(text: str, query: str) -> Optional[str]:
    if not text:
        return None
    start, end = _find_anchor(text, query)
    if start == 0 and end == 0:
        return "chars 0-%d" % min(len(text), 200)
    line = text.count("\n", 0, start) + 1
    return "line %d, chars %d-%d" % (line, start, end)


# ---------------------------------------------------------------------------
# Question extraction
# ---------------------------------------------------------------------------

def _norm_question_text(text: str) -> str:
    return re.sub(r"\s+", " ", nfc(text)).strip().lower()


def extract_questions(case_obj: Any, task_text: str = "") -> List[Dict[str, Any]]:
    """Find the case's search / question list in case.json, falling back to task.md."""
    raw_items: List[Any] = []

    question_key_norms = {norm_key(x) for x in QUESTION_KEYS}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str) and norm_key(k) in question_key_norms:
                    if isinstance(v, list):
                        raw_items.extend(v)
                        continue
                    if isinstance(v, dict):
                        for qk, qv in v.items():
                            if isinstance(qv, str):
                                raw_items.append({"id": str(qk), "question": qv})
                            elif isinstance(qv, dict):
                                item = dict(qv)
                                item.setdefault("id", str(qk))
                                raw_items.append(item)
                        continue
                walk(v)
        elif isinstance(node, list):
            for x in node:
                walk(x)

    walk(case_obj)

    questions: List[Dict[str, Any]] = []
    seen = set()

    def add(qtext: str, qid: Optional[str], extra: Optional[Dict[str, Any]] = None, source: str = "case.json") -> None:
        qt = norm_space(qtext)
        if not qt:
            return
        key = _norm_question_text(qt)
        if key in seen:
            return
        seen.add(key)
        item = {
            "question_id": qid or ("Q%d" % (len(questions) + 1)),
            "question": qt,
            "type_hint": None,
            "expected_target": None,
            "source": source,
        }
        if extra:
            for k in ("type", "kind", "expected", "target", "expected_target", "about", "file", "doc_id", "top_k", "hint"):
                if extra.get(k) not in (None, ""):
                    if k in {"type", "kind"}:
                        item["type_hint"] = str(extra[k])
                    elif k in {"expected", "target", "expected_target", "about", "file", "doc_id"}:
                        item["expected_target"] = extra[k]
                    elif k == "top_k":
                        try:
                            item["top_k"] = int(extra[k])
                        except Exception:
                            pass
                    elif k == "hint":
                        item["hint"] = str(extra[k])
        questions.append(item)

    for idx, item in enumerate(raw_items, start=1):
        if isinstance(item, str):
            add(item, None, None, "case.json")
        elif isinstance(item, dict):
            q = item.get("question") or item.get("q") or item.get("text") or item.get("query") or item.get("prompt") or item.get("title")
            qid = item.get("id") or item.get("qid") or item.get("question_id") or ("Q%d" % idx)
            if isinstance(q, str):
                add(q, str(qid), item, "case.json")

    if not questions and task_text:
        # parse sections of task.md that look like a question list
        lines = task_text.splitlines()
        in_section = False
        for line in lines:
            s = line.strip()
            if re.match(r"^#{1,6}\s+", s):
                in_section = bool(re.search(r"(question|query|queries|search|问题|检索|问答|任务清单)", s, re.IGNORECASE))
                continue
            if not in_section:
                continue
            m = re.match(r"^(?:\d+[\.\)）、]|[-*•])\s+(.+)$", s)
            if m:
                text = m.group(1).strip()
                if len(text) >= 6:
                    add(text, None, None, "task.md")
        # final fallback: explicit question sentences anywhere in task.md (incl. markdown table cells)
        if not questions:
            for line in lines:
                raw = line.strip()
                if raw.startswith("|") and raw.count("|") >= 2:
                    for cell in [c.strip() for c in raw.strip("|").split("|")]:
                        if 8 <= len(cell) <= 300 and (cell.endswith("?") or cell.endswith("？")):
                            add(cell, None, None, "task.md")
                    continue
                s2 = re.sub(r"^(?:\d+[\.\)）、]|[-*]+|#+)\s*", "", raw)
                if 8 <= len(s2) <= 300 and (s2.endswith("?") or s2.endswith("？")):
                    add(s2, None, None, "task.md")
    return questions


# ---------------------------------------------------------------------------
# Answering
# ---------------------------------------------------------------------------

def _classify(question: str, hint: Optional[str]) -> str:
    q = (question or "").lower()
    if hint:
        h = norm_key(hint)
        mapping = {
            "latest": "latest", "current": "latest", "version": "versions", "versions": "versions",
            "supersede": "supersede", "supersedes": "supersede", "duplicate": "duplicate", "duplicates": "duplicate",
            "alias": "duplicate", "count": "count", "missing": "missing", "hash": "hash", "sha256": "hash",
            "author": "author", "authors": "author", "year": "year", "obsolete": "obsolete", "diff": "diff",
            "difference": "diff", "lookup": "lookup", "search": "lookup", "find": "lookup", "retrieval": "lookup",
            "mention": "mention", "filter": "filter_list", "filter_list": "filter_list", "list": "filter_list",
            "metadata_missing": "metadata_missing", "summarize": "summarize", "summary": "summarize",
            "find_path": "find_path", "path": "find_path", "location": "find_path",
        }
        if h in mapping:
            return mapping[h]
    if re.search(r"(missing|incomplete|absent|缺少|缺失|不完整).{0,24}(metadata|fields?|元数据|字段)|(metadata|fields?|元数据|字段).{0,24}(missing|incomplete|absent|缺少|缺失|不完整)", q):
        return "metadata_missing"
    if re.search(r"(summar(y|ize|ise)|overview of|brief (description|overview)|概括|总结|摘要|简介|综述)", q) and not re.search(r"(how many|number of|多少|几个)", q):
        return "summarize"
    if re.search(r"(how\s+many|number\s+of|\bcount\b|total\s+number|多少|几个|数量|总计)", q):
        return "count"
    if (
        re.search(r"(list|which|show|find|give|enumerate|列出|哪些|筛选|找出).{0,48}(files?|documents?|papers?|records?|文档|文件|资料).{0,48}(project|课题|项目|year|年份|author|作者|type|类型|tag|标签)", q)
        or re.search(r"(belong(s)? to|属于|归属).{0,20}(project|课题|项目)", q)
        or re.search(r"(by|per)\s+(project|author|year|type|doc_type|tag)|按.{0,8}(项目|课题|年份|作者|类型|标签)", q)
    ):
        return "filter_list"
    is_author = bool(re.search(r"(who\s+wrote|who\s+are\s+the\s+authors|authors?|written\s+by|作者|谁写|撰写人)", q))
    is_year = bool(re.search(r"(which\s+year|what\s+year|\byear\b|年份|哪一年|哪年)", q))
    if is_author and is_year:
        return "author_year"
    if is_author:
        return "author"
    if is_year:
        return "year"
    if re.search(r"(sha-?256|checksum|hash\s+of|哈希|校验值|摘要值)", q):
        return "hash"
    if re.search(r"(how\s+many|number\s+of|\bcount\b|多少|几个|数量|total)", q):
        return "count"
    if re.search(r"(missing|absent|not\s+found|lost|丢失|缺失|找不到|无法找到)", q):
        return "missing"
    if re.search(r"(duplicat|identical|same\s+content|alias|副本|重复|内容相同|别名|identical\s+copies)", q):
        return "duplicate"
    if re.search(r"(supersed|replac|取代|替代|谁替代|让位)", q):
        return "supersede"
    if re.search(r"(differen|what\s+changed|changes?\s+between|区别|差异|改动|变化|比较)", q):
        return "diff"
    if re.search(r"(latest|newest|current\s+version|most\s+recent|最新|当前版本|最终版|应采用|使用哪)", q):
        return "latest"
    if re.search(r"(all\s+versions|version\s+history|versions?\s+of|版本列表|有哪些版本|版本历史|版本链)", q):
        return "versions"
    if re.search(r"(obsolete|deprecated|outdated|do\s+not\s+use|superseded|作废|过时|停用|不应使用)", q):
        return "obsolete"
    if re.search(r"(mention|mentioned|mentions|提到|提及|出现|包含)", q):
        return "mention"
    if re.search(r"(where\s+(is|are|was|can i find)|path\s+(of|for)|location\s+of|stored\s+(in|at)|存放在|路径|位置)", q):
        return "find_path"
    if re.search(r"(which\s+(file|document)|find\s+(the\s+)?(file|document)|locate|哪份|哪个文件|哪篇|检索|查找)", q):
        return "lookup"
    return "lookup"


_NAME_STOP = {
    "the", "a", "an", "of", "and", "or", "for", "to", "in", "on", "with", "by", "file", "files",
    "document", "documents", "report", "reports", "paper", "papers", "version", "versions",
}


def _norm_match_text(s: Any) -> str:
    t = nfc(s or "").lower()
    t = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _chain_names(chain: Dict[str, Any], ctx: Dict[str, Any]) -> List[str]:
    names: List[str] = []

    def add(x: Any) -> None:
        if isinstance(x, str) and x.strip():
            names.append(x)
            names.append(os.path.basename(x.replace("\\", "/")))
            names.append(os.path.splitext(os.path.basename(x.replace("\\", "/")))[0])
            ns = normalize_stem_for_grouping(x)
            if ns:
                names.append(ns)

    add(chain.get("doc_id"))
    add(chain.get("title"))
    for v in chain.get("versions", []):
        add(v.get("rel_path"))
        add(v.get("organized_rel_path"))
        add(v.get("path"))
        add(v.get("organized_path"))
        for ap in v.get("alias_paths") or []:
            add(ap)
    for m in ctx.get("manifest", []):
        if m.get("doc_id") == chain.get("doc_id") or (m.get("organized_path") and any(v.get("content_id") and m.get("organized_path") == v.get("organized_path") for v in chain.get("versions", []))):
            add(m.get("source_rel_path"))
            add(m.get("name"))
    return dedupe_preserve([n for n in names if n and len(n) >= 2])


def _match_targets(text: str, ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Find logical docs referenced in a question by doc_id / title / filename / token overlap."""
    low = _norm_match_text(text)
    q_tokens = {t for t in low.split() if len(t) >= 3 and t not in _NAME_STOP}
    scored: List[Tuple[int, int, int, Dict[str, Any]]] = []
    for chain in ctx["chains"]:
        best_pos = None
        best_len = 0
        for cand in _chain_names(chain, ctx):
            c_norm = _norm_match_text(cand)
            if len(c_norm) < 3:
                continue
            if c_norm in low:
                pos = low.find(c_norm)
                if best_pos is None or pos < best_pos or len(c_norm) > best_len:
                    best_pos, best_len = pos, len(c_norm)
        if best_pos is None:
            # token-overlap fallback against doc_id + title
            for cand in [chain.get("doc_id"), chain.get("title")]:
                c_tokens = [t for t in _norm_match_text(cand).split() if len(t) >= 3 and t not in _NAME_STOP]
                if not c_tokens:
                    continue
                hit = [t for t in c_tokens if t in q_tokens]
                ratio = len(hit) / float(len(c_tokens))
                if (len(c_tokens) <= 2 and len(hit) == len(c_tokens)) or ratio >= 0.6:
                    best_pos = 9000 - len(hit)
                    best_len = len(hit)
                    break
        if best_pos is not None:
            scored.append((best_pos, -best_len, chain["doc_id"], chain))
    scored.sort(key=lambda x: (x[0], x[1]))
    out: List[Dict[str, Any]] = []
    seen = set()
    for _, _, _, chain in scored:
        if chain["doc_id"] in seen:
            continue
        seen.add(chain["doc_id"])
        out.append(chain)
    return out


def _evidence_from_chain(chain: Dict[str, Any], version: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    v = version or chain.get("latest_version") or {}
    return {
        "doc_id": chain.get("doc_id"),
        "path": v.get("path"),
        "rel_path": v.get("organized_rel_path") or v.get("rel_path"),
        "sha256": v.get("sha256"),
        "version_label": v.get("version_label"),
        "snippet": "version chain: " + ", ".join(
            "%s(%s)" % (vv.get("version_label") or "order%d" % vv.get("order", 0), (vv.get("sha256") or "")[:8])
            for vv in chain.get("versions", [])
        ),
        "locator": "version_chain:%s" % chain.get("doc_id"),
        "source": "versions",
    }


def _version_evidence(chain: Dict[str, Any], v: Dict[str, Any], extra: str = "") -> Dict[str, Any]:
    return {
        "doc_id": chain.get("doc_id"),
        "path": v.get("path"),
        "rel_path": v.get("organized_rel_path") or v.get("rel_path"),
        "sha256": v.get("sha256"),
        "version_label": v.get("version_label"),
        "snippet": extra or ("version %s; is_latest=%s; supersedes=%s; superseded_by=%s" % (
            v.get("version_label") or v.get("order"), v.get("is_latest"), v.get("supersedes"), v.get("superseded_by"))),
        "locator": "versions[%d]" % v.get("order", 0),
        "source": "versions",
    }


def _tiny_terms(question: str) -> List[str]:
    """Extract content terms for 'which documents mention X' questions."""
    quoted = re.findall(r"[\"\u201c\u201d'\u2018\u2019\u300c\u300d\u300e\u300f]([^\"\u201c\u201d'\u2018\u2019\u300c\u300d\u300e\u300f]{2,80})[\"\u201c\u201d'\u2018\u2019\u300c\u300d\u300e\u300f]", question or "")
    if quoted:
        return [q.strip() for q in quoted if q.strip()]
    terms = re.findall(r"[A-Za-z0-9][A-Za-z0-9_\-\.]{1,}|[\u4e00-\u9fff]{2,}", question or "")
    generic = STOPWORDS | {"mention", "mentions", "mentioned", "mentioning", "contain", "contains", "containing", "document", "documents", "file", "files", "library", "which", "what", "who", "does", "do", "did", "report", "reports", "paper", "papers"}
    return [t for t in terms if t.lower() not in generic and len(t) >= 2]


def _snippet_around(text: str, terms: List[str], width: int = 150) -> Tuple[str, Optional[str]]:
    low = (text or "").lower()
    for term in terms:
        idx = low.find(term.lower())
        if idx >= 0:
            lo = max(0, idx - width // 2)
            hi = min(len(text), idx + len(term) + width)
            snip = norm_space(text[lo:hi])
            line = text.count("\n", 0, idx) + 1
            return (("..." if lo > 0 else "") + snip + ("..." if hi < len(text) else "")), "line %d, chars %d-%d" % (line, idx, idx + len(term))
    return "", None


def answer_questions(
    questions: Sequence[Dict[str, Any]],
    ctx: Dict[str, Any],
    index: Optional[Dict[str, Any]] = None,
    top_k: int = 5,
) -> List[Dict[str, Any]]:
    """Produce structured, evidence-backed answers / draft retrievals for each question."""
    answers: List[Dict[str, Any]] = []
    chains = ctx["chains"]
    docs = ctx.get("docs", [])
    by_docid_docs: Dict[str, List[Dict[str, Any]]] = {}
    for d in docs:
        by_docid_docs.setdefault(str(d.get("doc_id")), []).append(d)

    for q in questions:
        qid = q.get("question_id")
        qtext = q.get("question") or ""
        qtype = _classify(qtext, q.get("type_hint"))
        targets: List[Dict[str, Any]] = []
        if q.get("expected_target"):
            targets = _match_targets(str(q["expected_target"]), ctx)
        if not targets:
            targets = _match_targets(qtext, ctx)
        top_k_q = int(q.get("top_k") or top_k)
        ans: Dict[str, Any] = {
            "question_id": qid,
            "question": qtext,
            "question_type": qtype,
            "status": "answered",
            "answer": None,
            "answer_value": None,
            "confidence": "medium",
            "method": "deterministic",
            "needs_agent_synthesis": False,
            "evidence": [],
            "notes": [],
        }

        # BM25 fallback target inference for structured question types
        if not targets and index is not None and qtype in {"latest", "versions", "supersede", "diff", "duplicate", "author", "author_year", "year", "hash"}:
            hits = search_index(index, qtext, top_k=1)
            if hits:
                did = hits[0].get("doc_id")
                for ch in chains:
                    if ch.get("doc_id") == did:
                        targets = [ch]
                        ans["notes"].append("Target document inferred from the top BM25 hit; confirm against the cited evidence.")
                        ans["confidence"] = "medium"
                        break

        if qtype == "latest":
            if not targets:
                ans.update(status="unresolved", answer="No matching logical document was found for this question.", confidence="low")
            else:
                ev = []
                parts = []
                uncertain = False
                for ch in targets:
                    lv = ch.get("latest_version") or {}
                    ev.append(_evidence_from_chain(ch, lv))
                    for vv in ch["versions"]:
                        if vv.get("is_latest") and vv.get("superseded_by") is None:
                            ev.append(_version_evidence(ch, vv, "marked as latest version"))
                    parts.append("%s -> %s (%s, latest)" % (ch["doc_id"], lv.get("organized_rel_path") or lv.get("rel_path") or lv.get("path"), lv.get("version_label") or "unlabelled"))
                    if ch.get("order_uncertain"):
                        uncertain = True
                ans["answer"] = "; ".join(parts)
                ans["answer_value"] = [
                    {"doc_id": ch["doc_id"], "latest": ch.get("latest_version"), "version_count": ch["version_count"], "order_basis": ch.get("order_basis"), "order_uncertain": ch.get("order_uncertain")}
                    for ch in targets
                ]
                ans["evidence"] = ev
                ans["confidence"] = "low" if uncertain else "high"
                if uncertain:
                    ans["status"] = "partial"
                    ans["notes"].append("Version order relies on heuristic evidence; confirm with the cited version chain.")
            answers.append(ans)
            continue

        if qtype == "versions":
            if not targets:
                ans.update(status="unresolved", answer="No matching document found to list versions.", confidence="low")
            else:
                lines = []
                evs = []
                for ch in targets:
                    lines.append("%s (%d versions): " % (ch["doc_id"], ch["version_count"]) + " -> ".join(
                        "%s[%s] %s" % (v.get("version_label") or ("v%d" % v.get("order", 0)), (v.get("sha256") or "")[:8], os.path.basename(v.get("organized_rel_path") or v.get("rel_path") or ""))
                        for v in ch["versions"]
                    ))
                    for v in ch["versions"]:
                        evs.append(_version_evidence(ch, v))
                ans["answer"] = " | ".join(lines)
                ans["answer_value"] = [{"doc_id": ch["doc_id"], "versions": ch["versions"], "order_basis": ch.get("order_basis"), "order_uncertain": ch.get("order_uncertain")} for ch in targets]
                ans["evidence"] = evs
                ans["confidence"] = "high" if not any(ch.get("order_uncertain") for ch in targets) else "medium"
            answers.append(ans)
            continue

        if qtype == "supersede":
            if not targets:
                ans.update(status="unresolved", answer="No matching document found for the supersedes question.", confidence="low")
            else:
                parts = []
                evs = []
                for ch in targets:
                    if ch.get("order_evidence"):
                        for oe in ch["order_evidence"]:
                            ev_obj = oe.get("evidence") or {}
                            parts.append("%s supersedes %s (%s)" % (oe.get("newer"), oe.get("older"), ev_obj.get("quote") or oe.get("method")))
                            evs.append({"doc_id": ch["doc_id"], "path": (ch.get("latest_version") or {}).get("path"), "rel_path": (ch.get("latest_version") or {}).get("organized_rel_path") or (ch.get("latest_version") or {}).get("rel_path"), "sha256": (ch.get("latest_version") or {}).get("sha256"), "snippet": ev_obj.get("quote") or "", "locator": "line %s (%s)" % (ev_obj.get("line"), ev_obj.get("source_file")), "source": "admin_notes"})
                    else:
                        vs = ch["versions"]
                        if len(vs) > 1:
                            for a, b in zip(vs, vs[1:]):
                                parts.append("%s (%s) precedes/superseded by %s (%s) [basis: %s]" % (a.get("version_label") or a.get("content_id"), (a.get("sha256") or "")[:8], b.get("version_label") or b.get("content_id"), (b.get("sha256") or "")[:8], ", ".join(ch.get("order_basis") or ["heuristic"])))
                                evs.append(_evidence_from_chain(ch, b))
                        else:
                            parts.append("%s has a single version; no supersedes relation recorded" % ch["doc_id"])
                            evs.append(_evidence_from_chain(ch))
                ans["answer"] = "; ".join(parts)
                ans["answer_value"] = [{"doc_id": ch["doc_id"], "order_evidence": ch.get("order_evidence"), "order_basis": ch.get("order_basis"), "order_uncertain": ch.get("order_uncertain")} for ch in targets]
                ans["evidence"] = evs
                ans["confidence"] = "high" if any(ch.get("order_evidence") for ch in targets) else "medium"
            answers.append(ans)
            continue

        if qtype == "duplicate":
            evs = []
            parts = []
            val: Any = None
            if targets:
                manifest_by_src = {}
                for m in ctx.get("manifest", []):
                    for key in ("source_rel_path", "source_path", "name"):
                        if m.get(key):
                            manifest_by_src[os.path.basename(str(m[key]))] = m
                for ch in targets:
                    for v in ch["versions"]:
                        if len(v.get("alias_paths") or []) > 0:
                            alias_info = []
                            for ap in v["alias_paths"]:
                                m = manifest_by_src.get(os.path.basename(str(ap)))
                                alias_info.append({"source_path": ap, "organized_path": v.get("organized_rel_path") or v.get("rel_path"), "sha256": v.get("sha256"), "disposition": (m or {}).get("disposition")})
                            parts.append("%s (sha256 %s) is byte-identical to source copies: %s — they map to the same organized file" % (v.get("organized_rel_path") or v.get("rel_path"), (v.get("sha256") or "")[:12], ", ".join(v["alias_paths"])))
                            evs.append({"doc_id": ch["doc_id"], "path": v.get("path"), "rel_path": v.get("organized_rel_path") or v.get("rel_path"), "sha256": v.get("sha256"), "snippet": "identical source copies: " + ", ".join(v["alias_paths"]), "locator": "sha256 group %s" % (v.get("sha256") or "")[:12], "source": "duplicates"})
                            val = {"content_id": v.get("content_id"), "sha256": v.get("sha256"), "organized_path": v.get("organized_rel_path"), "alias_copies": alias_info}
                if not parts:
                    parts.append("No exact duplicate (identical SHA-256) was found for the referenced document(s): " + ", ".join(c["doc_id"] for c in targets))
                    for ch in targets:
                        evs.append(_evidence_from_chain(ch))
            else:
                groups = ctx.get("duplicates", [])
                if groups:
                    for g in groups:
                        parts.append("%d identical copies (sha256 %s): %s" % (g["count"], g["sha256"][:12], ", ".join(m.get("rel_path") or m.get("path") for m in g.get("members", []))))
                        evs.append({"path": g.get("primary_path"), "rel_path": g.get("primary_rel_path"), "sha256": g["sha256"], "snippet": "identical copies: " + ", ".join(m.get("rel_path") or m.get("path") for m in g.get("members", [])), "locator": "duplicates", "source": "duplicates"})
                    val = groups
                else:
                    parts.append("No exact duplicate files (identical SHA-256) exist in the library.")
            ans["answer"] = "; ".join(parts)
            ans["answer_value"] = val
            ans["evidence"] = evs
            ans["confidence"] = "high"
            answers.append(ans)
            continue

        if qtype == "count":
            stats = ctx.get("stats", {})
            ql = qtext.lower()
            val = None
            label = "items"
            if re.search(r"version", ql) or "版本" in ql:
                val = stats.get("total_versions")
                label = "total versions"
            elif re.search(r"duplicat|copy|copies|重复|副本", ql):
                val = sum((g["count"] - 1) for g in ctx.get("duplicates", []))
                label = "duplicate copies beyond the canonical file"
            elif re.search(r"missing|丢失|缺失", ql):
                val = len(ctx.get("unresolved_missing", []))
                label = "unresolved missing entries"
            elif re.search(r"recover|恢复|找回", ql):
                val = len(ctx.get("recovery", {}).get("restored", []))
                label = "recovered files"
            elif re.search(r"document|doc\b|paper|资料|文档|逻辑", ql):
                val = stats.get("documents")
                label = "logical documents"
            else:
                val = stats.get("input_files")
                label = "input files"
            breakdown = {
                "input_files": stats.get("input_files"),
                "unique_contents": stats.get("unique_contents"),
                "logical_documents": stats.get("documents"),
                "total_versions": stats.get("total_versions"),
                "duplicate_alias_files": stats.get("duplicate_alias_files"),
                "placed_files": stats.get("placed_files"),
            }
            mrecs = ctx.get("metadata_records", [])
            if re.search(r"(per|by|each|按|每)\s*(project|项目|课题)", qtext.lower()):
                by: Dict[str, int] = {}
                for m in mrecs:
                    k = str(m.get("fields", {}).get("project") or "unassigned")
                    by[k] = by.get(k, 0) + 1
                breakdown["by_project"] = by
            elif re.search(r"(per|by|each|按|每)\s*(year|年份|年度)", qtext.lower()):
                by = {}
                for m in mrecs:
                    k = str(m.get("fields", {}).get("year") or "unknown")
                    by[k] = by.get(k, 0) + 1
                breakdown["by_year"] = by
            elif re.search(r"(per|by|each|按|每)\s*(author|作者)", qtext.lower()):
                by = {}
                for m in mrecs:
                    authors = m.get("fields", {}).get("authors") or ["unknown"]
                    if not isinstance(authors, list):
                        authors = [authors]
                    for a in authors:
                        by[str(a)] = by.get(str(a), 0) + 1
                breakdown["by_author"] = by
            elif re.search(r"(per|by|each|按|每)\s*(type|类型|doc_type)", qtext.lower()):
                by = {}
                for m in mrecs:
                    k = str(m.get("fields", {}).get("doc_type") or "unknown")
                    by[k] = by.get(k, 0) + 1
                breakdown["by_doc_type"] = by
            ans["answer"] = "%s: %s (breakdown: %s)" % (label, val, json_dumps(breakdown))
            ans["answer_value"] = {"count": val, "label": label, "breakdown": breakdown}
            ans["confidence"] = "high"
            ans["evidence"] = [{"snippet": "stats: %s = %s" % (label, val), "locator": "result.stats", "source": "stats"}]
            answers.append(ans)
            continue

        if qtype == "missing":
            comps = ctx.get("index_info", {}).get("comparisons", [])
            recovery = ctx.get("recovery", {})
            overrides = recovery.get("overrides") or {}
            restored_by_entry = {r.get("matched_entry_id"): r for r in recovery.get("restored", []) if r.get("matched_entry_id")}
            items = []
            for c in comps:
                if c.get("status") in {"missing", "hash_mismatch", "size_mismatch"}:
                    if c["entry_id"] in overrides:
                        r = restored_by_entry.get(c["entry_id"]) or {}
                        res = {"resolution": "recovered", "recovered_from": r.get("rel_path"), "verified": bool(r.get("verified"))}
                    elif c.get("status") == "hash_mismatch":
                        res = {"resolution": "unresolved_hash_mismatch", "actual_path": c.get("actual_path"), "note": c.get("note")}
                    else:
                        res = {"resolution": "unresolved_missing"}
                    items.append(
                        {
                            "entry_id": c["entry_id"],
                            "expected_path": c.get("expected_path"),
                            "expected_sha256": c.get("expected_sha256"),
                            "status": c.get("status"),
                            "envelope": res,
                        }
                    )
            skipped = [m for m in ctx.get("manifest", []) if str(m.get("disposition", "")).startswith(("skipped", "unmatched", "quarantined", "recovery_unplaced"))]
            if items or skipped:
                lines = []
                for it in items:
                    e = it["envelope"]
                    if e["resolution"] == "recovered":
                        lines.append("%s (%s): recovered from %s (%s)" % (it["entry_id"], it["expected_path"], e.get("recovered_from"), "verified" if e.get("verified") else "unverified"))
                    else:
                        lines.append("%s (%s): %s" % (it["entry_id"], it["expected_path"], e["resolution"]))
                ans["answer"] = ("Index entries needing attention (%d): " % len(items)) + "; ".join(lines) + ((" | skipped/quarantined/unmatched files: %d" % len(skipped)) if skipped else "")
                ans["answer_value"] = {"entries": items, "skipped_or_quarantined": skipped, "unresolved_missing": ctx.get("unresolved_missing", [])}
                ans["evidence"] = [{"snippet": json_dumps(items[:5]), "locator": "index.comparisons", "source": "index"}] + [
                    {"path": s.get("source_path"), "sha256": s.get("sha256"), "snippet": "%s: %s" % (s.get("disposition"), s.get("reason")), "locator": s.get("file_id"), "source": "manifest"}
                    for s in skipped[:5]
                ]
                ans["confidence"] = "high"
            else:
                ans["answer"] = "No missing, skipped, quarantined or unmatched files were recorded."
                ans["answer_value"] = {"entries": [], "skipped_or_quarantined": [], "unresolved_missing": []}
                ans["confidence"] = "high"
            answers.append(ans)
            continue

        if qtype == "hash":
            hexes = re.findall(r"\b[0-9a-fA-F]{8,64}\b", qtext)
            if hexes:
                prefix = hexes[0].lower()
                matches = []
                for ch in chains:
                    for v in ch["versions"]:
                        if (v.get("sha256") or "").lower().startswith(prefix):
                            matches.append({"doc_id": ch["doc_id"], "rel_path": v.get("organized_rel_path") or v.get("rel_path"), "sha256": v.get("sha256"), "version_label": v.get("version_label")})
                ans["answer"] = "Hash prefix %s matches %d file(s): %s" % (prefix, len(matches), "; ".join(m.get("rel_path") or "" for m in matches) if matches else "none")
                ans["answer_value"] = matches
                ans["evidence"] = [{"path": m.get("rel_path"), "sha256": m.get("sha256"), "snippet": "sha256 prefix match", "locator": "manifest", "source": "inventory"} for m in matches]
                ans["confidence"] = "high"
            elif targets:
                vals = []
                for ch in targets:
                    for v in ch["versions"]:
                        vals.append({"doc_id": ch["doc_id"], "rel_path": v.get("organized_rel_path") or v.get("rel_path"), "sha256": v.get("sha256"), "version_label": v.get("version_label"), "is_latest": v.get("is_latest")})
                ans["answer"] = "; ".join("%s: %s" % (x["rel_path"], x["sha256"]) for x in vals)
                ans["answer_value"] = vals
                ans["evidence"] = [{"path": x["rel_path"], "sha256": x["sha256"], "snippet": "sha256 of %s" % x["rel_path"], "locator": "manifest", "source": "inventory"} for x in vals]
                ans["confidence"] = "high"
            else:
                ans.update(status="unresolved", answer="Could not identify which document the hash question refers to.", confidence="low")
            answers.append(ans)
            continue

        if qtype in {"author", "author_year", "year"}:
            if not targets:
                ans.update(status="unresolved", answer="Could not identify the referenced document.", confidence="low")
            else:
                fields = ["authors"]
                if qtype in {"author_year", "year"}:
                    fields.append("year")
                parts = []
                evs = []
                val = []
                for ch in targets:
                    mrec = next((m for m in ctx.get("metadata_records", []) if m.get("doc_id") == ch["doc_id"]), None)
                    for field in fields:
                        if mrec and mrec.get("fields", {}).get(field) not in (None, "", []):
                            v = mrec["fields"][field]
                            prov = mrec.get("provenance", {}).get(field, {})
                            parts.append("%s %s: %s" % (ch["doc_id"], field, v))
                            val.append({"doc_id": ch["doc_id"], field: v})
                            evs.append({"doc_id": ch["doc_id"], "path": prov.get("source"), "snippet": "%s = %s" % (field, v), "locator": prov.get("locator"), "source": prov.get("method") or "metadata"})
                        else:
                            parts.append("%s %s: not recorded in metadata" % (ch["doc_id"], field))
                ans["answer"] = "; ".join(parts)
                ans["answer_value"] = val
                ans["evidence"] = evs
                ans["confidence"] = "high" if val else "low"
                if not val:
                    ans["status"] = "partial"
            answers.append(ans)
            continue

        if qtype == "obsolete":
            parts = []
            evs = []
            for ch in chains:
                for v in ch["versions"]:
                    if v.get("status") == "obsolete" or (not v.get("is_latest") and v.get("superseded_by")):
                        parts.append("%s (version %s, sha %s) is superseded%s" % (v.get("organized_rel_path") or v.get("rel_path"), v.get("version_label") or v.get("order"), (v.get("sha256") or "")[:8], " and marked obsolete" if v.get("status") == "obsolete" else ""))
                        evs.append(_version_evidence(ch, v))
            ans["answer"] = "; ".join(parts) if parts else "No obsolete or superseded versions were recorded."
            ans["answer_value"] = parts
            ans["evidence"] = evs
            ans["confidence"] = "high"
            answers.append(ans)
            continue

        if qtype == "diff":
            if targets:
                ds = [d for d in ctx.get("diffs", []) if d.get("doc_id") in {c["doc_id"] for c in targets}]
                if ds:
                    parts = []
                    evs = []
                    for d in ds:
                        diff_lines = d.get("diff_lines") or []
                        added = [ln[1:].strip() for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++") and ln[1:].strip()]
                        removed = [ln[1:].strip() for ln in diff_lines if ln.startswith("-") and not ln.startswith("---") and ln[1:].strip()]
                        summary = "%s -> %s: +%d/-%d lines, similarity %.3f, size delta %+d bytes" % (
                            d.get("from_version_label") or d.get("from_content_id"), d.get("to_version_label") or d.get("to_content_id"),
                            d.get("lines_added", 0), d.get("lines_removed", 0), d.get("similarity", 0.0), d.get("size_delta", 0))
                        if added:
                            summary += ". Added/updated (extract): " + " | ".join(truncate(a, 90) for a in added[:5])
                        if removed:
                            summary += ". Removed/replaced (extract): " + " | ".join(truncate(r, 90) for r in removed[:5])
                        parts.append(summary)
                        evs.append({"doc_id": d.get("doc_id"), "sha256": d.get("to_sha256"), "snippet": " | ".join(diff_lines[:30]), "locator": "diff %s->%s" % ((d.get("from_sha256") or "")[:8], (d.get("to_sha256") or "")[:8]), "source": "version_diff"})
                    ans["answer"] = "; ".join(parts)
                    ans["answer_value"] = ds
                    ans["evidence"] = evs
                    ans["confidence"] = "medium"
                    ans["needs_agent_synthesis"] = False
                    ans["method"] = "diff_extractive"
                    ans["notes"].append("Extractive summary generated from the unified diff lines; refine with set-answer if a prose synthesis is desired.")
                else:
                    ans.update(status="unresolved", answer="The referenced document has a single version; no version diff is available.", confidence="medium")
            else:
                ans.update(status="unresolved", answer="Could not identify which document the diff question refers to.", confidence="low")
            answers.append(ans)
            continue

        if qtype == "mention":
            terms = _tiny_terms(qtext)
            doc_terms: List[Dict[str, Any]] = []
            if terms:
                term_hits: Dict[str, List[int]] = {}
                def _haystack(d: Dict[str, Any]) -> str:
                    parts = [d.get("text") or "", d.get("title") or "", json_dumps(d.get("fields") or {}), d.get("rel_path") or "", d.get("doc_id") or "", d.get("source_names") or ""]
                    return "\n".join(str(p) for p in parts).lower()

                haystacks = [_haystack(d) for d in docs]
                for ti, term in enumerate(terms):
                    tl = term.lower()
                    hits = [di for di, h in enumerate(haystacks) if tl in h]
                    term_hits[term] = hits
                nonempty = {t: h for t, h in term_hits.items() if h}
                if nonempty:
                    min_df = min(len(h) for h in nonempty.values())
                    specific = {t: h for t, h in nonempty.items() if len(h) <= max(min_df * 2, 2)}
                    doc_score: Dict[int, int] = {}
                    for t, h in specific.items():
                        for di in h:
                            doc_score[di] = doc_score.get(di, 0) + 1
                    ranked = sorted(doc_score.items(), key=lambda kv: (-kv[1], kv[0]))[: max(top_k_q, 8)]
                    for di, cnt in ranked:
                        d = docs[di]
                        ordered_terms = sorted([t for t in specific if di in term_hits[t]], key=lambda t: len(term_hits[t]))
                        snip, loc = _snippet_around(d.get("text") or "", ordered_terms or terms)
                        doc_terms.append(
                            {
                                "doc_id": d.get("doc_id"),
                                "rel_path": d.get("rel_path"),
                                "sha256": d.get("sha256"),
                                "version_label": d.get("version_label"),
                                "matched_terms": [t for t in specific if di in term_hits[t]],
                                "snippet": snip,
                                "locator": loc,
                                "source": "full_text_scan",
                            }
                        )
            if doc_terms:
                ans["answer"] = "Documents matching the query terms (%d): %s" % (len(doc_terms), "; ".join("%s [%s]" % (d["rel_path"], ", ".join(d["matched_terms"])) for d in doc_terms))
                ans["answer_value"] = doc_terms
                ans["evidence"] = doc_terms
                ans["confidence"] = "high"
                ans["method"] = "deterministic_full_text_scan"
            else:
                ans["answer"] = "No document in the library mentions the requested terms."
                ans["answer_value"] = []
                ans["confidence"] = "medium"
                ans["method"] = "deterministic_full_text_scan"
            answers.append(ans)
            continue

        if qtype == "filter_list":
            mrecs = ctx.get("metadata_records", [])
            ql = qtext.lower()
            chains_by_doc = {c["doc_id"]: c for c in chains}
            known_projects = sorted({str(m.get("fields", {}).get("project")) for m in mrecs if m.get("fields", {}).get("project")})
            known_types = sorted({str(m.get("fields", {}).get("doc_type")) for m in mrecs if m.get("fields", {}).get("doc_type")})
            known_authors = sorted({str(a) for m in mrecs for a in (m.get("fields", {}).get("authors") or []) if str(a).strip()})
            known_tags = sorted({str(t) for m in mrecs for t in (m.get("fields", {}).get("tags") or []) if str(t).strip()})
            conds: List[Tuple[str, Any]] = []
            for pv in known_projects:
                if pv.lower() in ql:
                    conds.append(("project", pv))
            if not any(c[0] == "project" for c in conds):
                mm = re.search(r"(?:project|课题|项目)\s*[:：]?\s*[\"\u201c']?([A-Za-z0-9_\-\u4e00-\u9fff]{2,40})", qtext)
                if mm and mm.group(1).lower() not in {"of", "the", "and"}:
                    conds.append(("project", mm.group(1)))
            for tv in known_types:
                if tv and re.search(r"(?<![a-z0-9])" + re.escape(tv.lower()) + r"(?![a-z0-9])", ql):
                    conds.append(("doc_type", tv))
            for av in known_authors:
                if av.lower() in ql:
                    conds.append(("authors", av))
            for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", qtext):
                conds.append(("year", int(y)))
            for tg in known_tags:
                if len(tg) >= 3 and tg.lower() in ql:
                    conds.append(("tags", tg))
            matched = []
            for m in mrecs:
                f = m.get("fields", {})
                ok = True
                for field, val in conds:
                    fv = f.get(field)
                    if field in {"authors", "tags"}:
                        vals = fv if isinstance(fv, list) else ([fv] if fv else [])
                        if not any((str(val).lower() in str(x).lower()) or (str(x).lower() in str(val).lower()) for x in vals if x):
                            ok = False
                            break
                    elif field == "year":
                        if str(fv) != str(val):
                            ok = False
                            break
                    else:
                        if not fv or (str(val).lower() not in str(fv).lower() and str(fv).lower() not in str(val).lower()):
                            ok = False
                            break
                if ok:
                    matched.append(m)
            if not conds:
                matched = list(mrecs)
            evs = []
            lines = []
            for m in matched:
                ch = chains_by_doc.get(m["doc_id"]) or {}
                lv = ch.get("latest_version") or {}
                f = m.get("fields", {})
                lines.append("%s (%s | %s | %s | %s) -> %s" % (
                    m["doc_id"], f.get("title") or "untitled", f.get("year") or "year?",
                    f.get("project") or "project?", f.get("doc_type") or "type?",
                    lv.get("organized_rel_path") or lv.get("rel_path") or "-"))
                evs.append({"doc_id": m["doc_id"], "path": lv.get("path"), "rel_path": lv.get("organized_rel_path") or lv.get("rel_path"), "sha256": lv.get("sha256"), "snippet": "metadata: " + json_dumps(f), "locator": "metadata[%s]" % m["doc_id"], "source": "metadata"})
            cond_desc = ", ".join("%s=%s" % (k, v) for k, v in conds) if conds else "no filters (all documents)"
            if matched:
                ans["answer"] = "%d document(s) match (%s): %s" % (len(matched), cond_desc, "; ".join(lines))
                ans["answer_value"] = [{"doc_id": m["doc_id"], "fields": m.get("fields", {})} for m in matched]
                ans["evidence"] = evs
                ans["confidence"] = "high"
            else:
                ans.update(status="unresolved", answer="No document matches the filter conditions (%s)." % cond_desc, confidence="low", evidence=[])
            answers.append(ans)
            continue

        if qtype == "metadata_missing":
            mrecs = ctx.get("metadata_records", [])
            tracked = ["title", "authors", "year", "project", "project_id", "doc_type", "version_label", "tags", "doi"]
            missing: Dict[str, List[str]] = {}
            for fld in tracked:
                missing[fld] = [m["doc_id"] for m in mrecs if m.get("fields", {}).get(fld) in (None, "", [])]
            parts = ["%s missing in %d/%d documents%s" % (
                fld, len(missing[fld]), len(mrecs),
                (": " + ", ".join(missing[fld])) if 0 < len(missing[fld]) <= 6 else "")
                for fld in tracked if missing[fld]]
            ans["answer"] = ("Metadata gaps: " + "; ".join(parts)) if parts else "No metadata gaps: all tracked fields are populated for every document."
            ans["answer_value"] = {"missing_by_field": missing, "documents": len(mrecs)}
            ans["evidence"] = [{"snippet": "missing_by_field=" + json_dumps(missing), "locator": "result.metadata", "source": "metadata"}]
            ans["confidence"] = "high"
            answers.append(ans)
            continue

        if qtype == "summarize":
            if not targets:
                ans.update(status="unresolved", answer="Could not identify which document to summarise.", confidence="low")
            else:
                parts = []
                evs = []
                for ch in targets:
                    mrec = next((m for m in ctx.get("metadata_records", []) if m.get("doc_id") == ch["doc_id"]), {}) or {}
                    lv = ch.get("latest_version") or {}
                    doc = None
                    for d in docs:
                        if d.get("doc_id") == ch["doc_id"] and (d.get("sha256") == lv.get("sha256") or d.get("is_latest")):
                            doc = d
                            break
                    text = (doc or {}).get("text") or ""
                    body = re.sub(r"(?s)^---\s*.*?\n---\s*", "", text).strip()
                    body = re.sub(r"\s+", " ", body)
                    f = mrec.get("fields", {})
                    head = "%s (%s, %s, %s)" % (f.get("title") or ch.get("title") or ch["doc_id"], ch["doc_id"], f.get("year") or "year?", f.get("project") or "project?")
                    parts.append(head + ": " + truncate(body, 320))
                    evs.append({"doc_id": ch["doc_id"], "path": lv.get("path"), "rel_path": lv.get("organized_rel_path") or lv.get("rel_path"), "sha256": lv.get("sha256"), "snippet": truncate(body, 220), "locator": "text:chars 0-320", "source": "document_text"})
                ans["answer"] = "; ".join(parts)
                ans["answer_value"] = [{"doc_id": ch["doc_id"], "latest": ch.get("latest_version")} for ch in targets]
                ans["evidence"] = evs
                ans["confidence"] = "medium"
                ans["method"] = "extractive_summary"
            answers.append(ans)
            continue

        if qtype == "find_path":
            if not targets:
                ans.update(status="unresolved", answer="Could not identify which document to locate.", confidence="low")
            else:
                parts = []
                evs = []
                for ch in targets:
                    lv = ch.get("latest_version") or {}
                    sources = [m.get("source_rel_path") for m in ctx.get("manifest", []) if m.get("doc_id") == ch["doc_id"] and m.get("source_rel_path")]
                    parts.append("%s: organized=%s; source(s)=%s; sha256=%s" % (ch["doc_id"], lv.get("organized_rel_path") or lv.get("rel_path"), ", ".join(sources) or "-", lv.get("sha256")))
                    evs.append({"doc_id": ch["doc_id"], "path": lv.get("path"), "rel_path": lv.get("organized_rel_path") or lv.get("rel_path"), "sha256": lv.get("sha256"), "snippet": "organized path: %s" % (lv.get("organized_rel_path") or lv.get("rel_path")), "locator": "versions[%s]" % ch["doc_id"], "source": "versions"})
                ans["answer"] = "; ".join(parts)
                ans["answer_value"] = [{"doc_id": ch["doc_id"], "latest": ch.get("latest_version")} for ch in targets]
                ans["evidence"] = evs
                ans["confidence"] = "high"
            answers.append(ans)
            continue

        # default: retrieval / lookup
        if index is not None and qtext.strip():
            hits = search_index(index, qtext, top_k=top_k_q)
            evs = []
            for h in hits:
                evs.append(
                    {
                        "doc_id": h.get("doc_id"),
                        "path": h.get("path"),
                        "rel_path": h.get("rel_path"),
                        "sha256": h.get("sha256"),
                        "version_label": h.get("version_label"),
                        "snippet": h.get("snippet"),
                        "locator": h.get("locator"),
                        "score": h.get("score"),
                        "source": "bm25_search",
                    }
                )
            if hits:
                ans["answer"] = "Top match: %s (score %.3f) — %s" % (hits[0].get("rel_path") or hits[0].get("path"), hits[0].get("score", 0.0), truncate(hits[0].get("snippet") or "", 220))
                ans["answer_value"] = hits
                ans["evidence"] = evs
                ans["confidence"] = "medium"
                ans["method"] = "bm25_retrieval"
                open_ended = bool(re.search(r"(summar|explain|why|how\s+does|compare|discuss|analyz|analys|解释|为什么|比较|分析|论述)", qtext.lower()))
                ans["needs_agent_synthesis"] = open_ended
                if open_ended:
                    ans["notes"].append("Open-ended question: a ranked extractive draft was produced from BM25 hits; refine it with set-answer grounded strictly in the cited snippets.")
                else:
                    ans["notes"].append("Deterministic BM25 top-hit answer; verify against the cited evidence if precision matters.")
            else:
                ans.update(status="unresolved", answer="No matching passage was found for this query.", confidence="low")
        else:
            ans.update(status="unresolved", answer="No search index or query text was available.", confidence="low")
        answers.append(ans)
    return answers


def json_dumps(obj: Any) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False)[:500]