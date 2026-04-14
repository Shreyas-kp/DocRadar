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

```markdown
## Troubleshooting

### Script Hangs with No Output

**Issue**: Running the script with `--mode hdfs` on a local filesystem path causes hanging.

**Solution**: 
- Use `--mode local` for **local filesystem paths** (e.g., `/home/cloudera/Desktop/Shared_Folder`, `/home/$USER/data`)
- Use `--mode hdfs` **only** for actual HDFS paths (e.g., `/user/$USER/input_docs`, `hdfs://namenode:9000/path`)

**Example - Local filesystem (correct):**
```bash
python3 "search_engine_hdfs copy 2.py" --mode local --source "/home/cloudera/Desktop/Shared_Folder" --query "mapreduce"
```

**Example - HDFS (correct):**
```bash
python3 "search_engine_hdfs copy 2.py" --mode hdfs --source "/user/cloudera/data" --query "mapreduce"
```

### Output Not Visible in Remote Terminals

On remote/SSH terminals, stdout buffering may prevent immediate output. The script is running—wait for completion or use:
```bash
python3 -u "search_engine_hdfs copy 2.py" --mode local --source "/path" --query "search_term"
```
(The `-u` flag forces unbuffered output.)

### HDFS Command Not Found

If you see `HDFS command 'hdfs' is not available`:
```bash
# Option 1: Use hadoop wrapper (Cloudera default)
python3 "search_engine_hdfs copy 2.py" --mode hdfs --source "/path" --hdfs-cmd "hadoop fs"

# Option 2: Full explicit command
python3 "search_engine_hdfs copy 2.py" --mode hdfs --source "/path" --hdfs-cmd "hdfs dfs"
```

---


Notes:
- `--source` makes runs non-interactive (recommended for servers/cron jobs).
- `--mode auto` also works; it chooses HDFS when path looks like HDFS and CLI is available.
- If your cluster uses `hadoop fs` wrappers, run with `--hdfs-cmd "hadoop fs"`.
- use `--index-file "_index.local.json"` for fresh index file.
- For  when things like python venv is indexed:
  - Option 1: Skip the entire Python directory (cleanest)

  - Option 2: Rebuild index with skip patterns and --rebuild

  - Option 3: Index only specific subdirectories

  The --rebuild flag forces re-indexing from scratch, discarding the old bloated index. Use Option 2 if you want clean results without the Python clutter.
  - `python3.8 "search_engine_hdfs copy 2.py" \
  --mode local \
  --source "/home/cloudera/Desktop/Shared_Folder" \
  --query "mapreduce" \
  --index-file "_index_local.json" \
  --skip-patterns "*Python-3.8*,*.c,*.rst" \
  --rebuild`
  - or for hdfs dfs files:
  - `python3.8 "search_engine_hdfs copy 2.py" \
  --mode local \
  --source "/home/cloudera/Desktop/Shared_Folder" \
  --query "mapreduce" \
  --index-file "_index.json"`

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
