"""Runner script to validate generated FHIR JSON bundles."""
from pathlib import Path
import sys

# Ensure repository root is in python path regardless of current working directory
REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from src.fhir_validator import main

if __name__ == "__main__":
    main()
