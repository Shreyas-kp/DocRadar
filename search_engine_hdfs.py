import argparse
import csv
import json
import math
import subprocess
import re
import tempfile
from collections import defaultdict, Counter
from pathlib import Path
from zipfile import ZipFile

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

SKIP_DIR_NAMES = {".git", ".venv", "__pycache__", "node_modules"}


def _import_optional(module_name):
    try:
        return __import__(module_name)
    except ImportError:
        return None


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
        except RuntimeError:
            return extract_office_xml_text(file_path)
    if ext in {".doc", ".odt"}:
        return extract_with_soffice(file_path)
    if ext == ".pptx":
        try:
            return extract_pptx_text(file_path)
        except RuntimeError:
            return extract_office_xml_text(file_path)
    if ext in {".ppt", ".odp"}:
        return extract_with_soffice(file_path)
    if ext in {".xlsx", ".xlsm"}:
        try:
            return extract_xlsx_text(file_path)
        except RuntimeError:
            return extract_office_xml_text(file_path)
    if ext in {".xls", ".ods"}:
        return extract_with_soffice(file_path)

    if is_probably_binary(file_path):
        raise RuntimeError("Binary file is not indexable as text")

    # Best-effort fallback for other text-like files.
    return Path(file_path).read_text(encoding="utf-8", errors="ignore")

def _looks_like_hdfs_path(path):
    return path.startswith("hdfs://") or path.startswith("/")


def _hdfs_available():
    try:
        probe = subprocess.run(
            ["hdfs", "dfs", "-ls", "/"],
            capture_output=True,
            text=True,
            check=False,
        )
        return probe.returncode == 0
    except FileNotFoundError:
        return False


def read_hdfs_files(hdfs_path):
    result = subprocess.run(
        ["hdfs", "dfs", "-ls", "-R", hdfs_path],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Failed to list files from HDFS")

    files = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("Found "):
            continue
        parts = line.split()
        if len(parts) < 8:
            continue
        permissions = parts[0]
        if permissions.startswith("d"):
            continue
        file_path = parts[-1]
        files.append(file_path)

    docs = {}
    with tempfile.TemporaryDirectory() as temp_dir:
        for file_path in files:
            local_target = Path(temp_dir) / Path(file_path).name
            pull = subprocess.run(
                ["hdfs", "dfs", "-get", "-f", file_path, str(local_target)],
                capture_output=True,
                text=True,
                check=False,
            )
            if pull.returncode != 0:
                continue
            try:
                docs[file_path] = extract_document_text(local_target)
            except (OSError, RuntimeError, ValueError):
                continue

    return docs


def read_local_files(local_path):
    root = Path(local_path)
    if not root.exists():
        raise FileNotFoundError(f"Local path does not exist: {local_path}")

    docs = {}
    for file_path in root.rglob("*"):
        if not file_path.is_file():
            continue
        if any(dir_name in SKIP_DIR_NAMES for dir_name in file_path.parts):
            continue
        try:
            docs[str(file_path)] = extract_document_text(file_path)
        except (OSError, RuntimeError, ValueError):
            continue
    return docs


def read_documents(source_path, mode="auto"):
    if mode == "hdfs":
        return read_hdfs_files(source_path)
    if mode == "local":
        return read_local_files(source_path)

    if _looks_like_hdfs_path(source_path) and _hdfs_available():
        return read_hdfs_files(source_path)

    return read_local_files(source_path)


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


def save_index(index_file, index, doc_freq, doc_lengths):
    payload = {
        "index": {term: postings for term, postings in index.items()},
        "doc_freq": doc_freq,
        "doc_lengths": doc_lengths,
        "total_docs": len(doc_lengths),
    }
    Path(index_file).write_text(json.dumps(payload), encoding="utf-8")


def load_index(index_file):
    data = json.loads(Path(index_file).read_text(encoding="utf-8"))
    return data["index"], data["doc_freq"], data["doc_lengths"], data["total_docs"]


def parse_args():
    parser = argparse.ArgumentParser(description="MVP document search with indexing and ranking")
    parser.add_argument(
        "--source",
        default="./data",
        help="Input data path. Use local path on Windows testing, HDFS path on Linux cluster.",
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "local", "hdfs"],
        default="auto",
        help="Read mode: auto-detect, force local, or force HDFS.",
    )
    parser.add_argument(
        "--index-file",
        default="search_index.json",
        help="Path to saved index file.",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Rebuild index from source even if index file exists.",
    )
    return parser.parse_args()


# -----------------------------
# MAIN PROGRAM
# -----------------------------
def main():
    args = parse_args()

    index_path = Path(args.index_file)

    if index_path.exists() and not args.rebuild:
        print(f"Loading existing index from {index_path}...")
        index, doc_freq, doc_lengths, total_docs = load_index(index_path)
    else:
        print(f"Reading files from source: {args.source} (mode={args.mode})")
        docs = read_documents(args.source, args.mode)
        if not docs:
            print("No supported files found. Check source path/mode and try again.")
            return

        print(f"Building index for {len(docs)} documents...")
        index, doc_freq, doc_lengths = build_index(docs)
        total_docs = len(doc_lengths)
        save_index(index_path, index, doc_freq, doc_lengths)
        print(f"Index saved to {index_path}")

    print("Ready! Type your search query (type 'exit' to quit)\n")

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
                print(f"{doc} (score: {score:.4f})")
            print()


if __name__ == "__main__":
    main()