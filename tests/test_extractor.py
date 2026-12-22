"""Unit tests for PDF extraction and text normalization."""
import os
from pathlib import Path
import sys
import types
import pytest
from src.extractor import clean_extracted_text, extract_text_from_pdf, extract_structured_pages

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = REPO_ROOT / "reports"


def test_clean_extracted_text():
    raw = "Patient\xa0Name\ue092 Jane Doe\nSYN\ue0881234\ue088X\n\n\n\nResult:\t\tPositive"
    cleaned = clean_extracted_text(raw)
    assert "Jane Doe" in cleaned
    assert ":" in cleaned
    assert "SYN-1234-X" in cleaned
    assert "\xa0" not in cleaned
    assert "\n\n\n\n" not in cleaned


def test_clean_extracted_text_ligatures():
    assert clean_extracted_text("ﬁle ﬂow ﬀ ﬃ ﬄ") == "file flow ff ffi ffl"


def test_clean_extracted_text_strips_bom_and_control_chars():
    raw = "\ufeffTest:\x00\ud800\ufffe Multi-Cancer\x0cLine 2\x07\udfff\uffff"
    cleaned = clean_extracted_text(raw)
    assert cleaned == "Test: Multi-Cancer\nLine 2"
    cleaned.encode("utf-8")


def test_extract_text_from_pdf():
    pdf_path = str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf")
    assert os.path.exists(pdf_path), "Sample report must exist"
    text = extract_text_from_pdf(pdf_path)
    assert len(text) > 0
    assert "Multi-Cancer Early Detection" in text or "CLINICAL REFERENCE" in text
    assert "Jane Q. Sample" in text
    assert "Cancer Signal Detected" in text


def test_extract_structured_pages():
    pdf_path = str(REPORTS_DIR / "synthetic_prostate_phi_panel.pdf")
    assert os.path.exists(pdf_path)
    pages = extract_structured_pages(pdf_path)
    assert len(pages) >= 1
    assert "page_number" in pages[0]
    assert "cleaned_text" in pages[0]
    assert "tables" in pages[0]
    assert len(pages[0]["tables"]) > 0


def test_missing_file_and_directory_raise(tmp_path):
    with pytest.raises(FileNotFoundError):
        extract_text_from_pdf(str(REPORTS_DIR / "non_existent_file.pdf"))
    with pytest.raises(FileNotFoundError):
        extract_text_from_pdf(str(tmp_path))
    with pytest.raises(FileNotFoundError):
        extract_structured_pages(str(tmp_path))


def test_corrupt_pdf_raises_runtime_error(tmp_path):
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"NOT A PDF FILE")
    with pytest.raises(RuntimeError):
        extract_text_from_pdf(str(bad_pdf))
    with pytest.raises(RuntimeError):
        extract_structured_pages(str(bad_pdf))


def test_pdfplumber_mid_document_failure_clears_pages_before_pypdf_fallback(monkeypatch):
    """If pdfplumber fails on page 2 after parsing page 1, pypdf fallback must not duplicate page 1."""
    pdf_path = str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf")

    class _FakePageOk:
        def extract_text(self, layout=False):
            return "PARTIAL_PLUMBER_PAGE_1"

        def extract_tables(self):
            return []

    class _FakePageBoom:
        def extract_text(self, layout=False):
            raise ValueError("Simulated mid-document pdfplumber crash")

        def extract_tables(self):
            raise ValueError("Simulated mid-document pdfplumber crash")

    class _FakePdf:
        pages = [_FakePageOk(), _FakePageBoom()]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fake_plumber = types.ModuleType("pdfplumber")
    fake_plumber.open = lambda path: _FakePdf()
    monkeypatch.setitem(sys.modules, "pdfplumber", fake_plumber)

    text = extract_text_from_pdf(pdf_path)
    assert "PARTIAL_PLUMBER_PAGE_1" not in text
    assert "Jane Q. Sample" in text

    pages = extract_structured_pages(pdf_path)
    assert [p["page_number"] for p in pages] == [1]
    assert "PARTIAL_PLUMBER_PAGE_1" not in pages[0]["raw_text"]
