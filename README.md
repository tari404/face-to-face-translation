# pdf-trans

Local-first CLI: English PDF → **Chinese-only** PDF via **Amazon Bedrock** (`global.anthropic.claude-sonnet-4-6`).

Design: hybrid layout (short overlay + in-frame reflow), cross-page semantic units, first-mention glossary `中文(English)`, `--pages` range, token usage in `status` / `report.md`.

> This repository previously hosted a small face-to-face translation web demo (`index.html`). The MVP product for this Project is the `pdf-trans` CLI below.

## Requirements

- Python 3.11+
- AWS credentials that can call Bedrock Runtime (AWS CLI profile or default chain)
- Optional: Noto / Source Han CJK font under `fonts/` (see `fonts/README.md`)

## Install

```bash
cd /path/to/face-to-face-translation
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Quick start (live Bedrock)

`--aws-profile` is **optional**. Omit it to use the default AWS credential chain (env vars, `~/.aws/credentials` default profile, SSO, instance/task role, …).

```bash
# Optional: route Bedrock HTTPS through a local proxy (region restrictions)
export HTTPS_PROXY=http://127.0.0.1:7890
# export HTTP_PROXY=http://127.0.0.1:7890   # if needed
# export NO_PROXY=localhost,127.0.0.1       # if needed

# 1) Init a job for pages 10–12 only (output PDF will contain only those pages)
pdf-trans init ./book.pdf --out ./work/book \
  --pages 10-12 \
  --glossary ./fixtures/glossary_seed.csv \
  --region ap-southeast-1 \
  --model-id global.anthropic.claude-sonnet-4-6
# Or pin a named profile:  --aws-profile my-bedrock

# 2) Run the pipeline
pdf-trans run ./work/book --concurrency 4

# 3) Inspect progress / tokens
pdf-trans status ./work/book

# 4) Outputs
#   ./work/book/out/translated.pdf
#   ./work/book/out/report.md
#   ./work/book/out/sidecar.jsonl
```

Resume after interruption:

```bash
pdf-trans resume ./work/book
```

### Page-range smoke test (Felix)

```bash
export HTTPS_PROXY=http://127.0.0.1:7890   # if your network needs it
pdf-trans init ./your.pdf --out ./work/smoke --pages 1-2 --region ap-southeast-1
pdf-trans run ./work/smoke
pdf-trans status ./work/smoke
# Confirm out/translated.pdf has 2 pages and report.md lists input/output/total tokens
```

## Dry-run / mock (no Bedrock)

Useful for verifying extract → segment → layout → render without AWS:

```bash
python scripts/make_fixture_pdf.py
pdf-trans init ./fixtures/sample_en.pdf --out ./work/demo --pages 1-2 --dry-run
pdf-trans run ./work/demo
pdf-trans status ./work/demo
```

`--dry-run` uses a deterministic mock Converse adapter. Token counts are estimates; live Bedrock reports real `usage` from Converse.

## CLI

| Command | Purpose |
|---------|---------|
| `pdf-trans init PDF --out DIR` | Copy source, write `meta.json` / `state.json` |
| `pdf-trans run DIR` | extract → segment → translate → layout → render |
| `pdf-trans resume DIR` | Continue from last incomplete phase |
| `pdf-trans status DIR` | Phase, blocks/chunks, **input/output/total tokens** |
| `pdf-trans export-sidecar DIR` | Write `out/sidecar.jsonl` |

Common flags: `--pages`, `--region`, `--model-id`, `--glossary`, `--concurrency`, `--dry-run`, `--from extract|segment|translate|layout|render`. Optional: `--aws-profile`.

Proxy is **env-only** (no CLI flag): set `HTTPS_PROXY` (and optionally `HTTP_PROXY` / `NO_PROXY`); the Bedrock client picks them up via botocore.

## Job layout

```text
work/book/
  source.pdf
  meta.json
  state.json
  extract/page-NNNN.json
  segment/blocks.jsonl
  glossary/terms.json
  translate/chunk-*.json      # disk cache (cache hits do not add tokens)
  usage.jsonl
  layout/page-NNNN.json
  out/translated.pdf          # selected pages only, Chinese body
  out/report.md
  out/sidecar.jsonl
```

## Auth & proxy notes

- No app-managed secrets. **`--aws-profile` is optional**; omit it to use the **boto3 default credential chain**.
- Pass `--aws-profile NAME` only when you need a non-default shared-config profile.
- Bedrock HTTP(S) honors **`HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY`** (standard env vars; no extra flags). Useful when direct regional access is blocked.
- Ensure credentials can invoke Bedrock in `--region` for model `global.anthropic.claude-sonnet-4-6`.
- This environment cannot fully smoke-test your Bedrock auth; run the page-range test on your machine.

## Tests

```bash
python scripts/make_fixture_pdf.py
pytest -q
```

All tests mock Converse / use `--dry-run` — no live Bedrock required.

## Caveats (MVP)

- Single-column segmentation first; complex multi-column / tables are best-effort.
- No OCR: image-only pages are flagged `needs_ocr` in the report.
- Cross-page sentences are merged for translation, then re-split via `split_plan`.
- Failed blocks keep English and are listed in `report.md`.
- Supply a CJK font for best embedding quality; otherwise PyMuPDF `china-s` is used.
