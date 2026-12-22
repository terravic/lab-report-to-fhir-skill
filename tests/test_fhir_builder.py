"""Unit tests for FHIR R4 Bundle and Resource Construction."""
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import pytest
from src.parser import parse_lab_report_file
from src.fhir_builder import FHIRBundleBuilder, convert_parsed_data_to_fhir, map_panel_loinc
from src.fhir_validator import validate_fhir_bundle

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = REPO_ROOT / "reports"


@pytest.fixture
def sample_parsed_data():
    return {
        "report_title": "Synthetic Cancer Screening Report",
        "patient": {
            "name": "Jane Q. Sample",
            "dob": "1972-05-12",
            "gender": "female",
            "patient_id": "MRN-123456"
        },
        "provider": {
            "name": "Dr. Avery Sterling",
            "npi": "1234567890"
        },
        "facility": {
            "name": "Clinical Reference Diagnostics Laboratory",
            "clia_id": "00D1234567",
            "address": "888 Synthetic Way, Fictional Heights, CA"
        },
        "specimen": {
            "specimen_id": "SYN-992834-X",
            "collection_date": "2026-08-07",
            "received_date": "2026-08-08",
            "report_date": "2026-08-14",
            "specimen_type": "Blood / Plasma"
        },
        "summary_result": {
            "status": "final",
            "result_text": "Cancer Signal Detected",
            "conclusion": "A cancer signal was detected in this blood sample."
        },
        "observations": [
            {
                "code": "94076-7",
                "display": "Cancer signal methylation analysis in cell-free DNA",
                "test_name": "Cancer Signal Status",
                "value": "Cancer Signal Detected",
                "value_type": "string",
                "interpretation": "A",
                "interpretation_display": "Abnormal",
                "reference_range": "Cancer Signal Not Detected"
            }
        ],
        "clinical_interpretation": "Clinical follow-up recommended.",
        "methodology": "NGS bisulfite sequencing.",
        "limitations": "Screening test only."
    }


def test_build_bundle_structure(sample_parsed_data):
    builder = FHIRBundleBuilder(sample_parsed_data, bundle_type="transaction")
    bundle = builder.build_bundle()

    assert bundle["resourceType"] == "Bundle"
    assert bundle["type"] == "transaction"
    assert len(bundle["entry"]) >= 5
    assert all("request" in e for e in bundle["entry"])

    res_types = [e["resource"]["resourceType"] for e in bundle["entry"]]
    assert "Patient" in res_types
    assert "Practitioner" in res_types
    assert "Organization" in res_types
    assert "Specimen" in res_types
    assert "Observation" in res_types
    assert "DiagnosticReport" in res_types
    assert validate_fhir_bundle(bundle)["is_valid"] is True


def test_patient_resource_attributes(sample_parsed_data):
    builder = FHIRBundleBuilder(sample_parsed_data)
    patient = builder.build_patient()

    assert patient["resourceType"] == "Patient"
    assert patient["name"][0]["family"] == "Sample"
    assert patient["name"][0]["given"] == ["Jane", "Q."]
    assert patient["gender"] == "female"
    assert patient["birthDate"] == "1972-05-12"
    assert patient["identifier"][0]["value"] == "MRN-123456"
    assert patient["identifier"][0]["system"] != "urn:ietf:rfc:3986"


def test_diagnostic_report_references(sample_parsed_data):
    builder = FHIRBundleBuilder(sample_parsed_data)
    bundle = builder.build_bundle()

    diag_entry = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "DiagnosticReport")
    obs_entries = [e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Observation"]

    assert diag_entry["status"] == "final"
    assert diag_entry["issued"] == "2026-08-14T00:00:00Z"
    assert len(diag_entry["result"]) == len(obs_entries)

    for r_ref in diag_entry["result"]:
        ref_uuid = r_ref["reference"]
        assert any(e["fullUrl"] == ref_uuid for e in bundle["entry"])


def test_organization_and_specimen_fhir_extensions():
    data = parse_lab_report_file(str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf"))
    builder = FHIRBundleBuilder(data)
    bundle = builder.build_bundle()

    # Organization CAP
    org = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Organization")
    systems = [i["system"] for i in org.get("identifier", [])]
    assert "urn:oid:2.16.840.1.113883.4.3.38" in systems
    assert "urn:oid:2.16.840.1.113883.4.7" in systems

    # Specimen container & volume
    spec = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Specimen")
    assert spec.get("container") is not None
    assert "Cell-Free DNA BCT" in spec["container"][0]["type"]["text"]
    assert spec.get("collection") is not None
    assert spec["collection"].get("quantity") is not None
    assert spec["collection"]["quantity"]["value"] == 10.0
    assert spec["collection"]["quantity"]["unit"] == "mL"

    # DiagnosticReport narrative and instant
    rep = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "DiagnosticReport")
    assert rep["issued"] == "2026-08-14T00:00:00Z"
    assert "Recommended Next Steps" in rep["conclusion"]
    assert "Laboratory Director Authorization" in rep["conclusion"]

    # Comma-formatted coverage threshold ">= 20,000x" must parse as 20000.0, not 20.0
    cov = next(
        e["resource"] for e in bundle["entry"]
        if e["resource"]["resourceType"] == "Observation" and e["resource"]["code"]["text"] == "Sequencing Coverage Depth"
    )
    assert cov["referenceRange"][0]["low"]["value"] == 20000.0


def test_fhir_r4_conformance_edge_cases():
    edge_data = {
        "report_title": "PSA & Free <Test> Panel",
        "patient": {"name": "Madonna", "gender": "female", "patient_id": "MRN-1"},
        "provider": {"name": "Dr. A & B <MD>"},
        "facility": {"name": "Lab <One> & Two"},
        "specimen": {
            "specimen_id": "SPEC<&>1",
            "specimen_type": "Serum & Plasma",
            "collection_date": "2026-08-01",
            "report_date": "2026-08-02",
            "volume": "... mL",
        },
        "summary_result": {"conclusion": "Value < 0.1 & normal"},
        "observations": [
            {
                "code": "LOCAL",
                "test_name": "Coverage & Depth",
                "value": 32500,
                "value_type": "quantity",
                "unit": "",
                "reference_range": ">= 20,000x",
            },
            {
                "code": "LOCAL",
                "test_name": "Multi-Dot Ref",
                "value": True,
                "value_type": "quantity",
                "reference_range": "< 1.2.3",
            },
            {
                "code": "LOCAL",
                "test_name": "NonFinite",
                "value": float("nan"),
                "value_type": "quantity",
            },
        ],
    }

    bundle = convert_parsed_data_to_fhir(edge_data, bundle_type="batch")
    assert bundle["type"] == "batch"
    assert all("request" in e for e in bundle["entry"])

    # Every text.div must be well-formed XHTML
    for entry in bundle["entry"]:
        div = entry["resource"].get("text", {}).get("div")
        if div:
            ET.fromstring(div)

    patient = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Patient")
    assert "given" not in patient["name"][0]  # single-word name omits empty given[]

    obs_by_name = {
        e["resource"]["code"]["text"]: e["resource"]
        for e in bundle["entry"]
        if e["resource"]["resourceType"] == "Observation"
    }
    # No empty unit field; >= 20,000x parses to 20000.0
    assert "unit" not in obs_by_name["Coverage & Depth"]["valueQuantity"]
    assert obs_by_name["Coverage & Depth"]["referenceRange"][0]["low"] == {"value": 20000.0}
    # bool and NaN are never emitted as valueQuantity; multi-dot "< 1.2.3" does not crash or misparse
    assert "valueQuantity" not in obs_by_name["Multi-Dot Ref"]
    assert "high" not in obs_by_name["Multi-Dot Ref"]["referenceRange"][0]
    assert "valueQuantity" not in obs_by_name["NonFinite"]

    assert validate_fhir_bundle(bundle)["is_valid"] is True

    # Zero observations omits empty DiagnosticReport.result[]
    empty_obs_data = dict(edge_data, observations=[])
    coll_bundle = convert_parsed_data_to_fhir(empty_obs_data, bundle_type="collection")
    assert all("request" not in e for e in coll_bundle["entry"])
    dr = next(e["resource"] for e in coll_bundle["entry"] if e["resource"]["resourceType"] == "DiagnosticReport")
    assert "result" not in dr
    assert validate_fhir_bundle(coll_bundle)["is_valid"] is True

    # Invalid bundle_type fails closed
    with pytest.raises(ValueError):
        FHIRBundleBuilder(edge_data, bundle_type="invalid_type")


def test_map_panel_loinc_specificity():
    assert map_panel_loinc("Prostate Early Detection Panel")["code"] == "72305-6"
    assert map_panel_loinc("Colorectal Early Detection Screening")["code"] == "94078-3"
    assert map_panel_loinc("Hereditary Early Detection NGS Panel")["code"] == "79207-7"
    assert map_panel_loinc("Multi-Cancer Early Detection Screening Report")["code"] == "94076-7"


def test_interpretation_display_never_downgrades_abnormal_codes_to_normal(sample_parsed_data):
    data = dict(sample_parsed_data)
    data["observations"] = [
        {"code": "77983-5", "test_name": "SEPT9", "value": "Positive", "value_type": "string", "interpretation": "POS"},
        {"code": "94076-7", "test_name": "ctDNA", "value": "Detected", "value_type": "string", "interpretation": "DET"},
        {"code": "69548-6", "test_name": "BRCA1", "value": "Pathogenic", "value_type": "string", "interpretation": "AA"},
        {"code": "LOCAL", "test_name": "NegTest", "value": "Negative", "value_type": "string", "interpretation": "NEG"},
        {"code": "LOCAL", "test_name": "CustomFlag", "value": "Indeterminate", "value_type": "string", "interpretation": "IND"},
    ]
    bundle = convert_parsed_data_to_fhir(data)
    obs_by_name = {
        e["resource"]["code"]["text"]: e["resource"]["interpretation"][0]["coding"][0]["display"]
        for e in bundle["entry"]
        if e["resource"]["resourceType"] == "Observation"
    }
    assert obs_by_name["SEPT9"] == "Positive"
    assert obs_by_name["ctDNA"] == "Detected"
    assert obs_by_name["BRCA1"] == "Critical abnormal"
    assert obs_by_name["NegTest"] == "Negative"
    assert obs_by_name["CustomFlag"] == "IND"
    assert validate_fhir_bundle(bundle)["is_valid"] is True


def test_builder_does_not_fabricate_clia_and_handles_none_whitespace_and_control_chars():
    with pytest.raises(ValueError, match="dictionary"):
        FHIRBundleBuilder(None)  # type: ignore[arg-type]

    minimal = {
        "report_title": "   ",
        "patient": {"name": "Alice\x00\x0c\ud800\ufffe\uffffSmith", "gender": "  Female  ", "dob": "\x00\ud800", "patient_id": "  "},
        "provider": {"name": "\x00\ufffe", "npi": None},
        "facility": {"name": "Independent Lab\ufffe\uffff", "clia_id": None, "lab_director": "Dr. Director"},
        "specimen": {"specimen_id": "  ", "collection_date": None, "volume": "7.5 mL"},
        "summary_result": None,
        "observations": None,
    }
    none_obs_bundle = convert_parsed_data_to_fhir(minimal)
    assert validate_fhir_bundle(none_obs_bundle)["is_valid"] is True
    assert not any(e["resource"]["resourceType"] == "Observation" for e in none_obs_bundle["entry"])

    dirty_data = dict(
        minimal,
        observations=[
            {
                "code": "LOCAL",
                "test_name": "Dirty\x00Obs\ufffe",
                "value": "Pos\ud800itive\uffff",
                "value_type": "string",
                "reference_range": "Neg\x00ative\ud800",
                "component": {"gene\x00_name": "BRCA1\ud800\ufffe", "\x00\ud800": "ignored"},
            }
        ],
    )
    bundle = convert_parsed_data_to_fhir(dirty_data)
    assert validate_fhir_bundle(bundle)["is_valid"] is True

    by_type = {e["resource"]["resourceType"]: e["resource"] for e in bundle["entry"]}
    assert "Practitioner" not in by_type
    assert "identifier" not in by_type["Organization"]
    assert by_type["Patient"]["name"][0]["text"] == "AliceSmith"
    assert by_type["Organization"]["name"] == "Independent Lab"
    assert by_type["Patient"]["gender"] == "female"
    assert "birthDate" not in by_type["Patient"]
    assert by_type["Specimen"]["collection"]["quantity"]["value"] == 7.5
    assert by_type["Observation"]["valueString"] == "Positive"
    assert by_type["Observation"]["referenceRange"][0]["text"] == "Negative"
    assert by_type["Observation"]["component"] == [{"code": {"text": "Gene Name"}, "valueString": "BRCA1"}]
    assert "CLIA ID: N/A" in by_type["DiagnosticReport"]["conclusion"]
    assert "CLIA ID: None" not in by_type["DiagnosticReport"]["conclusion"]

    # Entire bundle (narratives + structured fields) must serialize cleanly as UTF-8 with no illegal chars
    raw_json = json.dumps(bundle, ensure_ascii=False)
    raw_json.encode("utf-8")
    for bad_ch in ("\x00", "\x0c", "\ud800", "\ufffe", "\uffff"):
        assert bad_ch not in raw_json

    # Every text.div must be valid XML 1.0 even when raw input had control chars, surrogates, or noncharacters
    for entry in bundle["entry"]:
        div = entry["resource"].get("text", {}).get("div")
        if div:
            assert "\ud800" not in div and "\ufffe" not in div and "\uffff" not in div
            ET.fromstring(div)
