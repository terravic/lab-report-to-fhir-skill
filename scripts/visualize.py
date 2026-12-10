"""
CLI script to extract and generate the interactive, report-specific Web UI Dashboard for a lab report.
Usage:
    python3 scripts/visualize.py reports/synthetic_cancer_lab_report.pdf
    python3 scripts/visualize.py output/synthetic_colorectal_ctdna_fhir.json
    python3 scripts/visualize.py --no-open
"""

import os
from pathlib import Path
import sys
import json
import argparse

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from src.visualizer import generate_html_dashboard, open_in_browser
from src.parser import parse_lab_report_file
from src.fhir_builder import convert_parsed_data_to_fhir


def main():
    parser = argparse.ArgumentParser(description="Generate report-specific Web UI Dashboard from a lab report PDF or FHIR JSON.")
    parser.add_argument("input_file", nargs="?", default="reports/synthetic_cancer_lab_report.pdf", help="Path to input lab report PDF or FHIR JSON file (default: reports/synthetic_cancer_lab_report.pdf).")
    parser.add_argument("-o", "--output", default="ui/fhir_viewer.html", help="Path to output HTML dashboard (default: ui/fhir_viewer.html).")
    parser.add_argument("--no-open", action="store_true", help="Generate HTML without launching web browser.")

    args = parser.parse_args()

    if not os.path.isfile(args.input_file):
        print(f"Error: Input file '{args.input_file}' does not exist.", file=sys.stderr)
        sys.exit(1)

    ext = os.path.splitext(args.input_file)[1].lower()
    if ext == ".json":
        try:
            with open(args.input_file, "r", encoding="utf-8-sig") as f:
                bundle = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(f"Error reading JSON '{args.input_file}': {e}", file=sys.stderr)
            sys.exit(1)
        if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle" or not isinstance(bundle.get("entry"), list):
            print(f"Error: '{args.input_file}' is not a valid FHIR Bundle JSON object.", file=sys.stderr)
            sys.exit(1)
        print(f"Loaded FHIR JSON bundle from: {args.input_file}")
    elif ext == ".pdf":
        try:
            print(f"Extracting clinical data from: {args.input_file}")
            parsed_data = parse_lab_report_file(args.input_file)
            bundle = convert_parsed_data_to_fhir(parsed_data)
            print(f"Converted {args.input_file} into FHIR Bundle ({len(bundle.get('entry', []))} resources).")
        except (OSError, ValueError, RuntimeError) as e:
            print(f"Error converting PDF '{args.input_file}': {e}", file=sys.stderr)
            sys.exit(1)
    else:
        print(f"Error: Unsupported file format '{ext}'. Expected .json or .pdf.", file=sys.stderr)
        sys.exit(1)

    html_path = generate_html_dashboard(bundle=bundle, output_html_path=args.output)
    print(f"Generated report-specific Web UI dashboard at: {html_path}")

    # Also sync to skills directory if targeting the default viewer path
    if os.path.normpath(args.output) == os.path.normpath("ui/fhir_viewer.html") and os.path.isdir("skills/lab-report-to-fhir"):
        skills_ui_path = os.path.join("skills", "lab-report-to-fhir", "ui", "fhir_viewer.html")
        generate_html_dashboard(bundle=bundle, output_html_path=skills_ui_path)

    if not args.no_open:
        print("Opening in default web browser...")
        open_in_browser(html_path)


if __name__ == "__main__":
    main()
