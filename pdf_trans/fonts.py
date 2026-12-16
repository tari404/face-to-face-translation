"""CJK font discovery for embedding."""

from __future__ import annotations

import os
from pathlib import Path

# Candidate paths (Noto / Source Han). User may set PDF_TRANS_FONT_SANS / PDF_TRANS_FONT_SERIF.
_CANDIDATES_SANS = [
    "NotoSansCJKsc-Regular.otf",
    "NotoSansSC-Regular.otf",
    "SourceHanSansSC-Regular.otf",
    "NotoSansCJK-Regular.ttc",
]
_CANDIDATES_SERIF = [
    "NotoSerifCJKsc-Regular.otf",
    "NotoSerifSC-Regular.otf",
    "SourceHanSerifSC-Regular.otf",
    "NotoSerifCJK-Regular.ttc",
]


def _search_dirs() -> list[Path]:
    roots: list[Path] = []
    # Package-relative fonts/
    pkg = Path(__file__).resolve().parent.parent
    roots.append(pkg / "fonts")
    env = os.environ.get("PDF_TRANS_FONT_DIR")
    if env:
        roots.append(Path(env))
    roots.extend(
        [
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".fonts",
            Path.home() / ".local/share/fonts",
        ]
    )
    return roots


def _find_named(names: list[str]) -> Path | None:
    for root in _search_dirs():
        if not root.exists():
            continue
        for name in names:
            direct = root / name
            if direct.is_file():
                return direct
            # Recursive light search
            for p in root.rglob(name):
                if p.is_file():
                    return p
    return None


def resolve_fonts(
    sans: str | None = None, serif: str | None = None
) -> tuple[Path | None, Path | None, list[str]]:
    """Return (sans_path, serif_path, warnings)."""
    warnings: list[str] = []
    sans_env = os.environ.get("PDF_TRANS_FONT_SANS") or sans
    serif_env = os.environ.get("PDF_TRANS_FONT_SERIF") or serif

    sans_path = Path(sans_env) if sans_env and Path(sans_env).is_file() else None
    serif_path = Path(serif_env) if serif_env and Path(serif_env).is_file() else None

    if sans_path is None:
        sans_path = _find_named(_CANDIDATES_SANS)
    if serif_path is None:
        serif_path = _find_named(_CANDIDATES_SERIF)

    if sans_path is None and serif_path is not None:
        sans_path = serif_path
        warnings.append("sans CJK font not found; using serif font for all text")
    if serif_path is None and sans_path is not None:
        serif_path = sans_path
        warnings.append("serif CJK font not found; using sans font for all text")
    if sans_path is None and serif_path is None:
        warnings.append(
            "No CJK font found. Place NotoSansCJKsc-Regular.otf under ./fonts/ "
            "or set PDF_TRANS_FONT_SANS. Falling back to PyMuPDF china-s."
        )
    return sans_path, serif_path, warnings
