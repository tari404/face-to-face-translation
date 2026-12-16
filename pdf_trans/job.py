"""Job directory layout, meta, and state.json."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pdf_trans import DEFAULT_MODEL_ID, DEFAULT_REGION, GLOSSARY_VER, PROMPT_VER
from pdf_trans.pages import pages_label, parse_pages

PHASES = (
    "init",
    "extract",
    "segment",
    "translate",
    "layout",
    "render",
    "done",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class TokenUsage:
    input: int = 0
    output: int = 0
    total: int = 0
    calls: int = 0
    cache_hits: int = 0

    def add(self, inp: int, out: int) -> None:
        self.input += inp
        self.output += out
        self.total += inp + out
        self.calls += 1

    def hit_cache(self) -> None:
        self.cache_hits += 1


@dataclass
class JobState:
    phase: str = "init"
    updated_at: str = field(default_factory=utc_now)
    blocks_total: int = 0
    blocks_done: int = 0
    blocks_failed: int = 0
    chunks_total: int = 0
    chunks_done: int = 0
    needs_ocr_pages: list[int] = field(default_factory=list)
    cross_page_reflow: int = 0
    overflow_blocks: int = 0
    errors: list[str] = field(default_factory=list)
    tokens: TokenUsage = field(default_factory=TokenUsage)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JobState":
        tokens = data.get("tokens") or {}
        return cls(
            phase=data.get("phase", "init"),
            updated_at=data.get("updated_at", utc_now()),
            blocks_total=int(data.get("blocks_total", 0)),
            blocks_done=int(data.get("blocks_done", 0)),
            blocks_failed=int(data.get("blocks_failed", 0)),
            chunks_total=int(data.get("chunks_total", 0)),
            chunks_done=int(data.get("chunks_done", 0)),
            needs_ocr_pages=list(data.get("needs_ocr_pages") or []),
            cross_page_reflow=int(data.get("cross_page_reflow", 0)),
            overflow_blocks=int(data.get("overflow_blocks", 0)),
            errors=list(data.get("errors") or []),
            tokens=TokenUsage(
                input=int(tokens.get("input", 0)),
                output=int(tokens.get("output", 0)),
                total=int(tokens.get("total", 0)),
                calls=int(tokens.get("calls", 0)),
                cache_hits=int(tokens.get("cache_hits", 0)),
            ),
        )


class Job:
    """Filesystem-backed translation job."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    @property
    def source_pdf(self) -> Path:
        return self.root / "source.pdf"

    @property
    def meta_path(self) -> Path:
        return self.root / "meta.json"

    @property
    def state_path(self) -> Path:
        return self.root / "state.json"

    @property
    def extract_dir(self) -> Path:
        return self.root / "extract"

    @property
    def segment_dir(self) -> Path:
        return self.root / "segment"

    @property
    def translate_dir(self) -> Path:
        return self.root / "translate"

    @property
    def glossary_dir(self) -> Path:
        return self.root / "glossary"

    @property
    def layout_dir(self) -> Path:
        return self.root / "layout"

    @property
    def out_dir(self) -> Path:
        return self.root / "out"

    @property
    def usage_path(self) -> Path:
        return self.root / "usage.jsonl"

    @property
    def blocks_path(self) -> Path:
        return self.segment_dir / "blocks.jsonl"

    @property
    def terms_path(self) -> Path:
        return self.glossary_dir / "terms.json"

    @property
    def output_pdf(self) -> Path:
        return self.out_dir / "translated.pdf"

    @property
    def report_path(self) -> Path:
        return self.out_dir / "report.md"

    @property
    def sidecar_path(self) -> Path:
        return self.out_dir / "sidecar.jsonl"

    def ensure_dirs(self) -> None:
        for d in (
            self.extract_dir,
            self.segment_dir,
            self.translate_dir,
            self.glossary_dir,
            self.layout_dir,
            self.out_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def load_meta(self) -> dict[str, Any]:
        return json.loads(self.meta_path.read_text(encoding="utf-8"))

    def save_meta(self, meta: dict[str, Any]) -> None:
        self.meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def load_state(self) -> JobState:
        if not self.state_path.exists():
            return JobState()
        return JobState.from_dict(json.loads(self.state_path.read_text(encoding="utf-8")))

    def save_state(self, state: JobState) -> None:
        state.updated_at = utc_now()
        self.state_path.write_text(
            json.dumps(state.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def append_usage(self, record: dict[str, Any]) -> None:
        with self.usage_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    @classmethod
    def init(
        cls,
        pdf_path: Path,
        out_dir: Path,
        *,
        pages: str | None = None,
        glossary: Path | None = None,
        aws_profile: str | None = None,
        region: str = DEFAULT_REGION,
        model_id: str = DEFAULT_MODEL_ID,
        domain: str | None = None,
        dry_run: bool = False,
        concurrency: int = 4,
    ) -> "Job":
        import pymupdf as fitz

        pdf_path = Path(pdf_path).resolve()
        if not pdf_path.is_file():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")

        out_dir = Path(out_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        job = cls(out_dir)
        job.ensure_dirs()

        shutil.copy2(pdf_path, job.source_pdf)
        doc = fitz.open(job.source_pdf)
        try:
            page_count = doc.page_count
        finally:
            doc.close()

        page_list = parse_pages(pages, page_count)
        meta = {
            "source_path": str(pdf_path),
            "source_sha256": file_sha256(pdf_path),
            "page_count": page_count,
            "pages": page_list,
            "pages_label": pages_label(page_list),
            "aws_profile": aws_profile,
            "region": region,
            "model_id": model_id,
            "prompt_ver": PROMPT_VER,
            "glossary_ver": GLOSSARY_VER,
            "domain": domain,
            "dry_run": dry_run,
            "concurrency": concurrency,
            "created_at": utc_now(),
            "seed_glossary": None,
        }

        if glossary:
            glossary = Path(glossary).resolve()
            dest = job.glossary_dir / "seed.csv"
            shutil.copy2(glossary, dest)
            meta["seed_glossary"] = str(dest)

        job.save_meta(meta)
        job.save_state(JobState(phase="init"))
        if not job.terms_path.exists():
            job.terms_path.write_text("{}\n", encoding="utf-8")
        return job
