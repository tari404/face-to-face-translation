# CJK fonts for pdf-trans

Place an OFL CJK font here so the renderer can embed it:

- Preferred sans: `NotoSansCJKsc-Regular.otf` (or `NotoSansSC-Regular.otf`)
- Preferred serif: `NotoSerifCJKsc-Regular.otf` (or Source Han equivalents)

Download (examples):

- [Noto Sans SC](https://fonts.google.com/noto/specimen/Noto+Sans+SC)
- [Noto Serif SC](https://fonts.google.com/noto/specimen/Noto+Serif+SC)
- Source Han Sans / Serif from Adobe GitHub releases

Or set environment variables:

```bash
export PDF_TRANS_FONT_DIR=/path/to/fonts
export PDF_TRANS_FONT_SANS=/path/to/NotoSansCJKsc-Regular.otf
export PDF_TRANS_FONT_SERIF=/path/to/NotoSerifCJKsc-Regular.otf
```

If no file is found, pdf-trans falls back to PyMuPDF built-in `china-s` / `china-ss`.
