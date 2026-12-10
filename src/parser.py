"""
Lab Report Parser Module.
Extracts structured patient demographics, provider/lab details, specimen info,
test observations, reference ranges, and clinical interpretations from extracted PDF tables and text.
"""

from typing import Dict, Any, List, Optional, Tuple, Union
import math
import re
from datetime import date, datetime
from src.extractor import clean_extracted_text, extract_structured_pages, extract_text_from_pdf

# Unicode-aware character class for person/clinician names (letters, spaces, punctuation, apostrophes)
_NAME_CHAR = r"(?:[^\W\d_]|[\s\.\,\-'\u2019])"


def normalize_date(date_str: str) -> Optional[str]:
    """
    Parses various date string formats and converts to ISO-8601 (YYYY-MM-DD).
    """
    if not date_str:
        return None
        
    date_str = re.sub(r'\(Age\s*\d+\)', '', str(date_str)).strip().rstrip('.,;')
    
    formats = [
        "%Y-%m-%d",
        "%m/%d/%Y",
        "%m-%d-%Y",
        "%d/%m/%Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%b %d %Y",
        "%B %d %Y",
        "%d-%b-%Y",
        "%d %b %Y"
    ]
    
    for fmt in formats:
        try:
            dt = datetime.strptime(date_str, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue

    m_iso = re.search(r'(\d{4})[/.-](\d{1,2})[/.-](\d{1,2})', date_str)
    if m_iso:
        try:
            y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
            return datetime(y, m, d).strftime("%Y-%m-%d")
        except ValueError:
            pass
            
    m2 = re.search(r'([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})', date_str)
    if m2:
        for fmt in ("%b %d %Y", "%B %d %Y"):
            try:
                dt = datetime.strptime(f"{m2.group(1)} {m2.group(2)} {m2.group(3)}", fmt)
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue
                
    m1 = re.search(r'(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})', date_str)
    if m1:
        a, b, y = int(m1.group(1)), int(m1.group(2)), int(m1.group(3))
        for month, day in ((a, b), (b, a)):
            try:
                return datetime(y, month, day).strftime("%Y-%m-%d")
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
    if g in {"f", "female"} or re.search(r'\bfemale\b', g):
        return "female"
    if g in {"m", "male"} or re.search(r'\bmale\b', g):
        return "male"
    if g in {"o", "other", "non-binary", "nonbinary"} or re.search(r'\b(?:other|non[- ]?binary)\b', g):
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
    if t in {"h", "hh", "high", "(h)"} or (
        re.search(r'\bhigh\b|\(h\)', t) and not re.search(r'\b(?:no|not)\s+high\b', t)
    ):
        return "H", "High"
    if t in {"l", "ll", "low", "(l)"} or (
        re.search(r'\blow\b|\(l\)', t)
        and "low risk" not in t
        and not re.search(r'\b(?:no|not)\s+low\b', t)
    ):
        return "L", "Low"
    has_negated_abnormal = bool(re.search(r'\b(?:no|not)\s+abnormal\b', t))
    has_explicit_abnormal = bool(re.search(r'\babnormal\b', t)) and not has_negated_abnormal
    if t in {"n", "neg", "negative", "normal", "benign"} or (
        re.search(r'\b(?:no|not|none|negative|neg|non[- ]?pathogenic|benign|normal|false[- ]positive)\b', t)
        and not has_explicit_abnormal
    ):
        return "N", "Normal"
    if t in {"a", "aa", "pos", "positive", "abnormal", "pathogenic"} or re.search(
        r'\b(?:pathogenic|abnormal|positive|detected)\b', t
    ):
        return "A", "Abnormal"
    return "N", "Normal"


def _parse_numeric_value(raw_val: str, raw_units: str) -> Tuple[str, Union[float, str], str]:
    """Parses finite numeric values (including comma-formatted numbers and inline units)."""
    s = (raw_val or "").strip()
    units = (raw_units or "").strip()
    if not s:
        return "string", s, units

    if re.fullmatch(r'[+-]?\d+(?:,\d{3})*(?:\.\d+)?', s):
        num = float(s.replace(",", ""))
        if math.isfinite(num):
            return "quantity", num, units

    if not units:
        inline_m = re.fullmatch(r'([+-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*([%a-zA-Z][a-zA-Z0-9/%\-\^{}]*)', s)
        if inline_m:
            num = float(inline_m.group(1).replace(",", ""))
            if math.isfinite(num):
                return "quantity", num, inline_m.group(2).strip()

    return "string", s, units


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
                [clean_extracted_text(p.get("cleaned_text", p.get("raw_text", ""))) for p in input_data]
            )
            
        self.lines = [line.strip() for line in self.raw_text.split("\n") if line.strip()]
        self.extracted_tables = []
        for p in self.pages_data:
            for table in p.get("tables", []):
                cleaned_table = [[clean_extracted_text(cell or '') for cell in row] for row in table]
                self.extracted_tables.append(cleaned_table)
                
    def parse(self) -> Dict[str, Any]:
        """
        Parses all sections of the lab report into a unified dictionary.
        """
        specimen = self._extract_specimen_info()
        patient = self._extract_patient_info(reference_date_str=specimen.get("report_date"))
        report_data: Dict[str, Any] = {
            "report_title": self._extract_report_title(),
            "patient": patient,
            "provider": self._extract_provider_info(),
            "facility": self._extract_facility_info(),
            "specimen": specimen,
            "summary_result": self._extract_summary_result(),
            "observations": self._extract_observations(),
            "clinical_interpretation": self._extract_interpretation(),
            "clinical_recommendations": self._extract_recommendations(),
            "methodology": self._extract_methodology(),
            "limitations": self._extract_limitations(),
            "raw_text": self.raw_text
        }
        return report_data
        
    def _extract_report_title(self) -> str:
        """Extracts the lab report title or panel name."""
        for line in self.lines[:12]:
            line_clean = re.sub(r'^Test:\s*', '', line.strip(), flags=re.IGNORECASE).strip()
            if any(term in line_clean.lower() for term in [
                "multi-cancer early detection", "cancer detection", "diagnostic report",
                "liquid biopsy", "genetic test", "hereditary cancer", "pathology report",
                "laboratory report", "prostate health index", "ctdna panel", "early detection",
                "screening report", "ngs panel"
            ]):
                return line_clean
        return "Laboratory Diagnostic Report"

    def _extract_from_tables(self, pattern: str) -> Optional[str]:
        """Helper to find matching text across all extracted table cells."""
        for table in self.extracted_tables:
            for row in table:
                for cell in row:
                    m = re.search(pattern, cell, re.IGNORECASE)
                    if m:
                        return m.group(1).strip()
        return None

    def _extract_patient_info(self, reference_date_str: Optional[str] = None) -> Dict[str, Any]:
        """Extracts patient demographics."""
        patient: Dict[str, Any] = {
            "name": None,
            "dob": None,
            "age": None,
            "gender": "unknown",
            "patient_id": None
        }
        
        table_name = self._extract_from_tables(rf'Name:\s*({_NAME_CHAR}+?)(?:\n|$)')
        table_dob_raw = self._extract_from_tables(r'DOB:\s*([A-Za-z0-9\/\,\s\-\(\)Age]+?)(?:\n|$)')
        table_sex = self._extract_from_tables(r'(?:Sex|Gender):\s*([A-Za-z\-]+)')
        table_pid = self._extract_from_tables(r'Patient ID:\s*([A-Za-z0-9\-]+)')
        
        if table_name:
            patient["name"] = table_name
        if table_dob_raw:
            patient["dob"] = normalize_date(table_dob_raw)
            age_m = re.search(r'\(Age\s*(\d+)\)', table_dob_raw, re.IGNORECASE)
            if age_m:
                patient["age"] = int(age_m.group(1))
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
                if cand and not cand.lower().startswith("demographics") and not cand.lower().startswith("information"):
                    patient["name"] = cand
                    
        if not patient["dob"]:
            dob_match = re.search(
                r'DOB:\s*([A-Za-z0-9\/\,\s\-\(\)Age]+?)(?=\s*,?\s*(?:Facility|Sex|Gender|Female|Male|Other|Non-binary|Provider|Location|Collection|Patient ID|MRN)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if dob_match:
                raw_dob_str = dob_match.group(1).strip().rstrip(', ')
                patient["dob"] = normalize_date(raw_dob_str)
                age_m = re.search(r'\(Age\s*(\d+)\)', raw_dob_str, re.IGNORECASE)
                if age_m:
                    patient["age"] = int(age_m.group(1))

        if patient["age"] is None and patient["dob"]:
            try:
                dob_dt = datetime.strptime(patient["dob"], "%Y-%m-%d").date()
                ref_dt = date.today()
                if reference_date_str:
                    try:
                        ref_dt = datetime.strptime(reference_date_str, "%Y-%m-%d").date()
                    except ValueError:
                        pass
                age = ref_dt.year - dob_dt.year - ((ref_dt.month, ref_dt.day) < (dob_dt.month, dob_dt.day))
                patient["age"] = max(0, age)
            except ValueError:
                pass

        if patient["gender"] == "unknown":
            sex_match = re.search(r'(?:Sex|Gender):\s*([A-Za-z\-]+)', self.raw_text, re.IGNORECASE)
            if sex_match:
                patient["gender"] = normalize_gender(sex_match.group(1))
            else:
                demo_line_match = re.search(r'(?:Patient|Name|DOB):[^\n]*?\b(Female|Male|Non-binary)\b', self.raw_text, re.IGNORECASE)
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
            "name": None,
            "npi": None,
            "facility": None,
            "location": None
        }
        
        table_prov = self._extract_from_tables(rf'Provider:\s*({_NAME_CHAR}+?)(?:\n|$)')
        table_npi = self._extract_from_tables(r'NPI:\s*([0-9]{10})')
        table_fac = self._extract_from_tables(r'Facility:\s*([A-Za-z0-9\s\.\,\-]+?)(?:\n|$)')
        table_loc = self._extract_from_tables(r'Location:\s*([A-Za-z0-9\s\.\,\-]+?)(?:\n|$)')
        
        if table_prov:
            provider["name"] = table_prov
        if table_npi:
            provider["npi"] = table_npi
        if table_fac:
            provider["facility"] = table_fac
        if table_loc:
            provider["location"] = table_loc
            
        if not provider["name"]:
            prov_match = re.search(
                rf'Provider:\s*({_NAME_CHAR}+?)(?=\s*,?\s*(?:Specimen ID|Facility|NPI|Location|DOB|Collection)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if prov_match:
                cand = prov_match.group(1).strip().rstrip(', ')
                if cand and not cand.lower().startswith("information") and not cand.lower().startswith("clinician"):
                    provider["name"] = cand
                    
        if not provider["npi"]:
            npi_match = re.search(r'NPI:\s*([0-9]{10})', self.raw_text, re.IGNORECASE)
            if npi_match:
                provider["npi"] = npi_match.group(1).strip()

        if not provider["facility"]:
            fac_match = re.search(r'Facility:\s*([A-Za-z0-9\s\.\,\-]+?)(?=\s*,?\s*(?:NPI|Location|Collection|Specimen)\b|$|\n)', self.raw_text, re.IGNORECASE)
            if fac_match:
                provider["facility"] = fac_match.group(1).strip().rstrip(', ')

        if not provider["location"]:
            loc_match = re.search(r'Location:\s*([A-Za-z0-9\s\.\,\-]+?)(?=\s*,?\s*(?:Specimen|Report Date|NPI)\b|$|\n)', self.raw_text, re.IGNORECASE)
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
            "electronic_signature": "Electronically Signed"
        }
        
        # Testing laboratory name from top header line (handles wrapped "(SYNTHETIC..." suffix)
        for line in self.lines[:4]:
            if any(k in line.lower() for k in ["laboratory", "lab", "diagnostics", "genomics", "reference"]):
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

        collapsed_text = re.sub(r'\s+', ' ', self.raw_text)
        dir_match = re.search(
            rf'(?:Lab\s+Director|Director|Laboratory\s+Director):\s*({_NAME_CHAR}+?)(?=\s*(?:\(Synthetic\)|Electronic Signature|Date|CLIA\b|CAP\s*(?:Accr|#|ID|Accreditation)|\bCAP\b|\||$))',
            collapsed_text,
            re.IGNORECASE,
        )
        if dir_match:
            dir_str = dir_match.group(1).strip().rstrip(',;| ')
            facility["lab_director"] = dir_str
            
        # Address extraction from header or footer
        addr_match = re.search(r'([0-9]+\s+[A-Za-z0-9\s\.\,]+(?:Way|Parkway|Boulevard|Street|Avenue|Drive|Road|Suite|Blvd|Pkwy)[A-Za-z0-9\s\.\,]+,\s*[A-Z]{2}\s+[0-9]{5})', self.raw_text)
        if addr_match:
            facility["address"] = addr_match.group(1).strip()
        else:
            lab_addr_match = re.search(r'Laboratory Address:\s*([\s\S]+?)(?=CLIA|Laboratory Director|Date|$)', self.raw_text, re.IGNORECASE)
            if lab_addr_match:
                facility["address"] = " ".join([line.strip() for line in lab_addr_match.group(1).split("\n") if line.strip()])
            
        return facility

    def _extract_specimen_info(self) -> Dict[str, Any]:
        """Extracts specimen ID, collection date, received date, report date, type, tube, and volume."""
        specimen: Dict[str, Any] = {
            "specimen_id": None,
            "collection_date": None,
            "received_date": None,
            "report_date": None,
            "specimen_type": "Blood / Plasma",
            "collection_tube": None,
            "volume": None
        }
        
        table_sid = self._extract_from_tables(r'Specimen ID:\s*([A-Za-z0-9\-]+)')
        table_coll = self._extract_from_tables(r'Collection Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)')
        table_rec = self._extract_from_tables(r'Received Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)')
        table_rep = self._extract_from_tables(r'Report Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?:\n|$)')
        table_type = self._extract_from_tables(r'Specimen Type:\s*([A-Za-z0-9\s\/\-]+?)(?:\n|$)')
        table_tube = self._extract_from_tables(r'Tube:\s*([A-Za-z0-9\s\/\-\(\)\.]+?)(?:\n|$)')
        
        if table_sid:
            specimen["specimen_id"] = table_sid
        if table_coll:
            specimen["collection_date"] = normalize_date(table_coll)
        if table_rec:
            specimen["received_date"] = normalize_date(table_rec)
        if table_rep:
            specimen["report_date"] = normalize_date(table_rep)
        has_table_type = bool(table_type)
        if table_type:
            specimen["specimen_type"] = table_type
        if table_tube:
            specimen["collection_tube"] = table_tube
            vol_m = re.search(r'(\d+(?:\.\d+)?\s*mL)', table_tube, re.IGNORECASE)
            if vol_m:
                specimen["volume"] = vol_m.group(1)
            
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
            rec_match = re.search(r'Received Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Patient ID|Report|Report Date|Specimen|NPI)\b|$|\n)', self.raw_text, re.IGNORECASE)
            if rec_match:
                specimen["received_date"] = normalize_date(rec_match.group(1))

        if not specimen["report_date"]:
            rep_match = re.search(r'Report Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Test|Result|Summary|Methodology)\b|$|\n)', self.raw_text, re.IGNORECASE)
            if rep_match:
                specimen["report_date"] = normalize_date(rep_match.group(1))

        if not specimen["collection_tube"]:
            tube_match = re.search(r'Tube:\s*([A-Za-z0-9\s\/\-\(\)\.]+?)(?=\s+(?:Collection|Received|Report)|$|\n)', self.raw_text, re.IGNORECASE)
            if tube_match:
                specimen["collection_tube"] = tube_match.group(1).strip()
                vol_m = re.search(r'(\d+(?:\.\d+)?\s*mL)', specimen["collection_tube"], re.IGNORECASE)
                if vol_m:
                    specimen["volume"] = vol_m.group(1)

        if not has_table_type:
            spec_type_match = re.search(
                r'(?:Specimen Type|Sample Type|Specimen):\s*([A-Za-z0-9\s\/\-]+?)(?=\s*,?\s*(?:ID|Specimen ID|Collection|Collected|Received|Volume|Tube)\b|$|\n)',
                self.raw_text,
                re.IGNORECASE,
            )
            if spec_type_match:
                cand_type = spec_type_match.group(1).strip().rstrip(', ')
                if cand_type and not cand_type.lower().startswith(("chain", "custody", "tracking")):
                    specimen["specimen_type"] = cand_type
            
        return specimen

    def _extract_summary_result(self) -> Dict[str, Any]:
        """Extracts primary test result summary."""
        summary = {
            "status": "final",
            "result_text": None,
            "conclusion": None
        }
        
        res_match = re.search(r'(?:Result|Test Result Summary):\s*(Cancer Signal (?:Detected|Not Detected)|Positive(?:\s*\([^\)]+\))?|Negative(?:\s*\([^\)]+\))?|Normal|Abnormal|Elevated Risk(?:\s*\([^\)]+\))?|Pathogenic Variant Identified|Patient has an elevated [^\n\.]+)', self.raw_text, re.IGNORECASE)
        if res_match:
            summary["result_text"] = res_match.group(1).strip()
            
        narr_match = re.search(r'Test Result Summary[\s\S]+?(?:Result:\s*[^\n]+\n)?([\s\S]+?)(?=Cancer Signal Origin|Clinical Interpretation|Quantitative|Observations|Detailed Genetic Variant|Biomarker Findings|Test Results|Origin 1|Priority|Methodology|Laboratory Observations|$)', self.raw_text, re.IGNORECASE)
        if narr_match:
            summary["conclusion"] = " ".join([l.strip() for l in narr_match.group(1).split("\n") if l.strip()])
        else:
            conc_match = re.search(r'Conclusion:\s*([\s\S]+?)(?=Recommended Next Steps|Methodology|Limitations|Laboratory Director|SYNTHETIC LABORATORY REPORT|$)', self.raw_text, re.IGNORECASE)
            if conc_match:
                summary["conclusion"] = " ".join([l.strip() for l in conc_match.group(1).split("\n") if l.strip()])
            
        return summary

    def _extract_observations(self) -> List[Dict[str, Any]]:
        """Extracts discrete observation items from tables and text."""
        observations: List[Dict[str, Any]] = []
        seen_keys = set()

        # 1. Extract from Structured Tables
        for table in self.extracted_tables:
            if not table or len(table) < 2:
                continue
            
            header = [clean_extracted_text(c).lower() for c in table[0]]
            
            # Check for CSO Priority table
            if len(header) >= 3 and "priority" in header[0] and "origin" in header[1]:
                for row in table[1:]:
                    if len(row) >= 3:
                        orig_num_m = re.search(r'\d+', row[0])
                        num_str = orig_num_m.group(0) if orig_num_m else "1"
                        tissue = clean_extracted_text(row[1]).replace('\n', ' ')
                        freq = clean_extracted_text(row[2]).replace('\n', ' ')
                        obs_key = f"CSO_{num_str}_{tissue}"
                        if obs_key not in seen_keys:
                            observations.append({
                                "code": "94077-5",
                                "display": f"Predicted cancer signal origin {num_str}",
                                "test_name": f"Predicted Cancer Signal Origin {num_str}",
                                "value": f"{tissue} ({freq})",
                                "value_type": "string",
                                "component": {
                                    "tissue": tissue,
                                    "accuracy_frequency": freq
                                },
                                "interpretation": "A",
                                "interpretation_display": "Abnormal"
                            })
                            seen_keys.add(obs_key)
                continue

            # Check for Generic Laboratory / Oncology Observation Tables
            is_obs_table = any(k in header[0] for k in ['target', 'gene', 'biomarker', 'test', 'analyte'])
            if is_obs_table:
                loinc_col_idx = -1
                res_col_idx = 1 if len(header) == 2 else 2
                unit_col_idx = -1
                ref_col_idx = -1
                interp_col_idx = -1
                zyg_col_idx = -1

                for idx, col_name in enumerate(header):
                    if "loinc" in col_name:
                        loinc_col_idx = idx
                    elif "result" in col_name or "classification" in col_name or "value" in col_name:
                        res_col_idx = idx
                    elif "unit" in col_name:
                        unit_col_idx = idx
                    elif "reference" in col_name:
                        ref_col_idx = idx
                    elif "interpretation" in col_name or "flag" in col_name:
                        interp_col_idx = idx
                    elif "zygosity" in col_name:
                        zyg_col_idx = idx

                for row in table[1:]:
                    if len(row) < 2:
                        continue
                    test_name = clean_extracted_text(row[0]).replace('\n', ' ')
                    raw_loinc = clean_extracted_text(row[loinc_col_idx]) if 0 <= loinc_col_idx < len(row) else ""
                    if not raw_loinc or raw_loinc.lower() == "local":
                        loinc_code = "LOCAL"
                        code_system = "http://example.org/fhir/CodeSystem/local-lab-codes"
                    else:
                        loinc_code = raw_loinc
                        code_system = "http://loinc.org"
                    
                    raw_val = clean_extracted_text(row[res_col_idx]).replace('\n', ' ') if res_col_idx < len(row) else ""
                    raw_units = clean_extracted_text(row[unit_col_idx]) if 0 <= unit_col_idx < len(row) else ""
                    raw_ref = clean_extracted_text(row[ref_col_idx]).replace('\n', ' ') if 0 <= ref_col_idx < len(row) else ""
                    raw_interp = clean_extracted_text(row[interp_col_idx]) if 0 <= interp_col_idx < len(row) else ""
                    raw_zyg = clean_extracted_text(row[zyg_col_idx]) if 0 <= zyg_col_idx < len(row) else ""

                    icode, idisp = normalize_interpretation(raw_interp or raw_val)

                    # Extract components for variants (e.g. VAF %, HGVS, Zygosity)
                    components = {}
                    vaf_m = re.search(r'VAF:\s*([0-9\.]+\s*%)', raw_val)
                    if vaf_m:
                        components["vaf"] = vaf_m.group(1)
                    if raw_zyg and raw_zyg != "N/A":
                        components["zygosity"] = raw_zyg
                    hgvs_m = re.search(r'(c\.[0-9a-zA-Z_>\+dupdelins]+)', raw_val)
                    if hgvs_m:
                        components["hgvs_dna"] = hgvs_m.group(1)
                    prot_m = re.search(r'(p\.[0-9a-zA-Z_\*]+)', raw_val)
                    if prot_m:
                        components["hgvs_protein"] = prot_m.group(1)

                    val_type, obs_val, parsed_units = _parse_numeric_value(raw_val, raw_units)

                    obs_item = {
                        "code": loinc_code,
                        "code_system": code_system,
                        "display": test_name,
                        "test_name": test_name,
                        "value": obs_val,
                        "value_type": val_type,
                        "interpretation": icode,
                        "interpretation_display": idisp
                    }
                    if parsed_units:
                        obs_item["unit"] = parsed_units
                    if raw_ref:
                        obs_item["reference_range"] = raw_ref
                    if components:
                        obs_item["component"] = components

                    obs_key = f"{loinc_code}_{test_name}"
                    if obs_key not in seen_keys:
                        observations.append(obs_item)
                        seen_keys.add(obs_key)

        # 2. Mode 3 Plain-Text Bullet Observations (when no structured tables produced observations)
        if not observations:
            pre_narrative = re.split(
                r'(?:Recommended Next Steps|Clinical Interpretation|Methodology|Limitations|Conclusion:)',
                self.raw_text,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0]
            for line in pre_narrative.split("\n"):
                bullet_m = re.match(r'^[-*]\s+([^:\n]{2,80}):\s*(.+)$', line.strip())
                if not bullet_m:
                    continue
                test_name = bullet_m.group(1).strip()
                raw_rest = bullet_m.group(2).strip()
                parts = [p.strip() for p in raw_rest.split(",") if p.strip()]
                raw_val = parts[0] if parts else raw_rest
                raw_interp = ""
                components = {}
                for extra in parts[1:]:
                    low_extra = extra.lower()
                    if low_extra in {"heterozygous", "homozygous", "hemizygous"}:
                        components["zygosity"] = extra
                    elif low_extra in {"normal", "abnormal", "high", "low", "positive", "negative", "h", "l", "a", "n", "pos", "neg"}:
                        raw_interp = extra
                vaf_m = re.search(r'VAF:\s*([0-9\.]+\s*%)', raw_rest)
                if vaf_m:
                    components["vaf"] = vaf_m.group(1)
                hgvs_m = re.search(r'(c\.[0-9a-zA-Z_>\+dupdelins]+)', raw_rest)
                if hgvs_m:
                    components["hgvs_dna"] = hgvs_m.group(1)
                prot_m = re.search(r'(p\.[0-9a-zA-Z_\*]+)', raw_rest)
                if prot_m:
                    components["hgvs_protein"] = prot_m.group(1)

                icode, idisp = normalize_interpretation(raw_interp or raw_val)
                val_type, obs_val, parsed_units = _parse_numeric_value(raw_val, "")
                if re.search(r'\b(?:BRCA1|BRCA2|PALB2|TP53|CHEK2|CDH1|ATM|MLH1)\b', test_name, re.IGNORECASE):
                    loinc_code, code_system = "69548-6", "http://loinc.org"
                else:
                    loinc_code, code_system = "LOCAL", "http://example.org/fhir/CodeSystem/local-lab-codes"

                obs_item: Dict[str, Any] = {
                    "code": loinc_code,
                    "code_system": code_system,
                    "display": test_name,
                    "test_name": test_name,
                    "value": obs_val,
                    "value_type": val_type,
                    "interpretation": icode,
                    "interpretation_display": idisp,
                }
                if parsed_units:
                    obs_item["unit"] = parsed_units
                if components:
                    obs_item["component"] = components

                obs_key = f"{loinc_code}_{test_name}"
                if obs_key not in seen_keys:
                    observations.append(obs_item)
                    seen_keys.add(obs_key)

        # 3. Add Primary Result from Summary if not in table observations
        summary_result = self._extract_summary_result()
        res_text = summary_result.get("result_text") or ""
        
        if "Cancer Signal Detected" in res_text and "94076-7_Cancer Signal Status" not in seen_keys:
            obs = {
                "code": "94076-7",
                "display": "Cancer signal methylation analysis in cell-free DNA",
                "test_name": "Cancer Signal Status",
                "value": "Cancer Signal Detected",
                "value_type": "string",
                "interpretation": "A",
                "interpretation_display": "Abnormal",
                "reference_range": "Cancer Signal Not Detected"
            }
            observations.insert(0, obs)
            seen_keys.add("94076-7_Cancer Signal Status")
        elif "Cancer Signal Not Detected" in res_text and "94076-7_Cancer Signal Status" not in seen_keys:
            obs = {
                "code": "94076-7",
                "display": "Cancer signal methylation analysis in cell-free DNA",
                "test_name": "Cancer Signal Status",
                "value": "Cancer Signal Not Detected",
                "value_type": "string",
                "interpretation": "N",
                "interpretation_display": "Normal",
                "reference_range": "Cancer Signal Not Detected"
            }
            observations.insert(0, obs)
            seen_keys.add("94076-7_Cancer Signal Status")

        return observations

    def _extract_recommendations(self) -> List[str]:
        """Extracts actionable clinical recommendations and next steps."""
        recs = []
        rec_match = re.search(r'(?:Recommended Next Steps|Next Steps|Follow-up)[:\s]+([\s\S]+?)(?=Methodology|Limitations|Laboratory Director|Laboratory Authorization|Director|SYNTHETIC LABORATORY REPORT|$)', self.raw_text, re.IGNORECASE)
        if rec_match:
            block = rec_match.group(1).strip()
            for line in block.split('\n'):
                line = re.sub(r'^[\-\*\d\.]+\s*', '', line.strip())
                if line and len(line) > 15 and not any(line.lower().startswith(prefix) for prefix in [
                    "the 'cancer signal", "the prostate health index", "the presence of circulating", 
                    "the brca1", "a 'cancer signal", "recommended next steps"
                ]):
                    recs.append(line)
        return recs

    def _extract_interpretation(self) -> Optional[str]:
        """Extracts the clinical interpretation and recommendations block."""
        match = re.search(r'Clinical Interpretation(?: & Recommended Next Steps)?[\s:]+([\s\S]+?)(?=Methodology|Limitations|Laboratory Director|Laboratory Authorization|References|SYNTHETIC LABORATORY REPORT|$)', self.raw_text, re.IGNORECASE)
        if match:
            text = match.group(1).strip()
            return " ".join([l.strip() for l in text.split("\n") if l.strip()])
        return None

    def _extract_methodology(self) -> Optional[str]:
        """Extracts test methodology and assay description."""
        match = re.search(r'Methodology:\s*([\s\S]+?)(?=Limitations|Clinical Interpretation|Laboratory Authorization|Laboratory Director|SYNTHETIC LABORATORY REPORT|$)', self.raw_text, re.IGNORECASE)
        if match:
            text = match.group(1).strip()
            return " ".join([l.strip() for l in text.split("\n") if l.strip()])
        return None

    def _extract_limitations(self) -> Optional[str]:
        """Extracts test limitations and intended use."""
        match = re.search(r'Limitations:\s*([\s\S]+?)(?=Laboratory Authorization|Laboratory Director|Methodology|References|SYNTHETIC LABORATORY REPORT|$)', self.raw_text, re.IGNORECASE)
        if match:
            text = match.group(1).strip()
            return " ".join([l.strip() for l in text.split("\n") if l.strip()])
        return None


def parse_lab_report_file(pdf_path: str) -> Dict[str, Any]:
    """
    Convenience function to extract and parse a lab report PDF.
    """
    pages = extract_structured_pages(pdf_path)
    parser = LabReportParser(pages)
    return parser.parse()

