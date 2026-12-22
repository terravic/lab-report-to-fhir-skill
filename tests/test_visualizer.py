"""Unit tests for Report-Specific Web UI HTML Dashboard Generator."""

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import webbrowser
import pytest

from src.visualizer import (
    DEFAULT_VIEWER_PATH,
    atomic_output_file,
    generate_html_dashboard,
    open_in_browser,
    sync_default_viewer_mirror,
)
from src.parser import parse_lab_report_file
from src.fhir_builder import convert_parsed_data_to_fhir

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = REPO_ROOT / "reports"
OUTPUT_DIR = REPO_ROOT / "output"

_STYLE_BLOCK_RE = re.compile(r"<style>([\s\S]*?)</style>")
_UNSCOPED_THEME_SELECTOR_RE = re.compile(r'(?<![:\w-])\[data-theme=["\'](?:dark|light)["\']\]')
_SCRIPT_BLOCK_RE = re.compile(r"<script>([\s\S]*?)</script>")


class _ThemeSelectorParser(HTMLParser):
    """Collects #themeSelector container attrs and its child button attrs/SVG/visible text."""

    def __init__(self):
        super().__init__()
        self.selector_attrs = None
        self.buttons = {}
        self._in_selector_depth = 0
        self._current_btn_id = None
        self._svg_depth = 0

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if tag == "div" and attr_map.get("id") == "themeSelector":
            self.selector_attrs = attr_map
            self._in_selector_depth = 1
            return
        if self._in_selector_depth > 0:
            self._in_selector_depth += 1
            if tag == "button" and "id" in attr_map:
                self._current_btn_id = attr_map["id"]
                self.buttons[self._current_btn_id] = {
                    "attrs": attr_map,
                    "has_svg": False,
                    "visible_text": [],
                }
            elif tag == "svg" and self._current_btn_id is not None:
                self._svg_depth += 1
                self.buttons[self._current_btn_id]["has_svg"] = True

    def handle_endtag(self, tag):
        if self._in_selector_depth <= 0:
            return
        if tag == "svg" and self._svg_depth > 0:
            self._svg_depth -= 1
        elif tag == "button" and self._current_btn_id is not None:
            self._current_btn_id = None
        self._in_selector_depth -= 1

    def handle_data(self, data):
        if self._current_btn_id is not None and self._svg_depth == 0:
            stripped = data.strip()
            if stripped:
                self.buttons[self._current_btn_id]["visible_text"].append(stripped)


def _assert_theme_selector_markup(html_text: str, label: str) -> None:
    """Verifies the icon-only 3-way Light/Dark/System selector, ARIA attrs, legacy removal, and scoped dark CSS."""
    assert "btn-theme-toggle" not in html_text, f"{label} still has legacy btn-theme-toggle"
    assert "Dark Theme" not in html_text, f"{label} still has visible 'Dark Theme' text"
    assert "toggleTheme" not in html_text, f"{label} still references toggleTheme"

    style_m = _STYLE_BLOCK_RE.search(html_text)
    assert style_m is not None, f"{label} missing <style> block"
    assert not _UNSCOPED_THEME_SELECTOR_RE.search(style_m.group(1)), (
        f"{label} has unscoped [data-theme=...] CSS selector that can collide with #themeBtnDark"
    )

    parser = _ThemeSelectorParser()
    parser.feed(html_text)
    assert parser.selector_attrs is not None, f"{label} missing #themeSelector"
    assert parser.selector_attrs.get("role") == "group", f"{label} missing role=group"
    assert parser.selector_attrs.get("aria-label") == "Color theme", f"{label} missing aria-label"

    for btn_id, theme_val in (("themeBtnLight", "light"), ("themeBtnDark", "dark"), ("themeBtnSystem", "system")):
        assert btn_id in parser.buttons, f"{label} missing button #{btn_id}"
        info = parser.buttons[btn_id]
        attrs = info["attrs"]
        assert attrs.get("data-theme") == theme_val, f"{label} #{btn_id} missing data-theme={theme_val}"
        assert attrs.get("aria-pressed") == "false", f"{label} #{btn_id} missing aria-pressed=false"
        assert attrs.get("aria-label") and attrs.get("title"), f"{label} #{btn_id} missing accessible labels"
        assert "onclick" not in attrs, f"{label} #{btn_id} must not use inline onclick"
        assert info["has_svg"], f"{label} #{btn_id} missing inline SVG icon"
        assert not info["visible_text"], f"{label} #{btn_id} must have zero visible text, found: {info['visible_text']!r}"


def _render_report_html(pdf_name: str, out_html: Path) -> str:
    parsed = parse_lab_report_file(str(REPORTS_DIR / pdf_name))
    bundle = convert_parsed_data_to_fhir(parsed)
    res_path = generate_html_dashboard(bundle=bundle, output_html_path=str(out_html))
    assert Path(res_path).exists()
    return Path(res_path).read_text(encoding="utf-8")


def test_generate_report_specific_web_ui_cancer_report(tmp_path):
    content = _render_report_html("synthetic_cancer_lab_report.pdf", tmp_path / "cancer_report_dashboard.html")

    assert "<!DOCTYPE html>" in content
    assert "HL7 FHIR Clinical Diagnostic Report" in content
    assert "Jane Q. Sample" in content
    assert "Cancer Signal Status" in content
    assert 'id="clinical-dashboard"' in content
    assert 'id="fhir-inspector"' in content
    assert 'id="biomarkers-list"' in content
    assert 'id="recommendations-list"' in content
    _assert_theme_selector_markup(content, "cancer_report_dashboard.html")
    assert 'id="biomarker-search"' in content
    assert 'id="file-input"' in content
    assert "synthetic-banner" not in content

    assert 'id="sample-select"' not in content
    assert 'id="preset-selector"' not in content
    assert 'SAMPLE_PRESETS' not in content
    assert 'switchSample' not in content


def test_generate_report_specific_web_ui_colorectal_report(tmp_path):
    content = _render_report_html("synthetic_colorectal_ctdna.pdf", tmp_path / "colorectal_report_dashboard.html")

    assert "Harold K. Sample" in content
    assert "SEPT9" in content
    assert "KRAS" in content
    assert "Jane Q. Sample" not in content
    assert "Brenda S. Sample" not in content
    assert 'id="sample-select"' not in content


def test_generate_report_specific_web_ui_prostate_report(tmp_path):
    content = _render_report_html("synthetic_prostate_phi_panel.pdf", tmp_path / "prostate_report_dashboard.html")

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


def test_atomic_output_file_preserves_existing_file_and_cleans_tmp_on_error(tmp_path):
    dest = tmp_path / "dashboard.html"
    dest.write_text("original content", encoding="utf-8")

    with pytest.raises(RuntimeError, match="mid-write boom"):
        with atomic_output_file(dest) as f:
            f.write("partial")
            raise RuntimeError("mid-write boom")

    assert dest.read_text(encoding="utf-8") == "original content"
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_output_file_binary_mode_and_directory_error(tmp_path):
    dest = tmp_path / "nested" / "mirror.bin"
    payload = b"\x00\x01\xffbinary-payload"
    with atomic_output_file(dest, mode="wb") as f:
        f.write(payload)

    assert dest.read_bytes() == payload
    assert list(dest.parent.glob("*.tmp")) == []

    with pytest.raises(IsADirectoryError):
        with atomic_output_file(tmp_path):
            pass


def test_sync_default_viewer_mirror_updates_default_and_skips_other_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    default_viewer = tmp_path / DEFAULT_VIEWER_PATH
    default_viewer.parent.mkdir(parents=True, exist_ok=True)
    default_viewer.write_bytes(b"<html>v1</html>")

    # No-op when skills/lab-report-to-fhir directory does not exist
    assert sync_default_viewer_mirror(DEFAULT_VIEWER_PATH) is None

    # Creates and atomically updates mirror when targeting default viewer path
    skills_dir = tmp_path / "skills" / "lab-report-to-fhir"
    skills_dir.mkdir(parents=True)
    mirror_path = sync_default_viewer_mirror(DEFAULT_VIEWER_PATH)
    expected_mirror = Path("skills") / "lab-report-to-fhir" / "ui" / "fhir_viewer.html"
    assert mirror_path == expected_mirror
    assert (tmp_path / expected_mirror).read_bytes() == b"<html>v1</html>"
    assert list((tmp_path / expected_mirror).parent.glob("*.tmp")) == []

    # Non-default path does not touch mirror
    other_html = tmp_path / "ui" / "custom_report.html"
    other_html.write_bytes(b"<html>custom</html>")
    assert sync_default_viewer_mirror(str(other_html)) is None
    assert (tmp_path / expected_mirror).read_bytes() == b"<html>v1</html>"

    # Subsequent update to default viewer refreshes mirror atomically
    default_viewer.write_bytes(b"<html>v2</html>")
    assert sync_default_viewer_mirror(DEFAULT_VIEWER_PATH) == expected_mirror
    assert (tmp_path / expected_mirror).read_bytes() == b"<html>v2</html>"


def test_committed_dashboards_have_icon_only_theme_selector_and_mirror_parity():
    ui_viewer = REPO_ROOT / "ui" / "fhir_viewer.html"
    skill_viewer = REPO_ROOT / "skills" / "lab-report-to-fhir" / "ui" / "fhir_viewer.html"
    ui_viewer_bytes = ui_viewer.read_bytes()
    assert ui_viewer_bytes == skill_viewer.read_bytes(), "ui/fhir_viewer.html and skills mirror must be byte-identical"

    _assert_theme_selector_markup(ui_viewer_bytes.decode("utf-8"), str(ui_viewer))
    for html_path in (
        REPO_ROOT / "ui" / "synthetic_cancer_lab_report.html",
        REPO_ROOT / "ui" / "synthetic_colorectal_ctdna.html",
        REPO_ROOT / "ui" / "synthetic_hereditary_ngs_panel.html",
        REPO_ROOT / "ui" / "synthetic_mced_negative.html",
        REPO_ROOT / "ui" / "synthetic_prostate_phi_panel.html",
    ):
        _assert_theme_selector_markup(html_path.read_text(encoding="utf-8"), str(html_path))


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js required for embedded dashboard JS tests")
def test_visualizer_js_security_clinical_safety_and_edge_cases(tmp_path):
    """Runs embedded dashboard JS in Node.js to verify theme selector, XSS escaping, clinical safety, storage fallback, range gauge, upload validation, and bundle scoping."""
    prostate_bundle = json.loads((OUTPUT_DIR / "synthetic_prostate_phi_panel_fhir.json").read_text(encoding="utf-8"))

    out_html = tmp_path / "dash.html"
    generate_html_dashboard(prostate_bundle, str(out_html))
    html_text = out_html.read_text(encoding="utf-8")
    scripts = _SCRIPT_BLOCK_RE.findall(html_text)
    assert len(scripts) == 2
    head_script_src, script_src = scripts

    harness = r"""
const assert = require('assert');
const vm = require('vm');
const fs = require('fs');
const headScriptSrc = fs.readFileSync(process.argv[2], 'utf8');
const scriptSrc = fs.readFileSync(process.argv[3], 'utf8');
const allBundles = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));

function makeEl(tag, id, initialAttrs) {
  const attrs = Object.assign({}, initialAttrs || {});
  const classes = new Set();
  const listeners = {};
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
    addEventListener: (ev, fn) => { (listeners[ev] = listeners[ev] || []).push(fn); },
    dispatch: (ev, payload) => { (listeners[ev] || []).forEach(fn => fn(payload || {})); },
    appendChild: function(child) {
      if (child && child._isFragment) {
        this.children.push(...child.children);
        child.children = [];
      } else {
        this.children.push(child);
      }
      return child;
    },
    removeChild: function(child) { this.children = this.children.filter(c => c !== child); },
  };
}

function createBrowserEnv({ localStorage, matchMedia, querySelectorAll }) {
  const byId = {
    themeBtnLight: makeEl('button', 'themeBtnLight', { 'data-theme': 'light', 'aria-pressed': 'false' }),
    themeBtnDark: makeEl('button', 'themeBtnDark', { 'data-theme': 'dark', 'aria-pressed': 'false' }),
    themeBtnSystem: makeEl('button', 'themeBtnSystem', { 'data-theme': 'system', 'aria-pressed': 'false' }),
  };
  const getEl = (id) => {
    if (!byId[id]) byId[id] = makeEl('div', id);
    return byId[id];
  };
  const ctx = {
    console,
    setTimeout: () => 0,
    clearTimeout: () => {},
    localStorage,
    window: { addEventListener: () => {}, matchMedia },
    document: {
      readyState: 'complete',
      documentElement: makeEl('html'),
      body: makeEl('body'),
      getElementById: getEl,
      createElement: (tag) => makeEl(tag),
      createDocumentFragment: () => ({
        _isFragment: true,
        children: [],
        appendChild: function(child) { this.children.push(child); return child; },
      }),
      querySelectorAll: querySelectorAll
        ? (sel) => querySelectorAll(sel, getEl)
        : () => [],
      addEventListener: () => {},
    },
    FileReader: class {
      readAsText(file) { this.onload({ target: { result: file._content } }); }
    },
  };
  vm.createContext(ctx);
  return { ctx, getEl };
}

function testStorageFallbackAndInitialRender() {
  const env = createBrowserEnv({
    localStorage: {
      getItem: () => { throw new Error('SecurityError'); },
      setItem: () => { throw new Error('SecurityError'); },
    },
    matchMedia: () => ({ matches: false, addEventListener: () => {} }),
    querySelectorAll: (sel, getEl) => (sel === '.biomarker-row' ? getEl('biomarkers-list').children : []),
  });
  vm.runInContext(headScriptSrc, env.ctx);
  vm.runInContext(scriptSrc, env.ctx);

  assert.ok(env.getEl('patient-name').textContent.includes('Arthur B. Sample'), 'Dashboard must render when localStorage throws');
  assert.strictEqual(env.ctx.document.documentElement.getAttribute('data-theme'), 'light');
  assert.strictEqual(env.getEl('themeBtnSystem').getAttribute('aria-pressed'), 'true');
  assert.ok(env.getEl('themeBtnSystem').classList.contains('active'));
  assert.strictEqual(env.getEl('themeBtnLight').getAttribute('aria-pressed'), 'false');
  assert.strictEqual(env.getEl('themeBtnDark').getAttribute('aria-pressed'), 'false');
  return env;
}

function testInteractiveThemeSelector() {
  const store = {};
  let prefersDark = true;
  const mqListeners = [];
  const { ctx, getEl } = createBrowserEnv({
    localStorage: {
      getItem: (k) => (k in store ? store[k] : null),
      setItem: (k, v) => { store[k] = String(v); },
    },
    matchMedia: () => ({
      get matches() { return prefersDark; },
      addEventListener: (ev, fn) => { if (ev === 'change') mqListeners.push(fn); },
    }),
  });

  vm.runInContext(headScriptSrc, ctx);
  assert.strictEqual(ctx.document.documentElement.getAttribute('data-theme'), 'dark', 'Anti-FOUC head script must apply system dark');

  vm.runInContext(scriptSrc, ctx);
  assert.strictEqual(ctx.document.documentElement.getAttribute('data-theme'), 'dark');
  assert.strictEqual(getEl('themeBtnSystem').getAttribute('aria-pressed'), 'true');

  // Live OS theme change while in system mode
  prefersDark = false;
  mqListeners.forEach(fn => fn({ matches: false }));
  assert.strictEqual(ctx.document.documentElement.getAttribute('data-theme'), 'light');

  // Explicit Dark overrides OS preference
  getEl('themeBtnDark').dispatch('click');
  assert.strictEqual(ctx.document.documentElement.getAttribute('data-theme'), 'dark');
  assert.strictEqual(store.fhir_viewer_theme, 'dark');
  assert.strictEqual(getEl('themeBtnDark').getAttribute('aria-pressed'), 'true');
  assert.strictEqual(getEl('themeBtnSystem').getAttribute('aria-pressed'), 'false');

  mqListeners.forEach(fn => fn({ matches: false }));
  assert.strictEqual(ctx.document.documentElement.getAttribute('data-theme'), 'dark');

  // Explicit Light
  getEl('themeBtnLight').dispatch('click');
  assert.strictEqual(ctx.document.documentElement.getAttribute('data-theme'), 'light');
  assert.strictEqual(store.fhir_viewer_theme, 'light');
  assert.strictEqual(getEl('themeBtnLight').getAttribute('aria-pressed'), 'true');

  // Return to System resumes live OS tracking
  getEl('themeBtnSystem').dispatch('click');
  assert.strictEqual(store.fhir_viewer_theme, 'system');
  assert.strictEqual(getEl('themeBtnSystem').getAttribute('aria-pressed'), 'true');
  prefersDark = true;
  mqListeners.forEach(fn => fn({ matches: true }));
  assert.strictEqual(ctx.document.documentElement.getAttribute('data-theme'), 'dark');
}

function testLowFlagFilter({ getEl }) {
  const freePsaRow = getEl('biomarkers-list').children.find(r => (r.getAttribute('data-search-text') || '').includes('% free psa'));
  assert.ok(freePsaRow, 'Expected % Free PSA row');
  assert.strictEqual(freePsaRow.getAttribute('data-is-flagged'), 'true', 'Low (L) observation must be flagged');
}

function testNegativeBrcaClinicalSafety({ ctx, getEl }) {
  ctx.renderDashboard({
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
          conclusion: 'No pathogenic variant detected in BRCA1.',
        },
      },
    ],
  });
  assert.strictEqual(getEl('diagnostic-banner').className, 'result-banner status-normal');
  const recTexts = getEl('recommendations-list').children.map(c => c.textContent + c.innerHTML).join(' ');
  assert.doesNotMatch(recTexts, /salpingo-oophorectomy|RRSO/i);
}

function testXssAndGaugeSafety({ ctx, getEl }) {
  ctx.renderDashboard({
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
          address: [{ text: '<svg onload=alert(2)>' }],
        },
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
          referenceRange: [{ high: { value: 0 }, text: '<0.05%' }],
        },
      },
      {
        fullUrl: 'urn:uuid:obs-empty-vq',
        resource: {
          resourceType: 'Observation',
          id: 'obs-empty-vq',
          status: 'final',
          code: { text: 'EmptyVQ', coding: [{ code: 'LOCAL' }] },
          subject: { reference: 'urn:uuid:p2' },
          valueQuantity: {},
        },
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
          conclusion: 'Normal.\n\nRecommended Next Steps:\n- Follow up <img src=x onerror=alert(4)> with clinician',
        },
      },
    ],
  });
  const orgHtml = getEl('org-details').innerHTML;
  const rowsHtml = getEl('biomarkers-list').children.map(c => c.innerHTML).join('\n');
  const recsHtml = getEl('recommendations-list').children.map(c => c.innerHTML).join('\n');
  assert.doesNotMatch(orgHtml + rowsHtml + recsHtml, /<img|<svg|<script>/i);
  assert.doesNotMatch(rowsHtml, /NaN%/);
  assert.doesNotMatch(rowsHtml, /undefined/);
}

function testUploadRejectionAndPlainTextParser({ ctx, getEl }) {
  const prevBundle = vm.runInContext('ACTIVE_BUNDLE', ctx);
  ctx.processUploadedFile({ name: 'report.pdf', _content: '%PDF-1.4 binary' });
  assert.ok(getEl('status-toast').textContent.includes('Python CLI'));
  assert.strictEqual(vm.runInContext('ACTIVE_BUNDLE', ctx), prevBundle);

  ctx.processUploadedFile({ name: 'bad.json', _content: '[1, 2, 3]' });
  assert.ok(getEl('status-toast').textContent.includes('Error parsing uploaded JSON'));
  assert.strictEqual(vm.runInContext('ACTIVE_BUNDLE', ctx), prevBundle);

  const txtBundle = ctx.parseTextToFhirBundle('Name: Test Person\nDOB: 05/12/1972\nSex: Female\nCollection Date: Aug 7, 2026\nReport Date: Aug 14, 2026\n');
  assert.ok(txtBundle.entry.every(e => e.request && e.request.method === 'POST'));
  const txtPatient = txtBundle.entry.find(e => e.resource.resourceType === 'Patient').resource;
  const txtSpec = txtBundle.entry.find(e => e.resource.resourceType === 'Specimen').resource;
  const txtDr = txtBundle.entry.find(e => e.resource.resourceType === 'DiagnosticReport').resource;
  assert.strictEqual(txtPatient.birthDate, '1972-05-12');
  assert.ok(txtSpec.subject && txtSpec.subject.reference);
  assert.match(txtDr.issued || '', /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/);
  assert.ok(!JSON.stringify(txtBundle).includes('Dr. Eleanor Hayes'));
}

function testMultiPatientScoping({ ctx, getEl }) {
  ctx.renderDashboard(allBundles);
  assert.strictEqual(getEl('biomarkers-list').children.length, 6);

  // Two-patient bundle where Report 1 omits Practitioner and Report 2 includes one:
  // inspectResource('Practitioner') must NOT leak Report 2's practitioner into #json-display
  ctx.renderDashboard({
    resourceType: 'Bundle',
    type: 'collection',
    entry: [
      { fullUrl: 'urn:uuid:mp-p1', resource: { resourceType: 'Patient', id: 'mp-p1', name: [{ text: 'First Patient' }] } },
      {
        fullUrl: 'urn:uuid:mp-dr1',
        resource: {
          resourceType: 'DiagnosticReport',
          id: 'mp-dr1',
          status: 'final',
          code: { text: 'First Panel' },
          subject: { reference: 'urn:uuid:mp-p1' },
        },
      },
      { fullUrl: 'urn:uuid:mp-p2', resource: { resourceType: 'Patient', id: 'mp-p2', name: [{ text: 'Second Patient' }] } },
      { fullUrl: 'urn:uuid:mp-prac2', resource: { resourceType: 'Practitioner', id: 'mp-prac2', name: [{ text: 'Dr. Second Report' }] } },
      {
        fullUrl: 'urn:uuid:mp-dr2',
        resource: {
          resourceType: 'DiagnosticReport',
          id: 'mp-dr2',
          status: 'final',
          code: { text: 'Second Panel' },
          subject: { reference: 'urn:uuid:mp-p2' },
          performer: [{ reference: 'urn:uuid:mp-prac2' }],
        },
      },
    ],
  });
  assert.ok(getEl('json-display').innerHTML.includes('mp-dr1'));
  ctx.inspectResource('Practitioner');
  assert.ok(!getEl('json-display').innerHTML.includes('Dr. Second Report'), 'inspectResource must not leak another patient Practitioner');
  assert.ok(!getEl('json-display').innerHTML.includes('mp-prac2'), 'inspectResource must not leak another patient resource id');
  assert.ok(getEl('json-display').innerHTML.includes('mp-dr1'), 'Inspector must remain on active report when Practitioner is absent');
}

function testAbnormalInterpLabelsAndMalformedEntries({ ctx, getEl }) {
  ctx.renderDashboard({
    resourceType: 'Bundle',
    type: 'collection',
    entry: [
      { fullUrl: 'urn:uuid:p3', resource: { resourceType: 'Patient', id: 'p3', name: [{ text: 'Flag Pat' }] } },
      { fullUrl: 'urn:uuid:o-pos', resource: { resourceType: 'Observation', id: 'o-pos', status: 'final', code: { text: 'SEPT9' }, valueString: 'Positive', interpretation: [{ coding: [{ code: 'POS' }] }] } },
      { fullUrl: 'urn:uuid:o-aa', resource: { resourceType: 'Observation', id: 'o-aa', status: 'final', code: { text: 'BRCA1' }, valueString: 'Pathogenic', interpretation: [{ coding: [{ code: 'AA', display: 'Critical abnormal' }] }] } },
      { fullUrl: 'urn:uuid:o-det', resource: { resourceType: 'Observation', id: 'o-det', status: 'final', code: { text: 'ctDNA' }, valueString: 'Detected', interpretation: [{ coding: [{ code: 'DET' }] }] } },
      { fullUrl: 'urn:uuid:dr3', resource: { resourceType: 'DiagnosticReport', id: 'dr3', status: 'final', code: { text: 'Panel' }, subject: { reference: 'urn:uuid:p3' }, result: [{ reference: 'urn:uuid:o-pos' }, { reference: 'urn:uuid:o-aa' }, { reference: 'urn:uuid:o-det' }] } },
    ],
  });
  const badges = Object.fromEntries(
    getEl('biomarkers-list').children.map(r => [r.id, (r.innerHTML.match(/flag-badge[^>]*>([^<]+)</) || [])[1]])
  );
  assert.strictEqual(badges['obs-card-o-pos'], 'Positive');
  assert.strictEqual(badges['obs-card-o-aa'], 'Critical abnormal');
  assert.strictEqual(badges['obs-card-o-det'], 'Detected');

  // Malformed null/primitive entries must not throw TypeError in inspectResource / buildResourceTabs / syntaxHighlightJson
  ctx.renderDashboard({ resourceType: 'Bundle', type: 'collection', entry: [null, { resource: 'primitive-not-object' }] });
  assert.strictEqual(getEl('resource-tabs-bar').children.length, 1);
  assert.ok(ctx.syntaxHighlightJson('primitive').includes('primitive'));
}

function testP1P2ClinicalGaugeBannerInspectorAndUploadFixes({ ctx, getEl }) {
  // 1. Out-of-range numeric Abnormal (A) observation (e.g. ctDNA 2.1% vs <0.1%) plots in red zone (>65%), not green
  //    AND decimal conclusion (phi = 47.8) is not truncated mid-number
  //    AND missing CAP identifier renders N/A (never fabricated "Verified")
  //    AND FHIR HumanName with given+family (no text) renders properly
  //    AND valueCodeableConcept / valueInteger / valueBoolean render cleanly
  //    AND negated interpretation text with code N is not falsely marked Abnormal
  ctx.renderDashboard({
    resourceType: 'Bundle',
    type: 'collection',
    entry: [
      { fullUrl: 'urn:uuid:p4', resource: { resourceType: 'Patient', id: 'p4', name: [{ given: ['Ada', 'L.'], family: 'Lovelace' }] } },
      { fullUrl: 'urn:uuid:org4', resource: { resourceType: 'Organization', id: 'org4', name: 'Plain Lab', identifier: null } },
      {
        fullUrl: 'urn:uuid:o-ctdna',
        resource: {
          resourceType: 'Observation',
          id: 'o-ctdna',
          status: 'final',
          code: { text: 'Total ctDNA Fraction', coding: [{ code: 'LOCAL' }] },
          valueQuantity: { value: 2.1, unit: '%' },
          referenceRange: [{ text: '< 0.1%', high: { value: 0.1, unit: '%' } }],
          interpretation: [{ coding: [{ code: 'A', display: 'Abnormal' }] }],
        },
      },
      {
        fullUrl: 'urn:uuid:o-cc',
        resource: {
          resourceType: 'Observation',
          id: 'o-cc',
          status: 'final',
          code: { text: 'SEPT9 Coded' },
          valueCodeableConcept: { text: 'Negative' },
          interpretation: [{ text: 'No pathogenic variant', coding: [{ code: 'N' }] }],
        },
      },
      {
        fullUrl: 'urn:uuid:o-int',
        resource: {
          resourceType: 'Observation',
          id: 'o-int',
          status: 'final',
          code: { text: 'Variant Count' },
          valueInteger: 0,
        },
      },
      {
        fullUrl: 'urn:uuid:o-bool',
        resource: {
          resourceType: 'Observation',
          id: 'o-bool',
          status: 'final',
          code: { text: 'QC Passed' },
          valueBoolean: true,
        },
      },
      {
        fullUrl: 'urn:uuid:dr4',
        resource: {
          resourceType: 'DiagnosticReport',
          id: 'dr4',
          status: 'final',
          code: { text: 'Prostate Panel' },
          subject: { reference: 'urn:uuid:p4' },
          performer: [{ reference: 'urn:uuid:org4' }],
          result: [
            { reference: 'urn:uuid:o-ctdna' },
            { reference: 'urn:uuid:o-cc' },
            { reference: 'urn:uuid:o-int' },
            { reference: 'urn:uuid:o-bool' },
          ],
          conclusion: 'Patient has an elevated Prostate Health Index (phi = 47.8) indicating high risk. Follow up advised.',
        },
      },
    ],
  });

  assert.strictEqual(getEl('patient-name').textContent, 'Ada L. Lovelace');
  assert.ok(getEl('banner-subtitle').textContent.includes('phi = 47.8'), 'Decimal number must not be truncated');
  assert.ok(getEl('org-details').innerHTML.includes('CAP Accr: N/A'), 'Missing CAP must render N/A, not Verified');
  const ctdnaRow = getEl('biomarkers-list').children.find(r => r.id === 'obs-card-o-ctdna');
  const leftM = ctdnaRow.innerHTML.match(/left:\s*([0-9.]+)%/);
  assert.ok(leftM && parseFloat(leftM[1]) >= 72, `Out-of-range ctDNA pointer must be in red zone (>=72%), got ${leftM && leftM[1]}`);
  const ccRow = getEl('biomarkers-list').children.find(r => r.id === 'obs-card-o-cc');
  assert.ok(ccRow.innerHTML.includes('Negative'));
  assert.strictEqual(ccRow.getAttribute('data-is-flagged'), 'false', 'Negated normal interpretation text must not flag Abnormal');
  const intRow = getEl('biomarkers-list').children.find(r => r.id === 'obs-card-o-int');
  assert.ok(intRow.innerHTML.includes('>0 <'));
  const boolRow = getEl('biomarkers-list').children.find(r => r.id === 'obs-card-o-bool');
  assert.ok(boolRow.innerHTML.includes('True'));

  // 2. Stale filter/search resets on new bundle load, AND single Patient resource updates inspector instead of leaking prior patient JSON
  getEl('biomarker-search').value = 'ctdna';
  ctx.setCategoryFilter('flagged');
  ctx.handleUploadedPayload('\uFEFF' + JSON.stringify({ resourceType: 'Patient', id: 'bundle', name: [{ text: 'Fresh Patient' }] }), 'bom_patient.json', true);
  assert.strictEqual(getEl('biomarker-search').value, '');
  assert.strictEqual(getEl('pill-all').getAttribute('aria-pressed'), 'true');
  assert.strictEqual(getEl('pill-flagged').getAttribute('aria-pressed'), 'false');
  assert.ok(getEl('json-display').innerHTML.includes('Fresh Patient'), 'Inspector must update to new Bundle when DiagnosticReport is absent');
  assert.ok(!getEl('json-display').innerHTML.includes('Ada L. Lovelace'), 'Inspector must not leak prior patient JSON');

  // 3. Malformed Bundle without array entry fails closed with error toast instead of false success
  const prevBundle = vm.runInContext('ACTIVE_BUNDLE', ctx);
  ctx.handleUploadedPayload('{"resourceType":"Bundle","entry":"bad"}', 'bad_bundle.json', true);
  assert.ok(getEl('status-toast').textContent.includes('Error parsing uploaded JSON'));
  assert.strictEqual(vm.runInContext('ACTIVE_BUNDLE', ctx), prevBundle);

  // 4. Overflowing High/Low IEEE-754 gauge values and NaN stay in danger zones, never green normal zone (40%)
  const highOverflow = ctx.computeGaugeTrack(1e308, null, 0.1, 'H');
  assert.strictEqual(highOverflow.pct, 95, 'Overflowing High value must clamp to red high danger zone (95%)');
  const lowOverflow = ctx.computeGaugeTrack(-1e308, 0.1, null, 'L');
  assert.strictEqual(lowOverflow.pct, 5, 'Overflowing Low value must clamp to red low danger zone (5%)');
  assert.strictEqual(ctx.computeGaugeTrack(NaN, null, 0.1, 'H').pct, 85, 'NaN High value must fall back to high danger zone (85%)');
  assert.strictEqual(ctx.computeGaugeTrack(NaN, 0.1, null, 'L').pct, 15, 'NaN Low value must fall back to low danger zone (15%)');
}

const mainEnv = testStorageFallbackAndInitialRender();
testInteractiveThemeSelector();
testLowFlagFilter(mainEnv);
testNegativeBrcaClinicalSafety(mainEnv);
testXssAndGaugeSafety(mainEnv);
testUploadRejectionAndPlainTextParser(mainEnv);
testMultiPatientScoping(mainEnv);
testAbnormalInterpLabelsAndMalformedEntries(mainEnv);
testP1P2ClinicalGaugeBannerInspectorAndUploadFixes(mainEnv);
console.log('ALL_JS_CHECKS_PASSED');
"""
    head_script_file = tmp_path / "head_init.js"
    head_script_file.write_text(head_script_src, encoding="utf-8")
    script_file = tmp_path / "embedded.js"
    script_file.write_text(script_src, encoding="utf-8")
    harness_file = tmp_path / "harness.js"
    harness_file.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        ["node", str(harness_file), str(head_script_file), str(script_file), str(OUTPUT_DIR / "all_sample_bundles.json")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node JS verification failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "ALL_JS_CHECKS_PASSED" in proc.stdout
