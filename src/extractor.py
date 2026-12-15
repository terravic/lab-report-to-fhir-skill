"""
PDF Extraction Module.
Extracts raw text, page layouts, and tables from laboratory report PDF documents.
"""

from typing import Any, Callable, Dict, List, TypeVar
import os
import re

_T = TypeVar("_T")

# Single-pass replacement table for PDF typographic ligatures, known PUA font glyphs, and punctuation
_CHAR_TRANSLATION_TABLE = str.maketrans({
    '\ufb00': 'ff',
    '\ufb01': 'fi',
    '\ufb02': 'fl',
    '\ufb03': 'ffi',
    '\ufb04': 'ffl',
    '\ufb05': 'ft',
    '\ufb06': 'st',
    '\ue092': ':',
    '\ue088': '-',
    '\ue082': '(',
    '\ue083': ')',
    '\ue012': '-',
    '\ue013': '-',
    '\ue014': '.',
    '\ue015': ',',
    '\ue016': ';',
    '\ue017': '!',
    '\u2022': '-',
    '\u2013': '-',
    '\u2014': '--',
    '\xa0': ' ',
})
_CID_RE = re.compile(r'\(cid:\d+\)')
_PUA_RE = re.compile(r'[\ue000-\uf8ff]')
_HORIZ_WS_RE = re.compile(r'[ \t]+')
_MULTI_NL_RE = re.compile(r'\n{3,}')


def clean_extracted_text(text: str) -> str:
    """
    Cleans raw extracted text by fixing common PDF ligature artifacts,
    Private Use Area (PUA) font encodings, excessive whitespace, and non-printable characters.
    """
    if not text:
        return ""

    text = text.translate(_CHAR_TRANSLATION_TABLE)
    text = text.replace('(cid:127)', '-')
    text = _CID_RE.sub(' ', text)
    text = _PUA_RE.sub(' ', text)
    text = text.replace('\r\n', '\n').replace('\r', '\n')

    lines = [_HORIZ_WS_RE.sub(' ', line).strip() for line in text.split('\n')]
    return _MULTI_NL_RE.sub('\n\n', '\n'.join(lines)).strip()


def _extract_pdf_with_fallback(
    pdf_path: str,
    plumber_extractor: Callable[[Any], List[_T]],
    pypdf_extractor: Callable[[Any], List[_T]],
    err_context: str,
) -> List[_T]:
    """Runs pdfplumber extraction and falls back cleanly to pypdf if pdfplumber fails mid-document."""
    if not os.path.isfile(pdf_path):
        raise FileNotFoundError(f"PDF file not found at: {pdf_path}")

    try:
        import pdfplumber
        with pdfplumber.open(pdf_path) as pdf:
            return plumber_extractor(pdf)
    except Exception:
        try:
            import pypdf
            reader = pypdf.PdfReader(pdf_path)
            return pypdf_extractor(reader)
        except Exception as e:
            raise RuntimeError(f"Failed to {err_context}: {e}") from e


def extract_text_from_pdf(pdf_path: str) -> str:
    """
    Extracts all text content from a PDF file using pdfplumber with fallback to pypdf.

    Args:
        pdf_path: Path to the input PDF file.

    Returns:
        Cleaned text string of all pages.
    """
    extracted_pages = _extract_pdf_with_fallback(
        pdf_path,
        plumber_extractor=lambda pdf: [
            page.extract_text(layout=True) or page.extract_text() or "" for page in pdf.pages
        ],
        pypdf_extractor=lambda reader: [page.extract_text() or "" for page in reader.pages],
        err_context="extract text from PDF",
    )
    return clean_extracted_text("\n\n--- PAGE BREAK ---\n\n".join(extracted_pages))


def extract_structured_pages(pdf_path: str) -> List[Dict[str, Any]]:
    """
    Extracts structured page-level text and tabular data from a PDF.

    Args:
        pdf_path: Path to the input PDF file.

    Returns:
        List of dicts containing page_number, raw_text, cleaned_text, and extracted tables.
    """
    def _from_plumber(pdf: Any) -> List[Dict[str, Any]]:
        pages: List[Dict[str, Any]] = []
        for idx, page in enumerate(pdf.pages, start=1):
            raw_text = page.extract_text() or ""
            pages.append({
                "page_number": idx,
                "raw_text": raw_text,
                "cleaned_text": clean_extracted_text(raw_text),
                "tables": page.extract_tables() or [],
            })
        return pages

    def _from_pypdf(reader: Any) -> List[Dict[str, Any]]:
        pages: List[Dict[str, Any]] = []
        for idx, page in enumerate(reader.pages, start=1):
            raw_text = page.extract_text() or ""
            pages.append({
                "page_number": idx,
                "raw_text": raw_text,
                "cleaned_text": clean_extracted_text(raw_text),
                "tables": [],
            })
        return pages

    return _extract_pdf_with_fallback(
        pdf_path,
        plumber_extractor=_from_plumber,
        pypdf_extractor=_from_pypdf,
        err_context="extract structured pages from PDF",
    )
