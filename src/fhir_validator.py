"""
FHIR R4 Validator Module.
Validates structural integrity, required fields, coding systems, and referential integrity of FHIR R4 Bundles.
"""

from datetime import datetime
import re
from typing import Dict, Any, List, Set, Tuple, Optional

_FHIR_INSTANT_RE = re.compile(
    r'^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])'
    r'T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$'
)
_FHIR_DATE_RE = re.compile(r'^\d{4}(?:-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?)?$')


class FHIRValidator:
    """
    Validates HL7 FHIR R4 Bundles and clinical diagnostic resources.
    """

    ALLOWED_GENDERS = {"male", "female", "other", "unknown"}
    ALLOWED_DIAG_STATUS = {"registered", "partial", "preliminary", "final", "amended", "corrected", "appended", "cancelled", "entered-in-error", "unknown"}
    ALLOWED_OBS_STATUS = {"registered", "preliminary", "final", "amended", "corrected", "cancelled", "entered-in-error", "unknown"}
    ALLOWED_BUNDLE_TYPES = {"document", "message", "transaction", "transaction-response", "batch", "batch-response", "history", "searchset", "collection"}
    ALLOWED_REQUEST_METHODS = {"GET", "HEAD", "POST", "PUT", "DELETE", "PATCH"}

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

        # 1. Top level bundle validation
        if not isinstance(self.bundle, dict):
            self.errors.append("Bundle root must be a JSON object.")
            return self._build_result()

        if self.bundle.get("resourceType") != "Bundle":
            self.errors.append(f"Expected resourceType 'Bundle', got '{self.bundle.get('resourceType')}'.")

        b_type = self.bundle.get("type")
        if not isinstance(b_type, str) or b_type not in self.ALLOWED_BUNDLE_TYPES:
            self.errors.append(f"Invalid or missing Bundle type: '{b_type}'. Allowed types: {sorted(self.ALLOWED_BUNDLE_TYPES)}.")

        entries = self.bundle.get("entry")
        if not isinstance(entries, list) or len(entries) == 0:
            self.errors.append("Bundle must contain a non-empty 'entry' list.")
            return self._build_result()

        # 2. Collect resources, enforce bdl-3 request parity, and detect duplicate IDs/fullUrls
        resources: List[Dict[str, Any]] = []
        seen_full_urls: Set[str] = set()
        seen_resource_keys: Set[Tuple[str, str]] = set()
        seen_uuid_refs: Dict[str, str] = {}

        for idx, entry in enumerate(entries):
            if not isinstance(entry, dict):
                self.errors.append(f"Entry [{idx}] is not a valid JSON object.")
                continue

            # FHIR R4 bdl-3: request is required for transaction/batch, forbidden for collection
            req = entry.get("request")
            if b_type in {"transaction", "batch"}:
                if not isinstance(req, dict):
                    self.errors.append(f"Entry [{idx}] in '{b_type}' Bundle is missing required 'request' object (FHIR bdl-3).")
                else:
                    method = req.get("method")
                    url = req.get("url")
                    if method not in self.ALLOWED_REQUEST_METHODS:
                        self.errors.append(f"Entry [{idx}] request has invalid HTTP method '{method}'.")
                    if not isinstance(url, str) or not url.strip():
                        self.errors.append(f"Entry [{idx}] request is missing non-empty 'url'.")
            elif b_type == "collection" and "request" in entry:
                self.errors.append(f"Entry [{idx}] in 'collection' Bundle must not contain 'request' (FHIR bdl-3).")

            full_url = entry.get("fullUrl")
            if full_url is not None:
                if not isinstance(full_url, str) or not full_url.strip():
                    self.errors.append(f"Entry [{idx}] has invalid empty 'fullUrl'.")
                    full_url = None
                elif full_url in seen_full_urls:
                    self.errors.append(f"Duplicate Bundle entry fullUrl '{full_url}'.")
                else:
                    seen_full_urls.add(full_url)

            res = entry.get("resource")
            if not isinstance(res, dict):
                self.errors.append(f"Entry [{idx}] is missing a valid 'resource' object.")
                continue

            r_type = res.get("resourceType")
            r_id = res.get("id")

            if not isinstance(r_type, str) or not r_type.strip():
                self.errors.append(f"Entry [{idx}] resource is missing 'resourceType'.")
                continue

            if not isinstance(r_id, str) or not r_id.strip():
                self.errors.append(f"Entry [{idx}] ({r_type}) resource is missing 'id'.")
            else:
                res_key = (r_type, r_id)
                if res_key in seen_resource_keys:
                    self.errors.append(f"Duplicate resource identifier '{r_type}/{r_id}' in Bundle.")
                else:
                    seen_resource_keys.add(res_key)

                uuid_ref = f"urn:uuid:{r_id}"
                if uuid_ref in seen_uuid_refs and seen_uuid_refs[uuid_ref] != r_type:
                    self.errors.append(f"Duplicate resource id '{r_id}' used across multiple resource types.")
                seen_uuid_refs[uuid_ref] = r_type

                self.ref_to_type[f"{r_type}/{r_id}"] = r_type
                self.ref_to_type[uuid_ref] = r_type
                if full_url:
                    self.ref_to_type[full_url] = r_type

            self._check_no_empty_primitives(res, f"{r_type}({r_id or idx})")
            self.resource_counts[r_type] = self.resource_counts.get(r_type, 0) + 1
            resources.append(res)

        # 3. Validate specific resources
        has_patient = False
        has_diagnostic_report = False

        for res in resources:
            r_type = res.get("resourceType")
            if r_type == "Patient":
                has_patient = True
                self._validate_patient(res)
            elif r_type == "DiagnosticReport":
                has_diagnostic_report = True
                self._validate_diagnostic_report(res)
            elif r_type == "Observation":
                self._validate_observation(res)
            elif r_type == "Specimen":
                self._validate_specimen(res)
            elif r_type == "Organization":
                self._validate_organization(res)
            elif r_type == "Practitioner":
                self._validate_practitioner(res)

        if not has_patient:
            self.errors.append("Bundle is missing required 'Patient' resource.")
        if not has_diagnostic_report:
            self.errors.append("Bundle is missing required 'DiagnosticReport' resource.")

        return self._build_result()

    def _check_no_empty_primitives(self, obj: Any, path: str) -> None:
        """Enforces HL7 FHIR R4 rule ele-1: no empty strings or empty arrays."""
        if isinstance(obj, dict):
            for key, val in obj.items():
                child_path = f"{path}.{key}"
                if isinstance(val, str):
                    if not val.strip():
                        self.errors.append(f"{child_path} must not be an empty string (FHIR ele-1).")
                elif isinstance(val, list):
                    if len(val) == 0:
                        self.errors.append(f"{child_path} must not be an empty array (FHIR ele-1).")
                    else:
                        for i, item in enumerate(val):
                            self._check_no_empty_primitives(item, f"{child_path}[{i}]")
                elif isinstance(val, dict):
                    self._check_no_empty_primitives(val, child_path)

    def _resolve_reference(self, ref_str: Optional[str], expected_types: Optional[Set[str]] = None) -> bool:
        """Checks if a reference resolves to an existing resource of an allowed type in the bundle."""
        if not isinstance(ref_str, str) or not ref_str:
            return False
        actual_type = self.ref_to_type.get(ref_str)
        if actual_type is None:
            return False
        if expected_types is not None and actual_type not in expected_types:
            return False
        return True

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

    def _validate_patient(self, res: Dict[str, Any]):
        p_id = res.get("id", "unknown")
        gender = res.get("gender")
        if gender is not None and gender not in self.ALLOWED_GENDERS:
            self.errors.append(f"Patient ({p_id}) has invalid gender '{gender}'.")

        birth_date = res.get("birthDate")
        if birth_date is not None:
            if not isinstance(birth_date, str) or not _FHIR_DATE_RE.fullmatch(birth_date):
                self.errors.append(f"Patient ({p_id}) has invalid birthDate '{birth_date}'.")
            elif len(birth_date) == 10:
                try:
                    datetime.strptime(birth_date, "%Y-%m-%d")
                except ValueError:
                    self.errors.append(f"Patient ({p_id}) has impossible calendar birthDate '{birth_date}'.")
        
        name = res.get("name")
        if not name or not isinstance(name, list) or len(name) == 0:
            self.warnings.append(f"Patient ({p_id}) is missing 'name' element.")

    def _validate_diagnostic_report(self, res: Dict[str, Any]):
        r_id = res.get("id", "unknown")
        owner = f"DiagnosticReport ({r_id})"
        status = res.get("status")
        if not status or status not in self.ALLOWED_DIAG_STATUS:
            self.errors.append(f"{owner} has invalid status '{status}'.")

        code = res.get("code")
        if not isinstance(code, dict) or not isinstance(code.get("coding"), list) or not code.get("coding"):
            self.errors.append(f"{owner} is missing required 'code.coding'.")

        issued = res.get("issued")
        if issued is not None:
            if not isinstance(issued, str) or not _FHIR_INSTANT_RE.fullmatch(issued):
                self.errors.append(f"{owner} 'issued' must be a valid FHIR instant (YYYY-MM-DDThh:mm:ssZ), got '{issued}'.")
            else:
                try:
                    datetime.strptime(issued[:10], "%Y-%m-%d")
                except ValueError:
                    self.errors.append(f"{owner} 'issued' contains invalid calendar date '{issued}'.")

        self._validate_reference(owner, "subject", res.get("subject"), {"Patient", "Group", "Device", "Location"}, required=True)
        self._validate_reference_list(owner, "specimen", res.get("specimen"), {"Specimen"})
        self._validate_reference_list(owner, "performer", res.get("performer"), {"Practitioner", "PractitionerRole", "Organization", "CareTeam"})

        if "result" not in res or res.get("result") is None:
            self.warnings.append(f"{owner} contains no 'result' observation references.")
        else:
            self._validate_reference_list(owner, "result", res.get("result"), {"Observation"})

    def _validate_observation(self, res: Dict[str, Any]):
        o_id = res.get("id", "unknown")
        owner = f"Observation ({o_id})"
        status = res.get("status")
        if not status or status not in self.ALLOWED_OBS_STATUS:
            self.errors.append(f"{owner} has invalid status '{status}'.")

        code = res.get("code")
        if not isinstance(code, dict) or not isinstance(code.get("coding"), list) or not code.get("coding"):
            self.errors.append(f"{owner} is missing required 'code.coding'.")

        self._validate_reference(owner, "subject", res.get("subject"), {"Patient", "Group", "Device", "Location"}, required=True)
        if "specimen" in res:
            self._validate_reference(owner, "specimen", res.get("specimen"), {"Specimen"}, required=True)
        if "performer" in res:
            self._validate_reference_list(
                owner,
                "performer",
                res.get("performer"),
                {"Practitioner", "PractitionerRole", "Organization", "CareTeam", "Patient", "RelatedPerson"},
            )

        has_val = any([
            "valueQuantity" in res,
            "valueString" in res,
            "valueCodeableConcept" in res,
            "valueBoolean" in res,
            "valueInteger" in res,
            "component" in res,
            "dataAbsentReason" in res
        ])
        if not has_val:
            self.warnings.append(f"{owner} has no value[x] or component defined.")

    def _validate_specimen(self, res: Dict[str, Any]):
        s_id = res.get("id", "unknown")
        owner = f"Specimen ({s_id})"
        if "subject" in res:
            self._validate_reference(
                owner,
                "subject",
                res.get("subject"),
                {"Patient", "Group", "Device", "Substance", "Location"},
                required=True,
            )

    def _validate_organization(self, res: Dict[str, Any]):
        o_id = res.get("id", "unknown")
        if not res.get("name"):
            self.warnings.append(f"Organization ({o_id}) is missing 'name'.")

    def _validate_practitioner(self, res: Dict[str, Any]):
        p_id = res.get("id", "unknown")
        if not res.get("name"):
            self.warnings.append(f"Practitioner ({p_id}) is missing 'name'.")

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
    validator = FHIRValidator(bundle)
    return validator.validate()
