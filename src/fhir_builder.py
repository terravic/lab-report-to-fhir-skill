"""
FHIR Builder Module.
Constructs valid HL7 FHIR R4 JSON resources and Bundles from structured laboratory data.
"""

import html
import math
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

LOINC_SYSTEM = "http://loinc.org"
SNOMED_SYSTEM = "http://snomed.info/sct"
UCUM_SYSTEM = "http://unitsofmeasure.org"
LOCAL_CODE_SYSTEM = "http://example.org/fhir/CodeSystem/local-lab-codes"
INTERPRETATION_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
OBS_CATEGORY_SYSTEM = "http://terminology.hl7.org/CodeSystem/observation-category"
DIAG_CATEGORY_SYSTEM = "http://terminology.hl7.org/CodeSystem/v2-0074"
MRN_TYPE_SYSTEM = "http://terminology.hl7.org/CodeSystem/v2-0203"
MRN_SID_SYSTEM = "http://example.org/fhir/sid/mrn"
SPECIMEN_SID_SYSTEM = "http://example.org/fhir/sid/specimen-id"
REPORT_ACCESSION_SYSTEM = "http://example.org/fhir/sid/report-accession"
US_NPI_SYSTEM = "http://hl7.org/fhir/sid/us-npi"
CLIA_OID = "urn:oid:2.16.840.1.113883.4.7"
CAP_OID = "urn:oid:2.16.840.1.113883.4.3.38"

_FHIR_INSTANT_RE = re.compile(
    r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$'
)
_ISO_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_LOINC_CODE_RE = re.compile(r'^\d+-\d$')
_NUM_PAT = r'(\d+(?:,\d{3})*(?:\.\d+)?)(?!\.\d)'
_NUM_RE = re.compile(_NUM_PAT)
_RANGE_RE = re.compile(rf'{_NUM_PAT}\s*-\s*{_NUM_PAT}')
_LESS_RE = re.compile(rf'<[=\s]*{_NUM_PAT}')
_GREATER_RE = re.compile(rf'>[=\s]*{_NUM_PAT}')

_PANEL_LOINC_RULES: Tuple[Tuple[Tuple[str, ...], str, str], ...] = (
    (("liquid biopsy", "ctdna", "colorectal", "sept9"), "94078-3", "Circulating tumor DNA methylation and somatic mutation analysis panel"),
    (("hereditary", "brca", "genetic test", "germline", "ngs"), "79207-7", "Hereditary cancer predisposition panel Next generation sequencing"),
    (("prostate", "phi", "psa"), "72305-6", "Prostate Health Index and PSA sub-fractions panel"),
    (("cancer signal", "early detection", "mced"), "94076-7", "Cancer signal methylation analysis in cell-free DNA panel"),
)

_SPECIMEN_SNOMED_RULES: Tuple[Tuple[Tuple[str, ...], str, str], ...] = (
    (("plasma", "cfdna"), "119361006", "Plasma specimen"),
    (("serum",), "119364003", "Serum specimen"),
    (("whole blood", "blood"), "119297000", "Blood specimen"),
    (("tissue", "biopsy"), "119376003", "Tissue specimen"),
)


def generate_uuid() -> str:
    """Generates a UUIDv4 string."""
    return str(uuid.uuid4())


def get_current_iso_timestamp() -> str:
    """Returns current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _narrative(inner_html: str) -> Dict[str, str]:
    """Wraps XHTML content in a standard FHIR Narrative object."""
    return {
        "status": "generated",
        "div": f'<div xmlns="http://www.w3.org/1999/xhtml">{inner_html}</div>',
    }


def _uuid_ref(resource_uuid: str) -> Dict[str, str]:
    """Builds a FHIR urn:uuid Reference object."""
    return {"reference": f"urn:uuid:{resource_uuid}"}


def _to_fhir_instant(raw_date: Optional[str], fallback_iso: Optional[str] = None) -> str:
    """Converts a validated ISO date or instant string into a valid HL7 FHIR R4 instant."""
    fallback = fallback_iso or get_current_iso_timestamp()
    if not raw_date or not isinstance(raw_date, str):
        return fallback
    s = raw_date.strip()
    if _FHIR_INSTANT_RE.fullmatch(s):
        try:
            date.fromisoformat(s[:10])
            return s
        except ValueError:
            return fallback
    if _ISO_DATE_RE.fullmatch(s):
        try:
            date.fromisoformat(s)
            return f"{s}T00:00:00Z"
        except ValueError:
            return fallback
    return fallback


def _parse_finite_float(raw_num: str) -> Optional[float]:
    """Parses a comma-formatted numeric token into a finite float, or None."""
    try:
        val = float(raw_num.replace(",", ""))
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def _make_bound(num_val: float, unit_str: str) -> Dict[str, Any]:
    bound: Dict[str, Any] = {"value": num_val}
    if unit_str:
        bound["unit"] = unit_str
    return bound


def _build_reference_range(raw_range: Any, unit_str: str) -> Optional[List[Dict[str, Any]]]:
    """Builds a FHIR referenceRange entry with parsed numeric low/high bounds when present."""
    if not raw_range:
        return None
    ref_text = str(raw_range).strip()
    if not ref_text:
        return None

    ref_obj: Dict[str, Any] = {"text": ref_text}
    range_match = _RANGE_RE.search(ref_text)
    if range_match:
        low_v = _parse_finite_float(range_match.group(1))
        high_v = _parse_finite_float(range_match.group(2))
        if low_v is not None:
            ref_obj["low"] = _make_bound(low_v, unit_str)
        if high_v is not None:
            ref_obj["high"] = _make_bound(high_v, unit_str)
    elif (less_match := _LESS_RE.search(ref_text)):
        high_v = _parse_finite_float(less_match.group(1))
        if high_v is not None:
            ref_obj["high"] = _make_bound(high_v, unit_str)
    elif (greater_match := _GREATER_RE.search(ref_text)):
        low_v = _parse_finite_float(greater_match.group(1))
        if low_v is not None:
            ref_obj["low"] = _make_bound(low_v, unit_str)

    return [ref_obj]


def _build_observation_components(comp_data: Any) -> List[Dict[str, Any]]:
    """Builds FHIR Observation.component entries from a flat key/value mapping."""
    if not comp_data:
        return []
    components: List[Dict[str, Any]] = []
    for comp_k, comp_v in comp_data.items():
        comp_str = str(comp_v).strip() if comp_v is not None else ""
        if comp_str:
            components.append({
                "code": {"text": comp_k.replace('_', ' ').title()},
                "valueString": comp_str,
            })
    return components


def _parse_volume_quantity(raw_volume: Any) -> Optional[Dict[str, Any]]:
    """Parses specimen volume string into a UCUM mL Quantity dict, or None."""
    if not raw_volume:
        return None
    vol_match = _NUM_RE.search(str(raw_volume))
    if not vol_match:
        return None
    vol_val = _parse_finite_float(vol_match.group(1))
    if vol_val is None:
        return None
    return {
        "value": vol_val,
        "unit": "mL",
        "system": UCUM_SYSTEM,
        "code": "mL",
    }


def map_panel_loinc(report_title: str) -> Dict[str, str]:
    """Maps a report title to standard LOINC coding."""
    title_lower = report_title.lower() if report_title else ""
    for keywords, code, display in _PANEL_LOINC_RULES:
        if any(k in title_lower for k in keywords):
            return {"code": code, "display": display, "system": LOINC_SYSTEM}
    return {"code": "11502-2", "display": "Laboratory report", "system": LOINC_SYSTEM}


def map_specimen_snomed(specimen_type: str) -> Dict[str, str]:
    """Maps specimen type text to standard SNOMED CT coding."""
    type_lower = specimen_type.lower() if specimen_type else ""
    for keywords, code, display in _SPECIMEN_SNOMED_RULES:
        if any(k in type_lower for k in keywords):
            return {"code": code, "display": display, "system": SNOMED_SYSTEM}
    return {"code": "123038009", "display": "Specimen", "system": SNOMED_SYSTEM}


class FHIRBundleBuilder:
    """
    Constructs HL7 FHIR R4 Bundle containing Patient, Practitioner, Organization,
    Specimen, Observation(s), and DiagnosticReport resources.
    """

    SUPPORTED_BUNDLE_TYPES = {"transaction", "collection", "batch"}

    def __init__(self, parsed_data: Dict[str, Any], bundle_type: str = "transaction"):
        if bundle_type not in self.SUPPORTED_BUNDLE_TYPES:
            raise ValueError(
                f"Unsupported bundle_type '{bundle_type}'. Expected one of: {sorted(self.SUPPORTED_BUNDLE_TYPES)}."
            )
        self.data = parsed_data
        self.bundle_type = bundle_type
        self._now_iso = get_current_iso_timestamp()

        # Per-bundle UUIDs for cross-resource urn:uuid references
        self.patient_uuid = generate_uuid()
        self.practitioner_uuid = generate_uuid()
        self.org_uuid = generate_uuid()
        self.specimen_uuid = generate_uuid()
        self.report_uuid = generate_uuid()

    def _effective_date(self) -> str:
        spec_info = self.data.get("specimen", {})
        return spec_info.get("collection_date") or spec_info.get("report_date") or self._now_iso

    def build_patient(self) -> Dict[str, Any]:
        """Builds FHIR R4 Patient resource."""
        patient_info = self.data.get("patient", {})
        name_str = (patient_info.get("name") or "").strip() or "Unknown Patient"

        name_parts = name_str.split()
        if len(name_parts) > 1:
            family_name = name_parts[-1]
            given_names = name_parts[:-1]
        else:
            family_name = name_str
            given_names = []

        name_entry: Dict[str, Any] = {
            "use": "official",
            "text": name_str,
            "family": family_name,
        }
        if given_names:
            name_entry["given"] = given_names

        patient_resource: Dict[str, Any] = {
            "resourceType": "Patient",
            "id": self.patient_uuid,
            "text": _narrative(f"<p><b>Patient:</b> {html.escape(str(name_str))}</p>"),
            "identifier": [
                {
                    "use": "usual",
                    "type": {
                        "coding": [
                            {
                                "system": MRN_TYPE_SYSTEM,
                                "code": "MR",
                                "display": "Medical Record Number",
                            }
                        ]
                    },
                    "system": MRN_SID_SYSTEM,
                    "value": patient_info.get("patient_id") or f"MRN-{self.patient_uuid[:8]}",
                }
            ],
            "active": True,
            "name": [name_entry],
            "gender": patient_info.get("gender") or "unknown",
        }

        if patient_info.get("dob"):
            patient_resource["birthDate"] = patient_info["dob"]

        return patient_resource

    def build_practitioner(self) -> Optional[Dict[str, Any]]:
        """Builds FHIR R4 Practitioner resource."""
        provider_info = self.data.get("provider", {})
        provider_name = provider_info.get("name")
        npi = provider_info.get("npi")

        if not provider_name and not npi:
            return None

        name_str = provider_name or "Ordering Physician"
        practitioner_resource: Dict[str, Any] = {
            "resourceType": "Practitioner",
            "id": self.practitioner_uuid,
            "text": _narrative(f"<p><b>Practitioner:</b> {html.escape(str(name_str))}</p>"),
            "active": True,
            "name": [{"use": "official", "text": name_str}],
        }

        if npi:
            practitioner_resource["identifier"] = [{"system": US_NPI_SYSTEM, "value": npi}]

        return practitioner_resource

    def build_organization(self) -> Dict[str, Any]:
        """Builds FHIR R4 Organization (Performing Laboratory) resource."""
        facility_info = self.data.get("facility", {})
        facility_name = facility_info.get("name") or "Clinical Reference Diagnostics Laboratory"
        clia_id = facility_info.get("clia_id") or "00D1234567"

        org_resource: Dict[str, Any] = {
            "resourceType": "Organization",
            "id": self.org_uuid,
            "text": _narrative(f"<p><b>Laboratory:</b> {html.escape(str(facility_name))}</p>"),
            "active": True,
            "name": facility_name,
            "identifier": [{"system": CLIA_OID, "value": clia_id}],
        }

        if facility_info.get("cap_number"):
            org_resource["identifier"].append({
                "system": CAP_OID,
                "value": facility_info["cap_number"],
            })

        if facility_info.get("address"):
            org_resource["address"] = [{"use": "work", "text": facility_info["address"]}]

        return org_resource

    def build_specimen(self) -> Dict[str, Any]:
        """Builds FHIR R4 Specimen resource."""
        spec_info = self.data.get("specimen", {})
        specimen_id = spec_info.get("specimen_id") or f"SPEC-{self.specimen_uuid[:8]}"
        spec_type = spec_info.get("specimen_type") or "Blood / Plasma"
        snomed_coding = map_specimen_snomed(spec_type)

        specimen_resource: Dict[str, Any] = {
            "resourceType": "Specimen",
            "id": self.specimen_uuid,
            "text": _narrative(
                f"<p><b>Specimen ID:</b> {html.escape(str(specimen_id))} ({html.escape(str(spec_type))})</p>"
            ),
            "identifier": [{"system": SPECIMEN_SID_SYSTEM, "value": specimen_id}],
            "status": "available",
            "type": {"coding": [snomed_coding], "text": spec_type},
            "subject": _uuid_ref(self.patient_uuid),
        }

        collection_date = spec_info.get("collection_date")
        if collection_date:
            coll_obj: Dict[str, Any] = {"collectedDateTime": collection_date}
            volume_qty = _parse_volume_quantity(spec_info.get("volume"))
            if volume_qty is not None:
                coll_obj["quantity"] = volume_qty
            specimen_resource["collection"] = coll_obj

        if spec_info.get("received_date"):
            specimen_resource["receivedTime"] = spec_info["received_date"]

        if spec_info.get("collection_tube"):
            specimen_resource["container"] = [{"type": {"text": spec_info["collection_tube"]}}]

        return specimen_resource

    def _build_single_observation(self, item: Dict[str, Any], effective_date: str) -> Dict[str, Any]:
        """Builds one FHIR R4 Observation resource from a parsed observation dict."""
        obs_uuid = generate_uuid()
        code = str(item.get("code") or "LOCAL").strip() or "LOCAL"
        code_system = item.get("code_system") or (
            LOINC_SYSTEM if _LOINC_CODE_RE.fullmatch(code) else LOCAL_CODE_SYSTEM
        )
        display = item.get("display") or item.get("test_name") or "Laboratory Observation"
        test_name = item.get("test_name") or display
        val = item.get("value")
        val_type = item.get("value_type", "string")
        unit_str = (item.get("unit") or "").strip()

        obs_resource: Dict[str, Any] = {
            "resourceType": "Observation",
            "id": obs_uuid,
            "text": _narrative(f"<p><b>{html.escape(str(test_name))}:</b> {html.escape(str(val))}</p>"),
            "status": "final",
            "category": [
                {
                    "coding": [
                        {
                            "system": OBS_CATEGORY_SYSTEM,
                            "code": "laboratory",
                            "display": "Laboratory",
                        }
                    ]
                }
            ],
            "code": {
                "coding": [{"system": code_system, "code": code, "display": display}],
                "text": test_name,
            },
            "subject": _uuid_ref(self.patient_uuid),
            "effectiveDateTime": effective_date,
            "performer": [_uuid_ref(self.org_uuid)],
            "specimen": _uuid_ref(self.specimen_uuid),
        }

        # Guard against bool (subclass of int) and non-finite floats
        if (
            val_type == "quantity"
            and isinstance(val, (int, float))
            and not isinstance(val, bool)
            and math.isfinite(val)
        ):
            value_quantity: Dict[str, Any] = {"value": float(val)}
            if unit_str:
                value_quantity.update({"unit": unit_str, "system": UCUM_SYSTEM, "code": unit_str})
            obs_resource["valueQuantity"] = value_quantity
        else:
            val_str = str(val).strip() if val is not None else ""
            obs_resource["valueString"] = val_str or "N/A"

        components = _build_observation_components(item.get("component"))
        if components:
            obs_resource["component"] = components

        ref_range = _build_reference_range(item.get("reference_range"), unit_str)
        if ref_range:
            obs_resource["referenceRange"] = ref_range

        interp_code = item.get("interpretation")
        if interp_code:
            interp_display = item.get("interpretation_display") or ("Abnormal" if interp_code == "A" else "Normal")
            obs_resource["interpretation"] = [
                {
                    "coding": [
                        {
                            "system": INTERPRETATION_SYSTEM,
                            "code": interp_code,
                            "display": interp_display,
                        }
                    ]
                }
            ]

        return obs_resource

    def build_observations(self) -> List[Dict[str, Any]]:
        """Builds a list of FHIR R4 Observation resources."""
        effective_date = self._effective_date()
        return [
            self._build_single_observation(item, effective_date)
            for item in self.data.get("observations", [])
        ]

    def build_diagnostic_report(
        self,
        observation_resources: List[Dict[str, Any]],
        practitioner_resource: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Builds FHIR R4 DiagnosticReport resource linking all observations and metadata."""
        report_title = self.data.get("report_title") or "Laboratory Diagnostic Report"
        panel_coding = map_panel_loinc(report_title)

        spec_info = self.data.get("specimen", {})
        facility_info = self.data.get("facility", {})
        effective_date = self._effective_date()
        issued_date = _to_fhir_instant(spec_info.get("report_date"), fallback_iso=self._now_iso)

        summary_result = self.data.get("summary_result", {})
        conclusion_text = summary_result.get("conclusion") or summary_result.get("result_text") or "Diagnostic report complete."

        narrative_notes = []
        if self.data.get("clinical_interpretation"):
            narrative_notes.append(f"Clinical Interpretation: {self.data['clinical_interpretation']}")
        if self.data.get("clinical_recommendations"):
            recs_text = "\n".join(f"- {r}" for r in self.data["clinical_recommendations"])
            narrative_notes.append(f"Recommended Next Steps:\n{recs_text}")
        if self.data.get("methodology"):
            narrative_notes.append(f"Methodology: {self.data['methodology']}")
        if self.data.get("limitations"):
            narrative_notes.append(f"Limitations: {self.data['limitations']}")
        if facility_info.get("lab_director"):
            narrative_notes.append(
                f"Laboratory Director Authorization: {facility_info['lab_director']} | "
                f"{facility_info.get('electronic_signature', 'Electronically Signed')} | "
                f"CLIA ID: {facility_info.get('clia_id', 'N/A')}"
            )

        full_conclusion = conclusion_text
        if narrative_notes:
            full_conclusion += "\n\n" + "\n\n".join(narrative_notes)

        performers = []
        if practitioner_resource:
            performers.append(_uuid_ref(practitioner_resource["id"]))
        performers.append(_uuid_ref(self.org_uuid))

        diag_report: Dict[str, Any] = {
            "resourceType": "DiagnosticReport",
            "id": self.report_uuid,
            "text": _narrative(
                f"<h2>{html.escape(str(report_title))}</h2>"
                f"<p><b>Conclusion:</b> {html.escape(str(conclusion_text))}</p>"
            ),
            "identifier": [
                {
                    "system": REPORT_ACCESSION_SYSTEM,
                    "value": spec_info.get("specimen_id") or f"REP-{self.report_uuid[:8]}",
                }
            ],
            "status": "final",
            "category": [
                {
                    "coding": [
                        {
                            "system": DIAG_CATEGORY_SYSTEM,
                            "code": "LAB",
                            "display": "Laboratory",
                        }
                    ]
                }
            ],
            "code": {"coding": [panel_coding], "text": report_title},
            "subject": _uuid_ref(self.patient_uuid),
            "effectiveDateTime": effective_date,
            "issued": issued_date,
            "performer": performers,
            "specimen": [_uuid_ref(self.specimen_uuid)],
            "conclusion": full_conclusion,
        }

        if observation_resources:
            diag_report["result"] = [_uuid_ref(obs["id"]) for obs in observation_resources]

        return diag_report

    def build_bundle(self) -> Dict[str, Any]:
        """
        Builds and returns the complete HL7 FHIR R4 Bundle containing all linked resources.
        """
        patient = self.build_patient()
        practitioner = self.build_practitioner()
        org = self.build_organization()
        specimen = self.build_specimen()
        observations = self.build_observations()
        diag_report = self.build_diagnostic_report(observations, practitioner)

        all_resources: List[Dict[str, Any]] = [patient]
        if practitioner:
            all_resources.append(practitioner)
        all_resources.extend([org, specimen, *observations, diag_report])

        include_request = self.bundle_type in {"transaction", "batch"}
        entries = []
        for resource in all_resources:
            entry_obj: Dict[str, Any] = {
                "fullUrl": f"urn:uuid:{resource['id']}",
                "resource": resource,
            }
            if include_request:
                entry_obj["request"] = {"method": "POST", "url": resource["resourceType"]}
            entries.append(entry_obj)

        return {
            "resourceType": "Bundle",
            "id": generate_uuid(),
            "type": self.bundle_type,
            "timestamp": self._now_iso,
            "entry": entries,
        }


def convert_parsed_data_to_fhir(parsed_data: Dict[str, Any], bundle_type: str = "transaction") -> Dict[str, Any]:
    """
    Converts parsed lab data dictionary into an HL7 FHIR R4 Bundle.
    """
    builder = FHIRBundleBuilder(parsed_data, bundle_type=bundle_type)
    return builder.build_bundle()
