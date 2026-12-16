"""Job-level terminology bank with first-mention tracking."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any


class TermBank:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.terms: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8") or "{}")
            if isinstance(raw, dict):
                self.terms = raw

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.terms, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def load_seed_csv(self, csv_path: Path) -> int:
        n = 0
        with Path(csv_path).open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                en = (row.get("en") or row.get("EN") or "").strip()
                zh = (row.get("zh") or row.get("ZH") or "").strip()
                if not en or not zh:
                    continue
                key = en.lower()
                entry = self.terms.get(key) or {
                    "en": en,
                    "zh": zh,
                    "first_mentioned": False,
                    "mention_count": 0,
                    "first_seen_block": None,
                    "conflicts": [],
                    "note": (row.get("note") or "").strip() or None,
                }
                if entry.get("zh") and entry["zh"] != zh:
                    entry.setdefault("conflicts", []).append(zh)
                else:
                    entry["zh"] = zh
                    entry["en"] = en
                self.terms[key] = entry
                n += 1
        self.save()
        return n

    def hits_for(self, text: str) -> list[dict[str, Any]]:
        if not text or not self.terms:
            return []
        lower = text.lower()
        hits: list[dict[str, Any]] = []
        for key, entry in self.terms.items():
            en = entry.get("en") or key
            # Word-boundary-ish match for multi-word / acronyms
            pattern = r"(?<!\w)" + re.escape(en) + r"(?!\w)"
            if re.search(pattern, text, flags=re.IGNORECASE) or key in lower:
                hits.append(
                    {
                        "en": en,
                        "zh": entry.get("zh"),
                        "already_introduced": bool(entry.get("first_mentioned")),
                        "mention_count": int(entry.get("mention_count") or 0),
                    }
                )
        # Prefer longer English terms first when packing prompt
        hits.sort(key=lambda h: len(h["en"]), reverse=True)
        return hits[:40]

    def mark_introduced(self, en: str, block_id: str | None = None) -> None:
        key = en.lower()
        entry = self.terms.get(key) or {
            "en": en,
            "zh": None,
            "first_mentioned": False,
            "mention_count": 0,
            "first_seen_block": None,
            "conflicts": [],
        }
        if not entry.get("first_mentioned"):
            entry["first_mentioned"] = True
            entry["first_seen_block"] = block_id
        entry["mention_count"] = int(entry.get("mention_count") or 0) + 1
        self.terms[key] = entry

    def merge_new_terms(
        self, new_terms: list[dict[str, Any]], block_id: str | None = None
    ) -> list[str]:
        """Merge model-reported new terms. Returns conflict messages."""
        conflicts: list[str] = []
        for t in new_terms or []:
            en = (t.get("en") or "").strip()
            zh = (t.get("zh") or "").strip()
            if not en or not zh:
                continue
            key = en.lower()
            existing = self.terms.get(key)
            if existing and existing.get("zh") and existing["zh"] != zh:
                existing.setdefault("conflicts", []).append(zh)
                conflicts.append(f"{en}: {existing['zh']} vs {zh}")
            else:
                self.terms[key] = {
                    "en": en,
                    "zh": zh,
                    "first_mentioned": True,
                    "mention_count": 1,
                    "first_seen_block": block_id,
                    "conflicts": [],
                }
                continue
            existing["first_mentioned"] = True
            existing["mention_count"] = int(existing.get("mention_count") or 0) + 1
            self.terms[key] = existing
        return conflicts

    def stats(self) -> dict[str, int]:
        introduced = sum(1 for t in self.terms.values() if t.get("first_mentioned"))
        conflict_n = sum(1 for t in self.terms.values() if t.get("conflicts"))
        return {
            "total": len(self.terms),
            "introduced": introduced,
            "conflicts": conflict_n,
        }
