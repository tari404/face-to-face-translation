# Glossary policy removed from MVP; keep a tiny smoke that the module still imports
# if present for optional future use.

def test_glossary_module_optional():
    try:
        from pdf_trans import glossary  # noqa: F401
    except ImportError:
        pass
