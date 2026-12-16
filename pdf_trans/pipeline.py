"""Orchestrate extract → segment → translate → compose (Markdown)."""

from __future__ import annotations

from pdf_trans.compose import run_compose
from pdf_trans.extract import run_extract
from pdf_trans.job import Job
from pdf_trans.segment import run_segment
from pdf_trans.translate import run_translate

STAGE_ORDER = ["extract", "segment", "translate", "compose"]


def _index(stage: str) -> int:
    if stage not in STAGE_ORDER:
        raise ValueError(f"unknown stage {stage!r}; choose from {STAGE_ORDER}")
    return STAGE_ORDER.index(stage)


def run_pipeline(
    job: Job,
    *,
    from_stage: str | None = None,
    only: str | None = None,
) -> None:
    if only:
        stages = [only]
    else:
        start = _index(from_stage) if from_stage else 0
        stages = STAGE_ORDER[start:]

    for stage in stages:
        if stage == "extract":
            run_extract(job)
        elif stage == "segment":
            run_segment(job)
        elif stage == "translate":
            run_translate(job)
        elif stage == "compose":
            run_compose(job)


def resume_pipeline(job: Job) -> None:
    state = job.load_state()
    phase = state.phase
    if phase in ("done",):
        return
    if phase in ("init",):
        run_pipeline(job)
        return
    # Map legacy PDF stages onto compose
    if phase in ("layout", "render"):
        run_pipeline(job, from_stage="compose")
        return
    if phase not in STAGE_ORDER:
        run_pipeline(job)
        return
    run_pipeline(job, from_stage=phase)
