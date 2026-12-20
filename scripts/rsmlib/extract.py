"""File-type aware text extraction and heuristic metadata extraction.

Only the Python standard library is required. Optional third-party PDF
libraries (pypdf, PyPDF2, pdfminer, fitz) and the `pdftotext` binary are used
when present; otherwise the extractor reports the limitation honestly instead
of guessing.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from .util import MAX_TEXT_BYTES, decode_bytes, looks_binary, nfc, norm_space, read_json, truncate

MEDIA_BY_EXT = {
    ".txt": "text", ".log": "text", ".rst": "text", ".srt": "text", ".vtt": "text",
    ".md": "markdown", ".markdown": "markdown",
    ".json": "json", ".jsonl": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "yaml",
    ".csv": "csv", ".tsv": "csv",
    ".xml": "xml", ".html": "html", ".htm": "html",
    ".pdf": "pdf",
    ".docx": "word", ".doc": "word_legacy",
    ".xlsx": "excel", ".xls": "excel_legacy",
    ".pptx": "slide", ".ppt": "slide_legacy",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".bmp": "image",
    ".tif": "image", ".tiff": "image", ".webp": "image",
    ".zip": "archive", ".tar": "archive", ".gz": "archive", ".tgz": "archive",
    ".7z": "archive", ".rar": "archive",
    ".py": "code", ".r": "code", ".sh": "code", ".ps1": "code", ".js": "code", ".ts": "code",
    ".c": "code", ".h": "code", ".cpp": "code", ".java": "code", ".go": "code", ".rs": "code",
    ".f90": "code", ".m": "code", ".tex": "text", ".bib": "text", ".sql": "text",
}


def media_type_of(path: str, size: Optional[int] = None) -> str:
    ext = os.path.splitext(path)[1].lower()
    if size == 0:
        return "empty"
    return MEDIA_BY_EXT.get(ext, "binary")


def _read_capped_bytes(path: str, max_bytes: int) -> Tuple[bytes, bool]:
    with open(path, "rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        return data[:max_bytes], True
    return data, False


def _extract_pdf(path: str, max_chars: int) -> Tuple[Optional[str], str, Optional[str]]:
    """Try several PDF text backends. Returns (text, extractor, error)."""
    errors: List[str] = []
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(path)
            pages = []
            for page in reader.pages:
                try:
                    pages.append(page.extract_text() or "")
                except Exception as exc:  # noqa: BLE001
                    errors.append("%s page error: %s" % (mod_name, exc))
            text = "\n".join(pages).strip()
            if text:
                return truncate(text, max_chars), mod_name, None
            errors.append("%s produced no text" % mod_name)
        except Exception as exc:  # noqa: BLE001
            errors.append("%s unavailable: %s" % (mod_name, exc))
    try:
        from pdfminer.high_level import extract_text as _pdfminer_extract  # type: ignore

        text = (_pdfminer_extract(path) or "").strip()
        if text:
            return truncate(text, max_chars), "pdfminer", None
        errors.append("pdfminer produced no text")
    except Exception as exc:  # noqa: BLE001
        errors.append("pdfminer unavailable: %s" % exc)
    # PyMuPDF (prefer the modern pymupdf module name; only fall back to legacy fitz when needed)
    import warnings as _warnings

    _mu = None
    try:
        with _warnings.catch_warnings():
            _warnings.simplefilter("ignore")
            import pymupdf as _mu  # type: ignore
    except Exception as exc:  # noqa: BLE001
        errors.append("pymupdf unavailable: %s" % exc)
        try:
            with _warnings.catch_warnings():
                _warnings.simplefilter("ignore")
                import fitz as _mu  # type: ignore
        except Exception as exc2:  # noqa: BLE001
            errors.append("fitz unavailable: %s" % exc2)
            _mu = None
    if _mu is not None:
        try:
            doc = _mu.open(path)
            pages = [page.get_text() or "" for page in doc]
            try:
                doc.close()
            except Exception:
                pass
            text = "\n".join(pages).strip()
            if text:
                return truncate(text, max_chars), "pymupdf", None
            errors.append("pymupdf produced no text")
        except Exception as exc:  # noqa: BLE001
            errors.append("pymupdf failed: %s" % exc)
    # pdfplumber
    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(path) as pdf:
            pages = [(pg.extract_text() or "") for pg in pdf.pages]
        text = "\n".join(pages).strip()
        if text:
            return truncate(text, max_chars), "pdfplumber", None
        errors.append("pdfplumber produced no text")
    except Exception as exc:  # noqa: BLE001
        errors.append("pdfplumber unavailable: %s" % exc)
    for candidate in ("pdftotext", "pdftext", "pdf-to-text", "pdf_to_text"):
        exe = shutil.which(candidate)
        if exe:
            try:
                proc = subprocess.run([exe, "-layout", path, "-"], capture_output=True, timeout=120)
                text = proc.stdout.decode("utf-8", errors="replace").strip()
                if text:
                    return truncate(text, max_chars), candidate, None
                errors.append("%s produced no text" % candidate)
            except Exception as exc:  # noqa: BLE001
                errors.append("%s failed: %s" % (candidate, exc))
    mutool = shutil.which("mutool")
    if mutool:
        try:
            proc = subprocess.run([mutool, "draw", "-F", "txt", path], capture_output=True, timeout=120)
            text = proc.stdout.decode("utf-8", errors="replace").strip()
            if text:
                return truncate(text, max_chars), "mutool", None
            errors.append("mutool produced no text")
        except Exception as exc:  # noqa: BLE001
            errors.append("mutool failed: %s" % exc)
    return None, "none", "; ".join(errors[:6]) or "no PDF text extractor available"


def _ocr_image(path: str, max_chars: int) -> Tuple[Optional[str], str, Optional[str]]:
    """Optional OCR through the tesseract binary when it is installed."""
    exe = shutil.which("tesseract")
    if not exe:
        return None, "none", "no OCR engine available (tesseract not found)"
    try:
        if os.path.getsize(path) > 12 * 1024 * 1024:
            return None, "tesseract", "image too large for in-process OCR"
        langs: List[str] = []
        try:
            proc = subprocess.run([exe, "--list-langs"], capture_output=True, timeout=20)
            avail = proc.stdout.decode("utf-8", errors="replace") + proc.stderr.decode("utf-8", errors="replace")
            for lang in ("eng", "chi_sim"):
                if re.search(r"(?m)^\s*%s\s*$" % lang, avail):
                    langs.append(lang)
        except Exception:
            pass
        args = [exe, path, "stdout"]
        if langs:
            args += ["-l", "+".join(langs)]
        proc = subprocess.run(args, capture_output=True, timeout=120)
        text = proc.stdout.decode("utf-8", errors="replace").strip()
        if text:
            return truncate(text, max_chars), "tesseract", None
        return None, "tesseract", "tesseract produced no text"
    except Exception as exc:  # noqa: BLE001
        return None, "tesseract", str(exc)


def _extract_docx(path: str, max_chars: int) -> Tuple[Optional[str], str, Optional[str]]:
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            target = "word/document.xml"
            if target not in names:
                return None, "docx", "word/document.xml missing"
            root = ET.fromstring(zf.read(target))
            ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            paras = []
            for p in root.iter(ns + "p"):
                chunks = [t.text or "" for t in p.iter(ns + "t")]
                if chunks:
                    paras.append("".join(chunks))
            text = "\n".join(paras).strip()
            return truncate(text, max_chars), "docx-zip-xml", None
    except Exception as exc:  # noqa: BLE001
        return None, "docx-zip-xml", str(exc)


def _extract_pptx(path: str, max_chars: int) -> Tuple[Optional[str], str, Optional[str]]:
    try:
        with zipfile.ZipFile(path) as zf:
            slide_names = sorted(
                [n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)],
                key=lambda n: int(re.search(r"(\d+)", n).group(1)),
            )
            out = []
            for name in slide_names:
                root = ET.fromstring(zf.read(name))
                texts = [t.text or "" for t in root.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t")]
                if texts:
                    out.append("[%s]\n%s" % (name, "\n".join(texts)))
            text = "\n\n".join(out).strip()
            return truncate(text, max_chars), "pptx-zip-xml", None
    except Exception as exc:  # noqa: BLE001
        return None, "pptx-zip-xml", str(exc)


def _xlsx_rows(path: str) -> Tuple[List[Dict[str, str]], List[str], Optional[str]]:
    """Read the first non-empty worksheet of an .xlsx file into row dicts."""
    try:
        with zipfile.ZipFile(path) as zf:
            shared: List[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                for si in root.iter(ns + "si"):
                    shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
            sheet_names = sorted(
                [n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)],
                key=lambda n: int(re.search(r"(\d+)", n).group(1)),
            )
            if not sheet_names:
                return [], [], "no worksheet found"
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            for sheet_name in sheet_names:
                root = ET.fromstring(zf.read(sheet_name))
                raw_rows: List[List[str]] = []
                for row in root.iter(ns + "row"):
                    cells: Dict[int, str] = {}
                    for c in row.iter(ns + "c"):
                        ref = c.attrib.get("r", "A1")
                        m = re.match(r"([A-Z]+)", ref)
                        col_idx = 0
                        if m:
                            for ch in m.group(1):
                                col_idx = col_idx * 26 + (ord(ch) - 64)
                            col_idx -= 1
                        ctype = c.attrib.get("t", "")
                        v = c.find(ns + "v")
                        is_el = c.find(ns + "is")
                        if ctype == "s" and v is not None and v.text is not None:
                            try:
                                val = shared[int(v.text)]
                            except Exception:
                                val = ""
                        elif ctype == "inlineStr" and is_el is not None:
                            val = "".join(t.text or "" for t in is_el.iter(ns + "t"))
                        elif v is not None:
                            val = v.text or ""
                        else:
                            val = ""
                        cells[col_idx] = val
                    if cells:
                        width = max(cells.keys()) + 1
                        raw_rows.append([cells.get(i, "") for i in range(width)])
                if not raw_rows:
                    continue
                header = [norm_space(h) for h in raw_rows[0]]
                columns = [h or ("col%d" % (i + 1)) for i, h in enumerate(header)]
                rows: List[Dict[str, str]] = []
                for raw in raw_rows[1:]:
                    if not any(str(x).strip() for x in raw):
                        continue
                    row = {}
                    for i, col in enumerate(columns):
                        row[col] = norm_space(raw[i]) if i < len(raw) else ""
                    rows.append(row)
                if rows:
                    return rows, columns, None
            return [], [], None
    except Exception as exc:  # noqa: BLE001
        return [], [], str(exc)


def _extract_xlsx_text(path: str, max_chars: int) -> Tuple[Optional[str], str, Optional[str]]:
    rows, columns, err = _xlsx_rows(path)
    if err:
        return None, "xlsx-zip-xml", err
    lines = ["\t".join(columns)]
    for row in rows:
        lines.append("\t".join(str(row.get(c, "")) for c in columns))
    return truncate("\n".join(lines), max_chars), "xlsx-zip-xml", None


def extract_html_text(html: str) -> str:
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|h[1-6]|li|tr|section|article)>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    import html as html_mod

    text = html_mod.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def extract_text(path: str, media: Optional[str] = None, max_bytes: int = MAX_TEXT_BYTES) -> Dict[str, Any]:
    """Extract plain text from a file. Never raises; reports failures honestly."""
    result: Dict[str, Any] = {
        "available": False,
        "text": "",
        "extractor": "none",
        "encoding": None,
        "truncated": False,
        "error": None,
        "chars": 0,
    }
    if media is None:
        try:
            media = media_type_of(path, os.path.getsize(path))
        except OSError as exc:
            result["error"] = "stat failed: %s" % exc
            return result
    max_chars = max_bytes
    try:
        if media in {"text", "markdown", "code", "yaml"}:
            data, truncated = _read_capped_bytes(path, max_bytes)
            if looks_binary(data):
                result["error"] = "binary content in text file"
                return result
            text, enc = decode_bytes(data)
            result.update(available=True, text=text, extractor="decode:" + enc, encoding=enc, truncated=truncated, chars=len(text))
            return result
        if media in {"json", "csv", "xml", "html"}:
            data, truncated = _read_capped_bytes(path, max_bytes)
            text, enc = decode_bytes(data)
            if media == "html":
                text = extract_html_text(text)
            result.update(available=True, text=text, extractor="decode:" + enc, encoding=enc, truncated=truncated, chars=len(text))
            return result
        if media == "pdf":
            text, extractor, err = _extract_pdf(path, max_chars)
            if text is None:
                result["error"] = err
                return result
            result.update(available=True, text=text, extractor=extractor, chars=len(text))
            return result
        if media == "word":
            text, extractor, err = _extract_docx(path, max_chars)
            if text is None:
                result["error"] = err
                return result
            result.update(available=True, text=text, extractor=extractor, chars=len(text))
            return result
        if media == "slide":
            text, extractor, err = _extract_pptx(path, max_chars)
            if text is None:
                result["error"] = err
                return result
            result.update(available=True, text=text, extractor=extractor, chars=len(text))
            return result
        if media == "excel":
            text, extractor, err = _extract_xlsx_text(path, max_chars)
            if text is None:
                result["error"] = err
                return result
            result.update(available=True, text=text, extractor=extractor, chars=len(text))
            return result
        if media == "image":
            text, extractor, err = _ocr_image(path, max_chars)
            if text is None:
                result["extractor"] = extractor
                result["error"] = err or "no OCR text"
                return result
            result.update(available=True, text=text, extractor=extractor, chars=len(text))
            return result
        if media in {"archive", "binary", "word_legacy", "excel_legacy", "slide_legacy", "empty"}:
            result["error"] = "no text extractor for media type '%s'" % media
            return result
        data, truncated = _read_capped_bytes(path, max_bytes)
        if looks_binary(data):
            result["error"] = "unclassified binary content"
            return result
        text, enc = decode_bytes(data)
        result.update(available=True, text=text, extractor="fallback:" + enc, encoding=enc, truncated=truncated, chars=len(text))
        return result
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
        return result


def zip_members(path: str, limit: int = 200) -> List[Dict[str, Any]]:
    try:
        with zipfile.ZipFile(path) as zf:
            out = []
            for info in zf.infolist()[:limit]:
                out.append({"name": info.filename, "size": info.file_size, "is_dir": info.is_dir()})
            return out
    except Exception:
        return []


def parse_front_matter(text: str) -> Optional[Dict[str, Any]]:
    """Parse a leading YAML-like front matter block (simple subset, no PyYAML needed)."""
    if not text:
        return None
    stripped = text.lstrip("\ufeff")
    if not stripped.startswith("---"):
        return None
    lines = stripped.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    end = None
    for i in range(1, min(len(lines), 200)):
        if lines[i].strip() in {"---", "..."}:
            end = i
            break
    if end is None:
        return None
    data: Dict[str, Any] = {}
    current_list_key: Optional[str] = None
    for raw in lines[1:end]:
        line = raw.rstrip()
        if not line.strip() or line.strip().startswith("#"):
            continue
        m_item = re.match(r"^\s*-\s+(.*)$", line)
        if m_item and current_list_key:
            data.setdefault(current_list_key, [])
            if isinstance(data[current_list_key], list):
                data[current_list_key].append(_strip_quotes(m_item.group(1)))
            continue
        m = re.match(r"^([A-Za-z0-9_\-\u4e00-\u9fff ]+)\s*:\s*(.*)$", line)
        if not m:
            continue
        key = m.group(1).strip()
        value = m.group(2).strip()
        current_list_key = None
        if value == "":
            data[key] = []
            current_list_key = key
            continue
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            data[key] = [_strip_quotes(p.strip()) for p in inner.split(",") if p.strip()] if inner else []
        elif value.lower() in {"true", "false"}:
            data[key] = value.lower() == "true"
        elif re.match(r"^-?\d+(\.\d+)?$", value):
            data[key] = float(value) if "." in value else int(value)
        else:
            data[key] = _strip_quotes(value)
    return data if data else None


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def _sniff_delimiter(sample: str) -> str:
    first = sample.splitlines()[0] if sample.splitlines() else ""
    counts = {d: first.count(d) for d in [",", ";", "\t", "|"]}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def read_table_file(path: str, media: Optional[str] = None) -> Dict[str, Any]:
    """Read a csv/tsv/xlsx/json tabular file into rows of dicts."""
    media = media or media_type_of(path, os.path.getsize(path))
    out: Dict[str, Any] = {"ok": False, "rows": [], "columns": [], "kind": media, "error": None}
    try:
        if media == "csv":
            data, _ = _read_capped_bytes(path, MAX_TEXT_BYTES)
            text, _ = decode_bytes(data)
            if not text.strip():
                out["ok"] = True
                return out
            delim = "\t" if path.lower().endswith(".tsv") else _sniff_delimiter(text)
            reader = csv.DictReader(io.StringIO(text), delimiter=delim)
            rows = []
            for row in reader:
                clean = {}
                for k, v in row.items():
                    if k is None:
                        continue
                    clean[norm_space(k)] = norm_space(v)
                if any(clean.values()):
                    rows.append(clean)
            out.update(ok=True, rows=rows, columns=[norm_space(c) for c in (reader.fieldnames or []) if c])
            return out
        if media == "excel":
            rows, columns, err = _xlsx_rows(path)
            out.update(ok=err is None, rows=rows, columns=columns, error=err)
            return out
        if media == "json":
            obj = read_json(path)
            if obj is None:
                data, _ = _read_capped_bytes(path, MAX_TEXT_BYTES)
                text, _ = decode_bytes(data)
                objs = []
                for line in text.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        objs.append(json.loads(line))
                    except Exception:
                        continue
                if objs:
                    obj = objs
            rows, columns = _json_rows(obj)
            if rows is not None:
                out.update(ok=True, rows=rows, columns=columns)
            else:
                out.update(ok=False, error="json is not tabular")
            return out
        if media == "yaml":
            data, _ = _read_capped_bytes(path, MAX_TEXT_BYTES)
            text, _ = decode_bytes(data)
            obj = None
            try:
                import yaml  # type: ignore

                obj = yaml.safe_load(text)
            except Exception:
                obj = _simple_yaml_load(text)
            rows, columns = _json_rows(obj)
            if rows is not None:
                out.update(ok=True, rows=rows, columns=columns)
            else:
                out.update(ok=False, error="yaml is not tabular")
            return out
        if media in {"markdown", "text"}:
            data, _ = _read_capped_bytes(path, MAX_TEXT_BYTES)
            text, _ = decode_bytes(data)
            rows, columns = _markdown_table_rows(text)
            if rows:
                out.update(ok=True, rows=rows, columns=columns)
            else:
                out.update(ok=False, error="no markdown table found")
            return out
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
    return out


def _markdown_table_rows(text: str) -> Tuple[List[Dict[str, str]], List[str]]:
    """Parse the first markdown pipe table in text into row dicts."""
    lines = text.splitlines()
    i = 0
    while i + 2 < len(lines):
        header_line = lines[i].strip()
        sep_line = lines[i + 1].strip()
        if header_line.startswith("|") and re.match(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$", sep_line):
            def split_row(line: str) -> List[str]:
                s2 = line.strip()
                if s2.startswith("|"):
                    s2 = s2[1:]
                if s2.endswith("|"):
                    s2 = s2[:-1]
                return [norm_space(c) for c in s2.split("|")]

            headers = split_row(header_line)
            rows: List[Dict[str, str]] = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                cells = split_row(lines[j])
                if any(cells):
                    row = {}
                    for k, h in enumerate(headers):
                        row[h or ("col%d" % (k + 1))] = cells[k] if k < len(cells) else ""
                    rows.append(row)
                j += 1
            if rows and len(headers) >= 2:
                return rows, headers
            i = j
            continue
        i += 1
    return [], []


def _simple_yaml_load(text: str) -> Any:
    """Very small YAML subset loader: list of mappings and mapping of scalars."""
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        return None
    # list of mappings
    if lines[0].lstrip().startswith("- "):
        items: List[Dict[str, Any]] = []
        cur: Optional[Dict[str, Any]] = None
        for ln in lines:
            stripped = ln.strip()
            if stripped.startswith("- "):
                if cur is not None:
                    items.append(cur)
                cur = {}
                rest = stripped[2:].strip()
                if ":" in rest:
                    k, v = rest.split(":", 1)
                    cur[k.strip()] = _yaml_scalar(v.strip())
            elif ":" in stripped and cur is not None:
                k, v = stripped.split(":", 1)
                cur[k.strip()] = _yaml_scalar(v.strip())
        if cur is not None:
            items.append(cur)
        return items
    # mapping of scalars (may contain nested lists -> ignored levels kept as raw)
    obj: Dict[str, Any] = {}
    for ln in lines:
        stripped = ln.strip()
        if stripped.startswith("- "):
            continue
        if ":" in stripped:
            k, v = stripped.split(":", 1)
            obj[k.strip()] = _yaml_scalar(v.strip())
    return obj


def _yaml_scalar(v: str) -> Any:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in {"'", '"'}:
        return v[1:-1]
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        return [_yaml_scalar(x.strip()) for x in inner.split(",") if x.strip()] if inner else []
    if v.lower() in {"true", "false"}:
        return v.lower() == "true"
    if re.match(r"^-?\d+$", v):
        try:
            return int(v)
        except Exception:
            return v
    if re.match(r"^-?\d+\.\d+$", v):
        try:
            return float(v)
        except Exception:
            return v
    return v


def _json_rows(obj: Any) -> Tuple[Optional[List[Dict[str, Any]]], List[str]]:
    candidates: Any = obj
    if isinstance(obj, dict):
        for key in ("rows", "records", "items", "documents", "files", "entries", "data", "results"):
            if key in obj and isinstance(obj[key], list):
                candidates = obj[key]
                break
        else:
            candidates = None
    if isinstance(candidates, list) and candidates and all(isinstance(x, dict) for x in candidates):
        cols: List[str] = []
        for item in candidates:
            for k in item.keys():
                if k not in cols:
                    cols.append(str(k))
        return [dict(r) for r in candidates], cols
    return None, []


# ---------------------------------------------------------------------------
# Filename / version / content heuristics
# ---------------------------------------------------------------------------

_VERSION_NUM_RE = re.compile(r"(?:^|[_\-\s.（(])(?:v|ver|version|rev|r)(\d+(?:\.\d+)*)(?=$|[_\-\s.）)])", re.IGNORECASE)
_VERSION_ZH_RE = re.compile(r"(?:第\s*(\d+(?:\.\d+)*)\s*版|版本\s*[_\-\s]?(\d+(?:\.\d+)*))")
_DRAFT_RE = re.compile(r"(draft|草稿|初稿)", re.IGNORECASE)
_FINAL_RE = re.compile(r"(final|定稿|终稿|正式版|finalized)", re.IGNORECASE)
_REVISED_RE = re.compile(r"(revised|revision|修订|修改稿)", re.IGNORECASE)
_COPY_RE = re.compile(r"(?:^|[\s_\-（(])(copy|副本|拷贝|备份|backup|bak|\(\d+\)|（\d+）)(?:$|[\s_\-）)])", re.IGNORECASE)
_OLD_RE = re.compile(r"(?:^|[\s_\-（(])(old|旧版|旧|legacy)(?:$|[\s_\-）)])", re.IGNORECASE)
_NEW_RE = re.compile(r"(?:^|[\s_\-（(])(new|新版|新)(?:$|[\s_\-）)])", re.IGNORECASE)
_DATE_IN_NAME_RE = re.compile(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})")
_YEAR_IN_NAME_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


def extract_version_tokens(name: str) -> Dict[str, Any]:
    ext = os.path.splitext(name)[1]
    stem = os.path.splitext(name)[0]
    version_number: Optional[float] = None
    version_label: Optional[str] = None
    m = _VERSION_NUM_RE.search(stem)
    if m:
        version_label = "v" + m.group(1)
        try:
            version_number = float(m.group(1))
        except ValueError:
            version_number = None
    else:
        m2 = _VERSION_ZH_RE.search(stem)
        if m2:
            token = m2.group(1) or m2.group(2)
            version_label = "v" + token
            try:
                version_number = float(token)
            except ValueError:
                version_number = None
    if version_label is None:
        if _FINAL_RE.search(stem):
            version_label = "final"
        elif _DRAFT_RE.search(stem):
            version_label = "draft"
        elif _REVISED_RE.search(stem):
            version_label = "revised"
        elif _NEW_RE.search(stem):
            version_label = "new"
        elif _OLD_RE.search(stem):
            version_label = "old"
    date_m = _DATE_IN_NAME_RE.search(stem)
    date_hint = None
    if date_m:
        date_hint = "%s-%s-%s" % (date_m.group(1), date_m.group(2), date_m.group(3))
    year_m = _YEAR_IN_NAME_RE.search(stem)
    is_copy = bool(_COPY_RE.search(stem))
    is_old = bool(_OLD_RE.search(stem))
    status_hint = None
    if _FINAL_RE.search(stem):
        status_hint = "final"
    elif _DRAFT_RE.search(stem):
        status_hint = "draft"
    elif is_old:
        status_hint = "old"
    return {
        "version_number": version_number,
        "version_label": version_label,
        "date_hint": date_hint,
        "year_hint": int(year_m.group(1)) if year_m else None,
        "is_copy": is_copy,
        "is_old": is_old,
        "status_hint": status_hint,
    }


_STRIP_TOKEN_RE = re.compile(
    r"(?:(?:^|[_\-\s.（(])(?:v|ver|version|rev|r)\d+(?:\.\d+)*[)）]?"
    r"|第\s*\d+\s*版[)）]?|版本\s*[_\-\s]?\d+[)）]?"
    r"|final|finalized|draft|revised|revision|copy|backup|bak|old|new"
    r"|定稿|终稿|正式版|草稿|初稿|修订|修订版|修改稿|副本|拷贝|备份|旧版|新版|旧|新"
    r"|\(\d+\)|（\d+）| - Copy| - copy)(?=$|[_\-\s.）)])",
    re.IGNORECASE,
)


def normalize_stem_for_grouping(name: str) -> str:
    """Strip version / copy / status markers from a filename stem for grouping."""
    stem = os.path.splitext(os.path.basename(name))[0]
    s = nfc(stem)
    prev = None
    while prev != s:
        prev = s
        s = _STRIP_TOKEN_RE.sub("", s)
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", s, flags=re.UNICODE).lower()
    return s or nfc(stem).lower()


_AUTHOR_LINE_RE = re.compile(r"^\s*(?:authors?|author|作者|撰写人?|编写人?|负责人|负责人姓名)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_YEAR_LINE_RE = re.compile(r"^\s*(?:year|年份|年度)\s*[:：]\s*((?:19|20)\d{2})\b", re.IGNORECASE | re.MULTILINE)
_DATE_LINE_RE = re.compile(r"^\s*(?:date|日期|发布日期|完成日期|创建日期|成文日期|最后修改)\s*[:：]\s*([0-9]{4}[-/.年][0-9]{1,2}(?:[-/.月][0-9]{1,2}日?)?)", re.IGNORECASE | re.MULTILINE)
_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
_PROJECT_LINE_RE = re.compile(r"^\s*(?:project|项目|课题|基金)\s*(?:name|名称)?\s*[:：]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_PROJECT_ID_LINE_RE = re.compile(r"^\s*(?:project|grant|fund|项目|课题|基金)\s*(?:no\.?|number|id|编号|号)\s*[:：#]?\s*([A-Za-z0-9_.\-]{2,})\s*$", re.IGNORECASE | re.MULTILINE)
_INSTRUMENT_LINE_RE = re.compile(r"^\s*(?:instrument|equipment|device|仪器|设备|型号|model)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_TAGS_LINE_RE = re.compile(r"^\s*(?:keywords?|tags?|关键词|标签)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_VERSION_LINE_RE = re.compile(r"^\s*(?:version|版本|版次)\s*[:：]\s*([^\s]+)\s*$", re.IGNORECASE | re.MULTILINE)
_DOCID_LINE_RE = re.compile(r"^\s*(?:document[\s_-]*id|doc[\s_-]*id|文档编号|文件编号|编号|id)\s*[:：]\s*([A-Za-z0-9_.\-]{2,})\s*$", re.IGNORECASE | re.MULTILINE)
_TITLE_LINE_RE = re.compile(r"^\s*(?:title|标题|题目|名称)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_DOCTYPE_LINE_RE = re.compile(r"^\s*(?:doc[\s_-]*type|document[\s_-]*type|data[\s_-]*type|资料类型|数据类型|文档类型|类型)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, max(0, index)) + 1


def _split_list(value: str) -> List[str]:
    parts = re.split(r"[;；]|(?:\s*,\s*)|(?:\s+and\s+)|、", value)
    return [p.strip(" .;；,，") for p in parts if p and p.strip(" .;；,，")]


def content_metadata(path: str, text: str) -> Dict[str, Dict[str, Any]]:
    """Heuristically extract metadata fields from filename + text content.

    Returns {field: {value, source, locator, method, confidence}}.
    Never invents values: a field is only present when evidence was found.
    """
    name = os.path.basename(path)
    stem = os.path.splitext(name)[0]
    out: Dict[str, Dict[str, Any]] = {}
    ver = extract_version_tokens(name)

    def put(field: str, value: Any, locator: str, method: str, confidence: str = "medium") -> None:
        if value is None:
            return
        if isinstance(value, str) and not value.strip():
            return
        if field in out:
            return
        out[field] = {
            "value": value,
            "source": name,
            "locator": locator,
            "method": method,
            "confidence": confidence,
        }

    # --- filename evidence -------------------------------------------------
    if ver.get("version_number") is not None or ver.get("version_label"):
        put("version_label", ver.get("version_label"), "filename", "filename_version_regex", "medium")
    if ver.get("year_hint"):
        put("year_from_filename", ver["year_hint"], "filename", "filename_year_regex", "low")
    if ver.get("date_hint"):
        put("date_from_filename", ver["date_hint"], "filename", "filename_date_regex", "low")
    if ver.get("is_copy"):
        put("copy_marker", True, "filename", "filename_copy_regex", "medium")

    # --- structured content (front matter / json) ---------------------------
    front = None
    if text:
        stripped = text.lstrip("\ufeff").strip()
        if stripped.startswith("{"):
            try:
                obj = json.loads(stripped[:1_000_000])
                if isinstance(obj, dict):
                    front = obj
            except Exception:
                front = None
        if front is None:
            front = parse_front_matter(text)
    if front:
        key_map = {
            "doc_id": ["doc_id", "document_id", "id", "documentId", "docId"],
            "doc_type": ["doc_type", "document_type", "data_type", "type", "category", "资料类型", "类型"],
            "title": ["title", "name", "标题"],
            "authors": ["authors", "author", "作者"],
            "year": ["year", "年份"],
            "date": ["date", "日期", "published", "created"],
            "project": ["project", "project_name", "项目", "课题"],
            "project_id": ["project_id", "grant", "grant_id", "项目编号"],
            "instrument": ["instrument", "device", "仪器", "型号"],
            "version_label": ["version", "version_label", "版本"],
            "status": ["status", "状态"],
            "tags": ["tags", "keywords", "关键词", "标签"],
            "doi": ["doi", "DOI"],
            "language": ["language", "lang", "语言"],
            "source": ["source", "来源", "origin"],
            "abstract": ["abstract", "summary", "摘要"],
        }
        for field, keys in key_map.items():
            for key in keys:
                if key in front and front[key] not in (None, "", [], {}):
                    val = front[key]
                    if isinstance(val, list):
                        val = [norm_space(v) for v in val if norm_space(v)]
                    elif isinstance(val, str):
                        val = norm_space(val)
                    put(field, val, "front_matter.%s" % key, "front_matter", "high")
                    break

    if not text:
        return out

    # --- line-based evidence ------------------------------------------------
    m = _TITLE_LINE_RE.search(text)
    if m:
        put("title", norm_space(m.group(1))[:200], "line %d" % _line_of(text, m.start()), "line_regex:title", "high")

    if "title" not in out:
        md = re.search(r"^\s*#\s+(.{2,200}?)\s*$", text, re.MULTILINE)
        if md:
            put("title", norm_space(md.group(1)), "line %d" % _line_of(text, md.start()), "markdown_heading", "high")
        else:
            for i, line in enumerate(text.splitlines()[:12], start=1):
                s = norm_space(line)
                if not s or len(s) < 3 or len(s) > 140:
                    continue
                if s.startswith(("{", "}", "|", "---", "===")) or re.match(r"^[A-Za-z_ ]+[:：]\s", s):
                    continue
                if s.count(",") >= 2 or s.count("\t") >= 2:
                    continue  # table header row, not a title
                if re.match(r"^\[?\d+\]?[\.)、]", s):
                    continue
                put("title", s, "line %d" % i, "first_content_line", "medium")
                break

    m = _AUTHOR_LINE_RE.search(text)
    if m:
        authors = _split_list(m.group(1))
        if authors:
            put("authors", authors, "line %d" % _line_of(text, m.start()), "line_regex:authors", "high")

    m = _YEAR_LINE_RE.search(text)
    if m:
        put("year", int(m.group(1)), "line %d" % _line_of(text, m.start()), "line_regex:year", "high")
    else:
        m = _DATE_LINE_RE.search(text)
        if m:
            raw = m.group(1)
            ym = re.search(r"((?:19|20)\d{2})", raw)
            if ym:
                put("date", raw, "line %d" % _line_of(text, m.start()), "line_regex:date", "high")
                put("year", int(ym.group(1)), "line %d" % _line_of(text, m.start()), "line_regex:date", "high")
    if "year" not in out:
        ym = re.search(r"(?<!\d)((?:19|20)\d{2})(?:\s*年|\s*[-/.]\s*\d{1,2})", text[:2000])
        if ym:
            put("year", int(ym.group(1)), "char %d" % ym.start(), "content_year_regex", "low")

    m = _DOI_RE.search(text)
    if m:
        put("doi", m.group(1).rstrip(".,;)"), "char %d" % m.start(), "regex:doi", "high")

    m = _PROJECT_ID_LINE_RE.search(text)
    if m:
        put("project_id", m.group(1), "line %d" % _line_of(text, m.start()), "line_regex:project_id", "high")
    m = _PROJECT_LINE_RE.search(text)
    if m:
        put("project", norm_space(m.group(1))[:120], "line %d" % _line_of(text, m.start()), "line_regex:project", "high")

    m = _INSTRUMENT_LINE_RE.search(text)
    if m:
        put("instrument", norm_space(m.group(1))[:120], "line %d" % _line_of(text, m.start()), "line_regex:instrument", "high")

    m = _TAGS_LINE_RE.search(text)
    if m:
        tags = _split_list(m.group(1))
        if tags:
            put("tags", tags, "line %d" % _line_of(text, m.start()), "line_regex:tags", "medium")

    m = _VERSION_LINE_RE.search(text)
    if m:
        put("version_label", norm_space(m.group(1)), "line %d" % _line_of(text, m.start()), "line_regex:version", "high")

    m = _DOCTYPE_LINE_RE.search(text)
    if m:
        put("doc_type", norm_space(m.group(1))[:80], "line %d" % _line_of(text, m.start()), "line_regex:doc_type", "high")

    m = _DOCID_LINE_RE.search(text)
    if m:
        put("doc_id", m.group(1), "line %d" % _line_of(text, m.start()), "line_regex:doc_id", "high")

    # language heuristic
    sample = text[:4000]
    cjk = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in sample if ch.isascii() and ch.isalpha())
    if cjk + latin > 50:
        put("language", "zh" if cjk > latin * 0.4 else "en", "char 0-4000", "language_heuristic", "medium")

    # abstract / summary block (first ~1000 chars after a heading)
    m = re.search(r"(?im)^\s*(?:abstract|summary|摘要)\s*[:：]?\s*$", text)
    if m:
        after = text[m.end(): m.end() + 1200].strip()
        first_para = after.split("\n\n")[0].strip() if after else ""
        if first_para:
            put("abstract", truncate(norm_space(first_para), 600), "line %d" % _line_of(text, m.start()), "section:abstract", "medium")
    return out