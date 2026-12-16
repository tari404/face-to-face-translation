from pdf_trans import PAGE_BREAK_MARKER
from pdf_trans.segment import insert_page_breaks, segment_page, stitch_cross_page


def test_cross_page_stitch():
    blocks = [
        {
            "id": "p1-b0",
            "page": 1,
            "pages": [1],
            "role": "paragraph",
            "bbox": [72, 100, 500, 200],
            "font_size": 11,
            "font_name": "Times",
            "reading_order": 1,
            "text_en": "This sentence continues onto the next page without ending",
            "text_zh": None,
            "status": "pending",
        },
        {
            "id": "p2-b0",
            "page": 2,
            "pages": [2],
            "role": "paragraph",
            "bbox": [72, 72, 500, 120],
            "font_size": 11,
            "font_name": "Times",
            "reading_order": 2,
            "text_en": "because it was split by a page break.",
            "text_zh": None,
            "status": "pending",
        },
    ]
    out, n = stitch_cross_page(blocks)
    assert n == 1
    assert len(out) == 1
    assert out[0]["stitched"] is True
    assert "page break" in out[0]["text_en"]
    assert out[0]["pages"] == [1, 2]


def test_page_break_markers():
    blocks = [
        {
            "id": "p1-b0",
            "page": 1,
            "pages": [1],
            "role": "paragraph",
            "reading_order": 1,
            "text_en": "A",
            "status": "pending",
        },
        {
            "id": "p2-b0",
            "page": 2,
            "pages": [2],
            "role": "paragraph",
            "reading_order": 2,
            "text_en": "B",
            "status": "pending",
        },
    ]
    out = insert_page_breaks(blocks, [1, 2])
    markers = [b for b in out if b["role"] == "page_break"]
    assert len(markers) == 1
    assert markers[0]["text_en"] == PAGE_BREAK_MARKER


def test_segment_page_basic():
    page = {
        "page": 1,
        "width": 595,
        "height": 842,
        "spans": [
            {
                "id": "s1",
                "text": "Hello world.",
                "bbox": [72, 72, 200, 86],
                "font": "Helvetica",
                "size": 12,
                "flags": 0,
            },
            {
                "id": "s2",
                "text": "Second line here.",
                "bbox": [72, 90, 220, 104],
                "font": "Helvetica",
                "size": 12,
                "flags": 0,
            },
        ],
        "images": [],
    }
    blocks = segment_page(page)
    assert len(blocks) >= 1
    assert "Hello" in blocks[0]["text_en"]
