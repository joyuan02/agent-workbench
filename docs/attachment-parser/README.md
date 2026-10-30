# Independent attachment parser

The parser reads one explicitly supplied file. It does not import application configuration,
open a business database, inspect a user's directories, or call a paid model API.
`parser_cli` exchanges UTF-8 JSON and derived files through one job directory.
Public options are `ocr` (default true), `render` (default true), `encoding`, and
`zip_members`. Model/output/executable paths are not user options.

## Prepared environment

Prepared and verified on Windows x64 / CPython 3.12.3:

- Python: `D:\多智能体\.runtime-inspection\attachment-parser-20261027\venv\Scripts\python.exe`
- Models: `D:\多智能体\.runtime-inspection\attachment-parser-20261027\models`
- CPU torch 2.7.1+cpu / torchvision 0.22.1+cpu; no CUDA requirement.
- Docling-slim 2.142.1, RapidOCR 3.10.0, ONNX Runtime 1.31.1.
- `requirements-win-py312.lock` fixes 89 platform artifacts with SHA256. It is
  platform-specific; do not install it into the application `.venv`.
- `models.lock.json` fixes 5 model purposes, 10 supporting files and exact model
  repository revisions. Heron is Apache-2.0; the pinned TableFormer model card
  declares CDLA-Permissive-2.0. Code licenses do not replace model licenses.

For a fresh independent environment, create a Python 3.12 venv and run its
`python -m pip install --require-hashes -r docs/attachment-parser/requirements-win-py312.lock`.
Preparation is a separate explicit network operation:
`python scripts/attachments_prepare_models.py --directory ABSOLUTE_MODEL_DIRECTORY`.
It uses public unauthenticated downloads, exact repository revisions and expected
weight hashes. Jobs never call this script. `--ocr-only` prepares just the bundled
RapidOCR weights. Preserve the complete model directory and its manifest.

At runtime `MAC_ATTACHMENT_MODEL_DIR` may point to that trusted directory. Without
it, the default is `Path(sys.prefix).parent / "models"`. Every manifest file and
required weight is hashed before use. Missing/corrupt models fail explicitly;
image preview remains available when optional OCR is unavailable.

## Protocol and boundaries

Run `python -m workbench.attachments.parser_cli --input PATH --filename NAME
--output PATH --options-json JSON` with `PYTHONPATH` pointing to `backend`.
The original name, rather than a CAS `.blob` suffix, determines the parser.
Exit 0 includes ready/partial/needs_selection; exit 2 still writes structured
failed/unavailable JSON. The output has `schema_version`, `segments`, `assets`,
`coverage`, `warnings`, `status`, `complete` and parser/dependency/model versions.
Segments retain native structural metadata and source locators. Pages/slides/cells
are 1-based. A node spanning pages retains **all** pages and provenance; selecting
one overlapping page must not include the entire node.

Derived images are bounded to 10 MiB each. Large PNG previews become JPEG and may
be downscaled, with explicit warnings, dimensions and `scale_x/scale_y` in asset
metadata. OCR still uses the EXIF-normalized original bitmap; its pixel boxes are
not preview-pixel boxes. The immutable uploaded original is never rewritten.
Transparent RGBA/LA/palette images are composited onto white before preview and
OCR so black content remains visible. Asset normalization metadata records the
background treatment; this does not alter original pixels or upload bytes.

The CLI supplies a job-local synthetic `USERPROFILE` and Hugging Face cache/token
path, disables implicit tokens and offline-download fallbacks, and denies Python
socket connections/DNS. `parser.network.blocked_attempts` records denied attempts.
This is a process/network guard, **not a Windows kernel sandbox**. The job runner
must also enforce the hard process timeout, output budgets, asset-path confinement
and request ownership. No arbitrary host file path is a model input capability.

## Implemented format behavior

| Format | Extraction | Explicit limitation |
|---|---|---|
| TXT/MD/code/CSV/JSON/XML/YAML | strict UTF encodings or explicit encoding; unchanged text | Never execute code; binary/NUL and text budgets rejected |
| PNG/JPG/WebP/BMP/TIFF/GIF | normalized preview and local RapidOCR | Multi-frame first frame only; OCR does not interpret image semantics |
| PDF | fixed Docling CPU/PyPdfium backend, layout/TableFormer, regional OCR, all content layers, page/picture previews | No VLM; machine structure/OCR unverified; 200-page limit |
| DOCX | native paragraphs, tables, embedded images, headers/footers | Logical blocks, not rendered Word pagination; no external links fetched |
| XLSX | individual cells, formulas/cached values, format/merge metadata, embedded images | No formula execution/recalculation; charts not visually interpreted |
| PPTX | native shapes/text/tables/chart data/notes/images | Shape provenance, not whole-slide rendering; no media execution |
| ZIP | safe inventory, then only explicit selected members | No nested auto-expansion; path/collision/encryption/symlink/bomb limits |
| DOC | optional separately restricted adapter | No unrestricted host converter or claim of availability |

## Verification

`python -m unittest discover -s backend/tests -p test_attachment_parsers.py -v`
with `PYTHONPATH=backend` runs parser-only checks without application pytest
fixtures. Thirteen checks passed in the prepared environment, including real
DOCX/XLSX/PPTX, explicit ZIP selection, missing OCR fallback and a 24 MP noisy
photograph that requires bounded JPEG/downscaled preview while keeping its original.

`scripts/attachments_verify.py --directory DIRECTORY` generates only synthetic
fixtures and invokes the actual CLI in a minimal child environment with the socket
guard. It saves a concise `verification.json` and synthetic parser diagnostics.
`--skip-pdf` and `--pdf-only` split expensive PDF verification from native formats.
No uploaded/private material is needed for these checks.

The final `verification-pdf-complete/verification.json` records successful actual
CLI runs for a two-page native PDF (both page text markers and two native tables)
and a scanned PDF (OCR test marker). Both report zero blocked network attempts.
Native-format CLI verification also passed for MD, PNG/OCR, DOCX, XLSX, PPTX and
ZIP inventory/explicit selection. These are synthetic accuracy checks, not a
claim that arbitrary customer documents will parse without review.

The fixed PyPdfium backend avoids a reproduced docling-parse native glyph-resource
failure on the Chinese installation path. The Docling layout/table/OCR pipeline
still runs; this is not a silent plain-text PDF fallback.
