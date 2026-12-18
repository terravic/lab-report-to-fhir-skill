"""
Command Line Interface for Lab Report to FHIR Conversion.
Converts single or batch PDF lab reports into HL7 FHIR R4 JSON bundles.
"""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from src.parser import parse_lab_report_file
from src.fhir_builder import FHIRBundleBuilder, convert_parsed_data_to_fhir
from src.fhir_validator import validate_fhir_bundle
from src.visualizer import (
    DEFAULT_VIEWER_PATH,
    generate_html_dashboard,
    open_in_browser,
    sync_default_viewer_mirror,
)

DEFAULT_OUTPUT_DIR = "output"
STATUS_SUCCESS = "SUCCESS"
STATUS_FAILED = "FAILED"


def _default_output_path(pdf_path: str, output_dir: str) -> str:
    """Builds the default `<slug>_fhir.json` output path under `output_dir`."""
    slug = Path(pdf_path).stem.lower().replace(" ", "_")
    return str(Path(output_dir) / f"{slug}_fhir.json")


def _atomic_write_text(dest: Path, content: str) -> None:
    """Atomically writes UTF-8 text via a closed sibling temp file (Windows-safe)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=dest.parent,
            prefix=f".{dest.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            f.write(content)
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _launch_dashboard(bundle: Dict[str, Any], label: Optional[str] = None) -> None:
    """Generates the default Web UI dashboard, syncs the skill mirror if present, and opens it."""
    html_path = generate_html_dashboard(bundle=bundle, output_html_path=DEFAULT_VIEWER_PATH)
    sync_default_viewer_mirror(html_path)
    suffix = f" for {label}" if label else ""
    print(f"Generated Web UI dashboard{suffix} at: {html_path}")
    open_in_browser(html_path)


def process_single_file(
    pdf_path: str,
    output_path: Optional[str] = None,
    bundle_type: str = "transaction",
    validate: bool = True,
    compact: bool = False,
    view: bool = False,
) -> Dict[str, Any]:
    """Processes a single PDF lab report and writes FHIR JSON output."""
    if not Path(pdf_path).is_file():
        raise FileNotFoundError(f"Input file not found: {pdf_path}")
    if output_path and Path(output_path).is_dir():
        raise IsADirectoryError(f"Output path is an existing directory: {output_path}")

    print(f"Processing: {pdf_path}")
    parsed = parse_lab_report_file(pdf_path)
    bundle = convert_parsed_data_to_fhir(parsed, bundle_type=bundle_type)

    if validate:
        val_result = validate_fhir_bundle(bundle)
        if not val_result["is_valid"]:
            print(f"Validation Error for {pdf_path}: {val_result['errors']}", file=sys.stderr)
            raise ValueError(f"FHIR validation failed for {pdf_path}: {val_result['errors']}")
        print(f"Validated OK: {val_result['resource_counts']}")

    if output_path:
        out_p = Path(output_path)
        serialized = (
            json.dumps(bundle, separators=(',', ':'), allow_nan=False)
            if compact
            else json.dumps(bundle, indent=2, allow_nan=False)
        )
        _atomic_write_text(out_p, serialized)
        print(f"Saved FHIR Bundle to: {output_path}")

    if view:
        _launch_dashboard(bundle)

    return bundle


def process_directory(
    input_dir: str,
    output_dir: str,
    bundle_type: str = "transaction",
    validate: bool = True,
    compact: bool = False,
    view: bool = False,
) -> List[Dict[str, Any]]:
    """Processes all PDF files in a directory and returns per-file status records."""
    if not Path(input_dir).is_dir():
        raise NotADirectoryError(f"Input directory not found: {input_dir}")

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    with os.scandir(input_dir) as entries:
        pdf_files = sorted(
            entry.path
            for entry in entries
            if entry.name.lower().endswith(".pdf") and entry.is_file()
        )

    if not pdf_files:
        print(f"No PDF files found in {input_dir}", file=sys.stderr)
        return []

    print(f"Found {len(pdf_files)} PDF file(s) in {input_dir}")
    summary: List[Dict[str, Any]] = []
    first_view_target: Optional[Tuple[str, Dict[str, Any]]] = None

    for pdf in pdf_files:
        out_file = _default_output_path(pdf, output_dir)
        try:
            bundle = process_single_file(
                pdf,
                out_file,
                bundle_type=bundle_type,
                validate=validate,
                compact=compact,
                view=False,
            )
            summary.append({"file": pdf, "status": STATUS_SUCCESS, "output": out_file, "entries": len(bundle.get("entry", []))})
            if view and first_view_target is None:
                first_view_target = (pdf, bundle)
        except Exception as e:
            print(f"Failed processing {pdf}: {e}", file=sys.stderr)
            summary.append({"file": pdf, "status": STATUS_FAILED, "error": str(e)})

    print("\n--- Batch Processing Summary ---")
    for item in summary:
        src_name = Path(item["file"]).name
        if item["status"] == STATUS_SUCCESS:
            print(f"  [SUCCESS] {src_name} -> {Path(item['output']).name} ({item['entries']} resources)")
        else:
            print(f"  [FAILED]  {src_name}: {item['error']}")

    if first_view_target is not None:
        first_pdf, first_bundle = first_view_target
        _launch_dashboard(first_bundle, label=Path(first_pdf).name)

    return summary


def main():
    parser = argparse.ArgumentParser(
        description="Convert unstructured laboratory report PDFs into standard HL7 FHIR R4 JSON bundles."
    )
    parser.add_argument("-i", "--input", required=True, help="Path to input PDF file or directory containing PDF reports.")
    parser.add_argument("-o", "--output", help="Path to output JSON file or output directory.")
    parser.add_argument(
        "-t",
        "--type",
        choices=FHIRBundleBuilder.SUPPORTED_BUNDLE_TYPES,
        default="transaction",
        help="FHIR Bundle type (default: transaction).",
    )
    parser.add_argument("--no-validate", action="store_true", help="Disable schema and referential validation.")
    parser.add_argument("--compact", action="store_true", help="Output compact minified JSON instead of indented JSON.")
    parser.add_argument("--view", "--ui", action="store_true", help="Launch interactive Web UI dashboard in web browser after conversion.")

    args = parser.parse_args()

    try:
        if Path(args.input).is_dir():
            out_dir = args.output or DEFAULT_OUTPUT_DIR
            summary = process_directory(
                args.input,
                out_dir,
                bundle_type=args.type,
                validate=not args.no_validate,
                compact=args.compact,
                view=args.view,
            )
            if not summary or any(item["status"] != STATUS_SUCCESS for item in summary):
                sys.exit(1)
        else:
            out_path = args.output or _default_output_path(args.input, DEFAULT_OUTPUT_DIR)
            process_single_file(
                args.input,
                out_path,
                bundle_type=args.type,
                validate=not args.no_validate,
                compact=args.compact,
                view=args.view,
            )
    except (OSError, ValueError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
