from pathlib import Path

from pdf_trans.glossary import TermBank


def test_first_mention_hits(tmp_path: Path):
    path = tmp_path / "terms.json"
    bank = TermBank(path)
    bank.terms["amazon bedrock"] = {
        "en": "Amazon Bedrock",
        "zh": "亚马逊 Bedrock",
        "first_mentioned": False,
        "mention_count": 0,
        "first_seen_block": None,
        "conflicts": [],
    }
    hits = bank.hits_for("We call Amazon Bedrock for translation.")
    assert hits and hits[0]["already_introduced"] is False
    bank.mark_introduced("Amazon Bedrock", "p1-b0")
    bank.save()
    bank2 = TermBank(path)
    hits2 = bank2.hits_for("Amazon Bedrock again")
    assert hits2[0]["already_introduced"] is True


def test_seed_csv(tmp_path: Path):
    csv_path = tmp_path / "seed.csv"
    csv_path.write_text("en,zh,note\nFoo,傅,test\n", encoding="utf-8")
    bank = TermBank(tmp_path / "terms.json")
    assert bank.load_seed_csv(csv_path) == 1
    assert "foo" in bank.terms
