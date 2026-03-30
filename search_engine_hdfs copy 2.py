import argparse
import csv
import fnmatch
import hashlib
import json
import math
import os
import shlex
import subprocess
import re
import tempfile
from collections import defaultdict, Counter
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile, ZipFile

SUPPORTED_EXTENSIONS = {
    ".txt",
    ".md",
    ".rst",
    ".log",
    ".csv",
    ".tsv",
    ".json",
    ".xml",
    ".html",
    ".htm",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".tif",
    ".tiff",
    ".webp",
    ".pdf",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".odt",
    ".odp",
    ".ods",
}

INDEX_SCHEMA_VERSION = 1
SKIP_DIR_NAMES = {".git", ".venv", "__pycache__", "node_modules"}
DEFAULT_SKIP_PATTERNS = [
    "*.parts",
    "*.tmp",
    "*.temp",
    "*.crdownload",
    "*.partial",
    "*.download",
    "*.cache",
    "*.dat",
]


def _import_optional(module_name):
    try:
        return __import__(module_name)
    except ImportError:
        return None


def normalize_root_key(root_path):
    resolved = Path(root_path).resolve()
    key = str(resolved)
    if os.name == "nt" and not key.startswith("\\\\"):
        return key.lower()
    return key


def normalize_hdfs_root_key(root_path):
    root = str(root_path).strip()
    if not root:
        raise ValueError("HDFS root path is required")
    if root.startswith("hdfs://"):
        return root.rstrip("/") or root
    if not root.startswith("/"):
        root = "/" + root
    return root.rstrip("/") or "/"


def compute_file_hash(file_path, chunk_size=1024 * 1024):
    digest = hashlib.sha256()
    with open(file_path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def is_probably_binary(file_path, sample_size=4096):
    try:
        with open(file_path, "rb") as handle:
            chunk = handle.read(sample_size)
    except OSError:
        return True

    if not chunk:
        return False
    if b"\x00" in chunk:
        return True

    text_bytes = set(range(32, 127)) | {9, 10, 13, 12, 8}
    non_text = sum(byte not in text_bytes for byte in chunk)
    return (non_text / len(chunk)) > 0.30


def extract_pdf_text(file_path):
    pypdf = _import_optional("pypdf")
    if pypdf is not None:
        pages = []
        reader = pypdf.PdfReader(str(file_path))
        for page in reader.pages:
            pages.append(page.extract_text() or "")
        return "\n".join(pages)

    # Fallback: if Poppler is installed, pdftotext can still extract content.
    cmd = subprocess.run(
        ["pdftotext", str(file_path), "-"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    if cmd.returncode == 0:
        return cmd.stdout or ""

    raise RuntimeError("PDF support requires 'pypdf' or 'pdftotext'")


def extract_image_ocr_text(file_path):
    pil = _import_optional("PIL")
    pytesseract = _import_optional("pytesseract")
    if pil is None or pytesseract is None:
        raise RuntimeError("Image OCR requires 'Pillow' and 'pytesseract'")

    image = pil.Image.open(str(file_path))
    return pytesseract.image_to_string(image)


def extract_pdf_ocr_text(file_path):
    pdf2image = _import_optional("pdf2image")
    pytesseract = _import_optional("pytesseract")
    if pdf2image is None or pytesseract is None:
        raise RuntimeError("Scanned PDF OCR requires 'pdf2image' and 'pytesseract'")

    pages = pdf2image.convert_from_path(str(file_path))
    chunks = []
    for page in pages:
        text = pytesseract.image_to_string(page)
        if text:
            chunks.append(text)
    return "\n".join(chunks)


def extract_docx_text(file_path):
    docx = _import_optional("docx")
    if docx is None:
        raise RuntimeError("DOCX support requires 'python-docx'")
    document = docx.Document(str(file_path))
    return "\n".join(paragraph.text for paragraph in document.paragraphs)


def extract_pptx_text(file_path):
    pptx = _import_optional("pptx")
    if pptx is None:
        raise RuntimeError("PPTX support requires 'python-pptx'")

    prs = pptx.Presentation(str(file_path))
    chunks = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text:
                chunks.append(shape.text)
    return "\n".join(chunks)


def extract_xlsx_text(file_path):
    openpyxl = _import_optional("openpyxl")
    if openpyxl is None:
        raise RuntimeError("XLSX support requires 'openpyxl'")

    workbook = openpyxl.load_workbook(filename=str(file_path), read_only=True, data_only=True)
    chunks = []
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(values_only=True):
            values = [str(cell) for cell in row if cell is not None]
            if values:
                chunks.append(" ".join(values))
    return "\n".join(chunks)


def extract_csv_text(file_path, delimiter=","):
    chunks = []
    with open(file_path, "r", encoding="utf-8", errors="ignore", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        for row in reader:
            if row:
                chunks.append(" ".join(row))
    return "\n".join(chunks)


def extract_html_xml_text(file_path):
    raw = Path(file_path).read_text(encoding="utf-8", errors="ignore")
    # Basic tag stripping for indexing; avoids a heavy parser dependency.
    stripped = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", stripped).strip()


def extract_json_text(file_path):
    raw = Path(file_path).read_text(encoding="utf-8", errors="ignore")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    return json.dumps(data, ensure_ascii=False)


def extract_office_xml_text(file_path):
    # Fallback for OOXML zip containers if dedicated parser is unavailable.
    chunks = []
    try:
        with ZipFile(file_path) as archive:
            for member in archive.namelist():
                if member.endswith(".xml"):
                    try:
                        xml_text = archive.read(member).decode("utf-8", errors="ignore")
                    except OSError:
                        continue
                    xml_text = re.sub(r"<[^>]+>", " ", xml_text)
                    xml_text = re.sub(r"\s+", " ", xml_text).strip()
                    if xml_text:
                        chunks.append(xml_text)
    except (BadZipFile, OSError) as exc:
        raise RuntimeError(f"OOXML fallback failed: {exc}") from exc
    return "\n".join(chunks)


def extract_with_soffice(file_path):
    with tempfile.TemporaryDirectory() as temp_dir:
        convert = subprocess.run(
            [
                "soffice",
                "--headless",
                "--convert-to",
                "txt:Text",
                "--outdir",
                temp_dir,
                str(file_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            check=False,
        )
        if convert.returncode != 0:
            raise RuntimeError("Office conversion requires LibreOffice (soffice)")

        txt_file = Path(temp_dir) / f"{Path(file_path).stem}.txt"
        if not txt_file.exists():
            raise RuntimeError("Office conversion did not produce text output")
        return txt_file.read_text(encoding="utf-8", errors="ignore")


def extract_document_text(file_path):
    ext = Path(file_path).suffix.lower()

    if ext in {".txt", ".md", ".rst", ".log"}:
        return Path(file_path).read_text(encoding="utf-8", errors="ignore")
    if ext == ".csv":
        return extract_csv_text(file_path, delimiter=",")
    if ext == ".tsv":
        return extract_csv_text(file_path, delimiter="\t")
    if ext == ".json":
        return extract_json_text(file_path)
    if ext in {".html", ".htm", ".xml"}:
        return extract_html_xml_text(file_path)
    if ext == ".pdf":
        text = extract_pdf_text(file_path) or ""
        if text.strip():
            return text
        return extract_pdf_ocr_text(file_path)
    if ext in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}:
        return extract_image_ocr_text(file_path)
    if ext == ".docx":
        try:
            return extract_docx_text(file_path)
        except Exception:
            return extract_office_xml_text(file_path)
    if ext in {".doc", ".odt"}:
        return extract_with_soffice(file_path)
    if ext == ".pptx":
        try:
            return extract_pptx_text(file_path)
        except Exception:
            return extract_office_xml_text(file_path)
    if ext in {".ppt", ".odp"}:
        return extract_with_soffice(file_path)
    if ext in {".xlsx", ".xlsm"}:
        try:
            return extract_xlsx_text(file_path)
        except Exception:
            return extract_office_xml_text(file_path)
    if ext in {".xls", ".ods"}:
        return extract_with_soffice(file_path)

    if is_probably_binary(file_path):
        raise RuntimeError("Binary file is not indexable as text")

    # Best-effort fallback for other text-like files.
    return Path(file_path).read_text(encoding="utf-8", errors="ignore")

def get_file_id(root, file_path):
    rel_path = file_path.relative_to(root).as_posix()
    if os.name == "nt" and str(root).startswith("\\\\"):
        return rel_path
    if os.name == "nt":
        return rel_path.lower()
    return rel_path


def get_hdfs_file_id(root_path, file_path):
    root = normalize_hdfs_root_key(root_path)
    path = str(file_path)
    if path.startswith(root + "/"):
        return path[len(root) + 1 :]
    if path == root:
        return Path(path).name or path
    return path


def _looks_like_hdfs_path(path):
    value = str(path).strip()
    return value.startswith("hdfs://") or value.startswith("/")


def _split_cli_command(command_text):
    text = str(command_text or "").strip()
    if not text:
        return ["hdfs"]
    return shlex.split(text)


def _hdfs_cli_prefix(hdfs_cmd):
    parts = _split_cli_command(hdfs_cmd)
    if parts == ["hdfs"]:
        return ["hdfs", "dfs"]
    if parts == ["hadoop"]:
        return ["hadoop", "fs"]
    return parts


def _hdfs_cli_command(hdfs_cmd, action_parts):
    return _hdfs_cli_prefix(hdfs_cmd) + list(action_parts)


def _hdfs_available(hdfs_cmd):
    try:
        probe = subprocess.run(
            _hdfs_cli_command(hdfs_cmd, ["-ls", "/"]),
            capture_output=True,
            text=True,
            check=False,
        )
        return probe.returncode == 0
    except OSError:
        return False


def _parse_hdfs_datetime(date_text, time_text):
    try:
        dt = datetime.strptime(f"{date_text} {time_text}", "%Y-%m-%d %H:%M")
    except ValueError:
        return 0.0
    return dt.replace(tzinfo=timezone.utc).timestamp()


def list_hdfs_files(root_path, hdfs_cmd="hdfs"):
    root = normalize_hdfs_root_key(root_path)
    cmd = _hdfs_cli_command(hdfs_cmd, ["-ls", "-R", root])
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    if result.returncode != 0:
        error = (result.stderr or "").strip() or "Failed to list files in HDFS"
        raise RuntimeError(error)

    records = []
    for line in result.stdout.splitlines():
        text = line.strip()
        if not text or text.startswith("Found "):
            continue
        parts = text.split(maxsplit=7)
        if len(parts) < 8:
            continue
        permissions, _, _, _, size, date_text, time_text, full_path = parts
        if permissions.startswith("d"):
            continue
        records.append(
            {
                "path": full_path,
                "size": int(size),
                "last_modified": _parse_hdfs_datetime(date_text, time_text),
            }
        )
    return records


def read_hdfs_text_file(file_path, hdfs_cmd="hdfs"):
    result = subprocess.run(
        _hdfs_cli_command(hdfs_cmd, ["-cat", str(file_path)]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    if result.returncode != 0:
        error = (result.stderr or "").strip() or "Failed to read HDFS file"
        raise RuntimeError(error)
    return result.stdout


def file_signature(file_path):
    stat = file_path.stat()
    return {
        "last_modified": stat.st_mtime,
        "file_size": stat.st_size,
    }


def has_changed(existing_meta, current_signature):
    if not existing_meta:
        return True
    old_size = existing_meta.get("file_size")
    old_mtime = existing_meta.get("last_modified")
    return old_size != current_signature["file_size"] or abs(old_mtime - current_signature["last_modified"]) > 1e-6


def add_doc_to_inverted_index(root_entry, file_id, term_freq):
    index = root_entry["index"]
    doc_freq = root_entry["doc_freq"]
    doc_lengths = root_entry["doc_lengths"]

    doc_lengths[file_id] = sum(term_freq.values())
    for term, freq in term_freq.items():
        postings = index.setdefault(term, {})
        postings[file_id] = freq
    for term, postings in index.items():
        doc_freq[term] = len(postings)


def remove_doc_from_inverted_index(root_entry, file_id):
    index = root_entry["index"]
    doc_freq = root_entry["doc_freq"]
    doc_lengths = root_entry["doc_lengths"]

    for term in list(index.keys()):
        postings = index[term]
        if file_id in postings:
            postings.pop(file_id, None)
        if postings:
            doc_freq[term] = len(postings)
        else:
            index.pop(term, None)
            doc_freq.pop(term, None)

    doc_lengths.pop(file_id, None)


def load_or_create_index(index_path):
    if not index_path.exists():
        return {"schema_version": INDEX_SCHEMA_VERSION, "roots": {}}

    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"schema_version": INDEX_SCHEMA_VERSION, "roots": {}}

    if not isinstance(data, dict):
        return {"schema_version": INDEX_SCHEMA_VERSION, "roots": {}}

    if "roots" not in data or not isinstance(data.get("roots"), dict):
        return {"schema_version": INDEX_SCHEMA_VERSION, "roots": {}}

    data["schema_version"] = INDEX_SCHEMA_VERSION
    return data


def save_index(index_path, data):
    index_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def get_or_create_root_entry(index_data, root_key, root_path):
    roots = index_data.setdefault("roots", {})
    if root_key not in roots:
        roots[root_key] = {
            "root_path": str(root_path),
            "indexed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "files": {},
            "index": {},
            "doc_freq": {},
            "doc_lengths": {},
        }
    return roots[root_key]


def parse_file_to_term_freq(file_path):
    text = extract_document_text(file_path)
    words = preprocess(text)
    counts = Counter(words)
    return dict(counts)


def parse_text_to_term_freq(text):
    words = preprocess(text)
    return dict(Counter(words))


def _matches_skip_pattern(file_path, root, skip_patterns):
    if not skip_patterns:
        return False
    rel_path = file_path.relative_to(root).as_posix()
    name = file_path.name
    lower_rel = rel_path.lower()
    lower_name = name.lower()
    for pattern in skip_patterns:
        p = pattern.strip().lower()
        if not p:
            continue
        if fnmatch.fnmatch(lower_name, p) or fnmatch.fnmatch(lower_rel, p):
            return True
    return False


def incremental_index_root(root_path, root_entry, index_path, force_rebuild=False, skip_patterns=None):
    root = Path(root_path).resolve()
    files_meta = root_entry["files"]

    if force_rebuild:
        files_meta.clear()
        root_entry["index"] = {}
        root_entry["doc_freq"] = {}
        root_entry["doc_lengths"] = {}

    seen_ids = set()
    added = 0
    updated = 0
    unchanged = 0
    failed = 0
    failed_records = []

    for file_path in root.rglob("*"):
        if not file_path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in file_path.parts):
            continue
        if _matches_skip_pattern(file_path, root, skip_patterns or []):
            continue
        if file_path.resolve() == index_path.resolve():
            continue

        file_id = get_file_id(root, file_path)
        if file_id in seen_ids:
            continue
        seen_ids.add(file_id)

        signature = file_signature(file_path)
        current = files_meta.get(file_id)

        if not has_changed(current, signature):
            unchanged += 1
            continue

        try:
            term_freq = parse_file_to_term_freq(file_path)
        except Exception as exc:
            failed += 1
            failed_records.append(
                {
                    "relative_path": file_path.relative_to(root).as_posix(),
                    "error": str(exc),
                }
            )
            continue

        if current is not None:
            remove_doc_from_inverted_index(root_entry, file_id)
            updated += 1
        else:
            added += 1

        add_doc_to_inverted_index(root_entry, file_id, term_freq)
        files_meta[file_id] = {
            "relative_path": file_path.relative_to(root).as_posix(),
            "file_name": file_path.name,
            "last_modified": signature["last_modified"],
            "file_size": signature["file_size"],
            "content_hash": compute_file_hash(file_path),
        }

    stale_ids = set(files_meta.keys()) - seen_ids
    removed = 0
    for file_id in stale_ids:
        files_meta.pop(file_id, None)
        remove_doc_from_inverted_index(root_entry, file_id)
        removed += 1

    root_entry["indexed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {
        "added": added,
        "updated": updated,
        "removed": removed,
        "unchanged": unchanged,
        "failed": failed,
        "total_indexed": len(root_entry["files"]),
        "failed_records": failed_records,
    }


def incremental_index_hdfs_root(root_path, root_entry, force_rebuild=False, skip_patterns=None, hdfs_cmd="hdfs"):
    root = normalize_hdfs_root_key(root_path)
    files_meta = root_entry["files"]

    if force_rebuild:
        files_meta.clear()
        root_entry["index"] = {}
        root_entry["doc_freq"] = {}
        root_entry["doc_lengths"] = {}

    seen_ids = set()
    added = 0
    updated = 0
    unchanged = 0
    failed = 0
    failed_records = []

    for record in list_hdfs_files(root, hdfs_cmd=hdfs_cmd):
        full_path = record["path"]
        fake_file_path = Path(full_path)
        if _matches_skip_pattern(fake_file_path, Path(root), skip_patterns or []):
            continue

        file_id = get_hdfs_file_id(root, full_path)
        if file_id in seen_ids:
            continue
        seen_ids.add(file_id)

        signature = {
            "last_modified": record["last_modified"],
            "file_size": record["size"],
        }
        current = files_meta.get(file_id)

        if not has_changed(current, signature):
            unchanged += 1
            continue

        try:
            text = read_hdfs_text_file(full_path, hdfs_cmd=hdfs_cmd)
            term_freq = parse_text_to_term_freq(text)
        except Exception as exc:
            failed += 1
            failed_records.append({"relative_path": file_id, "error": str(exc)})
            continue

        if current is not None:
            remove_doc_from_inverted_index(root_entry, file_id)
            updated += 1
        else:
            added += 1

        add_doc_to_inverted_index(root_entry, file_id, term_freq)
        files_meta[file_id] = {
            "relative_path": file_id,
            "file_name": Path(file_id).name,
            "last_modified": signature["last_modified"],
            "file_size": signature["file_size"],
            "content_hash": "",
        }

    stale_ids = set(files_meta.keys()) - seen_ids
    removed = 0
    for file_id in stale_ids:
        files_meta.pop(file_id, None)
        remove_doc_from_inverted_index(root_entry, file_id)
        removed += 1

    root_entry["indexed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {
        "added": added,
        "updated": updated,
        "removed": removed,
        "unchanged": unchanged,
        "failed": failed,
        "total_indexed": len(root_entry["files"]),
        "failed_records": failed_records,
    }


def write_failed_log(log_path, root_path, failed_records):
    if not failed_records:
        if log_path.exists():
            log_path.unlink(missing_ok=True)
        return

    lines = [
        f"Root: {root_path}",
        f"Failed files: {len(failed_records)}",
        "",
    ]
    for item in failed_records:
        rel_path = item.get("relative_path", "")
        err = item.get("error", "Unknown error")
        lines.append(f"{rel_path}\t{err}")

    log_path.write_text("\n".join(lines), encoding="utf-8")


# -----------------------------
# STEP 2: PREPROCESS TEXT
# -----------------------------
def preprocess(text):
    text = text.lower()
    words = re.findall(r'\b\w+\b', text)
    return words


# -----------------------------
# STEP 3: BUILD INVERTED INDEX
# -----------------------------
def build_index(docs):
    index = defaultdict(dict)
    doc_lengths = {}

    for doc, content in docs.items():
        words = preprocess(content)
        doc_lengths[doc] = len(words)
        word_count = Counter(words)

        for word, count in word_count.items():
            index[word][doc] = count

    doc_freq = {word: len(docs_with_word) for word, docs_with_word in index.items()}
    return index, doc_freq, doc_lengths


# -----------------------------
# STEP 4: SEARCH + RANKING
# -----------------------------
def _idf_bm25(df, total_docs):
    return math.log(1 + ((total_docs - df + 0.5) / (df + 0.5)))


def _bm25_score(tf, df, doc_len, avg_doc_len, total_docs, k1=1.5, b=0.75):
    idf = _idf_bm25(df, total_docs)
    denom = tf + k1 * (1 - b + b * (doc_len / max(avg_doc_len, 1e-9)))
    return idf * ((tf * (k1 + 1)) / denom)


def search(query, index, doc_freq, doc_lengths, total_docs):
    query_words = preprocess(query)
    if not query_words:
        return []

    scores = defaultdict(float)
    avg_doc_len = sum(doc_lengths.values()) / max(total_docs, 1)

    for raw_word in query_words:
        matched_terms = []

        if raw_word in index:
            matched_terms.append((raw_word, 1.0))

        # Prefix matching improves recall (e.g., map -> mapreduce) but with lower weight.
        if len(raw_word) >= 3:
            prefix_hits = [term for term in index.keys() if term.startswith(raw_word)]
            for term in prefix_hits[:200]:
                if term != raw_word:
                    matched_terms.append((term, 0.6))

        for term, term_weight in matched_terms:
            df = doc_freq.get(term, 0)
            if df == 0:
                continue
            for doc, tf in index[term].items():
                doc_len = doc_lengths.get(doc, 0)
                scores[doc] += term_weight * _bm25_score(
                    tf=tf,
                    df=df,
                    doc_len=doc_len,
                    avg_doc_len=avg_doc_len,
                    total_docs=total_docs,
                )

    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return ranked


def prompt_root_directory(index_data):
    known_roots = list(index_data.get("roots", {}).values())
    print("Select a root directory to index/search:")
    if known_roots:
        for idx, root_info in enumerate(known_roots, start=1):
            print(f"  {idx}. {root_info.get('root_path', '')}")
    print("  N. Enter a new path")

    selection = input("Choice (number or N): ").strip()
    if selection.isdigit() and known_roots:
        num = int(selection)
        if 1 <= num <= len(known_roots):
            chosen = known_roots[num - 1].get("root_path", "")
            if chosen:
                return Path(chosen)

    custom_path = input("Enter full root directory path: ").strip().strip('"')
    if not custom_path:
        raise ValueError("Root directory is required")
    root = Path(custom_path).resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Invalid directory: {custom_path}")
    return root


def prompt_hdfs_directory(index_data):
    known_roots = []
    for root_info in index_data.get("roots", {}).values():
        root_path = root_info.get("root_path", "")
        if root_path.startswith("hdfs://") or root_path.startswith("/"):
            known_roots.append(root_path)

    print("Select an HDFS root directory to index/search:")
    if known_roots:
        for idx, root_path in enumerate(known_roots, start=1):
            print(f"  {idx}. {root_path}")
    print("  N. Enter a new HDFS path")

    selection = input("Choice (number or N): ").strip()
    if selection.isdigit() and known_roots:
        num = int(selection)
        if 1 <= num <= len(known_roots):
            return known_roots[num - 1]

    custom_path = input("Enter HDFS directory path: ").strip().strip('"')
    if not custom_path:
        raise ValueError("HDFS directory is required")
    return normalize_hdfs_root_key(custom_path)


def parse_args():
    parser = argparse.ArgumentParser(description="MVP document search with indexing and ranking")
    parser.add_argument(
        "--index-file",
        default="_index.json",
        help="Path to saved index file.",
    )
    parser.add_argument(
        "--source",
        default="",
        help="Source directory path. Local path for local mode, HDFS path for hdfs mode.",
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "local", "hdfs"],
        default="auto",
        help="Source mode: auto-detect, force local, or force HDFS.",
    )
    parser.add_argument(
        "--hdfs-cmd",
        default="hdfs",
        help="HDFS CLI command prefix (examples: 'hdfs', 'hdfs dfs', 'hadoop', 'hadoop fs').",
    )
    parser.add_argument(
        "--query",
        default="",
        help="Run one query in non-interactive mode and exit.",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Rebuild index from source even if index file exists.",
    )
    parser.add_argument(
        "--failed-log",
        default="failed_files.log",
        help="Path to log skipped/failed files for the current run.",
    )
    parser.add_argument(
        "--include-skipped-dirs",
        action="store_true",
        help="Include normally skipped directories (.git, .venv, __pycache__, node_modules).",
    )
    parser.add_argument(
        "--skip-patterns",
        default=",".join(DEFAULT_SKIP_PATTERNS),
        help="Comma-separated glob patterns to skip (applies to file name and relative path).",
    )
    return parser.parse_args()


# -----------------------------
# MAIN PROGRAM
# -----------------------------
def main():
    args = parse_args()

    index_path = Path(args.index_file)
    index_data = load_or_create_index(index_path)
    source_mode = args.mode

    if source_mode == "auto":
        if args.source:
            if _looks_like_hdfs_path(args.source) and _hdfs_available(args.hdfs_cmd):
                source_mode = "hdfs"
            else:
                source_mode = "local"
        else:
            source_mode = "local"

    if source_mode == "hdfs":
        if not _hdfs_available(args.hdfs_cmd):
            raise RuntimeError(f"HDFS command '{args.hdfs_cmd}' is not available or not configured")
        root_path = normalize_hdfs_root_key(args.source) if args.source else prompt_hdfs_directory(index_data)
        root_key = f"hdfs::{normalize_hdfs_root_key(root_path)}"
    else:
        root_path = Path(args.source).resolve() if args.source else prompt_root_directory(index_data)
        root_key = f"local::{normalize_root_key(root_path)}"

    root_entry = get_or_create_root_entry(index_data, root_key, root_path)

    print(f"Indexing root: {root_path} (mode={source_mode})")
    global SKIP_DIR_NAMES
    if args.include_skipped_dirs:
        SKIP_DIR_NAMES = set()

    skip_patterns = [item.strip() for item in args.skip_patterns.split(",") if item.strip()]

    if source_mode == "hdfs":
        stats = incremental_index_hdfs_root(
            root_path,
            root_entry,
            force_rebuild=args.rebuild,
            skip_patterns=skip_patterns,
            hdfs_cmd=args.hdfs_cmd,
        )
    else:
        stats = incremental_index_root(
            root_path,
            root_entry,
            index_path,
            force_rebuild=args.rebuild,
            skip_patterns=skip_patterns,
        )
    save_index(index_path, index_data)
    failed_log_path = Path(args.failed_log)
    write_failed_log(failed_log_path, root_path, stats.get("failed_records", []))

    print(f"Index file: {index_path}")
    print(
        "Index update complete: "
        f"added={stats['added']}, updated={stats['updated']}, removed={stats['removed']}, "
        f"unchanged={stats['unchanged']}, failed={stats['failed']}, total={stats['total_indexed']}"
    )
    if stats["failed"] > 0:
        print(f"Failed file details saved to: {failed_log_path}")

    index = root_entry["index"]
    doc_freq = root_entry["doc_freq"]
    doc_lengths = root_entry["doc_lengths"]
    total_docs = len(doc_lengths)
    files_meta = root_entry["files"]

    if total_docs == 0:
        print("No indexable files found in the selected directory.")
        return

    print("Ready! Type your search query (type 'exit' to quit)\n")

    if args.query:
        results = search(args.query, index, doc_freq, doc_lengths, total_docs)
        if not results:
            print("No results found")
            return

        print("Results:")
        for doc, score in results[:10]:
            rel_path = files_meta.get(doc, {}).get("relative_path", doc)
            print(f"{rel_path} (score: {score:.4f})")
        return

    while True:
        query = input("Search: ")

        if query.lower() == "exit":
            break

        results = search(query, index, doc_freq, doc_lengths, total_docs)

        if not results:
            print("No results found\n")
        else:
            print("Results:")
            for doc, score in results[:10]:
                rel_path = files_meta.get(doc, {}).get("relative_path", doc)
                print(f"{rel_path} (score: {score:.4f})")
            print()


if __name__ == "__main__":
    main()