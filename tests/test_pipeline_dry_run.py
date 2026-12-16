from pathlib import Path

import pymupdf as fitz
import pytest

from pdf_trans.cli import main
from pdf_trans.job import Job


@pytest.fixture(scope="module")
def sample_pdf() -> Path:
    root = Path(__file__).resolve().parents[1]
    script_out = root / "fixtures" / "sample_en.pdf"
    if not script_out.exists():
        import runpy

        runpy.run_path(str(root / "scripts" / "make_fixture_pdf.py"), run_name="__main__")
    assert script_out.is_file()
    return script_out


def test_full_dry_run_page_range(tmp_path: Path, sample_pdf: Path):
    job_dir = tmp_path / "job"
    glossary = Path(__file__).resolve().parents[1] / "fixtures" / "glossary_seed.csv"

    assert (
        main(
            [
                "init",
                str(sample_pdf),
                "--out",
                str(job_dir),
                "--pages",
                "1-2",
                "--glossary",
                str(glossary),
                "--dry-run",
            ]
        )
        == 0
    )

    assert main(["run", str(job_dir)]) == 0

    job = Job(job_dir)
    state = job.load_state()
    assert state.phase == "done"
    assert state.tokens.total > 0
    assert state.tokens.calls >= 1
    assert job.output_pdf.is_file()
    assert job.report_path.is_file()

    report = job.report_path.read_text(encoding="utf-8")
    assert "tokens" in report.lower() or "**input**" in report
    assert "1-2" in report

    doc = fitz.open(job.output_pdf)
    try:
        assert doc.page_count == 2  # only selected pages
    finally:
        doc.close()

    # status command
    assert main(["status", str(job_dir)]) == 0

    # resume on done is no-op success
    assert main(["resume", str(job_dir)]) == 0


def test_cache_hit_on_rerun(tmp_path: Path, sample_pdf: Path):
    job_dir = tmp_path / "job2"
    assert (
        main(
            [
                "init",
                str(sample_pdf),
                "--out",
                str(job_dir),
                "--pages",
                "3",
                "--dry-run",
            ]
        )
        == 0
    )
    assert main(["run", str(job_dir)]) == 0
    job = Job(job_dir)
    calls_1 = job.load_state().tokens.calls
    total_1 = job.load_state().tokens.total

    # Re-run translate+ later stages; cache should absorb translate
    assert main(["run", str(job_dir), "--from", "translate"]) == 0
    state = job.load_state()
    assert state.tokens.cache_hits >= 1
    # Total tokens should not grow on pure cache hits
    assert state.tokens.total == total_1
    assert state.tokens.calls == calls_1
