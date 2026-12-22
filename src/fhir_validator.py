"""
FHIR R4 Validator Module.
Validates structural integrity, required fields, coding systems, and referential integrity of FHIR R4 Bundles.
"""

import argparse
from collections import Counter
from datetime import date
import json
import math
import os
import re
import sys
from typing import AbstractSet, Any, Dict, Iterator, List, Optional, Set, Tuple, Union

_FHIR_INSTANT_RE = re.compile(
    r'^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])'
    r'T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$'
)
_FHIR_DATE_RE = re.compile(r'^\d{4}(?:-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?)?$')


def reject_json_constant(token: str) -> Any:
    """Rejects non-RFC-8259 JSON numeric constants (NaN, Infinity, -Infinity)."""
    raise ValueError(f"Non-standard JSON constant '{token}' is not allowed.")


def _is_valid_calendar_date(ymd: str) -> bool:
    """Returns True if `ymd` is a real YYYY-MM-DD calendar date."""
    try:
        date.fromisoformat(ymd)
        return True
    except ValueError:
        return False


def is_valid_fhir_instant(value: str) -> bool:
    """Returns True if `value` is a valid HL7 FHIR R4 instant with a real calendar date."""
    return bool(_FHIR_INSTANT_RE.fullmatch(value)) and _is_valid_calendar_date(value[:10])


class FHIRValidator:
    """
    Validates HL7 FHIR R4 Bundles and clinical diagnostic resources.
    """

    ALLOWED_GENDERS = frozenset({"male", "female", "other", "unknown"})
    ALLOWED_DIAG_STATUS = frozenset({"registered", "partial", "preliminary", "final", "amended", "corrected", "appended", "cancelled", "entered-in-error", "unknown"})
    ALLOWED_OBS_STATUS = frozenset({"registered", "preliminary", "final", "amended", "corrected", "cancelled", "entered-in-error", "unknown"})
    ALLOWED_BUNDLE_TYPES = frozenset({"document", "message", "transaction", "transaction-response", "batch", "batch-response", "history", "searchset", "collection"})
    ALLOWED_REQUEST_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "DELETE", "PATCH"})
    _TRANSACTION_BATCH_TYPES = frozenset({"transaction", "batch"})
    _SUBJECT_REF_TYPES = frozenset({"Patient", "Group", "Device", "Location"})
    _SPECIMEN_REF_TYPES = frozenset({"Specimen"})
    _OBS_RESULT_TYPES = frozenset({"Observation"})
    _DIAG_PERFORMER_TYPES = frozenset({"Practitioner", "PractitionerRole", "Organization", "CareTeam"})
    _OBS_PERFORMER_TYPES = frozenset({"Practitioner", "PractitionerRole", "Organization", "CareTeam", "Patient", "RelatedPerson"})
    _SPECIMEN_SUBJECT_TYPES = frozenset({"Patient", "Group", "Device", "Substance", "Location"})
    MAX_ELE1_ERRORS = 100
    MAX_ERROR_PATH_LEN = 512
    MAX_ERROR_SEGMENT_LEN = 128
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
        self.resource_counts: Counter[str] = Counter()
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

        timestamp = self.bundle.get("timestamp")
        if timestamp is not None:
            if not isinstance(timestamp, str) or not is_valid_fhir_instant(timestamp):
                self.errors.append(
                    f"Bundle 'timestamp' must be a valid FHIR instant (YYYY-MM-DDThh:mm:ssZ), got '{timestamp}'."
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
        if isinstance(bundle_type, str) and bundle_type in self._TRANSACTION_BATCH_TYPES:
            req = entry.get("request")
            if not isinstance(req, dict):
                self.errors.append(f"Entry [{idx}] in '{bundle_type}' Bundle is missing required 'request' object (FHIR bdl-3).")
                return
            method = req.get("method")
            url = req.get("url")
            if not isinstance(method, str) or method not in self.ALLOWED_REQUEST_METHODS:
                self.errors.append(f"Entry [{idx}] request has invalid HTTP method '{method}'.")
            if not isinstance(url, str) or not url.strip():
                self.errors.append(f"Entry [{idx}] request is missing non-empty 'url'.")
        elif bundle_type == "collection" and "request" in entry:
            self.errors.append(f"Entry [{idx}] in 'collection' Bundle must not contain 'request' (FHIR bdl-3).")

    def _validate_entry_full_url(self, idx: int, full_url: Any, seen_full_urls: Set[str]) -> Optional[str]:
        if full_url is None:
            return None
        if not isinstance(full_url, str) or not full_url.strip():
            self.errors.append(f"Entry [{idx}] has invalid empty 'fullUrl'.")
            return None
        if full_url in seen_full_urls:
            self.errors.append(f"Duplicate Bundle entry fullUrl '{full_url}'.")
        else:
            seen_full_urls.add(full_url)
        return full_url

    def _index_resource_refs(
        self,
        idx: int,
        resource_type: str,
        resource_id: Any,
        full_url: Optional[str],
        seen_resource_keys: Set[Tuple[str, str]],
        seen_uuid_refs: Dict[str, str],
    ) -> None:
        if not isinstance(resource_id, str) or not resource_id.strip():
            self.errors.append(f"Entry [{idx}] ({resource_type}) resource is missing 'id'.")
            return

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
            full_url = self._validate_entry_full_url(idx, entry.get("fullUrl"), seen_full_urls)

            resource = entry.get("resource")
            if not isinstance(resource, dict):
                self.errors.append(f"Entry [{idx}] is missing a valid 'resource' object.")
                continue

            resource_type = resource.get("resourceType")
            if not isinstance(resource_type, str) or not resource_type.strip():
                self.errors.append(f"Entry [{idx}] resource is missing 'resourceType'.")
                continue

            resource_id = resource.get("id")
            self._index_resource_refs(idx, resource_type, resource_id, full_url, seen_resource_keys, seen_uuid_refs)
            self._check_no_empty_primitives(resource, f"{resource_type}({resource_id or idx})")
            self.resource_counts[resource_type] += 1
            resources.append(resource)

        return resources

    def _check_no_empty_primitives(self, obj: Union[Dict[str, Any], List[Any]], path: str) -> None:
        """Enforces HL7 FHIR R4 rule ele-1 (no empty strings/arrays/objects) and finite JSON numbers."""
        active_ids: Set[int] = set()
        visited_ids: Set[int] = set()
        path_parts: List[Tuple[bool, Union[int, str]]] = []
        frames: List[Tuple[int, bool, Iterator[Tuple[Union[int, str], Any]]]] = []
        recorded_errors = 0
        root_prefix = (
            path
            if len(path) <= self.MAX_ERROR_SEGMENT_LEN
            else f"{path[:self.MAX_ERROR_SEGMENT_LEN - 3]}..."
        )

        def _format_segment(seg_is_list: bool, seg_key: Union[int, str], max_seg: int) -> str:
            if seg_is_list:
                return f"[{seg_key}]"
            key_str = str(seg_key)
            if len(key_str) > max_seg:
                key_str = f"{key_str[:max_seg - 3]}..."
            return f".{key_str}"

        def _format_path(
            leaf_is_list: Optional[bool] = None,
            leaf_key: Union[int, str, None] = None,
        ) -> str:
            budget = self.MAX_ERROR_PATH_LEN - len(root_prefix)
            tail_parts: List[str] = []
            tail_len = 0
            truncated = False
            seg_cap = min(self.MAX_ERROR_SEGMENT_LEN, max(16, budget - 4))

            if leaf_is_list is not None and leaf_key is not None:
                leaf_seg = _format_segment(leaf_is_list, leaf_key, seg_cap)
                tail_parts.append(leaf_seg)
                tail_len += len(leaf_seg)

            for idx in range(len(path_parts) - 1, -1, -1):
                seg_is_list, seg_key = path_parts[idx]
                seg = _format_segment(seg_is_list, seg_key, seg_cap)
                ellipsis_reserve = 3 if idx > 0 else 0
                if tail_len + len(seg) + ellipsis_reserve > budget:
                    truncated = True
                    break
                tail_parts.append(seg)
                tail_len += len(seg)

            tail = "".join(reversed(tail_parts))
            return f"{root_prefix}...{tail}" if truncated else f"{root_prefix}{tail}"

        def _record_error(
            suffix: str,
            leaf_is_list: Optional[bool] = None,
            leaf_key: Union[int, str, None] = None,
        ) -> bool:
            nonlocal recorded_errors
            if recorded_errors >= self.MAX_ELE1_ERRORS:
                self.errors.append(
                    f"{root_prefix} exceeded maximum ele-1 error limit ({self.MAX_ELE1_ERRORS}); remaining errors omitted."
                )
                return True
            self.errors.append(f"{_format_path(leaf_is_list, leaf_key)} {suffix}")
            recorded_errors += 1
            return False

        def _enter(
            container: Union[Dict[str, Any], List[Any]],
            edge: Optional[Tuple[bool, Union[int, str]]],
        ) -> bool:
            cid = id(container)
            edge_is_list = edge[0] if edge is not None else None
            edge_key = edge[1] if edge is not None else None
            if cid in active_ids:
                return _record_error("contains a circular reference.", edge_is_list, edge_key)
            if cid in visited_ids:
                return False
            if isinstance(container, list):
                if not container:
                    visited_ids.add(cid)
                    return _record_error("must not be an empty array (FHIR ele-1).", edge_is_list, edge_key)
                iterator: Iterator[Tuple[Union[int, str], Any]] = enumerate(container)
                is_list = True
            else:
                if not container:
                    visited_ids.add(cid)
                    return _record_error("must not be an empty object (FHIR ele-1).", edge_is_list, edge_key)
                iterator = iter(container.items())
                is_list = False

            active_ids.add(cid)
            if edge is not None:
                path_parts.append(edge)
            frames.append((cid, is_list, iterator))
            return False

        if _enter(obj, None):
            return
        while frames:
            cid, is_list, iterator = frames[-1]
            try:
                key, val = next(iterator)
            except StopIteration:
                frames.pop()
                active_ids.remove(cid)
                visited_ids.add(cid)
                if path_parts:
                    path_parts.pop()
                continue

            if isinstance(val, str):
                if not val.strip():
                    if _record_error("must not be an empty string (FHIR ele-1).", is_list, key):
                        return
            elif isinstance(val, float):
                if not math.isfinite(val):
                    if _record_error(f"must be a finite JSON number, got '{val}'.", is_list, key):
                        return
            elif isinstance(val, (dict, list)):
                if _enter(val, (is_list, key)):
                    return

    def _validate_status_and_coding(self, owner: str, resource: Dict[str, Any], allowed_statuses: AbstractSet[str]) -> None:
        """Checks required status value set and non-empty code.coding array."""
        status = resource.get("status")
        if not isinstance(status, str) or status not in allowed_statuses:
            self.errors.append(f"{owner} has invalid status '{status}'.")

        code = resource.get("code")
        if not isinstance(code, dict) or not isinstance(code.get("coding"), list) or not code.get("coding"):
            self.errors.append(f"{owner} is missing required 'code.coding'.")

    def _validate_reference(
        self,
        owner_label: str,
        field_name: str,
        ref_obj: Any,
        expected_types: AbstractSet[str],
        *,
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
        expected_types: AbstractSet[str],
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
        if gender is not None and (not isinstance(gender, str) or gender not in self.ALLOWED_GENDERS):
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

        self._validate_reference(owner, "subject", resource.get("subject"), self._SUBJECT_REF_TYPES, required=True)
        self._validate_reference_list(owner, "specimen", resource.get("specimen"), self._SPECIMEN_REF_TYPES)
        self._validate_reference_list(owner, "performer", resource.get("performer"), self._DIAG_PERFORMER_TYPES)

        result = resource.get("result")
        if result is None:
            self.warnings.append(f"{owner} contains no 'result' observation references.")
        else:
            self._validate_reference_list(owner, "result", result, self._OBS_RESULT_TYPES)

    def _validate_observation(self, resource: Dict[str, Any]) -> None:
        owner = f"Observation ({resource.get('id', 'unknown')})"
        self._validate_status_and_coding(owner, resource, self.ALLOWED_OBS_STATUS)

        self._validate_reference(owner, "subject", resource.get("subject"), self._SUBJECT_REF_TYPES, required=True)
        if "specimen" in resource:
            self._validate_reference(owner, "specimen", resource.get("specimen"), self._SPECIMEN_REF_TYPES, required=True)
        self._validate_reference_list(owner, "performer", resource.get("performer"), self._OBS_PERFORMER_TYPES)

        if not any(field in resource for field in self.OBSERVATION_VALUE_FIELDS):
            self.warnings.append(f"{owner} has no value[x] or component defined.")

    def _validate_specimen(self, resource: Dict[str, Any]) -> None:
        if "subject" in resource:
            self._validate_reference(
                f"Specimen ({resource.get('id', 'unknown')})",
                "subject",
                resource.get("subject"),
                self._SPECIMEN_SUBJECT_TYPES,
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


def _validate_json_file(file_path: str) -> bool:
    """Validates one FHIR bundle JSON file, prints its report, and returns True if valid."""
    base_name = os.path.basename(file_path)
    try:
        with open(file_path, "r", encoding="utf-8-sig") as f:
            bundle = json.load(f, parse_constant=reject_json_constant)
        result = validate_fhir_bundle(bundle)
        status_str = "VALID" if result["is_valid"] else "INVALID"
        print(f"[{status_str}] {base_name}")
        print(f"  Resources: {result['resource_counts']}")
        if result["errors"]:
            print(f"  Errors: {result['errors']}")
        if result["warnings"]:
            print(f"  Warnings: {result['warnings']}")
        return result["is_valid"]
    except Exception as e:
        print(f"[ERROR] {base_name}: {e}")
        return False
    finally:
        print()


def main() -> None:
    """CLI entrypoint for validating FHIR R4 JSON bundles."""
    parser = argparse.ArgumentParser(description="Validate FHIR R4 JSON bundles against schema and referential rules.")
    parser.add_argument("-i", "--input", required=True, help="Path to FHIR JSON file or directory containing JSON bundles.")
    args = parser.parse_args()

    files = _collect_json_files(args.input)
    if not files:
        print(f"No JSON files found in {args.input}", file=sys.stderr)
        sys.exit(1)

    print(f"Validating {len(files)} FHIR bundle file(s)...\n")
    # Evaluate every file before deciding exit status so batch output is complete
    results = [_validate_json_file(file_path) for file_path in files]
    if not all(results):
        sys.exit(1)
    print("All FHIR bundles passed validation successfully.")
