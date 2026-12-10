"""Unit tests for Report-Specific Web UI HTML Dashboard Generator."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import webbrowser
import pytest

from src.visualizer import generate_html_dashboard, open_in_browser
from src.parser import parse_lab_report_file
from src.fhir_builder import convert_parsed_data_to_fhir

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = REPO_ROOT / "reports"
OUTPUT_DIR = REPO_ROOT / "output"


def test_generate_report_specific_web_ui_cancer_report():
    parsed = parse_lab_report_file(str(REPORTS_DIR / "synthetic_cancer_lab_report.pdf"))
    bundle = convert_parsed_data_to_fhir(parsed)

    with tempfile.TemporaryDirectory() as tmpdir:
        out_html = os.path.join(tmpdir, "cancer_report_dashboard.html")
        res_path = generate_html_dashboard(bundle=bundle, output_html_path=out_html)

        assert os.path.exists(res_path)
        with open(res_path, "r", encoding="utf-8") as f:
            content = f.read()

        assert "<!DOCTYPE html>" in content
        assert "HL7 FHIR Clinical Diagnostic Report" in content
        assert "Jane Q. Sample" in content
        assert "Cancer Signal Status" in content
        assert 'id="clinical-dashboard"' in content
        assert 'id="fhir-inspector"' in content
        assert 'id="biomarkers-list"' in content
        assert 'id="recommendations-list"' in content
        assert 'id="btn-theme-toggle"' in content
        assert 'id="biomarker-search"' in content
        assert 'id="file-input"' in content
        assert "synthetic-banner" not in content

        assert 'id="sample-select"' not in content
        assert 'id="preset-selector"' not in content
        assert 'SAMPLE_PRESETS' not in content
        assert 'switchSample' not in content


def test_generate_report_specific_web_ui_colorectal_report():
    parsed = parse_lab_report_file(str(REPORTS_DIR / "synthetic_colorectal_ctdna.pdf"))
    bundle = convert_parsed_data_to_fhir(parsed)

    with tempfile.TemporaryDirectory() as tmpdir:
        out_html = os.path.join(tmpdir, "colorectal_report_dashboard.html")
        res_path = generate_html_dashboard(bundle=bundle, output_html_path=out_html)

        assert os.path.exists(res_path)
        with open(res_path, "r", encoding="utf-8") as f:
            content = f.read()

        assert "Harold K. Sample" in content
        assert "SEPT9" in content
        assert "KRAS" in content
        assert "Jane Q. Sample" not in content
        assert "Brenda S. Sample" not in content
        assert 'id="sample-select"' not in content


def test_generate_report_specific_web_ui_prostate_report():
    parsed = parse_lab_report_file(str(REPORTS_DIR / "synthetic_prostate_phi_panel.pdf"))
    bundle = convert_parsed_data_to_fhir(parsed)

    with tempfile.TemporaryDirectory() as tmpdir:
        out_html = os.path.join(tmpdir, "prostate_report_dashboard.html")
        res_path = generate_html_dashboard(bundle=bundle, output_html_path=out_html)

        assert os.path.exists(res_path)
        with open(res_path, "r", encoding="utf-8") as f:
            content = f.read()

        assert "Arthur B. Sample" in content
        assert "Total PSA" in content
        assert "Prostate Health Index" in content
        assert 'class="gauge-bar-track"' in content
        assert "Jane Q. Sample" not in content
        assert 'id="sample-select"' not in content


def test_visualizer_escapes_script_breakout_in_embedded_json(tmp_path):
    xss_payload = "</script><script>alert('XSS')</script>&\u2028\u2029"
    bundle = {
        "resourceType": "Bundle",
        "id": "xss-bundle",
        "type": "collection",
        "entry": [
            {
                "fullUrl": "urn:uuid:p1",
                "resource": {
                    "resourceType": "Patient",
                    "id": "p1",
                    "name": [{"text": xss_payload}],
                },
            }
        ],
    }
    out_html = tmp_path / "xss.html"
    generate_html_dashboard(bundle, str(out_html))
    html_text = out_html.read_text(encoding="utf-8")
    assert "</script><script>alert('XSS')</script>" not in html_text
    assert "\\u003c/script\\u003e\\u003cscript\\u003e" in html_text
    assert "\\u2028" in html_text
    assert "\\u2029" in html_text


def test_open_in_browser_passes_file_uri(tmp_path, monkeypatch):
    html_file = tmp_path / "report #1.html"
    html_file.write_text("<html></html>", encoding="utf-8")
    captured = []
    monkeypatch.setattr(webbrowser, "open", lambda url: captured.append(url) or True)
    assert open_in_browser(str(html_file)) is True
    assert len(captured) == 1
    assert captured[0].startswith("file://")
    assert "%20%231.html" in captured[0]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js required for embedded dashboard JS tests")
def test_visualizer_js_security_clinical_safety_and_edge_cases(tmp_path):
    """Runs the actual embedded dashboard JS in Node.js to verify XSS, clinical safety, storage, gauge, and upload fixes."""
    prostate_bundle = json.loads((OUTPUT_DIR / "synthetic_prostate_phi_panel_fhir.json").read_text(encoding="utf-8"))
    all_bundles = json.loads((OUTPUT_DIR / "all_sample_bundles.json").read_text(encoding="utf-8"))

    out_html = tmp_path / "dash.html"
    generate_html_dashboard(prostate_bundle, str(out_html))
    html_text = out_html.read_text(encoding="utf-8")
    script_m = re.search(r"<script>([\s\S]*?)</script>", html_text)
    assert script_m is not None
    script_src = script_m.group(1)

    harness = r"""
const vm = require('vm');
const fs = require('fs');
const scriptSrc = fs.readFileSync(process.argv[2], 'utf8');
const allBundles = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));

function makeEl(tag, id) {
  const attrs = {};
  const classes = new Set();
  return {
    tagName: tag || 'div',
    id: id || '',
    className: '',
    textContent: '',
    _innerHTML: '',
    get innerHTML() { return this._innerHTML; },
    set innerHTML(v) { this._innerHTML = String(v); if (v === '') this.children = []; },
    value: '',
    style: {},
    children: [],
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, f) => (f ? classes.add(c) : classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => { attrs[k] = String(v); },
    getAttribute: (k) => (k in attrs ? attrs[k] : null),
    appendChild: function(child) { this.children.push(child); return child; },
    removeChild: function(child) { this.children = this.children.filter(c => c !== child); },
  };
}

const byId = {};
const getEl = (id) => { if (!byId[id]) byId[id] = makeEl('div', id); return byId[id]; };
const ctx = {
  console,
  setTimeout: () => 0,
  localStorage: {
    getItem: () => { throw new Error('SecurityError'); },
    setItem: () => { throw new Error('SecurityError'); },
  },
  window: { addEventListener: () => {}, matchMedia: () => ({ matches: false }) },
  document: {
    readyState: 'complete',
    documentElement: makeEl('html'),
    body: makeEl('body'),
    getElementById: getEl,
    createElement: (tag) => makeEl(tag),
    querySelectorAll: (sel) => sel === '.biomarker-row' ? getEl('biomarkers-list').children : [],
    addEventListener: () => {},
  },
  FileReader: class {
    readAsText(file) { this.onload({ target: { result: file._content } }); }
  },
};
vm.createContext(ctx);
vm.runInContext(scriptSrc, ctx);

// 1. Strict localStorage SecurityError must NOT prevent initial dashboard render
if (!getEl('patient-name').textContent.includes('Arthur B. Sample')) {
  throw new Error('Dashboard failed to render when localStorage threw SecurityError');
}

// 2. Flagged filter must include Low (L) observations (% Free PSA in prostate panel)
const freePsaRow = getEl('biomarkers-list').children.find(r => (r.getAttribute('data-search-text') || '').includes('% free psa'));
if (!freePsaRow || freePsaRow.getAttribute('data-is-flagged') !== 'true') {
  throw new Error('Low (L) observation % Free PSA must have data-is-flagged=true');
}

// 3. Negative BRCA1 report must NOT show red Abnormal banner or fabricate RRSO surgery recommendation
const negBrcaBundle = {
  resourceType: 'Bundle',
  type: 'collection',
  entry: [
    { fullUrl: 'urn:uuid:p1', resource: { resourceType: 'Patient', id: 'p1', name: [{ text: 'Neg Patient' }] } },
    {
      fullUrl: 'urn:uuid:dr1',
      resource: {
        resourceType: 'DiagnosticReport',
        id: 'dr1',
        status: 'final',
        code: { text: 'BRCA1 Panel', coding: [{ code: '79207-7' }] },
        subject: { reference: 'urn:uuid:p1' },
        conclusion: 'No pathogenic variant detected in BRCA1.'
      }
    }
  ]
};
ctx.renderDashboard(negBrcaBundle);
if (getEl('diagnostic-banner').className !== 'result-banner status-normal') {
  throw new Error('Negative BRCA1 triggered wrong banner: ' + getEl('diagnostic-banner').className);
}
const recTexts = getEl('recommendations-list').children.map(c => c.textContent + c.innerHTML).join(' ');
if (/salpingo-oophorectomy|RRSO/i.test(recTexts)) {
  throw new Error('Fabricated RRSO recommendation appeared on negative BRCA1 report');
}

// 4. XSS innerHTML sinks + zero high gauge + empty valueQuantity
const xssAndGaugeBundle = {
  resourceType: 'Bundle',
  type: 'collection',
  entry: [
    { fullUrl: 'urn:uuid:p2', resource: { resourceType: 'Patient', id: 'p2', name: [{ text: 'Pat' }] } },
    {
      fullUrl: 'urn:uuid:org2',
      resource: {
        resourceType: 'Organization',
        id: 'org2',
        name: 'Lab',
        identifier: [{ value: '<img src=x onerror=alert(1)>' }],
        address: [{ text: '<svg onload=alert(2)>' }]
      }
    },
    {
      fullUrl: 'urn:uuid:obs-zero',
      resource: {
        resourceType: 'Observation',
        id: 'obs-zero',
        status: 'final',
        code: { text: '<img src=x onerror=alert(3)>', coding: [{ code: '<b>1</b>' }] },
        subject: { reference: 'urn:uuid:p2' },
        valueQuantity: { value: 0, unit: '<script>' },
        referenceRange: [{ high: { value: 0 }, text: '<0.05%' }]
      }
    },
    {
      fullUrl: 'urn:uuid:obs-empty-vq',
      resource: {
        resourceType: 'Observation',
        id: 'obs-empty-vq',
        status: 'final',
        code: { text: 'EmptyVQ', coding: [{ code: 'LOCAL' }] },
        subject: { reference: 'urn:uuid:p2' },
        valueQuantity: {}
      }
    },
    {
      fullUrl: 'urn:uuid:dr2',
      resource: {
        resourceType: 'DiagnosticReport',
        id: 'dr2',
        status: 'final',
        code: { text: 'Panel', coding: [{ code: '11502-2' }] },
        subject: { reference: 'urn:uuid:p2' },
        performer: [{ reference: 'urn:uuid:org2' }],
        result: [{ reference: 'urn:uuid:obs-zero' }, { reference: 'urn:uuid:obs-empty-vq' }],
        conclusion: 'Normal.\n\nRecommended Next Steps:\n- Follow up <img src=x onerror=alert(4)> with clinician'
      }
    }
  ]
};
ctx.renderDashboard(xssAndGaugeBundle);
const orgHtml = getEl('org-details').innerHTML;
const rowsHtml = getEl('biomarkers-list').children.map(c => c.innerHTML).join('\n');
const recsHtml = getEl('recommendations-list').children.map(c => c.innerHTML).join('\n');
if (/<img|<svg|<script>/i.test(orgHtml + rowsHtml + recsHtml)) {
  throw new Error('Unescaped XSS tag found in innerHTML sinks');
}
if (/NaN%/.test(rowsHtml)) {
  throw new Error('Gauge rendered NaN% when high === 0');
}
if (/undefined/.test(rowsHtml)) {
  throw new Error('Empty valueQuantity rendered undefined');
}

// 5. PDF upload rejected honestly without overwriting ACTIVE_BUNDLE; invalid JSON rejected
const prevBundle = vm.runInContext('ACTIVE_BUNDLE', ctx);
ctx.processUploadedFile({ name: 'report.pdf', _content: '%PDF-1.4 binary' });
if (!getEl('status-toast').textContent.includes('Python CLI')) {
  throw new Error('PDF upload did not display honest Python CLI message');
}
if (vm.runInContext('ACTIVE_BUNDLE', ctx) !== prevBundle) {
  throw new Error('PDF upload unexpectedly mutated ACTIVE_BUNDLE');
}
ctx.processUploadedFile({ name: 'bad.json', _content: '[1, 2, 3]' });
if (!getEl('status-toast').textContent.includes('Error parsing uploaded JSON')) {
  throw new Error('Non-FHIR JSON array was not rejected');
}
if (vm.runInContext('ACTIVE_BUNDLE', ctx) !== prevBundle) {
  throw new Error('Invalid JSON upload unexpectedly mutated ACTIVE_BUNDLE');
}

// 6. Client-side plain-text parser emits valid FHIR R4 structure without fabricating fake defaults
const txtBundle = ctx.parseTextToFhirBundle('Name: Test Person\nDOB: 05/12/1972\nSex: Female\nCollection Date: Aug 7, 2026\nReport Date: Aug 14, 2026\n');
if (!txtBundle.entry.every(e => e.request && e.request.method === 'POST')) {
  throw new Error('parseTextToFhirBundle transaction bundle missing request entries');
}
const txtPatient = txtBundle.entry.find(e => e.resource.resourceType === 'Patient').resource;
const txtSpec = txtBundle.entry.find(e => e.resource.resourceType === 'Specimen').resource;
const txtDr = txtBundle.entry.find(e => e.resource.resourceType === 'DiagnosticReport').resource;
if (txtPatient.birthDate !== '1972-05-12') {
  throw new Error('Expected ISO birthDate 1972-05-12, got ' + txtPatient.birthDate);
}
if (!txtSpec.subject || !txtSpec.subject.reference) {
  throw new Error('Specimen missing subject.reference');
}
if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/.test(txtDr.issued || '')) {
  throw new Error('DiagnosticReport.issued is not a FHIR instant: ' + txtDr.issued);
}
if (JSON.stringify(txtBundle).includes('Dr. Eleanor Hayes')) {
  throw new Error('parseTextToFhirBundle fabricated Dr. Eleanor Hayes');
}

// 7. Multi-patient bundle scopes observations strictly to active DiagnosticReport (not all 32 observations)
ctx.renderDashboard(allBundles);
const obsCount = getEl('biomarkers-list').children.length;
if (obsCount !== 6) {
  throw new Error('Expected 6 scoped observations for first report in all_sample_bundles.json, got ' + obsCount);
}
console.log('ALL_JS_CHECKS_PASSED');
"""
    script_file = tmp_path / "embedded.js"
    script_file.write_text(script_src, encoding="utf-8")
    harness_file = tmp_path / "harness.js"
    harness_file.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        ["node", str(harness_file), str(script_file), str(OUTPUT_DIR / "all_sample_bundles.json")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node JS verification failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "ALL_JS_CHECKS_PASSED" in proc.stdout
