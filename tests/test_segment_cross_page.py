from pdf_trans.segment import link_cross_page, segment_page


def test_cross_page_join():
    blocks_by_page = {
        1: [
            {
                "id": "p1-b0",
                "page": 1,
                "role": "paragraph",
                "bbox": [72, 100, 500, 200],
                "font_size": 11,
                "font_name": "Times",
                "serif": True,
                "reading_order": 1,
                "text_en": "This sentence continues onto the next page without ending",
                "text_zh": None,
                "cross_page_group_id": None,
                "cross_page_part": None,
                "status": "pending",
            }
        ],
        2: [
            {
                "id": "p2-b0",
                "page": 2,
                "role": "paragraph",
                "bbox": [72, 72, 500, 120],
                "font_size": 11,
                "font_name": "Times",
                "serif": True,
                "reading_order": 2,
                "text_en": "because it was split by a page break.",
                "text_zh": None,
                "cross_page_group_id": None,
                "cross_page_part": None,
                "status": "pending",
            }
        ],
    }
    n = link_cross_page(blocks_by_page)
    assert n == 1
    assert blocks_by_page[1][0]["cross_page_group_id"] == "cp-0001"
    assert blocks_by_page[2][0]["defer_translate"] is True
    assert "page break" in blocks_by_page[1][0]["text_en_full"]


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
    }
    blocks = segment_page(page)
    assert len(blocks) >= 1
    assert "Hello" in blocks[0]["text_en"]
