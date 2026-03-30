# DocRadar

DocRadar is an incremental document indexing, ranking and search tool for local directories.

It recursively scans a selected root folder, extracts text from multiple file types, updates only changed files, removes stale entries, and supports ranked search over the latest index.

## Features

- Interactive root directory selection per run
- Recursive indexing across subfolders
- Incremental index updates:
  - Add new files
  - Update changed files
  - Remove deleted files
- Per-root index isolation inside `_index.json`
- Multi-format extraction support:
  - Text: `.txt`, `.md`, `.csv`, `.json`, `.html`, `.xml`, etc.
  - Office/PDF: `.pdf`, `.docx`, `.pptx`, `.xlsx`, plus fallbacks
  - OCR path for images/scanned PDFs (if dependencies exist)
- Ranked search (BM25-style scoring + prefix recall)
- Failed file diagnostics in `failed_files.log`
- Skip support for heavy/noisy paths and file patterns

## Project Files

- `search_engine_hdfs copy.py`: Main DocRadar script
- `_index.json`: Persistent incremental index (generated)
- `failed_files.log`: Last run failure details (generated)

## Quick Start (Windows)

```powershell
# 1) Activate venv (optional if already active)
.\.venv\Scripts\Activate.ps1

# 2) Run DocRadar
python "search_engine_hdfs copy 2.py" --index-file "_index.json" --failed-log "failed_files.log"
```

## Quick Start (Linux / Cloudera)

```bash
# Local filesystem mode on Linux
python3 "search_engine_hdfs copy 2.py" \
  --mode local \
  --source "/home/$USER/data" \
  --index-file "_index.json" \
  --failed-log "failed_files.log"
```

```bash
# HDFS mode on edge node / Cloudera host with hdfs CLI configured
python3 "search_engine_hdfs copy 2.py" \
  --mode hdfs \
  --source "/user/$USER/input_docs" \
  --index-file "_index.json" \
  --failed-log "failed_files.log"
```

Notes:
- `--source` makes runs non-interactive (recommended for servers/cron jobs).
- `--mode auto` also works; it chooses HDFS when path looks like HDFS and CLI is available.
- If your cluster uses `hadoop fs` wrappers, run with `--hdfs-cmd "hadoop fs"`.

## Batch Query Mode

```bash
# Run one query and exit (no interactive prompt)
python3 "search_engine_hdfs copy 2.py" \
  --mode hdfs \
  --source "/user/$USER/input_docs" \
  --hdfs-cmd "hadoop fs" \
  --query "mapreduce" \
  --index-file "_index.json"
```

## Useful Options

```powershell
python "search_engine_hdfs copy 2.py" \
  --index-file "_index.json" \
  --failed-log "failed_files.log" \
  --skip-patterns "*.parts,*.tmp,*.crdownload,*.zip" \
  --rebuild
```

- `--rebuild`: Force full re-index for selected root
- `--skip-patterns`: Comma-separated glob patterns to ignore
- `--include-skipped-dirs`: Include `.git`, `.venv`, `node_modules`, `__pycache__`

## GitHub Upload (Existing Repo)

```bash
git add .
git commit -m "Initial commit: DocRadar incremental file indexer"
git branch -M main
git remote add origin https://github.com/<your-username>/DocRadar.git
git push -u origin main
```

## GitHub Upload (If Starting Fresh)

```bash
git init
git add .
git commit -m "Initial commit: DocRadar incremental file indexer"
git branch -M main
git remote add origin https://github.com/<your-username>/DocRadar.git
git push -u origin main
```

## Notes

- Do not prefill `_index.json` with machine-specific paths.
- Build index organically on each user machine.
- Large folders like `Downloads` may generate many failed/skipped entries; use `--skip-patterns` to optimize.
