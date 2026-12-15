"""
Lab Report Parser Module.
Extracts structured patient demographics, provider/lab details, specimen info,
test observations, reference ranges, and clinical interpretations from extracted PDF tables and text.
"""

from datetime import date, datetime
import math
import re
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from src.extractor import clean_extracted_text, extract_structured_pages

# Unicode-aware character class for person/clinician names (letters, spaces, punctuation, apostrophes)
_NAME_CHAR = r"(?:[^\W\d_]|[\s\.\,\-'\u2019])"

_LOINC_SYSTEM = "http://loinc.org"
_LOCAL_CODE_SYSTEM = "http://example.org/fhir/CodeSystem/local-lab-codes"

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m-%d-%Y",
    "%d/%m/%Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b %d %Y",
    "%B %d %Y",
    "%d-%b-%Y",
    "%d %b %Y",
)

_AGE_SUFFIX_RE = re.compile(r'\(Age\s*\d+\)')
_AGE_CAPTURE_RE = re.compile(r'\(Age\s*(\d+)\)', re.IGNORECASE)
_ISO_YMD_RE = re.compile(r'(\d{4})[/.-](\d{1,2})[/.-](\d{1,2})')
_MONTH_NAME_DATE_RE = re.compile(r'([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})')
_NUMERIC_DATE_RE = re.compile(r'(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})')

_GENDER_FEMALE_RE = re.compile(r'\bfemale\b')
_GENDER_MALE_RE = re.compile(r'\bmale\b')
_GENDER_OTHER_RE = re.compile(r'\b(?:other|non[- ]?binary)\b')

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
_OBS_HEADER_KEYWORDS = ('target', 'gene', 'biomarker', 'test', 'analyte')
_ZYGOSITY_VALUES = {"heterozygous", "homozygous", "hemizygous"}
_BULLET_INTERP_VALUES = {"normal", "abnormal", "high", "low", "positive", "negative", "h", "l", "a", "n", "pos", "neg"}


def normalize_date(date_str: str) -> Optional[str]:
    """
    Parses various date string formats and converts to ISO-8601 (YYYY-MM-DD).
    """
    if not date_str:
        return None

    date_str = _AGE_SUFFIX_RE.sub('', str(date_str)).strip().rstrip('.,;')

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    iso_match = _ISO_YMD_RE.search(date_str)
    if iso_match:
        try:
            y, m, d = int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))
            return date(y, m, d).isoformat()
        except ValueError:
            pass

    month_name_match = _MONTH_NAME_DATE_RE.search(date_str)
    if month_name_match:
        candidate = f"{month_name_match.group(1)} {month_name_match.group(2)} {month_name_match.group(3)}"
        for fmt in ("%b %d %Y", "%B %d %Y"):
            try:
                return datetime.strptime(candidate, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue

    numeric_date_match = _NUMERIC_DATE_RE.search(date_str)
    if numeric_date_match:
        a, b, y = int(numeric_date_match.group(1)), int(numeric_date_match.group(2)), int(numeric_date_match.group(3))
        for month, day in ((a, b), (b, a)):
            try:
                return date(y, month, day).isoformat()
            except ValueError:
                continue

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
    if t in {"h", "hh", "high", "(h)"} or (_HIGH_RE.search(t) and not _NEG_HIGH_RE.search(t)):
        return "H", "High"
    if t in {"l", "ll", "low", "(l)"} or (
        _LOW_RE.search(t) and "low risk" not in t and not _NEG_LOW_RE.search(t)
    ):
        return "L", "Low"
    has_negated_abnormal = bool(_NEG_ABNORMAL_RE.search(t))
    has_explicit_abnormal = bool(_ABNORMAL_WORD_RE.search(t)) and not has_negated_abnormal
    if t in {"n", "neg", "negative", "normal", "benign"} or (
        _NORMAL_WORD_RE.search(t) and not has_explicit_abnormal
    ):
        return "N", "Normal"
    if t in {"a", "aa", "pos", "positive", "abnormal", "pathogenic"} or _POSITIVE_WORD_RE.search(t):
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


def _compute_age(dob_str: str, reference_date_str: Optional[str]) -> Optional[int]:
    """Computes whole-year calendar age from ISO DOB and optional ISO reference date."""
    try:
        dob_dt = date.fromisoformat(dob_str)
    except ValueError:
        return None
    ref_dt = date.today()
    if reference_date_str:
        try:
            ref_dt = date.fromisoformat(reference_date_str)
        except ValueError:
            pass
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
    unit: str = "",
    reference_range: str = "",
    components: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Builds a normalized observation dict omitting empty optional fields."""
    obs_item: Dict[str, Any] = {
        "code": code,
        "code_system": code_system,
        "display": test_name,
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
    return {
        "code": "94076-7",
        "display": "Cancer signal methylation analysis in cell-free DNA",
        "test_name": "Cancer Signal Status",
        "value": "Cancer Signal Detected" if detected else "Cancer Signal Not Detected",
        "value_type": "string",
        "interpretation": "A" if detected else "N",
        "interpretation_display": "Abnormal" if detected else "Normal",
        "reference_range": "Cancer Signal Not Detected",
    }


def _cell(row: List[str], idx: int, flatten_newlines: bool = False) -> str:
    """Safely fetches a table cell by column index (returning '' if absent or negative)."""
    if idx < 0 or idx >= len(row):
        return ""
    val = row[idx]
    return val.replace('\n', ' ') if flatten_newlines else val


class LabReportParser:
    """
    Parser for clinical diagnostic laboratory reports and oncology panels.
    Accepts raw text or structured pages containing extracted tables.
    """

    def __init__(self, input_data: Union[str, List[Dict[str, Any]]]):
        if isinstance(input_data, str):
            self.raw_text = clean_extracted_text(input_data)
            self.pages_data = []
        else:
            self.pages_data = input_data
            self.raw_text = "\n\n--- PAGE BREAK ---\n\n".join(
                clean_extracted_text(p.get("cleaned_text", p.get("raw_text", ""))) for p in input_data
            )

        self.lines = [line.strip() for line in self.raw_text.split("\n") if line.strip()]
        self.extracted_tables: List[List[List[str]]] = []
        self._table_cells: List[str] = []
        for p in self.pages_data:
            for table in p.get("tables", []):
                cleaned_table = [[clean_extracted_text(cell or '') for cell in row] for row in table]
                self.extracted_tables.append(cleaned_table)
                for row in cleaned_table:
                    self._table_cells.extend(cell for cell in row if cell)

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
            "clinical_interpretation": self._extract_interpretation(),
            "clinical_recommendations": self._extract_recommendations(),
            "methodology": self._extract_methodology(),
            "limitations": self._extract_limitations(),
            "raw_text": self.raw_text,
        }

    def _extract_report_title(self) -> str:
        """Extracts the lab report title or panel name."""
        for line in self.lines[:12]:
            line_clean = re.sub(r'^Test:\s*', '', line.strip(), flags=re.IGNORECASE).strip()
            line_lower = line_clean.lower()
            if any(term in line_lower for term in _REPORT_TITLE_KEYWORDS):
                return line_clean
        return "Laboratory Diagnostic Report"

    def _extract_from_tables(self, pattern: Union[str, re.Pattern]) -> Optional[str]:
        """Helper to find matching text across all extracted table cells."""
        regex = pattern if isinstance(pattern, re.Pattern) else re.compile(pattern, re.IGNORECASE)
        for cell in self._table_cells:
            m = regex.search(cell)
            if m:
                return m.group(1).strip()
        return None

    def _extract_section(self, pattern: re.Pattern) -> Optional[str]:
        """Extracts a multi-line narrative section and collapses line breaks into single spaces."""
        match = pattern.search(self.raw_text)
        if not match:
            return None
        return " ".join(match.group(1).split())

    def _extract_patient_info(self, reference_date_str: Optional[str] = None) -> Dict[str, Any]:
        """Extracts patient demographics."""
        patient: Dict[str, Any] = {
            "name": None,
            "dob": None,
            "age": None,
            "gender": "unknown",
            "patient_id": None,
        }

        table_name = self._extract_from_tables(rf'Name:\s*({_NAME_CHAR}+?)(?:\n|$)')
        table_dob_raw = self._extract_from_tables(r'DOB:\s*([A-Za-z0-9\/\,\s\-\(\)Age]+?)(?:\n|$)')
        table_sex = self._extract_from_tables(r'(?:Sex|Gender):\s*([A-Za-z\-]+)')
        table_pid = self._extract_from_tables(r'Patient ID:\s*([A-Za-z0-9\-]+)')

        if table_name:
            patient["name"] = table_name
        if table_dob_raw:
            patient["dob"], patient["age"] = _parse_dob_and_age(table_dob_raw)
        if table_sex:
            patient["gender"] = normalize_gender(table_sex)
        if table_pid:
            patient["patient_id"] = table_pid

        if not patient["name"]:
            name_match = re.search(
                rf'(?:Name|Patient):\s*({_NAME_CHAR}+?)(?=\s*,?\s*(?:Provider|DOB|Sex|Gender|Patient ID|MRN|Specimen|Facility)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if name_match:
                cand = name_match.group(1).strip().rstrip(', ')
                if cand and not cand.lower().startswith(("demographics", "information")):
                    patient["name"] = cand

        if not patient["dob"]:
            dob_match = re.search(
                r'DOB:\s*([A-Za-z0-9\/\,\s\-\(\)Age]+?)(?=\s*,?\s*(?:Facility|Sex|Gender|Female|Male|Other|Non-binary|Provider|Location|Collection|Patient ID|MRN)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if dob_match:
                raw_dob_str = dob_match.group(1).strip().rstrip(', ')
                patient["dob"], patient["age"] = _parse_dob_and_age(raw_dob_str)

        if patient["age"] is None and patient["dob"]:
            patient["age"] = _compute_age(patient["dob"], reference_date_str)

        if patient["gender"] == "unknown":
            sex_match = re.search(r'(?:Sex|Gender):\s*([A-Za-z\-]+)', self.raw_text, re.IGNORECASE)
            if sex_match:
                patient["gender"] = normalize_gender(sex_match.group(1))
            else:
                demo_line_match = re.search(
                    r'(?:Patient|Name|DOB):[^\n]*?\b(Female|Male|Non-binary)\b',
                    self.raw_text,
                    re.IGNORECASE,
                )
                if demo_line_match:
                    patient["gender"] = normalize_gender(demo_line_match.group(1))

        if not patient["patient_id"]:
            id_match = re.search(r'(?:Patient ID|MRN|Subject ID):\s*([A-Za-z0-9\-]+)', self.raw_text, re.IGNORECASE)
            if id_match:
                patient["patient_id"] = id_match.group(1).strip()

        return patient

    def _extract_provider_info(self) -> Dict[str, Any]:
        """Extracts ordering provider / clinician information."""
        provider: Dict[str, Any] = {
            "name": self._extract_from_tables(rf'Provider:\s*({_NAME_CHAR}+?)(?:\n|$)'),
            "npi": self._extract_from_tables(r'NPI:\s*([0-9]{10})'),
            "facility": self._extract_from_tables(r'Facility:\s*([A-Za-z0-9\s\.\,\-]+?)(?:\n|$)'),
            "location": self._extract_from_tables(r'Location:\s*([A-Za-z0-9\s\.\,\-]+?)(?:\n|$)'),
        }

        if not provider["name"]:
            prov_match = re.search(
                rf'Provider:\s*({_NAME_CHAR}+?)(?=\s*,?\s*(?:Specimen ID|Facility|NPI|Location|DOB|Collection)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if prov_match:
                cand = prov_match.group(1).strip().rstrip(', ')
                if cand and not cand.lower().startswith(("information", "clinician")):
                    provider["name"] = cand

        if not provider["npi"]:
            npi_match = re.search(r'NPI:\s*([0-9]{10})', self.raw_text, re.IGNORECASE)
            if npi_match:
                provider["npi"] = npi_match.group(1).strip()

        if not provider["facility"]:
            fac_match = re.search(
                r'Facility:\s*([A-Za-z0-9\s\.\,\-]+?)(?=\s*,?\s*(?:NPI|Location|Collection|Specimen)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if fac_match:
                provider["facility"] = fac_match.group(1).strip().rstrip(', ')

        if not provider["location"]:
            loc_match = re.search(
                r'Location:\s*([A-Za-z0-9\s\.\,\-]+?)(?=\s*,?\s*(?:Specimen|Report Date|NPI)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if loc_match:
                provider["location"] = loc_match.group(1).strip().rstrip(', ')

        return provider

    def _extract_facility_info(self) -> Dict[str, Any]:
        """Extracts performing testing laboratory, address, CLIA ID, CAP accreditation, and medical director."""
        facility: Dict[str, Any] = {
            "name": None,
            "clia_id": None,
            "cap_number": None,
            "address": None,
            "lab_director": None,
            "electronic_signature": "Electronically Signed",
        }

        # Testing laboratory name from top header line (handles wrapped "(SYNTHETIC..." suffix)
        for line in self.lines[:4]:
            if any(k in line.lower() for k in ("laboratory", "lab", "diagnostics", "genomics", "reference")):
                clean_line = re.sub(r'\(SYNTHETIC[^\)]*\)?', '', line, flags=re.IGNORECASE).strip()
                if clean_line:
                    facility["name"] = clean_line
                    break

        if not facility["name"]:
            facility["name"] = "Clinical Diagnostic Laboratory"

        clia_match = re.search(r'CLIA(?:\s*ID)?:\s*([0-9A-Za-z]+)', self.raw_text, re.IGNORECASE)
        if clia_match:
            facility["clia_id"] = clia_match.group(1).strip()

        cap_match = re.search(r'CAP(?:\s*Accr)?:\s*([0-9]+)', self.raw_text, re.IGNORECASE)
        if cap_match:
            facility["cap_number"] = cap_match.group(1).strip()

        collapsed_text = " ".join(self.raw_text.split())
        dir_match = re.search(
            rf'(?:Lab\s+Director|Director|Laboratory\s+Director):\s*({_NAME_CHAR}+?)(?=\s*(?:\(Synthetic\)|Electronic Signature|Date|CLIA\b|CAP\s*(?:Accr|#|ID|Accreditation)|\bCAP\b|\||$))',
            collapsed_text,
            re.IGNORECASE,
        )
        if dir_match:
            facility["lab_director"] = dir_match.group(1).strip().rstrip(',;| ')

        addr_match = _US_ADDRESS_RE.search(self.raw_text)
        if addr_match:
            facility["address"] = addr_match.group(1).strip()
        else:
            lab_addr_match = re.search(
                r'Laboratory Address:\s*([\s\S]+?)(?=CLIA|Laboratory Director|Date|$)',
                self.raw_text,
                re.IGNORECASE,
            )
            if lab_addr_match:
                facility["address"] = " ".join(lab_addr_match.group(1).split())

        return facility

    def _extract_specimen_info(self) -> Dict[str, Any]:
        """Extracts specimen ID, collection date, received date, report date, type, tube, and volume."""
        table_coll = self._extract_from_tables(r'Collection Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)')
        table_rec = self._extract_from_tables(r'Received Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)')
        table_rep = self._extract_from_tables(r'Report Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)')

        specimen: Dict[str, Any] = {
            "specimen_id": self._extract_from_tables(r'Specimen ID:\s*([A-Za-z0-9\-]+)'),
            "collection_date": normalize_date(table_coll) if table_coll else None,
            "received_date": normalize_date(table_rec) if table_rec else None,
            "report_date": normalize_date(table_rep) if table_rep else None,
            "specimen_type": self._extract_from_tables(r'Specimen Type:\s*([A-Za-z0-9\s\/\-]+?)(?:\n|$)'),
            "collection_tube": self._extract_from_tables(r'Tube:\s*([A-Za-z0-9\s\/\-\(\)\.]+?)(?:\n|$)'),
            "volume": None,
        }

        if not specimen["specimen_id"]:
            spec_id_match = re.search(r'(?:Specimen ID|Specimen:[^\n]*?\bID):\s*([A-Za-z0-9\-]+)', self.raw_text, re.IGNORECASE)
            if spec_id_match:
                specimen["specimen_id"] = spec_id_match.group(1).strip()

        if not specimen["collection_date"]:
            coll_match = re.search(
                r'(?:Collection Date|Collected):\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Sex|Received|Report|Specimen)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if coll_match:
                specimen["collection_date"] = normalize_date(coll_match.group(1))

        if not specimen["received_date"]:
            rec_match = re.search(
                r'Received Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Patient ID|Report|Report Date|Specimen|NPI)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if rec_match:
                specimen["received_date"] = normalize_date(rec_match.group(1))

        if not specimen["report_date"]:
            rep_match = re.search(
                r'Report Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Test|Result|Summary|Methodology)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if rep_match:
                specimen["report_date"] = normalize_date(rep_match.group(1))

        if not specimen["collection_tube"]:
            tube_match = re.search(
                r'Tube:\s*([A-Za-z0-9\s\/\-\(\)\.]+?)(?=\s+(?:Collection|Received|Report)|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if tube_match:
                specimen["collection_tube"] = tube_match.group(1).strip()

        if specimen["collection_tube"]:
            vol_m = _VOLUME_ML_RE.search(specimen["collection_tube"])
            if vol_m:
                specimen["volume"] = vol_m.group(1)

        if not specimen["specimen_type"]:
            spec_type_match = re.search(
                r'(?:Specimen Type|Sample Type|Specimen):\s*([A-Za-z0-9\s\/\-]+?)(?=\s*,?\s*(?:ID|Specimen ID|Collection|Collected|Received|Volume|Tube)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if spec_type_match:
                cand_type = spec_type_match.group(1).strip().rstrip(', ')
                if cand_type and not cand_type.lower().startswith(("chain", "custody", "tracking")):
                    specimen["specimen_type"] = cand_type

        if not specimen["specimen_type"]:
            specimen["specimen_type"] = "Blood / Plasma"

        return specimen

    def _extract_summary_result(self) -> Dict[str, Any]:
        """Extracts primary test result summary."""
        summary: Dict[str, Any] = {
            "status": "final",
            "result_text": None,
            "conclusion": None,
        }

        res_match = re.search(
            r'(?:Result|Test Result Summary):\s*(Cancer Signal (?:Detected|Not Detected)|Positive(?:\s*\([^\)]+\))?|Negative(?:\s*\([^\)]+\))?|Normal|Abnormal|Elevated Risk(?:\s*\([^\)]+\))?|Pathogenic Variant Identified|Patient has an elevated [^\n\.]+)',
            self.raw_text,
            re.IGNORECASE,
        )
        if res_match:
            summary["result_text"] = res_match.group(1).strip()

        narr_match = re.search(
            r'Test Result Summary[\s\S]+?(?:Result:\s*[^\n]+\n)?([\s\S]+?)(?=Cancer Signal Origin|Clinical Interpretation|Quantitative|Observations|Detailed Genetic Variant|Biomarker Findings|Test Results|Origin 1|Priority|Methodology|Laboratory Observations|$)',
            self.raw_text,
            re.IGNORECASE,
        )
        if narr_match:
            summary["conclusion"] = " ".join(narr_match.group(1).split())
        else:
            conc_match = re.search(
                r'Conclusion:\s*([\s\S]+?)(?=Recommended Next Steps|Methodology|Limitations|Laboratory Director|SYNTHETIC LABORATORY REPORT|$)',
                self.raw_text,
                re.IGNORECASE,
            )
            if conc_match:
                summary["conclusion"] = " ".join(conc_match.group(1).split())

        return summary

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
            tissue = row[1].replace('\n', ' ')
            freq = row[2].replace('\n', ' ')
            obs_key = f"CSO_{num_str}_{tissue}"
            if obs_key in seen_keys:
                continue
            observations.append({
                "code": "94077-5",
                "display": f"Predicted cancer signal origin {num_str}",
                "test_name": f"Predicted Cancer Signal Origin {num_str}",
                "value": f"{tissue} ({freq})",
                "value_type": "string",
                "component": {"tissue": tissue, "accuracy_frequency": freq},
                "interpretation": "A",
                "interpretation_display": "Abnormal",
            })
            seen_keys.add(obs_key)

    def _extract_generic_table_observations(
        self,
        header: List[str],
        rows: List[List[str]],
        observations: List[Dict[str, Any]],
        seen_keys: Set[str],
    ) -> None:
        """Extracts discrete observations from a generic laboratory or oncology table."""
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

        for row in rows:
            if len(row) < 2:
                continue
            test_name = row[0].replace('\n', ' ')
            raw_loinc = _cell(row, col_idx["loinc"])
            if not raw_loinc or raw_loinc.lower() == "local":
                loinc_code, code_system = "LOCAL", _LOCAL_CODE_SYSTEM
            else:
                loinc_code, code_system = raw_loinc, _LOINC_SYSTEM

            obs_key = f"{loinc_code}_{test_name}"
            if obs_key in seen_keys:
                continue

            raw_val = _cell(row, col_idx["result"], flatten_newlines=True)
            raw_units = _cell(row, col_idx["unit"])
            raw_ref = _cell(row, col_idx["reference"], flatten_newlines=True)
            raw_interp = _cell(row, col_idx["interp"])
            raw_zyg = _cell(row, col_idx["zygosity"])

            icode, idisp = normalize_interpretation(raw_interp or raw_val)
            components = _extract_variant_components(raw_val, raw_zyg)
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
            raw_interp = ""
            raw_zyg = ""
            for extra in parts[1:]:
                low_extra = extra.lower()
                if low_extra in _ZYGOSITY_VALUES:
                    raw_zyg = extra
                elif low_extra in _BULLET_INTERP_VALUES:
                    raw_interp = extra

            if _HEREDITARY_GENE_RE.search(test_name):
                loinc_code, code_system = "69548-6", _LOINC_SYSTEM
            else:
                loinc_code, code_system = "LOCAL", _LOCAL_CODE_SYSTEM

            obs_key = f"{loinc_code}_{test_name}"
            if obs_key in seen_keys:
                continue

            icode, idisp = normalize_interpretation(raw_interp or raw_val)
            components = _extract_variant_components(raw_rest, raw_zyg)
            val_type, obs_val, parsed_units = _parse_numeric_value(raw_val, "")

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
                    components=components,
                )
            )
            seen_keys.add(obs_key)

    def _extract_observations(self, summary_result: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Extracts discrete observation items from tables and text."""
        observations: List[Dict[str, Any]] = []
        seen_keys: Set[str] = set()

        for table in self.extracted_tables:
            if not table or len(table) < 2:
                continue
            header = [c.lower() for c in table[0]]
            if len(header) >= 3 and "priority" in header[0] and "origin" in header[1]:
                self._extract_cso_table_observations(table[1:], observations, seen_keys)
            elif any(k in header[0] for k in _OBS_HEADER_KEYWORDS):
                self._extract_generic_table_observations(header, table[1:], observations, seen_keys)

        if not observations:
            self._extract_bullet_observations(observations, seen_keys)

        resolved_summary = summary_result if summary_result is not None else self._extract_summary_result()
        res_text = resolved_summary.get("result_text") or ""
        if "94076-7_Cancer Signal Status" not in seen_keys:
            if "Cancer Signal Detected" in res_text:
                observations.insert(0, _build_cancer_signal_observation(detected=True))
            elif "Cancer Signal Not Detected" in res_text:
                observations.insert(0, _build_cancer_signal_observation(detected=False))

        return observations

    def _extract_recommendations(self) -> List[str]:
        """Extracts actionable clinical recommendations and next steps."""
        recs = []
        rec_match = re.search(
            r'(?:Recommended Next Steps|Next Steps|Follow-up)[:\s]+([\s\S]+?)(?=Methodology|Limitations|Laboratory Director|Laboratory Authorization|Director|SYNTHETIC LABORATORY REPORT|$)',
            self.raw_text,
            re.IGNORECASE,
        )
        if rec_match:
            block = rec_match.group(1).strip()
            for line in block.split('\n'):
                line = re.sub(r'^[\-\*\d\.]+\s*', '', line.strip())
                if line and len(line) > 15 and not any(line.lower().startswith(prefix) for prefix in (
                    "the 'cancer signal", "the prostate health index", "the presence of circulating",
                    "the brca1", "a 'cancer signal", "recommended next steps",
                )):
                    recs.append(line)
        return recs

    def _extract_interpretation(self) -> Optional[str]:
        """Extracts the clinical interpretation and recommendations block."""
        return self._extract_section(_INTERPRETATION_SECTION_RE)

    def _extract_methodology(self) -> Optional[str]:
        """Extracts test methodology and assay description."""
        return self._extract_section(_METHODOLOGY_SECTION_RE)

    def _extract_limitations(self) -> Optional[str]:
        """Extracts test limitations and intended use."""
        return self._extract_section(_LIMITATIONS_SECTION_RE)


def parse_lab_report_file(pdf_path: str) -> Dict[str, Any]:
    """
    Convenience function to extract and parse a lab report PDF.
    """
    pages = extract_structured_pages(pdf_path)
    parser = LabReportParser(pages)
    return parser.parse()

