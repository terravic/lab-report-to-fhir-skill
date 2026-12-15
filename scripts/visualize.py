"""
CLI script to extract and generate the interactive, report-specific Web UI Dashboard for a lab report.
Usage:
    python3 scripts/visualize.py reports/synthetic_cancer_lab_report.pdf
    python3 scripts/visualize.py output/synthetic_colorectal_ctdna_fhir.json
    python3 scripts/visualize.py --no-open
"""

from pathlib import Path
import sys

# Ensure repository root is in python path regardless of current working directory
REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from src.visualizer import main

if __name__ == "__main__":
    main()
