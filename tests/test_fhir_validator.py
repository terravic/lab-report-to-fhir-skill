"""Unit tests for FHIR R4 validator."""
import copy
from src.fhir_validator import validate_fhir_bundle


def _make_valid_transaction_bundle():
    return {
        "resourceType": "Bundle",
        "id": "bundle-1",
        "type": "transaction",
        "entry": [
            {
                "fullUrl": "urn:uuid:patient-1",
                "resource": {
                    "resourceType": "Patient",
                    "id": "patient-1",
                    "name": [{"text": "John Doe"}],
                    "gender": "male",
                    "birthDate": "1980-01-01"
                },
                "request": {"method": "POST", "url": "Patient"}
            },
            {
                "fullUrl": "urn:uuid:org-1",
                "resource": {
                    "resourceType": "Organization",
                    "id": "org-1",
                    "name": "Reference Lab"
                },
                "request": {"method": "POST", "url": "Organization"}
            },
            {
                "fullUrl": "urn:uuid:spec-1",
                "resource": {
                    "resourceType": "Specimen",
                    "id": "spec-1",
                    "subject": {"reference": "urn:uuid:patient-1"}
                },
                "request": {"method": "POST", "url": "Specimen"}
            },
            {
                "fullUrl": "urn:uuid:obs-1",
                "resource": {
                    "resourceType": "Observation",
                    "id": "obs-1",
                    "status": "final",
                    "code": {
                        "coding": [{"system": "http://loinc.org", "code": "2857-1", "display": "Total PSA"}]
                    },
                    "subject": {"reference": "urn:uuid:patient-1"},
                    "specimen": {"reference": "urn:uuid:spec-1"},
                    "performer": [{"reference": "urn:uuid:org-1"}],
                    "valueQuantity": {"value": 5.4, "unit": "ng/mL"}
                },
                "request": {"method": "POST", "url": "Observation"}
            },
            {
                "fullUrl": "urn:uuid:report-1",
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "id": "report-1",
                    "status": "final",
                    "code": {
                        "coding": [{"system": "http://loinc.org", "code": "72305-6", "display": "Prostate Panel"}]
                    },
                    "subject": {"reference": "urn:uuid:patient-1"},
                    "issued": "2026-08-14T00:00:00Z",
                    "specimen": [{"reference": "urn:uuid:spec-1"}],
                    "performer": [{"reference": "urn:uuid:org-1"}],
                    "result": [{"reference": "urn:uuid:obs-1"}]
                },
                "request": {"method": "POST", "url": "DiagnosticReport"}
            }
        ]
    }


def test_valid_bundle_validation():
    res = validate_fhir_bundle(_make_valid_transaction_bundle())
    assert res["is_valid"] is True
    assert len(res["errors"]) == 0
    assert res["resource_counts"]["Patient"] == 1
    assert res["resource_counts"]["Observation"] == 1
    assert res["resource_counts"]["DiagnosticReport"] == 1


def test_invalid_bundle_missing_patient():
    invalid_bundle = {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [
            {
                "fullUrl": "urn:uuid:report-1",
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "id": "report-1",
                    "status": "final",
                    "code": {"coding": [{"system": "http://loinc.org", "code": "11502-2"}]},
                    "subject": {"reference": "urn:uuid:nonexistent-patient"},
                    "result": []
                },
                "request": {"method": "POST", "url": "DiagnosticReport"}
            }
        ]
    }

    res = validate_fhir_bundle(invalid_bundle)
    assert res["is_valid"] is False
    assert any("Patient" in e for e in res["errors"])
    assert any("could not be resolved" in e for e in res["errors"])


def test_invalid_resource_type():
    res = validate_fhir_bundle({"resourceType": "Observation"})
    assert res["is_valid"] is False
    assert any("Expected resourceType 'Bundle'" in e for e in res["errors"])


def test_validator_handles_null_and_non_dict_fields_without_crashing():
    for bad_subject in (None, "urn:uuid:patient-1", 123, []):
        b = _make_valid_transaction_bundle()
        b["entry"][-1]["resource"]["subject"] = bad_subject
        b["entry"][-2]["resource"]["subject"] = bad_subject
        b["entry"][2]["resource"]["subject"] = bad_subject
        res = validate_fhir_bundle(b)
        assert res["is_valid"] is False

    for bad_result in (None, "not-a-list", ["str-item"], [None], []):
        b = _make_valid_transaction_bundle()
        b["entry"][-1]["resource"]["result"] = bad_result
        res = validate_fhir_bundle(b)
        if bad_result is None:
            assert any("no 'result'" in w for w in res["warnings"])
        else:
            assert res["is_valid"] is False


def test_validator_enforces_specimen_performer_target_types_and_spoofing():
    # Unresolved specimen and performer references fail
    b = _make_valid_transaction_bundle()
    b["entry"][-1]["resource"]["specimen"] = [{"reference": "urn:uuid:missing-spec"}]
    b["entry"][-1]["resource"]["performer"] = [{"reference": "urn:uuid:missing-org"}]
    b["entry"][-2]["resource"]["specimen"] = {"reference": "urn:uuid:missing-obs-spec"}
    b["entry"][-2]["resource"]["performer"] = [{"reference": "urn:uuid:missing-obs-perf"}]
    res = validate_fhir_bundle(b)
    assert res["is_valid"] is False
    assert any("missing-spec" in e for e in res["errors"])
    assert any("missing-org" in e for e in res["errors"])
    assert any("missing-obs-spec" in e for e in res["errors"])
    assert any("missing-obs-perf" in e for e in res["errors"])

    # Target resourceType mismatch (DiagnosticReport.subject pointing to Observation)
    b_wrong = _make_valid_transaction_bundle()
    b_wrong["entry"][-1]["resource"]["subject"] = {"reference": "urn:uuid:obs-1"}
    res_wrong = validate_fhir_bundle(b_wrong)
    assert res_wrong["is_valid"] is False
    assert any("targets 'Observation'" in e for e in res_wrong["errors"])

    # Prefix spoofing (Patient/obs-1 where obs-1 is an Observation)
    b_spoof = _make_valid_transaction_bundle()
    b_spoof["entry"][-1]["resource"]["subject"] = {"reference": "Patient/obs-1"}
    res_spoof = validate_fhir_bundle(b_spoof)
    assert res_spoof["is_valid"] is False
    assert any("could not be resolved" in e for e in res_spoof["errors"])


def test_validator_enforces_bdl3_duplicates_issued_and_empty_primitives():
    # Transaction missing request fails (bdl-3)
    b_no_req = _make_valid_transaction_bundle()
    del b_no_req["entry"][0]["request"]
    res_no_req = validate_fhir_bundle(b_no_req)
    assert res_no_req["is_valid"] is False
    assert any("bdl-3" in e for e in res_no_req["errors"])

    # Collection with request fails (bdl-3)
    b_coll = _make_valid_transaction_bundle()
    b_coll["type"] = "collection"
    res_coll = validate_fhir_bundle(b_coll)
    assert res_coll["is_valid"] is False
    assert any("bdl-3" in e for e in res_coll["errors"])

    # Duplicate fullUrl / resource ID fails
    b_dup = _make_valid_transaction_bundle()
    b_dup["entry"].append(copy.deepcopy(b_dup["entry"][0]))
    res_dup = validate_fhir_bundle(b_dup)
    assert res_dup["is_valid"] is False
    assert any("Duplicate" in e for e in res_dup["errors"])

    # Date-only DiagnosticReport.issued fails
    b_issued = _make_valid_transaction_bundle()
    b_issued["entry"][-1]["resource"]["issued"] = "2026-08-14"
    res_issued = validate_fhir_bundle(b_issued)
    assert res_issued["is_valid"] is False
    assert any("issued" in e for e in res_issued["errors"])

    # Empty string primitive fails (FHIR ele-1)
    b_empty = _make_valid_transaction_bundle()
    b_empty["entry"][-2]["resource"]["valueQuantity"]["unit"] = ""
    res_empty = validate_fhir_bundle(b_empty)
    assert res_empty["is_valid"] is False
    assert any("ele-1" in e for e in res_empty["errors"])


def test_validator_handles_unhashable_json_enum_fields_without_crashing():
    cases = [
        lambda b: b.__setitem__("type", ["transaction"]),
        lambda b: b["entry"][0]["request"].__setitem__("method", ["POST"]),
        lambda b: b["entry"][-2]["resource"].__setitem__("status", ["final"]),
        lambda b: b["entry"][-1]["resource"].__setitem__("status", {"value": "final"}),
        lambda b: b["entry"][0]["resource"].__setitem__("gender", {"code": "male"}),
    ]
    for mutate in cases:
        bundle = _make_valid_transaction_bundle()
        mutate(bundle)
        res = validate_fhir_bundle(bundle)
        assert res["is_valid"] is False
        assert len(res["errors"]) >= 1


def test_validator_rejects_nonfinite_floats_empty_objects_and_invalid_timestamp():
    b_nan = _make_valid_transaction_bundle()
    b_nan["entry"][-2]["resource"]["valueQuantity"]["value"] = float("nan")
    res_nan = validate_fhir_bundle(b_nan)
    assert res_nan["is_valid"] is False
    assert any("finite" in e for e in res_nan["errors"])

    b_empty_obj = _make_valid_transaction_bundle()
    b_empty_obj["entry"][-2]["resource"]["valueQuantity"] = {}
    res_empty_obj = validate_fhir_bundle(b_empty_obj)
    assert res_empty_obj["is_valid"] is False
    assert any("ele-1" in e for e in res_empty_obj["errors"])

    b_ts = _make_valid_transaction_bundle()
    b_ts["timestamp"] = "2026-02-31T00:00:00Z"
    res_ts = validate_fhir_bundle(b_ts)
    assert res_ts["is_valid"] is False
    assert any("timestamp" in e for e in res_ts["errors"])
