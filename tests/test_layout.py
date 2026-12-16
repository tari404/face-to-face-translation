from pdf_trans.layout import plan_cross_page_split, layout_block


def test_split_plan_sentence():
    zh = "这是第一句。这是第二句。这是第三句用来落到下一页。"
    plan = plan_cross_page_split(
        zh,
        bbox_top=[72, 700, 500, 780],
        bbox_bot=[72, 72, 500, 200],
        font_size=11,
    )
    assert plan["parts"][0]["text"]
    assert "parts" in plan


def test_overlay_short():
    inst = layout_block(
        {
            "id": "p1-b0",
            "page": 1,
            "role": "heading",
            "bbox": [72, 72, 400, 90],
            "font_size": 14,
            "serif": False,
            "text_en": "Hello",
            "text_zh": "你好",
        }
    )
    assert inst["mode"] == "overlay"
