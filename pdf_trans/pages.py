"""Page-range parsing helpers."""

from __future__ import annotations

from typing import Iterable


def parse_pages(spec: str | None, page_count: int) -> list[int]:
    """Parse ``N-M`` / ``N`` / ``N,M-K`` into 1-based page numbers within [1, page_count]."""
    if not spec or not str(spec).strip():
        return list(range(1, page_count + 1))

    pages: set[int] = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a.strip()), int(b.strip())
            if start > end:
                start, end = end, start
            for p in range(start, end + 1):
                pages.add(p)
        else:
            pages.add(int(part))

    out = sorted(p for p in pages if 1 <= p <= page_count)
    if not out:
        raise ValueError(
            f"page range {spec!r} selects no pages in document with {page_count} pages"
        )
    return out


def pages_label(pages: Iterable[int]) -> str:
    pages = sorted(pages)
    if not pages:
        return ""
    ranges: list[str] = []
    start = prev = pages[0]
    for p in pages[1:]:
        if p == prev + 1:
            prev = p
            continue
        ranges.append(f"{start}-{prev}" if start != prev else str(start))
        start = prev = p
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)
