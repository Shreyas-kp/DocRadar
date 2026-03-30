# DocRadar TODO

## High Priority

- Add explicit dependency check command (`--doctor`) for:
  - `python-pptx`, `python-docx`, `openpyxl`, `pypdf`
  - OCR stack (`pytesseract`, `Pillow`, `pdf2image`, Tesseract binary, Poppler)
  - LibreOffice (`soffice`) fallback
- Add `failed_files.log` reason categories and summary counts
- Add unit tests for:
  - incremental add/update/remove
  - stale entry cleanup
  - duplicate ID prevention

## Search Quality

- Add phrase query support (quoted search)
- Add optional fuzzy matching and typo tolerance
- Add search snippet preview (matched terms in context)
- Add field/file-type weighting (e.g., docs > slides if desired)

## Performance

- Add parallel extraction/indexing with worker pool
- Avoid full-term scan for prefix matching (use trie/prefix map)
- Store and compare content hash only when timestamp/size changed
- Add lightweight cache for expensive extractors

## Reliability

- Add robust timeout/retry around external tools
- Add configurable max file size for parsing
- Add exclusion for hidden/system folders by default
- Add graceful handling for locked files and permission errors

## UX

- Add command-line `--root` option to bypass interactive prompt
- Add recent roots with last-indexed timestamp in menu
- Add progress bar for indexing large folders
- Add export command for search results (CSV/JSON)

## Release Readiness

- Add LICENSE
- Add CONTRIBUTING.md
- Add CHANGELOG.md
- Pin dependency versions in requirements file
