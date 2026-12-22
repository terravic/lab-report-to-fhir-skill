"""
Lab Report Parser Module.
Extracts structured patient demographics, provider/lab details, specimen info,
test observations, reference ranges, and clinical interpretations from extracted PDF tables and text.
"""

from datetime import date
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union

from src.extractor import clean_extracted_text, extract_structured_pages
from src.fhir_builder import LOCAL_CODE_SYSTEM, LOINC_SYSTEM

# Unicode-aware character class for person/clinician names (letters, spaces, punctuation, apostrophes)
_NAME_CHAR = r"(?:[^\W\d_]|[\s\.\,\-'\u2019])"

_LOINC_CANCER_SIGNAL = "94076-7"
_LOINC_CSO = "94077-5"
_LOINC_GENETIC_VARIANT = "69548-6"

_MONTH_MAP: Dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_AGE_CAPTURE_RE = re.compile(r'\(Age\s*(\d+)\)', re.IGNORECASE)
_ISO_YMD_RE = re.compile(r'(\d{4})[/.-](\d{1,2})[/.-](\d{1,2})')
_MONTH_NAME_DATE_RE = re.compile(r'([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})')
_DAY_MONTH_NAME_DATE_RE = re.compile(r'(\d{1,2})[-\s]([A-Za-z]+)[-\s](\d{4})')
_NUMERIC_DATE_RE = re.compile(r'(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})')

_GENDER_FEMALE_RE = re.compile(r'\bfemale\b')
_GENDER_MALE_RE = re.compile(r'\bmale\b')
_GENDER_OTHER_RE = re.compile(r'\b(?:other|non[- ]?binary)\b')

_EXACT_INTERP: Dict[str, Tuple[str, str]] = {
    "h": ("H", "High"),
    "hh": ("H", "High"),
    "high": ("H", "High"),
    "(h)": ("H", "High"),
    "l": ("L", "Low"),
    "ll": ("L", "Low"),
    "low": ("L", "Low"),
    "(l)": ("L", "Low"),
    "n": ("N", "Normal"),
    "neg": ("N", "Normal"),
    "negative": ("N", "Normal"),
    "normal": ("N", "Normal"),
    "benign": ("N", "Normal"),
    "a": ("A", "Abnormal"),
    "aa": ("A", "Abnormal"),
    "pos": ("A", "Abnormal"),
    "positive": ("A", "Abnormal"),
    "abnormal": ("A", "Abnormal"),
    "pathogenic": ("A", "Abnormal"),
}

_HIGH_RE = re.compile(r'\bhigh\b|\(h\)')
_NEG_HIGH_RE = re.compile(r'\b(?:no|not)\s+high\b')
_LOW_RE = re.compile(r'\blow\b|\(l\)')
_NEG_LOW_RE = re.compile(r'\b(?:no|not)\s+low\b')
_NEG_ABNORMAL_RE = re.compile(r'\b(?:no|not)\s+abnormal\b')
_ABNORMAL_WORD_RE = re.compile(r'\babnormal\b')
_NORMAL_WORD_RE = re.compile(
    r'\b(?:no|not|none|negative|neg|non[- ]?pathogenic|benign|normal|false[- ]positive)\b'
)
_POSITIVE_WORD_RE = re.compile(r'\b(?:pathogenic|abnormal|positive|detected)\b')

_PLAIN_NUMBER_RE = re.compile(r'[+-]?\d+(?:,\d{3})*(?:\.\d+)?')
_INLINE_UNIT_NUMBER_RE = re.compile(
    r'([+-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*([%a-zA-Z][a-zA-Z0-9/%\-\^{}]*)'
)

_TEST_PREFIX_RE = re.compile(r'^Test:\s*', re.IGNORECASE)
_SYNTHETIC_SUFFIX_RE = re.compile(r'\(SYNTHETIC[^\)]*\)?', re.IGNORECASE)

# Precompiled table-cell patterns (all require ':' and run only over key-value cells)
_TBL_PATIENT_NAME_RE = re.compile(rf'Name:\s*({_NAME_CHAR}+?)(?:\n|$)', re.IGNORECASE)
_TBL_DOB_RE = re.compile(r'DOB:\s*([A-Za-z0-9\/\,\s\-\(\)Age]+?)(?:\n|$)', re.IGNORECASE)
_SEX_RE = re.compile(r'(?:Sex|Gender):\s*([A-Za-z\-]+)', re.IGNORECASE)
_TBL_PATIENT_ID_RE = re.compile(r'Patient ID:\s*([A-Za-z0-9\-]+)', re.IGNORECASE)
_TBL_PROVIDER_NAME_RE = re.compile(rf'Provider:\s*({_NAME_CHAR}+?)(?:\n|$)', re.IGNORECASE)
_NPI_RE = re.compile(r'NPI:\s*([0-9]{10})', re.IGNORECASE)
_TBL_PROVIDER_FACILITY_RE = re.compile(r'Facility:\s*([A-Za-z0-9\s\.\,\-]+?)(?:\n|$)', re.IGNORECASE)
_TBL_PROVIDER_LOCATION_RE = re.compile(r'Location:\s*([A-Za-z0-9\s\.\,\-]+?)(?:\n|$)', re.IGNORECASE)
_TBL_COLL_DATE_RE = re.compile(r'Collection Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)', re.IGNORECASE)
_TBL_REC_DATE_RE = re.compile(r'Received Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)', re.IGNORECASE)
_TBL_REP_DATE_RE = re.compile(r'Report Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)', re.IGNORECASE)
_TBL_SPECIMEN_ID_RE = re.compile(r'Specimen ID:\s*([A-Za-z0-9\-]+)', re.IGNORECASE)
_TBL_SPECIMEN_TYPE_RE = re.compile(r'Specimen Type:\s*([A-Za-z0-9\s\/\-]+?)(?:\n|$)', re.IGNORECASE)
_TBL_TUBE_RE = re.compile(r'Tube:\s*([A-Za-z0-9\s\/\-\(\)\.]+?)(?:\n|$)', re.IGNORECASE)

# Precompiled raw-text fallback patterns
_TXT_PATIENT_NAME_RE = re.compile(
    rf'(?:Name|Patient):\s*({_NAME_CHAR}+?)(?=\s*,?\s*(?:Provider|DOB|Sex|Gender|Patient ID|MRN|Specimen|Facility)\b|$|\n)',
    re.IGNORECASE,
)
_TXT_DOB_RE = re.compile(
    r'DOB:\s*([A-Za-z0-9\/\,\s\-\(\)Age]+?)(?=\s*,?\s*(?:Facility|Sex|Gender|Female|Male|Other|Non-binary|Provider|Location|Collection|Patient ID|MRN)\b|$|\n)',
    re.IGNORECASE,
)
_TXT_DEMO_GENDER_RE = re.compile(r'(?:Patient|Name|DOB):[^\n]*?\b(Female|Male|Non-binary)\b', re.IGNORECASE)
_TXT_PATIENT_ID_RE = re.compile(r'(?:Patient ID|MRN|Subject ID):\s*([A-Za-z0-9\-]+)', re.IGNORECASE)
_TXT_PROVIDER_NAME_RE = re.compile(
    rf'Provider:\s*({_NAME_CHAR}+?)(?=\s*,?\s*(?:Specimen ID|Facility|NPI|Location|DOB|Collection)\b|$|\n)',
    re.IGNORECASE,
)
_TXT_PROVIDER_FACILITY_RE = re.compile(
    r'Facility:\s*([A-Za-z0-9\s\.\,\-]+?)(?=\s*,?\s*(?:NPI|Location|Collection|Specimen)\b|$|\n)',
    re.IGNORECASE,
)
_TXT_PROVIDER_LOCATION_RE = re.compile(
    r'Location:\s*([A-Za-z0-9\s\.\,\-]+?)(?=\s*,?\s*(?:Specimen|Report Date|NPI)\b|$|\n)',
    re.IGNORECASE,
)
_CLIA_RE = re.compile(r'CLIA(?:\s*ID)?:\s*([0-9A-Za-z]+)', re.IGNORECASE)
_CAP_RE = re.compile(r'CAP(?:\s*Accr)?:\s*([0-9]+)', re.IGNORECASE)
_LAB_DIRECTOR_RE = re.compile(
    rf'(?:Lab\s+Director|Director|Laboratory\s+Director):\s*({_NAME_CHAR}+?)(?=\s*(?:\(Synthetic\)|Electronic\s+Signature|Date|CLIA\b|CAP\s*(?:Accr|#|ID|Accreditation)|\bCAP\b|\||$))',
    re.IGNORECASE,
)
_LAB_ADDRESS_RE = re.compile(
    r'Laboratory Address:\s*([\s\S]+?)(?=CLIA|Laboratory Director|Date|$)',
    re.IGNORECASE,
)
_TXT_SPECIMEN_ID_RE = re.compile(r'(?:Specimen ID|Specimen:[^\n]*?\bID):\s*([A-Za-z0-9\-]+)', re.IGNORECASE)
_TXT_COLL_DATE_RE = re.compile(
    r'(?:Collection Date|Collected):\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Sex|Received|Report|Specimen)\b|$|\n)',
    re.IGNORECASE,
)
_TXT_REC_DATE_RE = re.compile(
    r'Received Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Patient ID|Report|Report Date|Specimen|NPI)\b|$|\n)',
    re.IGNORECASE,
)
_TXT_REP_DATE_RE = re.compile(
    r'Report Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Test|Result|Summary|Methodology)\b|$|\n)',
    re.IGNORECASE,
)
_TXT_TUBE_RE = re.compile(
    r'Tube:\s*([A-Za-z0-9\s\/\-\(\)\.]+?)(?=\s+(?:Collection|Received|Report)|$|\n)',
    re.IGNORECASE,
)
_TXT_SPECIMEN_TYPE_RE = re.compile(
    r'(?:Specimen Type|Sample Type|Specimen):\s*([A-Za-z0-9\s\/\-]+?)(?=\s*,?\s*(?:ID|Specimen ID|Collection|Collected|Received|Volume|Tube)\b|$|\n)',
    re.IGNORECASE,
)
_SUMMARY_RESULT_RE = re.compile(
    r'(?:Result|Test Result Summary):\s*(Cancer Signal (?:Detected|Not Detected)|Positive(?:\s*\([^\)]+\))?|Negative(?:\s*\([^\)]+\))?|Normal|Abnormal|Elevated Risk(?:\s*\([^\)]+\))?|Pathogenic Variant Identified|Patient has an elevated [^\n\.]+)',
    re.IGNORECASE,
)
_SUMMARY_NARRATIVE_RE = re.compile(
    r'Test Result Summary[\s\S]+?(?:Result:\s*[^\n]+\n)?([\s\S]+?)(?=Cancer Signal Origin|Clinical Interpretation|Quantitative|Observations|Detailed Genetic Variant|Biomarker Findings|Test Results|Origin 1|Priority|Methodology|Laboratory Observations|$)',
    re.IGNORECASE,
)
_SUMMARY_CONCLUSION_RE = re.compile(
    r'Conclusion:\s*([\s\S]+?)(?=Recommended Next Steps|Methodology|Limitations|Laboratory Director|SYNTHETIC LABORATORY REPORT|$)',
    re.IGNORECASE,
)
_RECOMMENDATIONS_BLOCK_RE = re.compile(
    r'(?:Recommended Next Steps|Next Steps|Follow-up)[:\s]+([\s\S]+?)(?=Methodology|Limitations|Laboratory Director|Laboratory Authorization|Director|SYNTHETIC LABORATORY REPORT|$)',
    re.IGNORECASE,
)
_REC_BULLET_RE = re.compile(r'^(?:[-*]|\d+\.)\s+(.+)$')

_DIGITS_RE = re.compile(r'\d+')
_VOLUME_ML_RE = re.compile(r'(\d+(?:\.\d+)?\s*mL)', re.IGNORECASE)
_VAF_RE = re.compile(r'VAF:\s*([0-9\.]+\s*%)')
_HGVS_DNA_RE = re.compile(r'(c\.[0-9a-zA-Z_>\+dupdelins]+)')
_HGVS_PROTEIN_RE = re.compile(r'(p\.[0-9a-zA-Z_\*]+)')
_BULLET_PRE_NARRATIVE_RE = re.compile(
    r'(?:Recommended Next Steps|Clinical Interpretation|Methodology|Limitations|Conclusion:)',
    re.IGNORECASE,
)
_BULLET_LINE_RE = re.compile(r'^[-*]\s+([^:\n]{2,80}):\s*(.+)$')
_HEREDITARY_GENE_RE = re.compile(
    r'\b(?:BRCA1|BRCA2|PALB2|TP53|CHEK2|CDH1|ATM|MLH1)\b',
    re.IGNORECASE,
)
_US_ADDRESS_RE = re.compile(
    r'([0-9]+[ \t]+[A-Za-z0-9 \t\.\,]+\b(?:Way|Parkway|Boulevard|Street|Avenue|Drive|Road|Suite|Blvd|Pkwy)\b[A-Za-z0-9 \t\.\,]+,[ \t]*[A-Z]{2}[ \t]+[0-9]{5})'
)
_INTERPRETATION_SECTION_RE = re.compile(
    r'Clinical Interpretation(?: & Recommended Next Steps)?[\s:]+([\s\S]+?)(?=Methodology|Limitations|Laboratory Director|Laboratory Authorization|References|SYNTHETIC LABORATORY REPORT|$)',
    re.IGNORECASE,
)
_METHODOLOGY_SECTION_RE = re.compile(
    r'Methodology:\s*([\s\S]+?)(?=Limitations|Clinical Interpretation|Laboratory Authorization|Laboratory Director|SYNTHETIC LABORATORY REPORT|$)',
    re.IGNORECASE,
)
_LIMITATIONS_SECTION_RE = re.compile(
    r'Limitations:\s*([\s\S]+?)(?=Laboratory Authorization|Laboratory Director|Methodology|References|SYNTHETIC LABORATORY REPORT|$)',
    re.IGNORECASE,
)

_REPORT_TITLE_KEYWORDS = (
    "multi-cancer early detection", "cancer detection", "diagnostic report",
    "liquid biopsy", "genetic test", "hereditary cancer", "pathology report",
    "laboratory report", "prostate health index", "ctdna panel", "early detection",
    "screening report", "ngs panel",
)
_FACILITY_NAME_KEYWORDS = ("laboratory", "lab", "diagnostics", "genomics", "reference")
_OBS_HEADER_KEYWORDS = ('target', 'gene', 'biomarker', 'test', 'analyte')
_ZYGOSITY_VALUES = frozenset({"heterozygous", "homozygous", "hemizygous"})
_BULLET_INTERP_VALUES = frozenset({"normal", "abnormal", "high", "low", "positive", "negative", "h", "l", "a", "n", "pos", "neg"})


def _obs_key(code: str, test_name: str) -> str:
    return f"{code}_{test_name}"


def _try_iso_date(year: int, month: int, day: int) -> Optional[str]:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def normalize_date(date_str: str) -> Optional[str]:
    """
    Parses various date string formats and converts to ISO-8601 (YYYY-MM-DD).
    """
    if not date_str:
        return None

    cleaned = _AGE_CAPTURE_RE.sub('', str(date_str)).strip().rstrip('.,;')
    if not cleaned:
        return None

    # Fast path for canonical ISO YYYY-MM-DD (C-implemented date.fromisoformat)
    if len(cleaned) == 10 and cleaned[4] == '-' and cleaned[7] == '-':
        try:
            return date.fromisoformat(cleaned).isoformat()
        except ValueError:
            return None

    iso_match = _ISO_YMD_RE.search(cleaned)
    if iso_match:
        parsed = _try_iso_date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        if parsed:
            return parsed

    month_match = _MONTH_NAME_DATE_RE.search(cleaned)
    if month_match:
        month = _MONTH_MAP.get(month_match.group(1).lower())
        if month:
            parsed = _try_iso_date(int(month_match.group(3)), month, int(month_match.group(2)))
            if parsed:
                return parsed

    day_month_match = _DAY_MONTH_NAME_DATE_RE.search(cleaned)
    if day_month_match:
        month = _MONTH_MAP.get(day_month_match.group(2).lower())
        if month:
            parsed = _try_iso_date(int(day_month_match.group(3)), month, int(day_month_match.group(1)))
            if parsed:
                return parsed

    numeric_match = _NUMERIC_DATE_RE.search(cleaned)
    if numeric_match:
        a, b, y = int(numeric_match.group(1)), int(numeric_match.group(2)), int(numeric_match.group(3))
        return _try_iso_date(y, a, b) or _try_iso_date(y, b, a)

    return None


def normalize_gender(gender_str: str) -> str:
    """
    Normalizes gender string to FHIR standard: male, female, other, unknown.
    """
    if not gender_str:
        return "unknown"
    g = gender_str.lower().strip()
    if g in {"f", "female"} or _GENDER_FEMALE_RE.search(g):
        return "female"
    if g in {"m", "male"} or _GENDER_MALE_RE.search(g):
        return "male"
    if g in {"o", "other", "non-binary", "nonbinary"} or _GENDER_OTHER_RE.search(g):
        return "other"
    return "unknown"


def normalize_interpretation(text: str) -> Tuple[str, str]:
    """
    Maps a clinical flag or qualitative result string to an HL7 v3 ObservationInterpretation code and display.
    Handles standalone HL7 codes (H, HH, L, LL, A, AA, POS, NEG, N) and negation-aware phrases.
    """
    t = (text or "").strip().lower()
    if not t:
        return "N", "Normal"
    exact = _EXACT_INTERP.get(t)
    if exact is not None:
        return exact
    if _HIGH_RE.search(t) and not _NEG_HIGH_RE.search(t):
        return "H", "High"
    # Exclude "low risk" (e.g. prostate PHI reference text) so it never triggers an HL7 Low (L) flag
    if _LOW_RE.search(t) and "low risk" not in t and not _NEG_LOW_RE.search(t):
        return "L", "Low"
    if _NORMAL_WORD_RE.search(t):
        has_explicit_abnormal = bool(_ABNORMAL_WORD_RE.search(t)) and not _NEG_ABNORMAL_RE.search(t)
        if not has_explicit_abnormal:
            return "N", "Normal"
    if _POSITIVE_WORD_RE.search(t):
        return "A", "Abnormal"
    return "N", "Normal"


def _parse_numeric_value(raw_val: str, raw_units: str) -> Tuple[str, Union[float, str], str]:
    """Parses finite numeric values (including comma-formatted numbers and inline units)."""
    s = (raw_val or "").strip()
    units = (raw_units or "").strip()
    if not s:
        return "string", s, units

    if _PLAIN_NUMBER_RE.fullmatch(s):
        num = float(s.replace(",", ""))
        if math.isfinite(num):
            return "quantity", num, units

    if not units:
        inline_m = _INLINE_UNIT_NUMBER_RE.fullmatch(s)
        if inline_m:
            num = float(inline_m.group(1).replace(",", ""))
            if math.isfinite(num):
                return "quantity", num, inline_m.group(2).strip()

    return "string", s, units


def _parse_dob_and_age(raw_dob: str) -> Tuple[Optional[str], Optional[int]]:
    """Extracts normalized ISO DOB and optional inline '(Age N)' from a raw DOB field."""
    dob = normalize_date(raw_dob)
    age_m = _AGE_CAPTURE_RE.search(raw_dob)
    age = int(age_m.group(1)) if age_m else None
    return dob, age


def _compute_age(dob_str: str, reference_date_str: Optional[str]) -> int:
    """Computes whole-year calendar age from validated ISO DOB and optional ISO reference date."""
    dob_dt = date.fromisoformat(dob_str)
    ref_dt = date.fromisoformat(reference_date_str) if reference_date_str else date.today()
    age = ref_dt.year - dob_dt.year - ((ref_dt.month, ref_dt.day) < (dob_dt.month, dob_dt.day))
    return max(0, age)


def _extract_variant_components(text: str, zygosity: str = "") -> Dict[str, str]:
    """Extracts genomic variant sub-components (VAF, zygosity, HGVS DNA/protein) from result text."""
    components: Dict[str, str] = {}
    vaf_m = _VAF_RE.search(text)
    if vaf_m:
        components["vaf"] = vaf_m.group(1)
    if zygosity and zygosity != "N/A":
        components["zygosity"] = zygosity
    hgvs_m = _HGVS_DNA_RE.search(text)
    if hgvs_m:
        components["hgvs_dna"] = hgvs_m.group(1)
    prot_m = _HGVS_PROTEIN_RE.search(text)
    if prot_m:
        components["hgvs_protein"] = prot_m.group(1)
    return components


def _build_observation(
    *,
    code: str,
    code_system: str,
    test_name: str,
    value: Union[float, str],
    value_type: str,
    interpretation: str,
    interpretation_display: str,
    display: Optional[str] = None,
    unit: str = "",
    reference_range: str = "",
    components: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Builds a normalized observation dict omitting empty optional fields."""
    obs_item: Dict[str, Any] = {
        "code": code,
        "code_system": code_system,
        "display": display or test_name,
        "test_name": test_name,
        "value": value,
        "value_type": value_type,
        "interpretation": interpretation,
        "interpretation_display": interpretation_display,
    }
    if unit:
        obs_item["unit"] = unit
    if reference_range:
        obs_item["reference_range"] = reference_range
    if components:
        obs_item["component"] = components
    return obs_item


def _build_cancer_signal_observation(detected: bool) -> Dict[str, Any]:
    """Builds the primary LOINC 94076-7 Cancer Signal Status observation."""
    return _build_observation(
        code=_LOINC_CANCER_SIGNAL,
        code_system=LOINC_SYSTEM,
        display="Cancer signal methylation analysis in cell-free DNA",
        test_name="Cancer Signal Status",
        value="Cancer Signal Detected" if detected else "Cancer Signal Not Detected",
        value_type="string",
        interpretation="A" if detected else "N",
        interpretation_display="Abnormal" if detected else "Normal",
        reference_range="Cancer Signal Not Detected",
    )


def _cell(row: List[str], idx: int, *, flatten_newlines: bool = False) -> str:
    """Safely fetches a table cell by column index (returning '' if absent or negative)."""
    if idx < 0 or idx >= len(row):
        return ""
    val = row[idx]
    return val.replace('\n', ' ') if flatten_newlines else val


def _map_observation_columns(header: List[str]) -> Dict[str, int]:
    """Maps normalized column names from an observation table header to column indices."""
    col_idx = {
        "loinc": -1,
        "result": 1 if len(header) == 2 else 2,
        "unit": -1,
        "reference": -1,
        "interp": -1,
        "zygosity": -1,
    }
    for idx, col_name in enumerate(header):
        if "loinc" in col_name:
            col_idx["loinc"] = idx
        elif "result" in col_name or "classification" in col_name or "value" in col_name:
            col_idx["result"] = idx
        elif "unit" in col_name:
            col_idx["unit"] = idx
        elif "reference" in col_name:
            col_idx["reference"] = idx
        elif "interpretation" in col_name or "flag" in col_name:
            col_idx["interp"] = idx
        elif "zygosity" in col_name:
            col_idx["zygosity"] = idx
    return col_idx


def _parse_bullet_extras(extras: List[str]) -> Tuple[str, str]:
    """Extracts optional `(interpretation, zygosity)` tags from trailing comma-separated bullet tokens."""
    raw_interp = ""
    raw_zyg = ""
    for extra in extras:
        low_extra = extra.lower()
        if low_extra in _ZYGOSITY_VALUES:
            raw_zyg = extra
        elif low_extra in _BULLET_INTERP_VALUES:
            raw_interp = extra
    return raw_interp, raw_zyg


def _append_parsed_observation(
    observations: List[Dict[str, Any]],
    seen_keys: Set[str],
    *,
    loinc_code: str,
    code_system: str,
    test_name: str,
    raw_val: str,
    raw_units: str = "",
    raw_ref: str = "",
    raw_interp: str = "",
    raw_zyg: str = "",
    variant_text: Optional[str] = None,
) -> None:
    """Deduplicates, normalizes, and appends one parsed observation item."""
    obs_key = _obs_key(loinc_code, test_name)
    if obs_key in seen_keys:
        return
    icode, idisp = normalize_interpretation(raw_interp or raw_val)
    components = _extract_variant_components(variant_text if variant_text is not None else raw_val, raw_zyg)
    val_type, obs_val, parsed_units = _parse_numeric_value(raw_val, raw_units)
    observations.append(
        _build_observation(
            code=loinc_code,
            code_system=code_system,
            test_name=test_name,
            value=obs_val,
            value_type=val_type,
            interpretation=icode,
            interpretation_display=idisp,
            unit=parsed_units,
            reference_range=raw_ref,
            components=components,
        )
    )
    seen_keys.add(obs_key)


class LabReportParser:
    """
    Parser for clinical diagnostic laboratory reports and oncology panels.
    Accepts raw text or structured pages containing extracted tables.
    """

    def __init__(self, input_data: Union[str, List[Dict[str, Any]]]):
        self.extracted_tables: List[List[List[str]]] = []
        self._kv_table_cells: List[str] = []

        if isinstance(input_data, str):
            self.raw_text = clean_extracted_text(input_data)
        else:
            self.raw_text = self._load_structured_pages(input_data)

        self.lines = [line.strip() for line in self.raw_text.split("\n") if line.strip()]

    @staticmethod
    def _clean_table(table: Any) -> List[List[str]]:
        if not table:
            return []
        return [
            [clean_extracted_text(str(cell) if cell is not None else "") for cell in row]
            for row in table
            if row
        ]

    def _load_structured_pages(self, pages: Iterable[Any]) -> str:
        """Ingests structured page dicts in a single pass, collecting text and cleaned tables."""
        page_texts: List[str] = []
        for page in pages:
            if not isinstance(page, dict):
                continue
            cleaned = page.get("cleaned_text")
            page_texts.append(
                cleaned if isinstance(cleaned, str) else clean_extracted_text(page.get("raw_text", ""))
            )
            for table in page.get("tables") or ():
                cleaned_table = self._clean_table(table)
                if not cleaned_table:
                    continue
                self.extracted_tables.append(cleaned_table)
                # All metadata table patterns require a ':' label delimiter; skip non-KV data cells
                self._kv_table_cells.extend(cell for row in cleaned_table for cell in row if ":" in cell)
        return "\n\n--- PAGE BREAK ---\n\n".join(page_texts)

    def parse(self) -> Dict[str, Any]:
        """
        Parses all sections of the lab report into a unified dictionary.
        """
        specimen = self._extract_specimen_info()
        patient = self._extract_patient_info(reference_date_str=specimen.get("report_date"))
        summary_result = self._extract_summary_result()
        return {
            "report_title": self._extract_report_title(),
            "patient": patient,
            "provider": self._extract_provider_info(),
            "facility": self._extract_facility_info(),
            "specimen": specimen,
            "summary_result": summary_result,
            "observations": self._extract_observations(summary_result=summary_result),
            "clinical_interpretation": self._extract_section(_INTERPRETATION_SECTION_RE),
            "clinical_recommendations": self._extract_recommendations(),
            "methodology": self._extract_section(_METHODOLOGY_SECTION_RE),
            "limitations": self._extract_section(_LIMITATIONS_SECTION_RE),
            "raw_text": self.raw_text,
        }

    def _extract_report_title(self) -> str:
        """Extracts the lab report title or panel name."""
        for line in self.lines[:12]:
            line_clean = _TEST_PREFIX_RE.sub('', line).strip()
            line_lower = line_clean.lower()
            if any(term in line_lower for term in _REPORT_TITLE_KEYWORDS):
                return line_clean
        return "Laboratory Diagnostic Report"

    @staticmethod
    def _search_first(
        texts: Iterable[str],
        pattern: re.Pattern,
        *,
        rstrip_chars: str = "",
        reject_prefixes: Tuple[str, ...] = (),
    ) -> Optional[str]:
        """Returns the first cleaned regex group(1) match across `texts` that passes prefix filters."""
        for text in texts:
            m = pattern.search(text)
            if not m:
                continue
            cand = m.group(1).strip()
            if rstrip_chars:
                cand = cand.rstrip(rstrip_chars)
            if not cand or (reject_prefixes and cand.lower().startswith(reject_prefixes)):
                continue
            return cand
        return None

    def _extract_from_tables(
        self,
        pattern: re.Pattern,
        *,
        rstrip_chars: str = "",
        reject_prefixes: Tuple[str, ...] = (),
    ) -> Optional[str]:
        """Finds matching text across extracted key-value table cells."""
        return self._search_first(
            self._kv_table_cells,
            pattern,
            rstrip_chars=rstrip_chars,
            reject_prefixes=reject_prefixes,
        )

    def _search_text(
        self,
        pattern: re.Pattern,
        *,
        rstrip_chars: str = "",
        reject_prefixes: Tuple[str, ...] = (),
    ) -> Optional[str]:
        return self._search_first(
            (self.raw_text,),
            pattern,
            rstrip_chars=rstrip_chars,
            reject_prefixes=reject_prefixes,
        )

    def _extract_field(
        self,
        table_pattern: re.Pattern,
        text_pattern: re.Pattern,
        *,
        rstrip_chars: str = "",
        reject_prefixes: Tuple[str, ...] = (),
    ) -> Optional[str]:
        """Extracts a field prioritizing structured table cells before raw text fallback."""
        return self._extract_from_tables(
            table_pattern,
            rstrip_chars=rstrip_chars,
            reject_prefixes=reject_prefixes,
        ) or self._search_text(
            text_pattern,
            rstrip_chars=rstrip_chars,
            reject_prefixes=reject_prefixes,
        )

    def _extract_section(self, pattern: re.Pattern) -> Optional[str]:
        """Extracts a multi-line narrative section and collapses line breaks into single spaces."""
        match = pattern.search(self.raw_text)
        if not match:
            return None
        return " ".join(match.group(1).replace("--- PAGE BREAK ---", " ").split()) or None

    def _extract_gender(self, table_sex: Optional[str]) -> str:
        if table_sex:
            gender = normalize_gender(table_sex)
            if gender != "unknown":
                return gender
        sex_text = self._search_text(_SEX_RE) or self._search_text(_TXT_DEMO_GENDER_RE)
        return normalize_gender(sex_text) if sex_text else "unknown"

    def _extract_dob_and_age(self, reference_date_str: Optional[str]) -> Tuple[Optional[str], Optional[int]]:
        """Extracts patient DOB and age, preferring structured table cells before raw text fallback."""
        raw_dob = self._extract_from_tables(_TBL_DOB_RE)
        dob, age = _parse_dob_and_age(raw_dob) if raw_dob else (None, None)
        if not dob:
            fallback_dob = self._search_text(_TXT_DOB_RE, rstrip_chars=", ")
            if fallback_dob:
                fb_dob, fb_age = _parse_dob_and_age(fallback_dob)
                dob = fb_dob or dob
                if age is None:
                    age = fb_age
        if age is None and dob:
            age = _compute_age(dob, reference_date_str)
        return dob, age

    def _extract_patient_info(self, reference_date_str: Optional[str] = None) -> Dict[str, Any]:
        """Extracts patient demographics."""
        dob, age = self._extract_dob_and_age(reference_date_str)
        return {
            "name": self._extract_field(
                _TBL_PATIENT_NAME_RE,
                _TXT_PATIENT_NAME_RE,
                rstrip_chars=", ",
                reject_prefixes=("demographics", "information"),
            ),
            "dob": dob,
            "age": age,
            "gender": self._extract_gender(self._extract_from_tables(_SEX_RE)),
            "patient_id": self._extract_field(_TBL_PATIENT_ID_RE, _TXT_PATIENT_ID_RE),
        }

    def _extract_provider_info(self) -> Dict[str, Any]:
        """Extracts ordering provider / clinician information."""
        return {
            "name": self._extract_field(
                _TBL_PROVIDER_NAME_RE,
                _TXT_PROVIDER_NAME_RE,
                rstrip_chars=", ",
                reject_prefixes=("information", "clinician"),
            ),
            "npi": self._extract_field(_NPI_RE, _NPI_RE),
            "facility": self._extract_field(_TBL_PROVIDER_FACILITY_RE, _TXT_PROVIDER_FACILITY_RE, rstrip_chars=", "),
            "location": self._extract_field(_TBL_PROVIDER_LOCATION_RE, _TXT_PROVIDER_LOCATION_RE, rstrip_chars=", "),
        }

    def _extract_facility_info(self) -> Dict[str, Any]:
        """Extracts performing testing laboratory, address, CLIA ID, CAP accreditation, and medical director."""
        facility_name: Optional[str] = None
        for line in self.lines[:4]:
            if any(k in line.lower() for k in _FACILITY_NAME_KEYWORDS):
                clean_line = _SYNTHETIC_SUFFIX_RE.sub('', line).strip()
                if clean_line:
                    facility_name = clean_line
                    break

        dir_match = _LAB_DIRECTOR_RE.search(self.raw_text)
        lab_director = (" ".join(dir_match.group(1).split()).rstrip(',;| ') or None) if dir_match else None

        addr_match = _US_ADDRESS_RE.search(self.raw_text)
        address = addr_match.group(1).strip() if addr_match else self._extract_section(_LAB_ADDRESS_RE)

        return {
            "name": facility_name or "Clinical Diagnostic Laboratory",
            "clia_id": self._search_text(_CLIA_RE),
            "cap_number": self._search_text(_CAP_RE),
            "address": address,
            "lab_director": lab_director,
            "electronic_signature": "Electronically Signed",
        }

    def _extract_date_field(self, table_pattern: re.Pattern, text_pattern: re.Pattern) -> Optional[str]:
        table_val = self._extract_from_tables(table_pattern)
        if table_val:
            parsed = normalize_date(table_val)
            if parsed:
                return parsed
        text_val = self._search_text(text_pattern)
        return normalize_date(text_val) if text_val else None

    def _extract_specimen_info(self) -> Dict[str, Any]:
        """Extracts specimen ID, collection date, received date, report date, type, tube, and volume."""
        collection_tube = self._extract_field(_TBL_TUBE_RE, _TXT_TUBE_RE)
        vol_match = _VOLUME_ML_RE.search(collection_tube) if collection_tube else None
        specimen_type = self._extract_field(
            _TBL_SPECIMEN_TYPE_RE,
            _TXT_SPECIMEN_TYPE_RE,
            rstrip_chars=", ",
            reject_prefixes=("chain", "custody", "tracking"),
        )
        return {
            "specimen_id": self._extract_field(_TBL_SPECIMEN_ID_RE, _TXT_SPECIMEN_ID_RE),
            "collection_date": self._extract_date_field(_TBL_COLL_DATE_RE, _TXT_COLL_DATE_RE),
            "received_date": self._extract_date_field(_TBL_REC_DATE_RE, _TXT_REC_DATE_RE),
            "report_date": self._extract_date_field(_TBL_REP_DATE_RE, _TXT_REP_DATE_RE),
            "specimen_type": specimen_type or "Blood / Plasma",
            "collection_tube": collection_tube,
            "volume": vol_match.group(1) if vol_match else None,
        }

    def _extract_summary_result(self) -> Dict[str, Any]:
        """Extracts primary test result summary."""
        return {
            "status": "final",
            "result_text": self._search_text(_SUMMARY_RESULT_RE),
            "conclusion": (
                self._extract_section(_SUMMARY_NARRATIVE_RE)
                or self._extract_section(_SUMMARY_CONCLUSION_RE)
            ),
        }

    def _extract_cso_table_observations(
        self,
        rows: List[List[str]],
        observations: List[Dict[str, Any]],
        seen_keys: Set[str],
    ) -> None:
        """Extracts Predicted Cancer Signal Origin rows from a priority-ranked table."""
        for row in rows:
            if len(row) < 3:
                continue
            orig_num_m = _DIGITS_RE.search(row[0])
            num_str = orig_num_m.group(0) if orig_num_m else "1"
            tissue = row[1].replace('\n', ' ').strip()
            if not tissue:
                continue
            freq = row[2].replace('\n', ' ').strip()
            obs_key = f"CSO_{num_str}_{tissue}"
            if obs_key in seen_keys:
                continue
            observations.append(
                _build_observation(
                    code=_LOINC_CSO,
                    code_system=LOINC_SYSTEM,
                    display=f"Predicted cancer signal origin {num_str}",
                    test_name=f"Predicted Cancer Signal Origin {num_str}",
                    value=f"{tissue} ({freq})",
                    value_type="string",
                    interpretation="A",
                    interpretation_display="Abnormal",
                    components={"tissue": tissue, "accuracy_frequency": freq},
                )
            )
            seen_keys.add(obs_key)

    def _extract_generic_table_observations(
        self,
        header: List[str],
        rows: List[List[str]],
        observations: List[Dict[str, Any]],
        seen_keys: Set[str],
    ) -> None:
        """Extracts discrete observations from a generic laboratory or oncology table."""
        col_idx = _map_observation_columns(header)
        for row in rows:
            if len(row) < 2:
                continue
            test_name = row[0].replace('\n', ' ').strip()
            if not test_name:
                continue
            raw_loinc = _cell(row, col_idx["loinc"])
            if not raw_loinc or raw_loinc.lower() == "local":
                loinc_code, code_system = "LOCAL", LOCAL_CODE_SYSTEM
            else:
                loinc_code, code_system = raw_loinc, LOINC_SYSTEM

            _append_parsed_observation(
                observations,
                seen_keys,
                loinc_code=loinc_code,
                code_system=code_system,
                test_name=test_name,
                raw_val=_cell(row, col_idx["result"], flatten_newlines=True),
                raw_units=_cell(row, col_idx["unit"]),
                raw_ref=_cell(row, col_idx["reference"], flatten_newlines=True),
                raw_interp=_cell(row, col_idx["interp"]),
                raw_zyg=_cell(row, col_idx["zygosity"]),
            )

    def _extract_bullet_observations(
        self,
        observations: List[Dict[str, Any]],
        seen_keys: Set[str],
    ) -> None:
        """Fallback: extracts plain-text bullet observations when tables yield no observations."""
        pre_narrative = _BULLET_PRE_NARRATIVE_RE.split(self.raw_text, maxsplit=1)[0]
        for line in pre_narrative.split("\n"):
            bullet_m = _BULLET_LINE_RE.match(line.strip())
            if not bullet_m:
                continue
            test_name = bullet_m.group(1).strip()
            raw_rest = bullet_m.group(2).strip()
            parts = [p.strip() for p in raw_rest.split(",") if p.strip()]
            raw_val = parts[0] if parts else raw_rest
            raw_interp, raw_zyg = _parse_bullet_extras(parts[1:])

            if _HEREDITARY_GENE_RE.search(test_name):
                loinc_code, code_system = _LOINC_GENETIC_VARIANT, LOINC_SYSTEM
            else:
                loinc_code, code_system = "LOCAL", LOCAL_CODE_SYSTEM

            _append_parsed_observation(
                observations,
                seen_keys,
                loinc_code=loinc_code,
                code_system=code_system,
                test_name=test_name,
                raw_val=raw_val,
                raw_interp=raw_interp,
                raw_zyg=raw_zyg,
                variant_text=raw_rest,
            )

    def _extract_observations(self, summary_result: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Extracts discrete observation items from tables and text."""
        observations: List[Dict[str, Any]] = []
        seen_keys: Set[str] = set()

        for table in self.extracted_tables:
            if not table or len(table) < 2 or not table[0]:
                continue
            header = [c.lower() for c in table[0]]
            if len(header) >= 3 and "priority" in header[0] and "origin" in header[1]:
                self._extract_cso_table_observations(table[1:], observations, seen_keys)
            elif any(k in header[0] for k in _OBS_HEADER_KEYWORDS):
                self._extract_generic_table_observations(header, table[1:], observations, seen_keys)

        if not observations:
            self._extract_bullet_observations(observations, seen_keys)

        res_lower = (summary_result.get("result_text") or "").lower()
        if _obs_key(_LOINC_CANCER_SIGNAL, "Cancer Signal Status") not in seen_keys:
            if "cancer signal not detected" in res_lower:
                observations.insert(0, _build_cancer_signal_observation(detected=False))
            elif "cancer signal detected" in res_lower:
                observations.insert(0, _build_cancer_signal_observation(detected=True))

        return observations

    def _extract_recommendations(self) -> List[str]:
        """Extracts actionable clinical recommendations and next steps."""
        rec_match = _RECOMMENDATIONS_BLOCK_RE.search(self.raw_text)
        if not rec_match:
            return []

        block = rec_match.group(1).strip()
        bulleted: List[str] = []
        for raw_line in block.split('\n'):
            line = raw_line.strip()
            if not line:
                continue
            bullet_m = _REC_BULLET_RE.match(line)
            if bullet_m:
                bulleted.append(bullet_m.group(1).strip())
            elif bulleted:
                # Re-join wrapped continuation lines onto the preceding bullet item
                bulleted[-1] = f"{bulleted[-1]} {line}"

        if bulleted:
            return [item for item in bulleted if len(item) > 15]

        return [
            line.strip()
            for line in block.split('\n')
            if len(line.strip()) > 15 and not line.strip().lower().startswith("recommended next steps")
        ]


def parse_lab_report_file(pdf_path: str) -> Dict[str, Any]:
    """
    Convenience function to extract and parse a lab report PDF.
    """
    pages = extract_structured_pages(pdf_path)
    parser = LabReportParser(pages)
    return parser.parse()
