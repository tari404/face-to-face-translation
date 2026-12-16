#!/usr/bin/env python3
"""Create a small multi-page English PDF for offline pipeline tests."""

from __future__ import annotations

from pathlib import Path

import pymupdf as fitz


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "fixtures" / "sample_en.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()

    # Page 1 — short heading + paragraph ending mid-sentence (cross-page)
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((72, 72), "Introduction to Semantic Units", fontsize=16)
    p1.insert_textbox(
        fitz.Rect(72, 110, 520, 780),
        (
            "This sample document exercises the pdf-trans pipeline. "
            "Amazon Bedrock is used for translation when credentials are available. "
            "A cross-page sentence begins here and continues without a terminal mark "
            "so that the segmenter must join the semantic unit across the page "
            "boundary when the next page starts with a lowercase continuation"
        ),
        fontsize=11,
    )

    # Page 2 — continuation + short label
    p2 = doc.new_page(width=595, height=842)
    p2.insert_textbox(
        fitz.Rect(72, 72, 520, 200),
        " that would otherwise look awkward if split naively in the Chinese output.",
        fontsize=11,
    )
    p2.insert_text((72, 220), "Note: short overlay", fontsize=11)
    p2.insert_textbox(
        fitz.Rect(72, 250, 520, 500),
        (
            "Longer body text follows. Machine translation quality depends on glossary "
            "first-mention rules. The term Neural Machine Translation should appear "
            "with an English gloss on first use only."
        ),
        fontsize=11,
    )

    # Page 3 — independent short page for --pages filtering
    p3 = doc.new_page(width=595, height=842)
    p3.insert_text((72, 72), "Appendix", fontsize=14)
    p3.insert_textbox(
        fitz.Rect(72, 100, 520, 300),
        "This third page exists so page-range selection can omit it from the output PDF.",
        fontsize=11,
    )

    doc.save(out)
    doc.close()
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
