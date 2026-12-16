from pdf_trans import PAGE_BREAK_MARKER
from pdf_trans.compose import block_to_markdown


def test_image_skip_placeholder():
    md = block_to_markdown(
        {
            "role": "image_skip",
            "page": 3,
            "skip_reason": "image",
        }
    )
    assert md is not None
    assert "已跳过" in md
    assert "第 3 页" in md


def test_page_break_line():
    md = block_to_markdown(
        {"role": "page_break", "page": 1, "text_zh": PAGE_BREAK_MARKER}
    )
    assert PAGE_BREAK_MARKER in (md or "")


def test_heading_markdown():
    md = block_to_markdown(
        {
            "role": "heading",
            "page": 1,
            "font_size": 16,
            "text_zh": "引言",
            "status": "done",
        }
    )
    assert md is not None
    assert md.strip().startswith("##")
    assert "引言" in md
