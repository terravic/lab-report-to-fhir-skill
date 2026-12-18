"""Unit tests for lab report parsing and entity extraction."""
from pathlib import Path
from src.parser import (
    normalize_date,
    normalize_gender,
    normalize_interpretation,
    LabReportParser,
    parse_lab_report_file,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = REPO_ROOT / "reports"


def test_normalize_date():
    assert normalize_date("05/12/1972") == "1972-05-12"
    assert normalize_date("1972-05-12") == "1972-05-12"
    assert normalize_date("Aug 7, 2026") == "2026-08-07"
    assert normalize_date("August 7, 2026") == "2026-08-07"
    assert normalize_date("08-07-2026") == "2026-08-07"
    assert normalize_date("Collected: 25/08/2026") == "2026-08-25"
    assert normalize_date("Collected: 2026-07-15") == "2026-07-15"
    # Impossible calendar dates must be rejected
    assert normalize_date("13/45/2026") is None
    assert normalize_date("02/31/2026") is None
    assert normalize_date("00/00/0000") is None
    assert normalize_date("") is None
    assert normalize_date(None) is None


def test_normalize_gender():
    assert normalize_gender("Female") == "female"
    assert normalize_gender("F") == "female"
    assert normalize_gender("Male") == "male"
    assert normalize_gender("M") == "male"
    assert normalize_gender("Non-binary") == "other"
    assert normalize_gender("Other") == "other"
    assert normalize_gender("Unknown") == "unknown"
    assert normalize_gender("false") == "unknown"
    assert normalize_gender("foo") == "unknown"
    assert normalize_gender("missing") == "unknown"
    assert normalize_gender("") == "unknown"


def test_normalize_interpretation_negation_and_standalone_flags():
    # Negated / benign strings must not be misclassified as Abnormal or Low
    assert normalize_interpretation("Negative / No Pathogenic Variant") == ("N", "Normal")
    assert normalize_interpretation("Not Positive") == ("N", "Normal")
    assert normalize_interpretation("Cancer Signal Not Detected") == ("N", "Normal")
    assert normalize_interpretation("Below detection limit") == ("N", "Normal")
    assert normalize_interpretation("Low Risk") == ("N", "Normal")
    assert normalize_interpretation("False-positive") == ("N", "Normal")
    assert normalize_interpretation("NEG") == ("N", "Normal")
    assert normalize_interpretation("N") == ("N", "Normal")

    # Standalone HL7 flags must never be downgraded to Normal
    assert normalize_interpretation("H") == ("H", "High")
    assert normalize_interpretation("HH") == ("H", "High")
    assert normalize_interpretation("High (H)") == ("H", "High")
    assert normalize_interpretation("L") == ("L", "Low")
    assert normalize_interpretation("LL") == ("L", "Low")
    assert normalize_interpretation("Low (L)") == ("L", "Low")
    assert normalize_interpretation("A") == ("A", "Abnormal")
    assert normalize_interpretation("AA") == ("A", "Abnormal")
    assert normalize_interpretation("POS") == ("A", "Abnormal")
    assert normalize_interpretation("Pathogenic - c.5266dupC") == ("A", "Abnormal")
    assert normalize_interpretation("Abnormal (Positive)") == ("A", "Abnormal")


def test_parse_sample_mced_report():
    data = parse_lab_report_file(str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf"))
    assert data["patient"]["name"] == "Jane Q. Sample"
    assert data["patient"]["dob"] == "1972-05-12"
    assert data["patient"]["gender"] == "female"
    assert data["patient"]["patient_id"] == "P-44556677"
    assert "Dr. Avery Sterling" in data["provider"]["name"]
    assert data["provider"]["npi"] == "1234567890"
    assert data["specimen"]["specimen_id"] == "SYN-992834-X"
    assert data["specimen"]["collection_date"] == "2026-08-07"
    assert data["specimen"]["received_date"] == "2026-08-08"
    assert data["specimen"]["report_date"] == "2026-08-14"
    assert "Cancer Signal Detected" in data["summary_result"]["result_text"]
    assert len(data["observations"]) >= 3
    assert "SYNTHETIC" not in data["facility"]["name"]
    assert data["facility"]["name"] == "CLINICAL REFERENCE DIAGNOSTICS LABORATORY"
    
    # Check CSO components
    origins = [o for o in data["observations"] if "Origin" in o["test_name"]]
    assert len(origins) == 2
    assert any("Lung" in o["value"] for o in origins)
    assert any("Pancreas" in o["value"] for o in origins)

    # Check inline-unit numeric parsing
    cfdna = next(o for o in data["observations"] if o["test_name"] == "cfDNA Concentration")
    assert cfdna["value_type"] == "quantity"
    assert cfdna["value"] == 14.2
    assert cfdna["unit"] == "ng/mL"
    cov = next(o for o in data["observations"] if o["test_name"] == "Sequencing Coverage Depth")
    assert cov["value_type"] == "quantity"
    assert cov["value"] == 32500.0
    assert cov["unit"] == "x"


def test_parse_colorectal_ctdna_report():
    data = parse_lab_report_file(str(REPORTS_DIR / "synthetic_colorectal_ctdna.pdf"))
    assert data["patient"]["name"] == "Harold K. Sample"
    assert data["patient"]["dob"] == "1964-04-18"
    assert data["patient"]["gender"] == "male"
    assert "Positive" in data["summary_result"]["result_text"]
    assert len(data["observations"]) >= 4
    assert "SYNTHETIC" not in data["facility"]["name"]

    obs_names = [o["test_name"] for o in data["observations"]]
    assert "SEPT9 Methylation" in obs_names
    assert "KRAS Mutation Analysis" in obs_names
    assert "TP53 Mutation Analysis" in obs_names


def test_parse_hereditary_ngs_report():
    data = parse_lab_report_file(str(REPORTS_DIR / "synthetic_hereditary_ngs_panel.pdf"))
    assert data["patient"]["name"] == "Brenda S. Sample"
    assert data["patient"]["gender"] == "female"
    assert "Pathogenic" in data["summary_result"]["result_text"]
    assert "SYNTHETIC" not in data["facility"]["name"]

    brca1_obs = next(o for o in data["observations"] if "BRCA1" in o["test_name"])
    assert "c.5266dupC" in brca1_obs["value"]
    assert brca1_obs["interpretation"] == "A"


def test_parse_prostate_phi_report():
    data = parse_lab_report_file(str(REPORTS_DIR / "synthetic_prostate_phi_panel.pdf"))
    assert data["patient"]["name"] == "Arthur B. Sample"
    assert data["patient"]["gender"] == "male"
    assert len(data["observations"]) == 5
    assert "SYNTHETIC" not in data["facility"]["name"]

    psa_obs = next(o for o in data["observations"] if o["test_name"] == "Total PSA")
    assert psa_obs["value"] == 5.6
    assert psa_obs["unit"] == "ng/mL"
    assert psa_obs["interpretation"] == "H"

    phi_obs = next(o for o in data["observations"] if "phi" in o["test_name"].lower())
    assert phi_obs["value"] == 47.8
    assert phi_obs["interpretation"] == "H"


def test_parse_full_governance_and_specimen_details():
    data = parse_lab_report_file(str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf"))
    
    # Patient age
    assert data["patient"]["age"] == 54
    assert data["patient"]["dob"] == "1972-05-12"
    
    # Facility governance
    assert "CLINICAL REFERENCE" in data["facility"]["name"]
    assert data["facility"]["clia_id"] == "00D1234567"
    assert data["facility"]["cap_number"] == "8923412"
    assert "Dr. Eleanor Hayes" in data["facility"]["lab_director"]
    assert "FCAP" in data["facility"]["lab_director"]
    assert data["facility"]["address"] is not None
    
    # Specimen custody
    assert data["specimen"]["specimen_id"] == "SYN-992834-X"
    assert "Cell-Free DNA BCT" in data["specimen"]["collection_tube"]
    assert "10.0 mL" in data["specimen"]["volume"]
    assert data["specimen"]["collection_date"] == "2026-08-07"
    assert data["specimen"]["received_date"] == "2026-08-08"
    assert data["specimen"]["report_date"] == "2026-08-14"
    
    # Recommendations
    assert len(data["clinical_recommendations"]) >= 2
    assert any("imaging" in r.lower() for r in data["clinical_recommendations"])


def test_genomic_variant_components_parsing():
    data = parse_lab_report_file(str(REPORTS_DIR / "synthetic_hereditary_ngs_panel.pdf"))
    brca1 = next(o for o in data["observations"] if "BRCA1" in o["test_name"])
    assert brca1.get("component") is not None
    assert brca1["component"].get("zygosity") == "Heterozygous"
    assert brca1["component"].get("hgvs_dna") == "c.5266dupC"
    assert brca1["component"].get("hgvs_protein") == "p.Gln1756Profs*74"

    crc = parse_lab_report_file(str(REPORTS_DIR / "synthetic_colorectal_ctdna.pdf"))
    kras = next(o for o in crc["observations"] if "KRAS" in o["test_name"])
    assert kras.get("component") is not None
    assert kras["component"].get("vaf") == "1.8%"
    assert kras["component"].get("hgvs_protein") == "p.G12D"


def test_parser_table_edge_cases_nonfinite_flags_unicode_and_two_col():
    pages = [{
        "page_number": 1,
        "raw_text": (
            "Name: José García\nDOB: 01/15/1980\nSex: Male\n"
            "Specimen Type: Raw Fallback\n"
            "Limitations: Screening only.\n"
            "SYNTHETIC LABORATORY REPORT - FOR TESTING PURPOSES ONLY"
        ),
        "cleaned_text": (
            "Name: José García\nDOB: 01/15/1980\nSex: Male\n"
            "Specimen Type: Raw Fallback\n"
            "Limitations: Screening only.\n"
            "SYNTHETIC LABORATORY REPORT - FOR TESTING PURPOSES ONLY"
        ),
        "tables": [
            [["Specimen Type: Serum"]],
            [
                ["Analyte", "LOINC", "Result", "Flag"],
                ["BRCA2", "69548-6", "Negative / No Pathogenic Variant", ""],
                ["Potassium", "2823-3", "6.2", "H"],
                ["Sodium", "2951-2", "128", "L"],
                ["BadFloat", "Local", "NaN", ""],
                ["InfFloat", "Local", "Infinity", ""],
            ],
            [
                ["Test", "Value"],
                ["Glucose", "95 mg/dL"],
            ],
        ],
    }]
    parsed = LabReportParser(pages).parse()
    assert parsed["patient"]["name"] == "José García"
    assert parsed["specimen"]["specimen_type"] == "Serum"
    assert "SYNTHETIC LABORATORY REPORT" not in (parsed["limitations"] or "")

    by_name = {o["test_name"]: o for o in parsed["observations"]}
    assert by_name["BRCA2"]["interpretation"] == "N"
    assert by_name["Potassium"]["interpretation"] == "H"
    assert by_name["Sodium"]["interpretation"] == "L"
    assert by_name["BadFloat"]["value_type"] == "string"
    assert by_name["InfFloat"]["value_type"] == "string"
    assert by_name["Glucose"]["value_type"] == "quantity"
    assert by_name["Glucose"]["value"] == 95.0
    assert by_name["Glucose"]["unit"] == "mg/dL"


def test_parser_mode3_plain_text_readme_prompt4():
    prompt_text = """
Patient: Brenda S. Sample, DOB: 09/30/1985, Female, Patient ID: SYN-MRN-9912048
Provider: Dr. Ethan Ross, NPI: 9847392015
Specimen: Whole Blood, ID: SYN-SPEC-NGS-2098, Collected: 2026-07-15
Test: Hereditary Cancer Risk 15-Gene NGS Panel
Result: Pathogenic Variant Identified
- BRCA1 Genetic Analysis: Pathogenic - c.5266dupC (p.Gln1756Profs*74), Heterozygous, Abnormal
- BRCA2 Genetic Analysis: Negative / No Pathogenic Variant, Normal
- TP53 Genetic Analysis: Negative / No Pathogenic Variant, Normal
Conclusion: Heterozygous pathogenic founder mutation in BRCA1 confirming HBOC syndrome.
"""
    parsed = LabReportParser(prompt_text).parse()
    assert parsed["patient"]["name"] == "Brenda S. Sample"
    assert parsed["patient"]["dob"] == "1985-09-30"
    assert parsed["patient"]["gender"] == "female"
    assert parsed["patient"]["patient_id"] == "SYN-MRN-9912048"
    assert parsed["provider"]["name"] == "Dr. Ethan Ross"
    assert parsed["provider"]["npi"] == "9847392015"
    assert parsed["specimen"]["specimen_type"] == "Whole Blood"
    assert parsed["specimen"]["specimen_id"] == "SYN-SPEC-NGS-2098"
    assert parsed["specimen"]["collection_date"] == "2026-07-15"
    assert len(parsed["observations"]) == 3
    by_name = {o["test_name"]: o for o in parsed["observations"]}
    assert by_name["BRCA1 Genetic Analysis"]["interpretation"] == "A"
    assert by_name["BRCA2 Genetic Analysis"]["interpretation"] == "N"
    assert by_name["TP53 Genetic Analysis"]["interpretation"] == "N"


def test_parser_handles_malformed_tables_reject_prefixes_and_case_insensitive_mced():
    assert normalize_date("05/12/1972 (age 54)") == "1972-05-12"
    pages = [{
        "page_number": 1,
        "raw_text": (
            "\ufeffName: Jane Fallback\n"
            "Result: CANCER SIGNAL NOT DETECTED\n"
            "Methodology:   \n"
        ),
        "cleaned_text": (
            "Name: Jane Fallback\n"
            "Result: CANCER SIGNAL NOT DETECTED\n"
            "Methodology:   \n"
        ),
        "tables": None,
    }, {
        "page_number": 2,
        "raw_text": "",
        "cleaned_text": "",
        "tables": [
            [["Name: Demographics"], ["Name: Real Patient, "]],
            [[]],
            [["Test", "Result"], ["", "ignored"], ["Glucose", "90 mg/dL"]],
        ],
    }]
    parsed = LabReportParser(pages).parse()
    assert parsed["patient"]["name"] == "Real Patient"
    assert parsed["methodology"] is None
    obs_names = [o["test_name"] for o in parsed["observations"]]
    assert obs_names == ["Cancer Signal Status", "Glucose"]
    assert parsed["observations"][0]["value"] == "Cancer Signal Not Detected"
    assert parsed["observations"][0]["interpretation"] == "N"
