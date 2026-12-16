from pdf_trans.pages import pages_label, parse_pages


def test_parse_pages_range():
    assert parse_pages("2-4", 10) == [2, 3, 4]


def test_parse_pages_mixed():
    assert parse_pages("1,3-4", 5) == [1, 3, 4]


def test_parse_pages_all():
    assert parse_pages(None, 3) == [1, 2, 3]


def test_pages_label():
    assert pages_label([1, 2, 3, 5]) == "1-3,5"
