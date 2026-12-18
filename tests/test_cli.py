"""Integration tests for CLI execution and wrapper scripts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import pytest
import src.cli as cli
from src.cli import process_single_file, process_directory

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = REPO_ROOT / "reports"
OUTPUT_DIR = REPO_ROOT / "output"


def test_cli_process_single_file_non_mutating(tmp_path, monkeypatch):
    """Running process_single_file without view=True must not create or mutate CWD ui/ files."""
    work_cwd = tmp_path / "cwd"
    work_cwd.mkdir()
    monkeypatch.chdir(work_cwd)

    out_json = tmp_path / "output_bundle.json"
    bundle = process_single_file(
        str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf"),
        str(out_json),
        validate=True,
    )

    assert out_json.exists()
    assert not (work_cwd / "ui").exists()
    assert not (work_cwd / "skills").exists()
    assert bundle["resourceType"] == "Bundle"

    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["resourceType"] == "Bundle"
    assert len(data["entry"]) > 0


def test_cli_process_directory_non_mutating(tmp_path, monkeypatch):
    work_cwd = tmp_path / "cwd"
    work_cwd.mkdir()
    monkeypatch.chdir(work_cwd)

    out_dir = tmp_path / "out"
    summary = process_directory(str(REPORTS_DIR), str(out_dir), validate=True)
    assert len(summary) == 5
    assert all(s["status"] == "SUCCESS" for s in summary)
    json_files = sorted(os.listdir(out_dir))
    assert len(json_files) == 5
    assert all(jf.endswith(".json") for jf in json_files)
    assert not (work_cwd / "ui").exists()
    assert not (work_cwd / "skills").exists()


def test_cli_fails_closed_on_validation_error(tmp_path, monkeypatch):
    out_json = tmp_path / "should_not_exist.json"
    monkeypatch.setattr(
        cli,
        "validate_fhir_bundle",
        lambda b: {"is_valid": False, "errors": ["Simulated validation failure"], "warnings": [], "resource_counts": {}},
    )

    with pytest.raises(ValueError, match="FHIR validation failed"):
        process_single_file(str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf"), str(out_json), validate=True)
    assert not out_json.exists()

    monkeypatch.setattr(
        sys,
        "argv",
        ["cli", "-i", str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf"), "-o", str(out_json)],
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code != 0
    assert not out_json.exists()


def test_cli_batch_exits_nonzero_on_corrupt_or_empty_dir(tmp_path, monkeypatch):
    # Empty directory -> exit non-zero
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    monkeypatch.setattr(sys, "argv", ["cli", "-i", str(empty_dir), "-o", str(tmp_path / "out_empty")])
    with pytest.raises(SystemExit) as exc_empty:
        cli.main()
    assert exc_empty.value.code != 0

    # Directory containing corrupt PDF -> exit non-zero
    bad_dir = tmp_path / "corrupt"
    bad_dir.mkdir()
    (bad_dir / "bad.pdf").write_bytes(b"NOT A PDF")
    monkeypatch.setattr(sys, "argv", ["cli", "-i", str(bad_dir), "-o", str(tmp_path / "out_bad")])
    with pytest.raises(SystemExit) as exc_bad:
        cli.main()
    assert exc_bad.value.code != 0


def test_cli_handles_glob_metacharacters_and_uppercase_pdf(tmp_path):
    bracket_dir = tmp_path / "reports[1]"
    bracket_dir.mkdir()
    shutil.copy2(REPORTS_DIR / "synthetic_cancer_lab_report.pdf", bracket_dir / "UPPER_REPORT.PDF")

    out_dir = tmp_path / "out"
    summary = process_directory(str(bracket_dir), str(out_dir), validate=True)
    assert len(summary) == 1
    assert summary[0]["status"] == "SUCCESS"


@pytest.mark.parametrize("script_rel", [
    "scripts/convert.py",
    "scripts/validate.py",
    "scripts/visualize.py",
    "scripts/generate_reports.py",
    "skills/lab-report-to-fhir/scripts/convert.py",
    "skills/lab-report-to-fhir/scripts/validate.py",
    "skills/lab-report-to-fhir/scripts/visualize.py",
])
def test_wrapper_scripts_run_from_non_root_cwd(tmp_path, script_rel):
    """Every wrapper script must resolve REPO_ROOT via __file__ and run cleanly outside repo root."""
    script_path = REPO_ROOT / script_rel
    assert script_path.is_file(), f"Missing wrapper script: {script_path}"
    if script_rel.endswith("generate_reports.py"):
        out_dir = tmp_path / "gen_reports"
        cmd = [sys.executable, str(script_path), str(out_dir)]
    else:
        cmd = [sys.executable, str(script_path), "--help"]
    proc = subprocess.run(cmd, cwd=str(tmp_path), capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"{script_rel} failed from {tmp_path}: {proc.stderr}"


def test_validate_script_handles_brackets_and_utf8_bom(tmp_path):
    bracket_dir = tmp_path / "dir[1]"
    bracket_dir.mkdir()
    src_json = (OUTPUT_DIR / "synthetic_cancer_lab_report_fhir.json").read_text(encoding="utf-8")
    (bracket_dir / "BOM_VALID.JSON").write_text(src_json, encoding="utf-8-sig")

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/validate.py"), "-i", str(bracket_dir)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "[VALID] BOM_VALID.JSON" in proc.stdout


def test_visualize_script_rejects_non_fhir_json(tmp_path):
    bad_json = tmp_path / "not_fhir.json"
    bad_json.write_text("[1, 2, 3]", encoding="utf-8")
    out_html = tmp_path / "viewer.html"

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/visualize.py"), str(bad_json), "-o", str(out_html), "--no-open"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert not out_html.exists()


def test_validate_and_visualize_reject_nan_json_and_dir_output(tmp_path):
    nan_json = tmp_path / "nan_bundle.json"
    nan_json.write_text(
        '{"resourceType":"Bundle","type":"collection","entry":[{"resource":{"resourceType":"Observation","id":"o1","valueQuantity":{"value":NaN}}}]}',
        encoding="utf-8",
    )
    val_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/validate.py"), "-i", str(nan_json)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert val_proc.returncode != 0
    assert "Non-standard JSON constant" in val_proc.stdout

    out_html = tmp_path / "nan_viewer.html"
    vis_nan = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/visualize.py"), str(nan_json), "-o", str(out_html), "--no-open"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert vis_nan.returncode != 0
    assert "Traceback" not in vis_nan.stderr
    assert not out_html.exists()

    out_dir = tmp_path / "existing_dir"
    out_dir.mkdir()
    vis_dir = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts/visualize.py"),
            str(OUTPUT_DIR / "synthetic_cancer_lab_report_fhir.json"),
            "-o",
            str(out_dir),
            "--no-open",
        ],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert vis_dir.returncode != 0
    assert "Traceback" not in vis_dir.stderr
    assert "Error:" in vis_dir.stderr
