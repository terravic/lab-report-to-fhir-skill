"""
FHIR R4 Validator Module.
Validates structural integrity, required fields, coding systems, and referential integrity of FHIR R4 Bundles.
"""

import argparse
from datetime import date
import json
import os
import re
import sys
from typing import Any, Dict, List, Set, Tuple

_FHIR_INSTANT_RE = re.compile(
    r'^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])'
    r'T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$'
)
_FHIR_DATE_RE = re.compile(r'^\d{4}(?:-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?)?$')


def _is_valid_calendar_date(ymd: str) -> bool:
    """Returns True if `ymd` is a real YYYY-MM-DD calendar date."""
    try:
        date.fromisoformat(ymd)
        return True
    except ValueError:
        return False


class FHIRValidator:
    """
    Validates HL7 FHIR R4 Bundles and clinical diagnostic resources.
    """

    ALLOWED_GENDERS = {"male", "female", "other", "unknown"}
    ALLOWED_DIAG_STATUS = {"registered", "partial", "preliminary", "final", "amended", "corrected", "appended", "cancelled", "entered-in-error", "unknown"}
    ALLOWED_OBS_STATUS = {"registered", "preliminary", "final", "amended", "corrected", "cancelled", "entered-in-error", "unknown"}
    ALLOWED_BUNDLE_TYPES = {"document", "message", "transaction", "transaction-response", "batch", "batch-response", "history", "searchset", "collection"}
    ALLOWED_REQUEST_METHODS = {"GET", "HEAD", "POST", "PUT", "DELETE", "PATCH"}
    OBSERVATION_VALUE_FIELDS = (
        "valueQuantity",
        "valueString",
        "valueCodeableConcept",
        "valueBoolean",
        "valueInteger",
        "component",
        "dataAbsentReason",
    )

    def __init__(self, bundle: Dict[str, Any]):
        self.bundle = bundle
        self.errors: List[str] = []
        self.warnings: List[str] = []
        self.resource_counts: Dict[str, int] = {}
        self.ref_to_type: Dict[str, str] = {}

    def validate(self) -> Dict[str, Any]:
        """
        Executes all validation checks on the bundle.

        Returns:
            Dict containing is_valid, errors, warnings, and resource_counts.
        """
        self.errors.clear()
        self.warnings.clear()
        self.resource_counts.clear()
        self.ref_to_type.clear()

        if not isinstance(self.bundle, dict):
            self.errors.append("Bundle root must be a JSON object.")
            return self._build_result()

        if self.bundle.get("resourceType") != "Bundle":
            self.errors.append(f"Expected resourceType 'Bundle', got '{self.bundle.get('resourceType')}'.")

        bundle_type = self.bundle.get("type")
        if not isinstance(bundle_type, str) or bundle_type not in self.ALLOWED_BUNDLE_TYPES:
            self.errors.append(
                f"Invalid or missing Bundle type: '{bundle_type}'. Allowed types: {sorted(self.ALLOWED_BUNDLE_TYPES)}."
            )

        entries = self.bundle.get("entry")
        if not isinstance(entries, list) or not entries:
            self.errors.append("Bundle must contain a non-empty 'entry' list.")
            return self._build_result()

        resources = self._collect_and_index_entries(entries, bundle_type)

        validators = {
            "Patient": self._validate_patient,
            "DiagnosticReport": self._validate_diagnostic_report,
            "Observation": self._validate_observation,
            "Specimen": self._validate_specimen,
            "Organization": self._validate_organization,
            "Practitioner": self._validate_practitioner,
        }
        for resource in resources:
            validator_fn = validators.get(resource.get("resourceType"))
            if validator_fn:
                validator_fn(resource)

        if "Patient" not in self.resource_counts:
            self.errors.append("Bundle is missing required 'Patient' resource.")
        if "DiagnosticReport" not in self.resource_counts:
            self.errors.append("Bundle is missing required 'DiagnosticReport' resource.")

        return self._build_result()

    def _validate_entry_request(self, idx: int, bundle_type: Any, entry: Dict[str, Any]) -> None:
        """Enforces FHIR R4 bdl-3: request required for transaction/batch, forbidden for collection."""
        if bundle_type in {"transaction", "batch"}:
            req = entry.get("request")
            if not isinstance(req, dict):
                self.errors.append(f"Entry [{idx}] in '{bundle_type}' Bundle is missing required 'request' object (FHIR bdl-3).")
                return
            method = req.get("method")
            url = req.get("url")
            if method not in self.ALLOWED_REQUEST_METHODS:
                self.errors.append(f"Entry [{idx}] request has invalid HTTP method '{method}'.")
            if not isinstance(url, str) or not url.strip():
                self.errors.append(f"Entry [{idx}] request is missing non-empty 'url'.")
        elif bundle_type == "collection" and "request" in entry:
            self.errors.append(f"Entry [{idx}] in 'collection' Bundle must not contain 'request' (FHIR bdl-3).")

    def _collect_and_index_entries(self, entries: List[Any], bundle_type: Any) -> List[Dict[str, Any]]:
        """Validates entry wrappers, enforces bdl-3/ele-1, detects duplicate IDs/fullUrls, and indexes references."""
        resources: List[Dict[str, Any]] = []
        seen_full_urls: Set[str] = set()
        seen_resource_keys: Set[Tuple[str, str]] = set()
        seen_uuid_refs: Dict[str, str] = {}

        for idx, entry in enumerate(entries):
            if not isinstance(entry, dict):
                self.errors.append(f"Entry [{idx}] is not a valid JSON object.")
                continue

            self._validate_entry_request(idx, bundle_type, entry)

            full_url = entry.get("fullUrl")
            if full_url is not None:
                if not isinstance(full_url, str) or not full_url.strip():
                    self.errors.append(f"Entry [{idx}] has invalid empty 'fullUrl'.")
                    full_url = None
                elif full_url in seen_full_urls:
                    self.errors.append(f"Duplicate Bundle entry fullUrl '{full_url}'.")
                else:
                    seen_full_urls.add(full_url)

            resource = entry.get("resource")
            if not isinstance(resource, dict):
                self.errors.append(f"Entry [{idx}] is missing a valid 'resource' object.")
                continue

            resource_type = resource.get("resourceType")
            resource_id = resource.get("id")
            if not isinstance(resource_type, str) or not resource_type.strip():
                self.errors.append(f"Entry [{idx}] resource is missing 'resourceType'.")
                continue

            if not isinstance(resource_id, str) or not resource_id.strip():
                self.errors.append(f"Entry [{idx}] ({resource_type}) resource is missing 'id'.")
            else:
                res_key = (resource_type, resource_id)
                if res_key in seen_resource_keys:
                    self.errors.append(f"Duplicate resource identifier '{resource_type}/{resource_id}' in Bundle.")
                else:
                    seen_resource_keys.add(res_key)

                uuid_ref = f"urn:uuid:{resource_id}"
                if uuid_ref in seen_uuid_refs and seen_uuid_refs[uuid_ref] != resource_type:
                    self.errors.append(f"Duplicate resource id '{resource_id}' used across multiple resource types.")
                seen_uuid_refs[uuid_ref] = resource_type

                self.ref_to_type[f"{resource_type}/{resource_id}"] = resource_type
                self.ref_to_type[uuid_ref] = resource_type
                if full_url:
                    self.ref_to_type[full_url] = resource_type

            self._check_no_empty_primitives(resource, f"{resource_type}({resource_id or idx})")
            self.resource_counts[resource_type] = self.resource_counts.get(resource_type, 0) + 1
            resources.append(resource)

        return resources

    def _check_no_empty_primitives(self, obj: Any, path: str) -> None:
        """Enforces HL7 FHIR R4 rule ele-1: no empty strings or empty arrays."""
        if not isinstance(obj, dict):
            return
        for key, val in obj.items():
            child_path = f"{path}.{key}"
            if isinstance(val, str):
                if not val.strip():
                    self.errors.append(f"{child_path} must not be an empty string (FHIR ele-1).")
            elif isinstance(val, list):
                if not val:
                    self.errors.append(f"{child_path} must not be an empty array (FHIR ele-1).")
                    continue
                for i, item in enumerate(val):
                    self._check_no_empty_primitives(item, f"{child_path}[{i}]")
            elif isinstance(val, dict):
                self._check_no_empty_primitives(val, child_path)

    def _validate_status_and_coding(self, owner: str, resource: Dict[str, Any], allowed_statuses: Set[str]) -> None:
        """Checks required status value set and non-empty code.coding array."""
        status = resource.get("status")
        if not status or status not in allowed_statuses:
            self.errors.append(f"{owner} has invalid status '{status}'.")

        code = resource.get("code")
        if not isinstance(code, dict) or not isinstance(code.get("coding"), list) or not code.get("coding"):
            self.errors.append(f"{owner} is missing required 'code.coding'.")

    def _validate_reference(
        self,
        owner_label: str,
        field_name: str,
        ref_obj: Any,
        expected_types: Set[str],
        required: bool = False,
    ) -> None:
        """Validates a single FHIR Reference object safely against null/non-dict values and target types."""
        if ref_obj is None:
            if required:
                self.errors.append(f"{owner_label} is missing required '{field_name}.reference'.")
            return
        if not isinstance(ref_obj, dict):
            self.errors.append(f"{owner_label} '{field_name}' must be a JSON object.")
            return
        ref_str = ref_obj.get("reference")
        if not isinstance(ref_str, str) or not ref_str.strip():
            self.errors.append(f"{owner_label} '{field_name}' is missing 'reference'.")
            return
        actual_type = self.ref_to_type.get(ref_str)
        if actual_type is None:
            self.errors.append(f"{owner_label} {field_name} reference '{ref_str}' could not be resolved.")
        elif actual_type not in expected_types:
            self.errors.append(
                f"{owner_label} {field_name} reference '{ref_str}' targets '{actual_type}', "
                f"expected one of {sorted(expected_types)}."
            )

    def _validate_reference_list(
        self,
        owner_label: str,
        field_name: str,
        ref_list: Any,
        expected_types: Set[str],
    ) -> None:
        """Validates a list of FHIR Reference objects safely."""
        if ref_list is None:
            return
        if not isinstance(ref_list, list):
            self.errors.append(f"{owner_label} '{field_name}' must be a list.")
            return
        for idx, item in enumerate(ref_list):
            self._validate_reference(owner_label, f"{field_name}[{idx}]", item, expected_types, required=True)

    def _validate_patient(self, resource: Dict[str, Any]) -> None:
        patient_id = resource.get("id", "unknown")
        gender = resource.get("gender")
        if gender is not None and gender not in self.ALLOWED_GENDERS:
            self.errors.append(f"Patient ({patient_id}) has invalid gender '{gender}'.")

        birth_date = resource.get("birthDate")
        if birth_date is not None:
            if not isinstance(birth_date, str) or not _FHIR_DATE_RE.fullmatch(birth_date):
                self.errors.append(f"Patient ({patient_id}) has invalid birthDate '{birth_date}'.")
            elif len(birth_date) == 10 and not _is_valid_calendar_date(birth_date):
                self.errors.append(f"Patient ({patient_id}) has impossible calendar birthDate '{birth_date}'.")

        name = resource.get("name")
        if not isinstance(name, list) or not name:
            self.warnings.append(f"Patient ({patient_id}) is missing 'name' element.")

    def _validate_diagnostic_report(self, resource: Dict[str, Any]) -> None:
        owner = f"DiagnosticReport ({resource.get('id', 'unknown')})"
        self._validate_status_and_coding(owner, resource, self.ALLOWED_DIAG_STATUS)

        issued = resource.get("issued")
        if issued is not None:
            if not isinstance(issued, str) or not _FHIR_INSTANT_RE.fullmatch(issued):
                self.errors.append(f"{owner} 'issued' must be a valid FHIR instant (YYYY-MM-DDThh:mm:ssZ), got '{issued}'.")
            elif not _is_valid_calendar_date(issued[:10]):
                self.errors.append(f"{owner} 'issued' contains invalid calendar date '{issued}'.")

        self._validate_reference(owner, "subject", resource.get("subject"), {"Patient", "Group", "Device", "Location"}, required=True)
        self._validate_reference_list(owner, "specimen", resource.get("specimen"), {"Specimen"})
        self._validate_reference_list(owner, "performer", resource.get("performer"), {"Practitioner", "PractitionerRole", "Organization", "CareTeam"})

        result = resource.get("result")
        if result is None:
            self.warnings.append(f"{owner} contains no 'result' observation references.")
        else:
            self._validate_reference_list(owner, "result", result, {"Observation"})

    def _validate_observation(self, resource: Dict[str, Any]) -> None:
        owner = f"Observation ({resource.get('id', 'unknown')})"
        self._validate_status_and_coding(owner, resource, self.ALLOWED_OBS_STATUS)

        self._validate_reference(owner, "subject", resource.get("subject"), {"Patient", "Group", "Device", "Location"}, required=True)
        if "specimen" in resource:
            self._validate_reference(owner, "specimen", resource.get("specimen"), {"Specimen"}, required=True)
        if "performer" in resource:
            self._validate_reference_list(
                owner,
                "performer",
                resource.get("performer"),
                {"Practitioner", "PractitionerRole", "Organization", "CareTeam", "Patient", "RelatedPerson"},
            )

        if not any(field in resource for field in self.OBSERVATION_VALUE_FIELDS):
            self.warnings.append(f"{owner} has no value[x] or component defined.")

    def _validate_specimen(self, resource: Dict[str, Any]) -> None:
        if "subject" in resource:
            self._validate_reference(
                f"Specimen ({resource.get('id', 'unknown')})",
                "subject",
                resource.get("subject"),
                {"Patient", "Group", "Device", "Substance", "Location"},
                required=True,
            )

    def _validate_organization(self, resource: Dict[str, Any]) -> None:
        if not resource.get("name"):
            self.warnings.append(f"Organization ({resource.get('id', 'unknown')}) is missing 'name'.")

    def _validate_practitioner(self, resource: Dict[str, Any]) -> None:
        if not resource.get("name"):
            self.warnings.append(f"Practitioner ({resource.get('id', 'unknown')}) is missing 'name'.")

    def _build_result(self) -> Dict[str, Any]:
        return {
            "is_valid": len(self.errors) == 0,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "resource_counts": dict(self.resource_counts)
        }


def validate_fhir_bundle(bundle: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convenience function to validate an HL7 FHIR R4 Bundle.
    """
    return FHIRValidator(bundle).validate()


def _collect_json_files(input_path: str) -> List[str]:
    """Collects JSON file paths from a file or directory, exiting with an error if invalid."""
    if os.path.isdir(input_path):
        with os.scandir(input_path) as entries:
            return sorted(
                entry.path
                for entry in entries
                if entry.name.lower().endswith(".json") and entry.is_file()
            )
    if os.path.isfile(input_path):
        return [input_path]
    print(f"Input path does not exist: {input_path}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    """CLI entrypoint for validating FHIR R4 JSON bundles."""
    parser = argparse.ArgumentParser(description="Validate FHIR R4 JSON bundles against schema and referential rules.")
    parser.add_argument("-i", "--input", required=True, help="Path to FHIR JSON file or directory containing JSON bundles.")
    args = parser.parse_args()

    files = _collect_json_files(args.input)
    if not files:
        print(f"No JSON files found in {args.input}", file=sys.stderr)
        sys.exit(1)

    all_valid = True
    print(f"Validating {len(files)} FHIR bundle file(s)...\n")

    for file_path in files:
        try:
            with open(file_path, "r", encoding="utf-8-sig") as f:
                bundle = json.load(f)
            result = validate_fhir_bundle(bundle)
            status_str = "VALID" if result["is_valid"] else "INVALID"
            print(f"[{status_str}] {os.path.basename(file_path)}")
            print(f"  Resources: {result['resource_counts']}")
            if result["errors"]:
                print(f"  Errors: {result['errors']}")
                all_valid = False
            if result["warnings"]:
                print(f"  Warnings: {result['warnings']}")
        except Exception as e:
            print(f"[ERROR] {os.path.basename(file_path)}: {e}")
            all_valid = False
        print()

    if not all_valid:
        sys.exit(1)
    print("All FHIR bundles passed validation successfully.")
