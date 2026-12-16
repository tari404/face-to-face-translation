# pdf-trans

Local-first CLI: English PDF → **readable Chinese Markdown** via **Amazon Bedrock** (`global.anthropic.claude-sonnet-4-6`).

Pipeline: extract → segment (cross-page stitch + `【分页】`) → Bedrock Converse (structured JSON, free translation) → `out/translated.md`. Token usage in `status` / `report.md`.

> Primary deliverable is Markdown — not a redrawn Chinese PDF. Images / untranslatable regions are skipped with placeholders.

## Requirements

- Python 3.11+
- AWS credentials that can call Bedrock Runtime (default chain or optional `--aws-profile`)
- Optional proxy via `HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY`

## Install

```bash
cd /path/to/face-to-face-translation
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Quick start (live Bedrock)

`--aws-profile` is **optional** (default credential chain when omitted).

```bash
# Optional: route Bedrock HTTPS through a local proxy
export HTTPS_PROXY=http://127.0.0.1:7890

pdf-trans init ./book.pdf --out ./work/book \
  --pages 10-12 \
  --region ap-southeast-1

pdf-trans run ./work/book --concurrency 4
pdf-trans status ./work/book

# Primary output:
#   ./work/book/out/translated.md
#   ./work/book/out/report.md   (includes input/output/total tokens)
```

### Page-range Markdown smoke test (Felix)

```bash
export HTTPS_PROXY=http://127.0.0.1:7890   # if needed
pdf-trans init ./your.pdf --out ./work/smoke --pages 1-2 --region ap-southeast-1
pdf-trans run ./work/smoke
pdf-trans status ./work/smoke
# Open out/translated.md — Chinese body, 【分页】 between pages, token totals in report.md
```

Resume:

```bash
pdf-trans resume ./work/book
```

## Dry-run / mock (no Bedrock)

```bash
python3 scripts/make_fixture_pdf.py
pdf-trans init ./fixtures/sample_en.pdf --out ./work/demo --pages 1-2 --dry-run
pdf-trans run ./work/demo
pdf-trans status ./work/demo
```

## CLI

| Command | Purpose |
|---------|---------|
| `pdf-trans init PDF --out DIR` | Copy source, write `meta.json` / `state.json` |
| `pdf-trans run DIR` | extract → segment → translate → compose |
| `pdf-trans resume DIR` | Continue from last incomplete phase |
| `pdf-trans status DIR` | Phase, blocks/chunks, **tokens**, output path |
| `pdf-trans export-sidecar DIR` | Write `out/sidecar.jsonl` |

Flags: `--pages`, `--region`, `--model-id`, `--concurrency`, `--dry-run`, `--from extract|segment|translate|compose`. Optional: `--aws-profile`.

Proxy is env-only: `HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY`.

## Job layout

```text
work/book/
  source.pdf
  meta.json
  state.json
  extract/page-NNNN.json
  segment/blocks.jsonl
  translate/chunk-*.json
  usage.jsonl
  out/translated.md           # primary Chinese Markdown
  out/report.md
  out/sidecar.jsonl
```

## Auth & proxy

- No app-managed secrets; boto3 default credential chain unless `--aws-profile` is set.
- Bedrock honors `HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY`.
- Default region: `ap-southeast-1` (override with `--region`).

## Tests

```bash
python3 scripts/make_fixture_pdf.py
pytest -q
```

## Caveats (MVP)

- Single-column segmentation first; complex multi-column / tables are best-effort.
- No OCR: image-only pages become Markdown placeholders (`needs_ocr` in report).
- Free translation — no forced glossary / `中文(English)` first-mention policy.
- PDF redraw path is out of MVP scope.
