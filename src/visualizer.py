"""
FHIR Lab Report Visualizer.
Generates an interactive Web UI Dashboard from an HL7 FHIR R4 Bundle.
Includes Light/Dark/System theme selector, client-side FHIR JSON & plain-text file upload (JSON, TXT, CSV),
specimen chain-of-custody timeline, genomic variant chips, discrete biomarker range gauges,
actionable clinical recommendations, and synchronized bidirectional FHIR JSON inspection.
"""

import argparse
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import webbrowser
from typing import Any, Dict, Iterator, Optional

from src.fhir_validator import reject_json_constant

DEFAULT_VIEWER_PATH = "ui/fhir_viewer.html"

_HTML_SCRIPT_JSON_ESCAPE = str.maketrans({
    "&": "\\u0026",
    "<": "\\u003c",
    ">": "\\u003e",
    "\u2028": "\\u2028",
    "\u2029": "\\u2029",
})


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>HL7 FHIR Clinical Diagnostic Report Dashboard</title>
  <script>
    // Resolve theme before first paint to prevent light/dark FOUC
    (function () {
      var pref = 'system';
      try {
        var saved = localStorage.getItem('fhir_viewer_theme');
        if (saved === 'light' || saved === 'dark' || saved === 'system') pref = saved;
      } catch (_) {}
      var isDark = pref === 'dark';
      if (pref === 'system') {
        try {
          isDark = !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
        } catch (_) {}
      }
      document.documentElement.setAttribute('data-theme', isDark ? 'dark' : 'light');
    })();
  </script>
  <style>
    :root {
      --bg-main: #f8fafc;
      --bg-card: #ffffff;
      --bg-subtle: #f1f5f9;
      --text-main: #0f172a;
      --text-muted: #64748b;
      --border-color: #e2e8f0;
      --border-focus: #0284c7;
      
      --primary: #0284c7;
      --primary-dark: #0369a1;
      --primary-light: #e0f2fe;
      
      --success: #16a34a;
      --success-bg: #dcfce7;
      --success-border: #86efac;
      --success-text: #14532d;
      
      --danger: #dc2626;
      --danger-bg: #fee2e2;
      --danger-border: #fca5a5;
      --danger-text: #7f1d1d;
      
      --warning: #d97706;
      --warning-bg: #fef3c7;
      --warning-border: #fcd34d;
      --warning-text: #78350f;

      --inspector-bg: #0f172a;
      --inspector-header-bg: #1e293b;
      --inspector-border: #334155;
      --inspector-text: #f8fafc;

      --font-sans: system-ui, -apple-system, sans-serif;
      --font-mono: ui-monospace, monospace;
      --shadow-sm: 0 1px 2px 0 rgb(0 0 0 / 0.05);
      --shadow-md: 0 4px 6px -1px rgb(0 0 0 / 0.1), 0 2px 4px -2px rgb(0 0 0 / 0.1);
      --radius: 8px;
    }

    :root[data-theme="dark"] {
      --bg-main: #0b0f19;
      --bg-card: #131b2e;
      --bg-subtle: #1e293b;
      --text-main: #f8fafc;
      --text-muted: #94a3b8;
      --border-color: #27354f;
      --border-focus: #38bdf8;
      
      --primary: #0284c7;
      --primary-dark: #0ea5e9;
      --primary-light: #082f49;
      
      --success: #22c55e;
      --success-bg: #052e16;
      --success-border: #15803d;
      --success-text: #86efac;
      
      --danger: #ef4444;
      --danger-bg: #450a0a;
      --danger-border: #991b1b;
      --danger-text: #fca5a5;
      
      --warning: #f59e0b;
      --warning-bg: #451a03;
      --warning-border: #92400e;
      --warning-text: #fde68a;

      --inspector-bg: #070b14;
      --inspector-header-bg: #0f172a;
      --inspector-border: #1e293b;
      --inspector-text: #f8fafc;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }

    body {
      font-family: var(--font-sans);
      background-color: var(--bg-main);
      color: var(--text-main);
      line-height: 1.5;
      font-size: 13.5px;
      display: flex;
      flex-direction: column;
      height: 100vh;
      overflow: hidden;
      transition: background-color 0.2s ease, color 0.2s ease;
    }

    /* App Header */
    header {
      background-color: var(--bg-card);
      border-bottom: 1px solid var(--border-color);
      padding: 8px 18px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-shrink: 0;
    }

    .brand-section {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .brand-title {
      font-size: 15px;
      font-weight: 700;
      color: var(--text-main);
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .report-badge {
      background-color: var(--primary-light);
      color: var(--primary);
      font-size: 11px;
      font-weight: 600;
      padding: 3px 8px;
      border-radius: 4px;
      border: 1px solid var(--border-color);
      white-space: nowrap;
      max-width: 320px;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .controls-section {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }

    button {
      font-family: var(--font-sans);
      font-size: 12px;
      padding: 5px 10px;
      border-radius: var(--radius);
      border: 1px solid var(--border-color);
      background-color: var(--bg-card);
      color: var(--text-main);
      cursor: pointer;
      transition: all 0.15s ease;
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-weight: 500;
    }

    button:focus {
      outline: none;
      border-color: var(--border-focus);
      box-shadow: 0 0 0 2px rgba(2, 132, 199, 0.2);
    }

    button:hover {
      background-color: var(--bg-subtle);
    }

    .btn-primary {
      background-color: var(--primary);
      color: #ffffff;
      border-color: var(--primary);
    }
    .btn-primary:hover {
      background-color: var(--primary-dark);
    }

    .view-toggle,
    .theme-selector {
      display: inline-flex;
      align-items: center;
      background-color: var(--bg-subtle);
      padding: 2px;
      border-radius: var(--radius);
      border: 1px solid var(--border-color);
    }

    .theme-selector {
      gap: 2px;
    }

    .view-toggle button,
    .theme-selector-btn {
      border: none;
      background: transparent;
      border-radius: 5px;
      color: var(--text-muted);
    }

    .view-toggle button {
      padding: 3px 8px;
      font-size: 11.5px;
    }

    .theme-selector-btn {
      padding: 4px 6px;
      min-width: 26px;
      height: 24px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      line-height: 1;
    }

    .theme-selector-btn:hover {
      background-color: transparent;
      color: var(--text-main);
    }

    .theme-selector-btn:focus {
      box-shadow: 0 0 0 2px rgba(2, 132, 199, 0.35);
    }

    .view-toggle button.active,
    .theme-selector-btn.active,
    .theme-selector-btn[aria-pressed="true"] {
      background-color: var(--bg-card);
      color: var(--text-main);
      box-shadow: var(--shadow-sm);
    }

    .view-toggle button.active {
      font-weight: 600;
    }

    .theme-selector-btn svg {
      display: block;
      flex-shrink: 0;
      width: 15px;
      height: 15px;
      fill: none;
      stroke: currentColor;
      stroke-width: 2;
      stroke-linecap: round;
      stroke-linejoin: round;
    }

    /* Notification Status Toast */
    #status-toast {
      display: none;
      background-color: var(--primary);
      color: #ffffff;
      padding: 6px 16px;
      font-size: 12px;
      font-weight: 600;
      text-align: center;
      flex-shrink: 0;
      transition: all 0.2s ease;
    }

    /* Main Container with Grid */
    main {
      flex: 1;
      display: grid;
      grid-template-columns: 1fr 1fr;
      overflow: hidden;
      background-color: var(--bg-main);
      min-height: 0;
      position: relative;
    }

    main.view-clinical-only {
      grid-template-columns: 1fr !important;
    }
    main.view-clinical-only #fhir-inspector {
      display: none !important;
    }

    main.view-json-only {
      grid-template-columns: 1fr !important;
    }
    main.view-json-only #clinical-dashboard {
      display: none !important;
    }

    /* Clinical Dashboard Column */
    #clinical-dashboard {
      overflow-y: auto;
      padding: 16px 20px;
      border-right: 1px solid var(--border-color);
      display: flex;
      flex-direction: column;
      gap: 14px;
      min-height: 0;
    }

    /* FHIR Inspector Column */
    #fhir-inspector {
      overflow-y: hidden;
      background-color: var(--inspector-bg);
      color: var(--inspector-text);
      display: flex;
      flex-direction: column;
      height: 100%;
      min-height: 0;
    }

    /* Diagnostic Result Banner Card */
    .result-banner {
      padding: 14px 18px;
      border-radius: var(--radius);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      border: 1px solid transparent;
      cursor: pointer;
      transition: all 0.15s ease;
    }

    .result-banner:hover {
      box-shadow: var(--shadow-md);
    }

    .result-banner.active-resource {
      box-shadow: 0 0 0 3px rgba(2, 132, 199, 0.4);
    }

    .result-banner.status-abnormal {
      background-color: var(--danger-bg);
      border-color: var(--danger-border);
      color: var(--danger-text);
    }

    .result-banner.status-normal {
      background-color: var(--success-bg);
      border-color: var(--success-border);
      color: var(--success-text);
    }

    .result-banner.status-elevated {
      background-color: var(--warning-bg);
      border-color: var(--warning-border);
      color: var(--warning-text);
    }

    .result-title {
      font-size: 16px;
      font-weight: 700;
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .result-subtitle {
      font-size: 12.5px;
      margin-top: 3px;
      opacity: 0.92;
      line-height: 1.4;
    }

    .tag-badge {
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      padding: 4px 10px;
      border-radius: 9999px;
      border: 1px solid currentColor;
      white-space: nowrap;
    }

    /* Demographics 4-Card Grid */
    .demographics-grid {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 10px;
    }

    .info-card {
      background-color: var(--bg-card);
      border: 1px solid var(--border-color);
      border-radius: var(--radius);
      padding: 11px 13px;
      cursor: pointer;
      transition: all 0.15s ease;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }

    .info-card:hover {
      border-color: var(--primary);
    }

    .info-card.active-resource {
      border-color: var(--primary);
      box-shadow: 0 0 0 2px rgba(2, 132, 199, 0.25);
    }

    .info-card-header {
      font-size: 10.5px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-muted);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }

    .info-card-value {
      font-size: 13.5px;
      font-weight: 600;
      color: var(--text-main);
    }

    .info-card-sub {
      font-size: 11.5px;
      color: var(--text-muted);
      line-height: 1.4;
    }

    .fhir-pill {
      font-family: var(--font-mono);
      font-size: 9.5px;
      padding: 1px 5px;
      border-radius: 4px;
      background-color: var(--bg-subtle);
      color: var(--text-muted);
      border: 1px solid var(--border-color);
    }

    /* Specimen Processing Timeline */
    .specimen-timeline-container {
      margin-top: 6px;
      padding-top: 6px;
      border-top: 1px dashed var(--border-color);
    }

    .timeline-steps {
      display: flex;
      align-items: center;
      justify-content: space-between;
      position: relative;
    }

    .timeline-steps::before {
      content: "";
      position: absolute;
      top: 6px;
      left: 12px;
      right: 12px;
      height: 2px;
      background-color: var(--border-color);
      z-index: 1;
    }

    .timeline-step {
      display: flex;
      flex-direction: column;
      align-items: center;
      position: relative;
      z-index: 2;
      font-size: 10px;
      color: var(--text-muted);
    }

    .timeline-dot {
      width: 13px;
      height: 13px;
      border-radius: 50%;
      background-color: var(--success);
      border: 2px solid var(--bg-card);
      margin-bottom: 2px;
    }

    .timeline-step-label {
      font-weight: 600;
      color: var(--text-main);
    }

    .timeline-step-date {
      font-size: 9.5px;
      color: var(--text-muted);
      font-family: var(--font-mono);
    }

    /* Search & Filter Controls */
    .filter-bar {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .search-row {
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .search-input {
      flex: 1;
      font-family: var(--font-sans);
      font-size: 12.5px;
      padding: 6px 12px;
      border-radius: var(--radius);
      border: 1px solid var(--border-color);
      background-color: var(--bg-card);
      color: var(--text-main);
    }
    .search-input:focus {
      outline: none;
      border-color: var(--border-focus);
    }

    .filter-pills {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }

    .filter-pill-btn {
      font-size: 11px;
      padding: 3px 8px;
      border-radius: 12px;
      border: 1px solid var(--border-color);
      background-color: var(--bg-card);
      color: var(--text-muted);
      cursor: pointer;
      font-weight: 500;
    }

    .filter-pill-btn.active {
      background-color: var(--primary);
      color: #ffffff;
      border-color: var(--primary);
      font-weight: 600;
    }

    /* Section Title */
    .section-title {
      font-size: 12px;
      font-weight: 700;
      color: var(--text-main);
      text-transform: uppercase;
      letter-spacing: 0.04em;
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-top: 4px;
    }

    /* Biomarkers Container */
    .biomarkers-container {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .biomarker-row {
      background-color: var(--bg-card);
      border: 1px solid var(--border-color);
      border-radius: var(--radius);
      padding: 10px 14px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      cursor: pointer;
      transition: all 0.15s ease;
    }

    .biomarker-row:hover {
      border-color: var(--primary);
      box-shadow: var(--shadow-sm);
    }

    .biomarker-row.active-resource {
      border-color: var(--primary);
      box-shadow: 0 0 0 2px rgba(2, 132, 199, 0.25);
    }

    .biomarker-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }

    .biomarker-name {
      font-size: 13.5px;
      font-weight: 600;
      color: var(--text-main);
    }

    .biomarker-code-badge {
      font-family: var(--font-mono);
      font-size: 10.5px;
      background-color: var(--bg-subtle);
      color: var(--text-muted);
      padding: 1px 5px;
      border-radius: 4px;
      border: 1px solid var(--border-color);
      margin-left: 6px;
    }

    .biomarker-result-val {
      font-size: 14px;
      font-weight: 700;
      display: flex;
      align-items: baseline;
      gap: 4px;
    }

    .biomarker-unit {
      font-size: 11.5px;
      font-weight: 500;
      color: var(--text-muted);
    }

    .flag-badge {
      font-size: 10.5px;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 4px;
    }
    .flag-normal { background-color: var(--success-bg); color: var(--success); }
    .flag-high { background-color: var(--danger-bg); color: var(--danger); }
    .flag-low { background-color: var(--warning-bg); color: var(--warning); }

    /* Visual Range Gauge */
    .range-gauge {
      display: flex;
      flex-direction: column;
      gap: 3px;
      margin-top: 2px;
    }

    .gauge-bar-track {
      height: 7px;
      border-radius: 4px;
      position: relative;
    }

    .gauge-pointer {
      position: absolute;
      top: -3px;
      width: 5px;
      height: 13px;
      background-color: #0f172a;
      border: 1px solid #ffffff;
      border-radius: 2px;
      transform: translateX(-50%);
      box-shadow: 0 1px 3px rgba(0,0,0,0.3);
    }

    :root[data-theme="dark"] .gauge-pointer {
      background-color: #ffffff;
      border: 1px solid #000000;
    }

    .gauge-labels {
      display: flex;
      justify-content: space-between;
      font-size: 10.5px;
      color: var(--text-muted);
      font-family: var(--font-mono);
    }

    /* Molecular Variant & CSO Component Chips */
    .variant-chips-container {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      margin-top: 2px;
    }

    .variant-chip {
      font-family: var(--font-mono);
      font-size: 10.5px;
      padding: 2px 6px;
      border-radius: 4px;
      background-color: var(--bg-subtle);
      border: 1px solid var(--border-color);
      color: var(--text-main);
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }

    .variant-chip strong {
      color: var(--primary);
    }

    .origin-progress-bar {
      height: 6px;
      background-color: var(--bg-subtle);
      border-radius: 3px;
      overflow: hidden;
      margin-top: 4px;
      border: 1px solid var(--border-color);
    }

    .origin-progress-fill {
      height: 100%;
      background-color: var(--danger);
      border-radius: 3px;
    }

    /* Actionable Recommendations List */
    .recommendations-container {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }

    .recommendation-item {
      background-color: var(--bg-card);
      border: 1px solid var(--border-color);
      border-left: 3px solid var(--primary);
      border-radius: var(--radius);
      padding: 9px 12px;
      font-size: 12px;
      line-height: 1.5;
      color: var(--text-main);
      cursor: pointer;
    }
    .recommendation-item:hover {
      border-color: var(--primary);
    }

    /* Structured Clinical Narrative & Metadata Accordions */
    .narrative-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }

    .clinical-card {
      background-color: var(--bg-card);
      border: 1px solid var(--border-color);
      border-radius: var(--radius);
      padding: 10px 12px;
      font-size: 12px;
      line-height: 1.5;
      cursor: pointer;
    }

    .clinical-card:hover {
      border-color: var(--primary);
    }

    .info-card:focus-visible,
    .biomarker-row:focus-visible,
    .result-banner:focus-visible,
    .clinical-card:focus-visible {
      outline: 2px solid var(--border-focus);
      outline-offset: 2px;
    }

    .clinical-card-title {
      font-size: 10.5px;
      font-weight: 700;
      text-transform: uppercase;
      color: var(--text-muted);
      margin-bottom: 4px;
      letter-spacing: 0.04em;
    }

    .governance-badge {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-size: 10.5px;
      font-weight: 600;
      color: var(--success);
      background-color: var(--success-bg);
      padding: 2px 6px;
      border-radius: 4px;
      border: 1px solid var(--success-border);
      margin-top: 4px;
    }

    /* FHIR Inspector Header */
    .inspector-header {
      background-color: var(--inspector-header-bg);
      padding: 8px 14px;
      border-bottom: 1px solid var(--inspector-border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-shrink: 0;
    }

    .inspector-title {
      font-size: 12px;
      font-weight: 700;
      color: #94a3b8;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      display: flex;
      align-items: center;
      gap: 6px;
    }

    .resource-tabs {
      display: flex;
      gap: 3px;
      overflow-x: auto;
      padding: 6px 12px;
      background-color: var(--inspector-header-bg);
      border-bottom: 1px solid var(--inspector-border);
      flex-shrink: 0;
    }

    .tab-btn {
      font-family: var(--font-mono);
      font-size: 10.5px;
      background-color: var(--inspector-bg);
      color: #94a3b8;
      border: 1px solid var(--inspector-border);
      padding: 3px 8px;
      border-radius: 4px;
      white-space: nowrap;
      cursor: pointer;
    }

    .tab-btn.active {
      background-color: #0284c7;
      color: #ffffff;
      border-color: #38bdf8;
      font-weight: 600;
    }

    /* JSON Display */
    .json-code-container {
      flex: 1;
      padding: 14px;
      overflow: auto;
      font-family: var(--font-mono);
      font-size: 11.5px;
      line-height: 1.55;
      background-color: var(--inspector-bg);
    }

    pre {
      margin: 0;
      white-space: pre-wrap;
      word-break: break-all;
      color: #f8fafc;
    }

    .json-key { color: #38bdf8; font-weight: 600; }
    .json-string { color: #4ade80; }
    .json-number { color: #f59e0b; }
    .json-boolean { color: #ec4899; font-weight: 600; }
    .json-null { color: #94a3b8; font-style: italic; }

    /* Drag and Drop Overlay */
    .drop-overlay {
      position: absolute;
      inset: 0;
      background: rgba(2, 132, 199, 0.15);
      backdrop-filter: blur(2px);
      border: 3px dashed var(--primary);
      display: none;
      align-items: center;
      justify-content: center;
      z-index: 50;
      font-size: 18px;
      font-weight: 700;
      color: var(--primary);
      pointer-events: none;
    }

    .drag-active .drop-overlay {
      display: flex;
    }

    /* Responsive */
    @media (max-width: 960px) {
      main {
        grid-template-columns: 1fr !important;
        grid-template-rows: 1fr 1fr;
      }
      #clinical-dashboard {
        border-right: none;
        border-bottom: 1px solid var(--border-color);
      }
      .demographics-grid, .narrative-grid {
        grid-template-columns: 1fr;
      }
    }
  </style>
</head>
<body>

  <div id="status-toast" role="status" aria-live="polite"></div>

  <header>
    <div class="brand-section">
      <span class="brand-title">HL7 FHIR Clinical Diagnostic Report</span>
      <span class="report-badge" id="header-patient-tag">Processed Lab Report</span>
    </div>

    <div class="controls-section">
      <div class="view-toggle" role="group" aria-label="Layout view">
        <button type="button" id="btn-view-split" class="active" aria-pressed="true" onclick="setViewMode('split')">Split View</button>
        <button type="button" id="btn-view-clinical" aria-pressed="false" onclick="setViewMode('clinical')">Clinical</button>
        <button type="button" id="btn-view-json" aria-pressed="false" onclick="setViewMode('json')">FHIR JSON</button>
      </div>

      <div id="themeSelector" class="theme-selector" role="group" aria-label="Color theme">
        <button type="button" id="themeBtnLight" class="theme-selector-btn" data-theme="light" title="Light theme" aria-label="Light theme" aria-pressed="false">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="12" r="4"></circle>
            <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"></path>
          </svg>
        </button>
        <button type="button" id="themeBtnDark" class="theme-selector-btn" data-theme="dark" title="Dark theme" aria-label="Dark theme" aria-pressed="false">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path>
          </svg>
        </button>
        <button type="button" id="themeBtnSystem" class="theme-selector-btn" data-theme="system" title="System theme" aria-label="System theme" aria-pressed="false">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <rect x="2" y="3" width="20" height="14" rx="2"></rect>
            <path d="M8 21h8M12 17v4"></path>
          </svg>
        </button>
      </div>
      <input type="file" id="file-input" accept=".json,.txt,.csv" style="display: none;" onchange="handleFileSelect(event)">
      <button type="button" onclick="document.getElementById('file-input').click()">Upload Report</button>
      <button type="button" id="btn-download-json" onclick="downloadBundleJson()">Download JSON</button>
      <button type="button" id="btn-copy-json" class="btn-primary" onclick="copyActiveJson()">Copy JSON</button>
    </div>
  </header>

  <main id="main-container">
    <div class="drop-overlay">
      Drop FHIR JSON or Plain-Text Lab Report (JSON, TXT, CSV) Here to Inspect
    </div>

    <section id="clinical-dashboard">
      <div id="diagnostic-banner" class="result-banner status-abnormal" tabindex="0" onclick="inspectResource('DiagnosticReport')" onkeydown="handleCardKeydown(event, 'DiagnosticReport')">
        <div>
          <div class="result-title" id="banner-title">Diagnostic Test Result</div>
          <div class="result-subtitle" id="banner-subtitle">Clinical Diagnostic Panel</div>
        </div>
        <div class="tag-badge" id="banner-flag">Finding</div>
      </div>

      <div class="demographics-grid">
        <div class="info-card" id="card-patient" tabindex="0" onclick="inspectResource('Patient')" onkeydown="handleCardKeydown(event, 'Patient')">
          <div class="info-card-header">
            <span>Patient Demographics</span>
            <span class="fhir-pill">Patient</span>
          </div>
          <div class="info-card-value" id="patient-name">Patient Name</div>
          <div class="info-card-sub" id="patient-details">DOB: N/A | MRN: N/A</div>
        </div>

        <div class="info-card" id="card-specimen" tabindex="0" onclick="inspectResource('Specimen')" onkeydown="handleCardKeydown(event, 'Specimen')">
          <div class="info-card-header">
            <span>Specimen Tracking & Custody</span>
            <span class="fhir-pill">Specimen</span>
          </div>
          <div class="info-card-value" id="specimen-type">Biological Specimen</div>
          <div class="info-card-sub" id="specimen-details">ID: N/A</div>
          <div class="specimen-timeline-container">
            <div class="timeline-steps">
              <div class="timeline-step">
                <div class="timeline-dot"></div>
                <div class="timeline-step-label">Collected</div>
                <div class="timeline-step-date" id="time-collected">--</div>
              </div>
              <div class="timeline-step">
                <div class="timeline-dot"></div>
                <div class="timeline-step-label">Received</div>
                <div class="timeline-step-date" id="time-received">--</div>
              </div>
              <div class="timeline-step">
                <div class="timeline-dot"></div>
                <div class="timeline-step-label">Processed</div>
                <div class="timeline-step-date">Assay QC</div>
              </div>
              <div class="timeline-step">
                <div class="timeline-dot"></div>
                <div class="timeline-step-label">Reported</div>
                <div class="timeline-step-date" id="time-reported">--</div>
              </div>
            </div>
          </div>
        </div>

        <div class="info-card" id="card-provider" tabindex="0" onclick="inspectResource('Practitioner')" onkeydown="handleCardKeydown(event, 'Practitioner')">
          <div class="info-card-header">
            <span>Ordering Clinician</span>
            <span class="fhir-pill">Practitioner</span>
          </div>
          <div class="info-card-value" id="provider-name">Ordering Physician</div>
          <div class="info-card-sub" id="provider-details">NPI: N/A</div>
        </div>

        <div class="info-card" id="card-organization" tabindex="0" onclick="inspectResource('Organization')" onkeydown="handleCardKeydown(event, 'Organization')">
          <div class="info-card-header">
            <span>Testing Facility & Governance</span>
            <span class="fhir-pill">Organization</span>
          </div>
          <div class="info-card-value" id="org-name">Testing Laboratory</div>
          <div class="info-card-sub" id="org-details">CLIA ID: N/A</div>
          <div class="governance-badge">[Verified Electronic Sign-Off]</div>
        </div>
      </div>

      <div class="section-title">
        <span>Discrete Biomarkers & Clinical Observations</span>
        <span class="fhir-pill" id="obs-count-badge">0 Observations</span>
      </div>

      <div class="filter-bar">
        <div class="search-row">
          <input type="text" class="search-input" id="biomarker-search" aria-label="Filter biomarkers, analytes, LOINC codes, or variants" placeholder="Filter biomarkers, analytes, LOINC codes, or variants..." oninput="filterBiomarkers()">
        </div>
        <div class="filter-pills" role="group" aria-label="Filter observations by category">
          <button type="button" class="filter-pill-btn active" id="pill-all" aria-pressed="true" onclick="setCategoryFilter('all')">All Observations</button>
          <button type="button" class="filter-pill-btn" id="pill-flagged" aria-pressed="false" onclick="setCategoryFilter('flagged')">Flagged / Abnormal</button>
          <button type="button" class="filter-pill-btn" id="pill-quantitative" aria-pressed="false" onclick="setCategoryFilter('quantitative')">Quantitative Gauges</button>
          <button type="button" class="filter-pill-btn" id="pill-genomic" aria-pressed="false" onclick="setCategoryFilter('genomic')">Genomic Variants</button>
        </div>
      </div>

      <div class="biomarkers-container" id="biomarkers-list"></div>

      <div class="section-title">
        <span>Actionable Clinical Recommendations & Next Steps</span>
      </div>
      <div class="recommendations-container" id="recommendations-list" onclick="inspectResource('DiagnosticReport')"></div>

      <div class="narrative-grid">
        <div class="clinical-card" tabindex="0" onclick="inspectResource('DiagnosticReport')" onkeydown="handleCardKeydown(event, 'DiagnosticReport')">
          <div class="clinical-card-title">Assay Methodology & Platform</div>
          <div id="methodology-text">Sequencing and biomarker quantification details.</div>
        </div>
        <div class="clinical-card" tabindex="0" onclick="inspectResource('DiagnosticReport')" onkeydown="handleCardKeydown(event, 'DiagnosticReport')">
          <div class="clinical-card-title">Intended Use & Clinical Limitations</div>
          <div id="limitations-text">Assay screening limitations and diagnostic caveats.</div>
        </div>
      </div>
    </section>

    <section id="fhir-inspector">
      <div class="inspector-header">
        <div class="inspector-title">
          <span>FHIR Resource Inspector</span>
          <span class="fhir-pill" id="inspected-resource-type">Bundle</span>
        </div>
        <div style="font-size: 11px; color: #94a3b8;" id="inspected-resource-id">Transaction Bundle</div>
      </div>

      <div class="resource-tabs" id="resource-tabs-bar"></div>

      <div class="json-code-container">
        <pre id="json-display"></pre>
      </div>
    </section>
  </main>

  <script>
    let ACTIVE_BUNDLE = __ACTIVE_BUNDLE_JSON__;
    let currentSelectedResource = null;
    let activeCategoryFilter = 'all';
    let toastTimerId = null;
    let activeTabEl = null;
    let bundleTabEl = null;
    let activeCardEl = null;
    let tabByResource = new WeakMap();
    let activeResourceByType = new Map();
    let renderedBiomarkerIndex = [];
    const highlightedJsonCache = new WeakMap();
    const buttonFeedbackTimers = new WeakMap();

    const INTERP_DISPLAY_MAP = {
      A: 'Abnormal',
      AA: 'Critical abnormal',
      H: 'High',
      HH: 'Critical high',
      L: 'Low',
      LL: 'Critical low',
      N: 'Normal',
      NEG: 'Negative',
      POS: 'Positive',
      DET: 'Detected',
    };
    const ABNORMAL_HIGH_CODES = new Set(['A', 'H', 'POS', 'DET', 'AA', 'HH']);
    const LOW_CODES = new Set(['L', 'LL']);
    const CATEGORY_FILTERS = ['all', 'flagged', 'quantitative', 'genomic'];
    const FILTER_KEY_BY_CATEGORY = { flagged: 'isFlagged', quantitative: 'isQuant', genomic: 'isGenomic' };
    const VIEW_MODES = ['split', 'clinical', 'json'];
    const VIEW_CLASS_BY_MODE = { clinical: 'view-clinical-only', json: 'view-json-only' };
    const CARD_BY_RESOURCE_TYPE = {
      Patient: 'card-patient',
      Practitioner: 'card-provider',
      Organization: 'card-organization',
      Specimen: 'card-specimen',
      DiagnosticReport: 'diagnostic-banner',
    };
    const HTML_ESCAPE_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
    const FHIR_SYSTEMS = {
      LOINC: 'http://loinc.org',
      INTERPRETATION: 'http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation',
      MRN: 'http://example.org/fhir/sid/mrn',
      SPECIMEN_ID: 'http://example.org/fhir/sid/specimen-id',
      US_NPI: 'http://hl7.org/fhir/sid/us-npi',
      CLIA: 'urn:oid:2.16.840.1.113883.4.7',
      CAP: 'urn:oid:2.16.840.1.113883.4.3.38',
    };
    const PLAIN_TEXT_GENDER_MAP = new Map([
      ['f', 'female'],
      ['female', 'female'],
      ['m', 'male'],
      ['male', 'male'],
      ['other', 'other'],
      ['non-binary', 'other'],
    ]);
    const HIGH_RISK_TRACK_GRADIENT = 'linear-gradient(to right, #86efac 0%, #86efac 65%, #fca5a5 65%, #fca5a5 100%)';
    const LOW_RISK_TRACK_GRADIENT = 'linear-gradient(to right, #fca5a5 0%, #fca5a5 35%, #86efac 35%, #86efac 100%)';
    const PANEL_CLASSIFICATION_RULES = [
      { pattern: /prostate|phi|psa/i, title: 'Prostate Health Index and Early Cancer Biomarker Panel', loinc: '72305-6' },
      { pattern: /colorectal|liquid biopsy|ctdna|sept9/i, title: 'Liquid Biopsy Colorectal ctDNA Early Screening Report', loinc: '94078-3' },
      { pattern: /hereditary|brca|genetic|ngs panel/i, title: 'Hereditary Cancer Risk 15-Gene NGS Panel', loinc: '79207-7' },
      { pattern: /early detection|mced|cancer signal/i, title: 'Multi-Cancer Early Detection Screening Report', loinc: '94076-7' },
    ];

    function appendChildrenBatched(container, nodes) {
      if (typeof document.createDocumentFragment === 'function') {
        const frag = document.createDocumentFragment();
        for (const node of nodes) frag.appendChild(node);
        container.appendChild(frag);
      } else {
        for (const node of nodes) container.appendChild(node);
      }
    }

    function showToast(message, duration = 3000) {
      const toast = document.getElementById('status-toast');
      if (!toast) return;
      if (toastTimerId && typeof clearTimeout === 'function') clearTimeout(toastTimerId);
      toast.textContent = message;
      toast.style.display = 'block';
      toastTimerId = setTimeout(() => {
        toast.style.display = 'none';
        toastTimerId = null;
      }, duration);
    }

    // HTML Escape helper to prevent XSS in innerHTML sinks
    function escapeHtml(val) {
      return String(val == null ? '' : val).replace(/[&<>"']/g, c => HTML_ESCAPE_MAP[c]);
    }

    // Safe localStorage wrappers (prevents SecurityError on strict file:// or sandboxed origins)
    function safeStorageGet(key) {
      try { return localStorage.getItem(key); } catch (_) { return null; }
    }
    function safeStorageSet(key, val) {
      try { localStorage.setItem(key, val); } catch (_) {}
    }

    const THEME_STORAGE_KEY = 'fhir_viewer_theme';
    const DARK_MEDIA_QUERY = '(prefers-color-scheme: dark)';
    const THEME_BUTTON_IDS = ['themeBtnLight', 'themeBtnDark', 'themeBtnSystem'];
    const VALID_THEMES = new Set(['light', 'dark', 'system']);
    let currentThemePreference = 'system';
    let themeButtons = [];

    function normalizeThemePreference(value) {
      return VALID_THEMES.has(value) ? value : 'system';
    }

    function getSystemPrefersDark() {
      try {
        return !!(window.matchMedia && window.matchMedia(DARK_MEDIA_QUERY).matches);
      } catch (_) {
        return false;
      }
    }

    function resolveEffectiveTheme(pref, systemPrefersDarkOverride) {
      if (pref !== 'system') return pref;
      const isSystemDark = typeof systemPrefersDarkOverride === 'boolean'
        ? systemPrefersDarkOverride
        : getSystemPrefersDark();
      return isSystemDark ? 'dark' : 'light';
    }

    function updateThemeButtons(pref) {
      for (const btn of themeButtons) {
        const isActive = btn.getAttribute('data-theme') === pref;
        btn.classList.toggle('active', isActive);
        btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      }
    }

    function applyEffectiveTheme(pref, systemPrefersDarkOverride) {
      document.documentElement.setAttribute('data-theme', resolveEffectiveTheme(pref, systemPrefersDarkOverride));
      updateThemeButtons(pref);
    }

    function setTheme(theme) {
      const pref = normalizeThemePreference(theme);
      currentThemePreference = pref;
      safeStorageSet(THEME_STORAGE_KEY, pref);
      applyEffectiveTheme(pref);
    }

    function bindSystemThemeListener() {
      if (!window.matchMedia) return;
      try {
        const mediaQuery = window.matchMedia(DARK_MEDIA_QUERY);
        if (!mediaQuery) return;
        const onSystemChange = (event) => {
          if (currentThemePreference !== 'system') return;
          const isDark = typeof event?.matches === 'boolean' ? event.matches : getSystemPrefersDark();
          applyEffectiveTheme('system', isDark);
        };
        if (typeof mediaQuery.addEventListener === 'function') {
          mediaQuery.addEventListener('change', onSystemChange);
        } else if (typeof mediaQuery.addListener === 'function') {
          mediaQuery.addListener(onSystemChange);
        }
      } catch (_) {}
    }

    function initTheme() {
      themeButtons = THEME_BUTTON_IDS.map(id => document.getElementById(id)).filter(Boolean);
      currentThemePreference = normalizeThemePreference(safeStorageGet(THEME_STORAGE_KEY));
      applyEffectiveTheme(currentThemePreference);

      for (const btn of themeButtons) {
        btn.addEventListener('click', () => setTheme(btn.getAttribute('data-theme')));
      }
      bindSystemThemeListener();
    }

    function syntaxHighlightJson(jsonObj) {
      if (!jsonObj) return '';
      const canCache = typeof jsonObj === 'object';
      if (canCache) {
        const cached = highlightedJsonCache.get(jsonObj);
        if (cached !== undefined) return cached;
      }
      const escaped = JSON.stringify(jsonObj, null, 2).replace(/[&<>]/g, c => HTML_ESCAPE_MAP[c]);
      const highlighted = escaped.replace(
        /("(\\u[a-zA-Z0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+\-]?\d+)?)/g,
        function (match) {
          const first = match[0];
          let cls = 'json-number';
          if (first === '"') {
            cls = match[match.length - 1] === ':' ? 'json-key' : 'json-string';
          } else if (first === 't' || first === 'f') {
            cls = 'json-boolean';
          } else if (first === 'n') {
            cls = 'json-null';
          }
          return '<span class="' + cls + '">' + match + '</span>';
        }
      );
      if (canCache) highlightedJsonCache.set(jsonObj, highlighted);
      return highlighted;
    }

    // Normalize common date strings to validated ISO YYYY-MM-DD (returns '' if invalid)
    function normalizeDateJs(raw) {
      if (!raw) return '';
      const s = String(raw).replace(/\(Age\s*\d+\)/i, '').trim().replace(/[.,;]+$/, '');
      const validYmd = (y, m, d) => {
        const dt = new Date(Date.UTC(y, m - 1, d));
        if (dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d) {
          return `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
        }
        return '';
      };
      const isoM = s.match(/(\d{4})[/.-](\d{1,2})[/.-](\d{1,2})/);
      if (isoM) return validYmd(parseInt(isoM[1], 10), parseInt(isoM[2], 10), parseInt(isoM[3], 10));
      const mdyM = s.match(/(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})/);
      if (mdyM) {
        const a = parseInt(mdyM[1], 10);
        const b = parseInt(mdyM[2], 10);
        const y = parseInt(mdyM[3], 10);
        return validYmd(y, a, b) || validYmd(y, b, a);
      }
      const monMap = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12 };
      const txtM = s.match(/([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})/);
      if (txtM) {
        const m = monMap[txtM[1].slice(0, 3).toLowerCase()];
        if (m) return validYmd(parseInt(txtM[3], 10), m, parseInt(txtM[2], 10));
      }
      return '';
    }

    function genUuid() {
      if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID();
      }
      return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
        const r = Math.random() * 16 | 0;
        const v = c === 'x' ? r : (r & 0x3 | 0x8);
        return v.toString(16);
      });
    }

    const uuidRef = (id) => ({ reference: `urn:uuid:${id}` });
    const makePostEntry = (resource) => ({
      fullUrl: `urn:uuid:${resource.id}`,
      resource,
      request: { method: 'POST', url: resource.resourceType },
    });

    function extractPlainTextPatient(rawText) {
      const nameMatch = rawText.match(/(?:Name|Patient):\s*([^\n:,]+?)(?=\s*,?\s*(?:Provider|DOB|Sex|Gender|Patient ID|MRN|Specimen|Facility)\b|$|\n)/i);
      const name = (nameMatch?.[1] && !nameMatch[1].toLowerCase().includes('information'))
        ? nameMatch[1].trim()
        : 'Unknown Patient';
      const dobMatch = rawText.match(/DOB:\s*([A-Za-z0-9\/\,\s\-\(\)Age]+?)(?=\s*,?\s*(?:Facility|Sex|Gender|Female|Male|Provider|Location|Collection|Patient ID|MRN)\b|$|\n)/i);
      const dob = dobMatch ? normalizeDateJs(dobMatch[1]) : '';
      const sexMatch = rawText.match(/(?:Sex|Gender):\s*([A-Za-z\-]+)/i);
      const sexRaw = sexMatch ? sexMatch[1].toLowerCase().trim() : '';
      const gender = PLAIN_TEXT_GENDER_MAP.get(sexRaw) || 'unknown';
      const idMatch = rawText.match(/(?:Patient ID|MRN|Subject ID):\s*([A-Za-z0-9\-]+)/i);
      const mrn = idMatch ? idMatch[1].trim() : `MRN-${Math.floor(100000 + Math.random() * 900000)}`;
      return { name, dob, gender, mrn };
    }

    function extractPlainTextSpecimen(rawText) {
      const idMatch = rawText.match(/(?:Specimen ID|Accession #|Sample ID):\s*([A-Za-z0-9\-]+)/i);
      const typeMatch = rawText.match(/(?:Specimen Type|Sample Type|Specimen):\s*([A-Za-z0-9\s\/\-]+?)(?=\s*,?\s*(?:ID|Specimen ID|Collection|Collected|Received|Volume|Tube)\b|$|\n)/i);
      const tubeMatch = rawText.match(/Tube:\s*([A-Za-z0-9\s\/\-\(\)\.]+?)(?=\s+(?:Collection|Received|Report)|$|\n)/i);
      const collMatch = rawText.match(/(?:Collection Date|Collected):\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Received|Report Date|DOB)\b|$|\n)/i);
      const recMatch = rawText.match(/Received Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Report Date|Specimen)\b|$|\n)/i);
      const repMatch = rawText.match(/Report Date:\s*([A-Za-z0-9\/\,\s\-]+?)(?=\s*,?\s*(?:Test|Result|Summary)\b|$|\n)/i);
      return {
        specId: idMatch ? idMatch[1].trim() : `SPEC-${Math.floor(10000 + Math.random() * 90000)}`,
        specType: typeMatch ? typeMatch[1].trim().replace(/,\s*$/, '') : 'Biological Specimen',
        specTube: tubeMatch ? tubeMatch[1].trim() : '',
        collDate: collMatch ? normalizeDateJs(collMatch[1]) : '',
        recDate: recMatch ? normalizeDateJs(recMatch[1]) : '',
        repDate: repMatch ? normalizeDateJs(repMatch[1]) : '',
      };
    }

    function extractPlainTextObservations(rawText, patientId, effectiveDate) {
      const observations = [];
      const hasCancerSignalNotDetected = /Cancer Signal Not Detected/i.test(rawText);
      const hasCancerSignalDetected = !hasCancerSignalNotDetected && /Cancer Signal Detected/i.test(rawText);
      if (hasCancerSignalDetected || hasCancerSignalNotDetected) {
        observations.push({
          resourceType: 'Observation',
          id: genUuid(),
          status: 'final',
          code: { coding: [{ system: FHIR_SYSTEMS.LOINC, code: '94076-7', display: 'Cancer signal methylation analysis in cell-free DNA' }], text: 'Cancer Signal Status' },
          subject: uuidRef(patientId),
          effectiveDateTime: effectiveDate,
          valueString: hasCancerSignalDetected ? 'Cancer Signal Detected' : 'Cancer Signal Not Detected',
          interpretation: [{
            coding: [{
              system: FHIR_SYSTEMS.INTERPRETATION,
              code: hasCancerSignalDetected ? 'A' : 'N',
              display: hasCancerSignalDetected ? 'Abnormal' : 'Normal',
            }],
          }],
        });
      }

      const origRegex = /Origin\s*(\d+):?\s*([A-Za-z\s]+?)\s*(?:\((\d+\%)\)|(\d+\%))/gi;
      let origMatch;
      while ((origMatch = origRegex.exec(rawText)) !== null) {
        const origNum = origMatch[1];
        const tissue = origMatch[2].trim();
        const freq = origMatch[3] || origMatch[4] || '';
        observations.push({
          resourceType: 'Observation',
          id: genUuid(),
          status: 'final',
          code: { coding: [{ system: FHIR_SYSTEMS.LOINC, code: '94077-5', display: `Predicted cancer signal origin ${origNum}` }], text: `Predicted Cancer Signal Origin ${origNum}` },
          subject: uuidRef(patientId),
          effectiveDateTime: effectiveDate,
          valueString: `${tissue} (${freq})`,
          component: [
            { code: { text: 'Tissue' }, valueString: tissue },
            { code: { text: 'Accuracy Frequency' }, valueString: freq },
          ],
          interpretation: [{ coding: [{ system: FHIR_SYSTEMS.INTERPRETATION, code: 'A', display: 'Abnormal' }] }],
        });
      }
      return observations;
    }

    function extractPlainTextMetadata(rawText) {
      // Only include Practitioner if found; do not fabricate missing governance identifiers
      const provMatch = rawText.match(/Provider:\s*([^\n:]+?)(?=\s*,?\s*(?:Specimen ID|Facility|NPI|Location|DOB|Collection)\b|$|\n)/i);
      const provName = (provMatch?.[1] && !provMatch[1].toLowerCase().includes('information'))
        ? provMatch[1].trim().replace(/,\s*$/, '')
        : '';
      const provNpi = rawText.match(/NPI:\s*([0-9]{10})/i)?.[1]?.trim() || '';

      const firstLine = (rawText.split('\n')[0] || '').replace(/\(SYNTHETIC[^\)]*\)?/i, '').trim();
      const facName = (firstLine && /laboratory|lab|diagnostics|genomics|reference/i.test(firstLine))
        ? firstLine
        : 'Clinical Diagnostic Laboratory';
      const cliaId = rawText.match(/CLIA(?:\s*ID)?:\s*([A-Za-z0-9]+)/i)?.[1]?.trim() || '';
      const capNum = rawText.match(/CAP(?:\s*Accr)?:\s*([0-9]+)/i)?.[1]?.trim() || '';

      const summaryMatch = rawText.match(/Test Result Summary[\s\S]+?(?:Result:\s*[^\n]+\n)?([\s\S]+?)(?=Cancer Signal Origin|Clinical Interpretation|Quantitative|Observations|Detailed Genetic Variant|Biomarker Findings|Test Results|Origin 1|Priority|Methodology|Laboratory Observations|$)/i);
      const concMatch = !summaryMatch?.[1]
        ? rawText.match(/Conclusion:\s*([\s\S]+?)(?=Recommended Next Steps|Methodology|Limitations|$)/i)
        : null;
      const conclusion = (summaryMatch?.[1] || concMatch?.[1] || 'Laboratory diagnostic panel complete.')
        .replace(/\n+/g, ' ')
        .trim();

      // Specific organ/assay panels matched before generic early detection
      const panelRule = PANEL_CLASSIFICATION_RULES.find(r => r.pattern.test(rawText));
      return {
        provName,
        provNpi,
        facName,
        cliaId,
        capNum,
        conclusion,
        panelTitle: panelRule ? panelRule.title : 'Laboratory Diagnostic Panel',
        panelLoinc: panelRule ? panelRule.loinc : '11502-2',
      };
    }

    function buildPlainTextPatientResource(pat, patientId) {
      const resource = {
        resourceType: 'Patient',
        id: patientId,
        name: [{ use: 'official', text: pat.name }],
        gender: pat.gender,
        identifier: [{ system: FHIR_SYSTEMS.MRN, value: pat.mrn }],
      };
      if (pat.dob) resource.birthDate = pat.dob;
      return resource;
    }

    function buildPlainTextOrganizationResource(meta, orgId) {
      const resource = { resourceType: 'Organization', id: orgId, name: meta.facName };
      const identifiers = [];
      if (meta.cliaId) identifiers.push({ system: FHIR_SYSTEMS.CLIA, value: meta.cliaId });
      if (meta.capNum) identifiers.push({ system: FHIR_SYSTEMS.CAP, value: meta.capNum });
      if (identifiers.length > 0) resource.identifier = identifiers;
      return resource;
    }

    function buildPlainTextSpecimenResource(spec, specimenId, patientId) {
      const resource = {
        resourceType: 'Specimen',
        id: specimenId,
        type: { text: spec.specType },
        identifier: [{ system: FHIR_SYSTEMS.SPECIMEN_ID, value: spec.specId }],
        subject: uuidRef(patientId),
      };
      if (spec.collDate) resource.collection = { collectedDateTime: spec.collDate };
      if (spec.recDate) resource.receivedTime = spec.recDate;
      if (spec.specTube) resource.container = [{ type: { text: spec.specTube } }];
      return resource;
    }

    // Client-side Heuristic Plain-Text Lab Parser to FHIR R4 Bundle
    function parseTextToFhirBundle(rawText) {
      rawText = String(rawText == null ? '' : rawText).replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
      const patientId = genUuid();
      const orgId = genUuid();
      const specimenId = genUuid();
      const reportId = genUuid();

      const pat = extractPlainTextPatient(rawText);
      const spec = extractPlainTextSpecimen(rawText);
      const meta = extractPlainTextMetadata(rawText);

      const todayIso = new Date().toISOString().split('T')[0];
      const effectiveDate = spec.collDate || spec.repDate || todayIso;
      const issuedInstant = spec.repDate ? `${spec.repDate}T00:00:00Z` : new Date().toISOString();
      const observations = extractPlainTextObservations(rawText, patientId, effectiveDate);

      const performers = [uuidRef(orgId)];
      const resources = [buildPlainTextPatientResource(pat, patientId)];
      if (meta.provName || meta.provNpi) {
        const practitionerId = genUuid();
        const practRes = {
          resourceType: 'Practitioner',
          id: practitionerId,
          name: [{ use: 'official', text: meta.provName || 'Ordering Physician' }],
        };
        if (meta.provNpi) practRes.identifier = [{ system: FHIR_SYSTEMS.US_NPI, value: meta.provNpi }];
        resources.push(practRes);
        performers.unshift(uuidRef(practitionerId));
      }

      const reportResource = {
        resourceType: 'DiagnosticReport',
        id: reportId,
        status: 'final',
        code: { coding: [{ system: FHIR_SYSTEMS.LOINC, code: meta.panelLoinc, display: meta.panelTitle }], text: meta.panelTitle },
        subject: uuidRef(patientId),
        effectiveDateTime: effectiveDate,
        issued: issuedInstant,
        performer: performers,
        specimen: [uuidRef(specimenId)],
        conclusion: meta.conclusion,
      };
      if (observations.length > 0) {
        reportResource.result = observations.map(obs => uuidRef(obs.id));
      }
      resources.push(
        buildPlainTextOrganizationResource(meta, orgId),
        buildPlainTextSpecimenResource(spec, specimenId, patientId),
        ...observations,
        reportResource,
      );

      return {
        resourceType: 'Bundle',
        id: 'bundle-' + Math.floor(100000 + Math.random() * 900000),
        type: 'transaction',
        timestamp: new Date().toISOString(),
        entry: resources.map(makePostEntry),
      };
    }

    function setCategoryFilter(category) {
      activeCategoryFilter = category;
      for (const cat of CATEGORY_FILTERS) {
        const pill = document.getElementById(`pill-${cat}`);
        if (!pill) continue;
        const isActive = category === cat;
        pill.classList.toggle('active', isActive);
        pill.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      }
      filterBiomarkers();
    }

    function filterBiomarkers() {
      const q = (document.getElementById('biomarker-search').value || '').toLowerCase();
      const filterKey = FILTER_KEY_BY_CATEGORY[activeCategoryFilter];
      for (const item of renderedBiomarkerIndex) {
        const visible = (!filterKey || item[filterKey]) && (!q || item.searchText.includes(q));
        if (item.visible !== visible) {
          item.visible = visible;
          item.el.style.display = visible ? 'flex' : 'none';
        }
      }
    }

    function getObsInterpCode(obs, fallback = '') {
      return String(obs?.interpretation?.[0]?.coding?.[0]?.code || fallback).toUpperCase();
    }

    function extractReportContext(bundle) {
      const refIndex = new Map();
      const putIfAbsent = (key, resource) => {
        if (key && !refIndex.has(key)) refIndex.set(key, resource);
      };

      const diagReports = [];
      const patients = [];
      const allObservations = [];
      const firstByType = {};

      for (const e of bundle.entry) {
        const r = e?.resource;
        if (!r || typeof r !== 'object') continue;
        putIfAbsent(e.fullUrl, r);
        if (r.id) {
          putIfAbsent(`${r.resourceType}/${r.id}`, r);
          putIfAbsent(`urn:uuid:${r.id}`, r);
        }
        const rt = r.resourceType;
        if (rt && !(rt in firstByType)) firstByType[rt] = r;
        if (rt === 'DiagnosticReport') diagReports.push(r);
        else if (rt === 'Patient') patients.push(r);
        else if (rt === 'Observation') allObservations.push(r);
      }

      const resolveRef = (ref) => (typeof ref === 'string' && ref ? (refIndex.get(ref) || null) : null);
      const diagReport = diagReports[0] || {};
      const singlePatient = patients.length <= 1;
      const fallbackResource = (type) => (singlePatient ? firstByType[type] : null) || {};

      // Scope linked resources strictly to the active DiagnosticReport so multi-patient bundles never mix records
      const patient = resolveRef(diagReport.subject?.reference) || patients[0] || {};
      const performerResources = Array.isArray(diagReport.performer)
        ? diagReport.performer.map(p => resolveRef(p?.reference)).filter(Boolean)
        : [];
      const practitioner = performerResources.find(r => r.resourceType === 'Practitioner') || fallbackResource('Practitioner');
      const organization = performerResources.find(r => r.resourceType === 'Organization') || fallbackResource('Organization');
      const specimen = resolveRef(diagReport.specimen?.[0]?.reference) || fallbackResource('Specimen');

      let observations = [];
      if (Array.isArray(diagReport.result) && diagReport.result.length > 0) {
        observations = diagReport.result
          .map(r => resolveRef(r?.reference))
          .filter(r => r && r.resourceType === 'Observation');
      } else if (singlePatient) {
        observations = allObservations;
      }

      return { diagReports, patients, diagReport, patient, practitioner, organization, specimen, observations };
    }

    function renderDiagnosticBanner(diagReport, observations) {
      const conclusion = String(diagReport.conclusion || diagReport.code?.text || 'Diagnostic Report').trim();
      const firstSentence = conclusion.split(/\.(?:\s|$)|\n/)[0].trim() || conclusion;
      const hasAbnormalObs = observations.some(obs => {
        const code = getObsInterpCode(obs);
        return ABNORMAL_HIGH_CODES.has(code) || LOW_CODES.has(code);
      });

      const hasNegatedFinding =
        /\b(?:no|not|negative\s+for|without|absence\s+of)\s+(?:a\s+|any\s+)?(?:cancer\s+signal|pathogenic(?:\s+\w+){0,2}\s+variant|likely\s+pathogenic|positive)\b/i.test(firstSentence)
        || /\bcancer\s+signal\s+(?:was\s+)?not\s+detected\b/i.test(firstSentence);
      const hasFalsePositiveOnly = /\bfalse[- ]positive\b/i.test(firstSentence);
      const isPathogenicOrDetected = !hasNegatedFinding && !hasFalsePositiveOnly && (
        /\bcancer\s+signal\s+(?:was\s+)?detected\b|\bpathogenic(?:\s+\w+){0,2}\s+variant\b|\bpositive\b/i.test(firstSentence)
      );
      const hasNegatedElevated = /\b(?:no|not)\s+(?:elevated|high\s+risk)\b/i.test(firstSentence);
      const isElevatedRisk = !hasNegatedElevated && (
        /\belevated\s+(?:prostate\s+health\s+index|risk|probability|circulating)\b|\bhigh\s+risk\b/i.test(firstSentence)
      );

      const banner = document.getElementById('diagnostic-banner');
      const bannerTitle = document.getElementById('banner-title');
      const bannerSubtitle = document.getElementById('banner-subtitle');
      const bannerFlag = document.getElementById('banner-flag');

      if (isPathogenicOrDetected) {
        banner.className = 'result-banner status-abnormal';
        bannerFlag.textContent = 'Abnormal / Pathogenic';
      } else if (isElevatedRisk || hasAbnormalObs) {
        banner.className = 'result-banner status-elevated';
        bannerFlag.textContent = 'Elevated Risk / Abnormal Finding';
      } else {
        banner.className = 'result-banner status-normal';
        bannerFlag.textContent = 'Normal / Negative';
      }

      bannerTitle.textContent = diagReport.code?.text || 'Laboratory Diagnostic Panel';
      bannerSubtitle.textContent = firstSentence.length > 150 ? firstSentence.substring(0, 150) + '...' : firstSentence;
    }

    function computeAgeSuffix(patDob, refRaw) {
      if (typeof patDob !== 'string' || !patDob) return '';
      const dobParts = patDob.split('-').map(p => parseInt(p, 10));
      if (!Number.isFinite(dobParts[0])) return '';
      const refDate = refRaw && !isNaN(Date.parse(refRaw)) ? new Date(refRaw) : new Date();
      let age = refDate.getUTCFullYear() - dobParts[0];
      if (dobParts.length >= 3 && Number.isFinite(dobParts[1]) && Number.isFinite(dobParts[2])) {
        const refMonth = refDate.getUTCMonth() + 1;
        const refDay = refDate.getUTCDate();
        if (refMonth < dobParts[1] || (refMonth === dobParts[1] && refDay < dobParts[2])) {
          age -= 1;
        }
      }
      return age >= 0 ? ` (Age ${age})` : '';
    }

    function formatHumanName(nameList, fallback) {
      const first = Array.isArray(nameList) ? nameList[0] : null;
      if (!first || typeof first !== 'object') return fallback;
      if (typeof first.text === 'string' && first.text.trim()) return first.text.trim();
      const parts = [];
      if (Array.isArray(first.given)) {
        for (const g of first.given) {
          if (typeof g === 'string' && g.trim()) parts.push(g.trim());
        }
      }
      if (typeof first.family === 'string' && first.family.trim()) parts.push(first.family.trim());
      return parts.join(' ') || fallback;
    }

    function renderDemographicsCards({ diagReport, patient, specimen, practitioner, organization }) {
      const patName = formatHumanName(patient.name, 'Unknown Patient');
      const patDob = patient.birthDate || 'N/A';
      const patGender = String(patient.gender || 'Unknown').toUpperCase();
      const patMrn = patient.identifier?.[0]?.value || 'N/A';
      const ageStr = computeAgeSuffix(patient.birthDate, diagReport.issued || diagReport.effectiveDateTime || '');

      document.getElementById('patient-name').textContent = patName;
      document.getElementById('patient-details').textContent = `DOB: ${patDob}${ageStr} | ${patGender} | MRN: ${patMrn}`;
      document.getElementById('header-patient-tag').textContent = `${patName} | ${patMrn}`;

      const specType = specimen.type?.text || specimen.type?.coding?.[0]?.display || 'Biological Specimen';
      const specId = specimen.identifier?.[0]?.value || 'N/A';
      const specTube = specimen.container?.[0]?.type?.text || '';
      const specCollDate = specimen.collection?.collectedDateTime || diagReport.effectiveDateTime || 'N/A';
      const specRecDate = specimen.receivedTime || specCollDate;
      const specRepDate = diagReport.issued || diagReport.effectiveDateTime || 'N/A';

      document.getElementById('specimen-type').textContent = specType + (specTube ? ` | ${specTube}` : '');
      document.getElementById('specimen-details').textContent = `Specimen ID: ${specId}`;
      document.getElementById('time-collected').textContent = specCollDate;
      document.getElementById('time-received').textContent = specRecDate;
      document.getElementById('time-reported').textContent = specRepDate;

      const docName = formatHumanName(practitioner.name, 'Ordering Clinician');
      const docNpi = practitioner.identifier?.[0]?.value || 'N/A';
      document.getElementById('provider-name').textContent = docName;
      document.getElementById('provider-details').textContent = `NPI: ${docNpi} | Clinical Diagnostics`;

      const orgName = organization.name || 'Testing Clinical Laboratory';
      const orgIds = Array.isArray(organization.identifier)
        ? organization.identifier.filter(i => i && typeof i === 'object')
        : [];
      const cliaIdObj = orgIds.find(i => String(i.system || '').includes('4.7')) || orgIds[0] || {};
      const capObj = orgIds.find(i => String(i.system || '').includes('4.3.38')) || {};
      const cliaVal = cliaIdObj.value || 'N/A';
      const capVal = capObj.value || 'N/A';
      const orgAddr = organization.address?.[0]?.text || '';

      document.getElementById('org-name').textContent = orgName;
      document.getElementById('org-details').innerHTML = `CLIA ID: ${escapeHtml(cliaVal)} | CAP Accr: ${escapeHtml(capVal)}${orgAddr ? '<br/>' + escapeHtml(orgAddr) : ''}`;
    }

    function formatRefDisplay(refText, low, high, unitSuffix) {
      if (refText) return refText;
      if (low !== null && high !== null) return `${low} - ${high}${unitSuffix}`;
      if (high !== null) return `< ${high}${unitSuffix}`;
      if (low !== null) return `> ${low}${unitSuffix}`;
      return 'Reference Range N/A';
    }

    function parseReferenceBounds(rr) {
      const parseRefNum = (s) => {
        const v = parseFloat(String(s).replace(/,/g, ''));
        return Number.isFinite(v) ? v : null;
      };
      let low = (typeof rr.low?.value === 'number' && Number.isFinite(rr.low.value)) ? rr.low.value : null;
      let high = (typeof rr.high?.value === 'number' && Number.isFinite(rr.high.value)) ? rr.high.value : null;
      const refText = rr.text || '';

      if (high === null) {
        const lessM = refText.match(/<[=\s]*(\d+(?:,\d{3})*(?:\.\d+)?)/);
        if (lessM) high = parseRefNum(lessM[1]);
      }
      if (low === null) {
        const grtM = refText.match(/>[=\s]*(\d+(?:,\d{3})*(?:\.\d+)?)/);
        if (grtM) low = parseRefNum(grtM[1]);
      }
      if (low === null && high === null) {
        const rangeM = refText.match(/(\d+(?:,\d{3})*(?:\.\d+)?)\s*-\s*(\d+(?:,\d{3})*(?:\.\d+)?)/);
        if (rangeM) {
          low = parseRefNum(rangeM[1]);
          high = parseRefNum(rangeM[2]);
        }
      }
      return { low, high, refText };
    }

    function computeGaugeTrack(numVal, low, high, interpUpper) {
      const clampPct = (val, min, max, fallback = 40) => {
        const clamped = Math.min(max, Math.max(min, val));
        return Number.isFinite(clamped) ? clamped : fallback;
      };
      if (interpUpper === 'H' || interpUpper === 'HH' || (high !== null && numVal > high)) {
        const pct = (high !== null && high > 0) ? clampPct(70 + ((numVal - high) / high) * 25, 72, 95, 85) : 85;
        return { pct, trackGradient: HIGH_RISK_TRACK_GRADIENT };
      }
      if (LOW_CODES.has(interpUpper) || (low !== null && numVal < low)) {
        const pct = (low !== null && low > 0) ? clampPct(30 - ((low - numVal) / low) * 20, 5, 30, 15) : 15;
        return { pct, trackGradient: LOW_RISK_TRACK_GRADIENT };
      }
      if (low !== null && high !== null && high > low) {
        return { pct: clampPct(10 + ((numVal - low) / (high - low)) * 50, 10, 60), trackGradient: HIGH_RISK_TRACK_GRADIENT };
      }
      if (high !== null && high > 0) {
        return { pct: clampPct((numVal / high) * 50, 10, 55), trackGradient: HIGH_RISK_TRACK_GRADIENT };
      }
      return { pct: 40, trackGradient: HIGH_RISK_TRACK_GRADIENT };
    }

    function buildRangeGaugeHtml(numVal, rr, unit, interpUpper) {
      const { low, high, refText } = parseReferenceBounds(rr);
      const { pct, trackGradient } = computeGaugeTrack(numVal, low, high, interpUpper);
      const unitSuffix = unit ? ` ${unit}` : '';
      const refDisplay = formatRefDisplay(refText, low, high, unitSuffix);

      return `
        <div class="range-gauge">
          <div class="gauge-bar-track" style="background: ${trackGradient};">
            <div class="gauge-pointer" style="left: ${pct}%;"></div>
          </div>
          <div class="gauge-labels">
            <span>Ref: ${escapeHtml(refDisplay)}</span>
            <span>Result: ${escapeHtml(numVal)}${escapeHtml(unitSuffix)}</span>
          </div>
        </div>
      `;
    }

    function resolveFlagClass(isFlagAbnormal, isFlagLow) {
      if (isFlagAbnormal) return 'flag-high';
      if (isFlagLow) return 'flag-low';
      return 'flag-normal';
    }

    function buildSpecializedObservationHtml(obs, obsName, displayVal, numVal, unit, interpUpper) {
      if (numVal !== null) {
        return buildRangeGaugeHtml(numVal, obs.referenceRange?.[0] || {}, unit, interpUpper);
      }
      if (/predicted cancer signal origin/i.test(obsName)) {
        const pctM = displayVal.match(/(\d+(?:\.\d+)?)\s*%/);
        const rawPct = pctM ? parseFloat(pctM[1]) : 0;
        const pctVal = Number.isFinite(rawPct) ? Math.max(0, Math.min(100, rawPct)) : 0;
        return `
          <div class="origin-progress-bar">
            <div class="origin-progress-fill" style="width: ${pctVal}%;"></div>
          </div>
        `;
      }
      if (Array.isArray(obs.component) && obs.component.length > 0) {
        const chips = obs.component.map(c => {
          const cName = c?.code?.text || 'Detail';
          const cVal = c?.valueString || '';
          return `<span class="variant-chip"><strong>${escapeHtml(cName)}:</strong> ${escapeHtml(cVal)}</span>`;
        }).join('');
        return `<div class="variant-chips-container">${chips}</div>`;
      }
      return '';
    }

    function extractObservationValue(obs) {
      if (typeof obs.valueQuantity?.value === 'number' && Number.isFinite(obs.valueQuantity.value)) {
        return { displayVal: String(obs.valueQuantity.value), unit: obs.valueQuantity.unit || '', numVal: obs.valueQuantity.value };
      }
      if (typeof obs.valueInteger === 'number' && Number.isFinite(obs.valueInteger)) {
        return { displayVal: String(obs.valueInteger), unit: '', numVal: obs.valueInteger };
      }
      if (typeof obs.valueBoolean === 'boolean') {
        return { displayVal: obs.valueBoolean ? 'True' : 'False', unit: '', numVal: null };
      }
      if (obs.valueCodeableConcept && typeof obs.valueCodeableConcept === 'object') {
        const displayVal = String(
          obs.valueCodeableConcept.text
          || obs.valueCodeableConcept.coding?.[0]?.display
          || obs.valueCodeableConcept.coding?.[0]?.code
          || 'N/A'
        );
        return { displayVal, unit: '', numVal: null };
      }
      if (obs.valueString) {
        return { displayVal: String(obs.valueString), unit: '', numVal: null };
      }
      return { displayVal: 'N/A', unit: '', numVal: null };
    }

    function classifyObservation(obs, obsName, displayVal, numVal) {
      const interpUpper = getObsInterpCode(obs, 'N');
      const interpText = obs.interpretation?.[0]?.text
        || obs.interpretation?.[0]?.coding?.[0]?.display
        || INTERP_DISPLAY_MAP[interpUpper]
        || (interpUpper && interpUpper !== 'N' ? interpUpper : 'Normal');
      const interpTextLower = interpText.toLowerCase();
      const hasNegatedInterpText = /\b(?:no|not|non[- ]?)\s*(?:abnormal|pathogenic)\b/i.test(interpTextLower);
      const isFlagAbnormal = ABNORMAL_HIGH_CODES.has(interpUpper)
        || (!hasNegatedInterpText && (interpTextLower.includes('abnormal') || interpTextLower.includes('pathogenic')));
      const isFlagLow = LOW_CODES.has(interpUpper);
      return {
        interpUpper,
        interpText,
        isFlagAbnormal,
        isFlagLow,
        isFlagged: isFlagAbnormal || isFlagLow,
        isQuant: numVal !== null,
        isGenomic: /brca|kras|braf|tp53|palb2|chek2|cdh1|sept9|variant|mutation|gene/i.test(obsName)
          || /c\.|p\.|vaf|pathogenic/i.test(displayVal),
      };
    }

    function buildBiomarkerRow(obs, idx) {
      const obsName = obs.code?.text || obs.code?.coding?.[0]?.display || `Observation ${idx + 1}`;
      const loincCode = obs.code?.coding?.[0]?.code || 'Local';
      const { displayVal, unit, numVal } = extractObservationValue(obs);
      const {
        interpUpper,
        interpText,
        isFlagAbnormal,
        isFlagLow,
        isFlagged,
        isQuant,
        isGenomic,
      } = classifyObservation(obs, obsName, displayVal, numVal);
      const searchText = `${obsName} ${loincCode} ${displayVal} ${interpText}`.toLowerCase();

      const row = document.createElement('div');
      row.className = 'biomarker-row';
      row.id = obs.id ? `obs-card-${obs.id}` : `obs-card-idx-${idx}`;
      row.setAttribute('tabindex', '0');
      row.setAttribute('data-search-text', searchText);
      row.setAttribute('data-is-flagged', isFlagged ? 'true' : 'false');
      row.setAttribute('data-is-quant', isQuant ? 'true' : 'false');
      row.setAttribute('data-is-genomic', isGenomic ? 'true' : 'false');
      row.onclick = () => inspectResourceObject(obs);
      row.onkeydown = (ev) => activateOnKeydown(ev, () => inspectResourceObject(obs));

      const specializedHtml = buildSpecializedObservationHtml(obs, obsName, displayVal, numVal, unit, interpUpper);
      row.innerHTML = `
        <div class="biomarker-header">
          <div>
            <span class="biomarker-name">${escapeHtml(obsName)}</span>
            <span class="biomarker-code-badge">LOINC: ${escapeHtml(loincCode)}</span>
          </div>
          <div style="display: flex; align-items: center; gap: 8px;">
            <div class="biomarker-result-val">${escapeHtml(displayVal)} <span class="biomarker-unit">${escapeHtml(unit)}</span></div>
            <span class="flag-badge ${resolveFlagClass(isFlagAbnormal, isFlagLow)}">${escapeHtml(interpText)}</span>
          </div>
        </div>
        ${specializedHtml}
      `;
      return { el: row, searchText, isFlagged, isQuant, isGenomic, visible: true };
    }

    function extractRecommendationsFromConclusion(fullText) {
      const rawRecMatch = fullText.match(/Recommended Next Steps:?[\s\S]+?(?=Methodology|Limitations|Laboratory Director|$)/i);
      if (!rawRecMatch) return [];
      const recLines = [];
      for (const line of rawRecMatch[0].split('\n')) {
        const cleanLine = line.replace(/^-\s*|^Recommended Next Steps:?\s*/i, '').trim();
        if (cleanLine.length > 10) recLines.push(cleanLine);
      }
      return recLines;
    }

    function renderClinicalNarrative(diagReport) {
      // Never fabricate clinical advice if none extracted
      const recsContainer = document.getElementById('recommendations-list');
      recsContainer.innerHTML = '';

      const fullText = diagReport.conclusion || '';
      const recLines = extractRecommendationsFromConclusion(fullText);
      const recNodes = [];
      if (recLines.length === 0) {
        const item = document.createElement('div');
        item.className = 'recommendation-item';
        item.textContent = 'No specific recommendations extracted from report.';
        recNodes.push(item);
      } else {
        for (const rec of recLines) {
          const item = document.createElement('div');
          item.className = 'recommendation-item';
          item.innerHTML = `<strong>-</strong> ${escapeHtml(rec)}`;
          recNodes.push(item);
        }
      }
      appendChildrenBatched(recsContainer, recNodes);

      const methMatch = fullText.match(/Methodology:\s*([\s\S]+?)(?=Limitations|Laboratory Director|$)/i);
      const limMatch = fullText.match(/Limitations:\s*([\s\S]+?)(?=Laboratory Director|Methodology|$)/i);
      document.getElementById('methodology-text').textContent = methMatch ? methMatch[1].trim() : 'Not specified in report.';
      document.getElementById('limitations-text').textContent = limMatch ? limMatch[1].trim() : 'Not specified in report.';
    }

    function renderDashboard(bundle) {
      if (!bundle || typeof bundle !== 'object' || Array.isArray(bundle)) return;
      if (!bundle.entry && bundle.resourceType && bundle.resourceType !== 'Bundle') {
        bundle = { resourceType: 'Bundle', type: 'collection', entry: [{ resource: bundle }] };
      }
      if (!Array.isArray(bundle.entry)) return;
      ACTIVE_BUNDLE = bundle;
      currentSelectedResource = null;
      activeTabEl = null;
      bundleTabEl = null;
      activeCardEl = null;

      const ctx = extractReportContext(bundle);
      activeResourceByType = new Map();
      for (const r of [ctx.diagReport, ctx.patient, ctx.practitioner, ctx.organization, ctx.specimen]) {
        if (r && r.resourceType) activeResourceByType.set(r.resourceType, r);
      }

      if (ctx.diagReports.length > 1 || ctx.patients.length > 1) {
        showToast(`Multi-report bundle detected (${Math.max(ctx.diagReports.length, ctx.patients.length)} reports). Showing first report only.`, 5000);
      }

      renderDiagnosticBanner(ctx.diagReport, ctx.observations);
      renderDemographicsCards(ctx);

      document.getElementById('obs-count-badge').textContent = `${ctx.observations.length} Observations`;
      const obsContainer = document.getElementById('biomarkers-list');
      obsContainer.innerHTML = '';
      renderedBiomarkerIndex = ctx.observations.map((obs, idx) => buildBiomarkerRow(obs, idx));
      appendChildrenBatched(obsContainer, renderedBiomarkerIndex.map(item => item.el));
      const searchInput = document.getElementById('biomarker-search');
      if (searchInput) searchInput.value = '';
      setCategoryFilter('all');

      renderClinicalNarrative(ctx.diagReport);
      buildResourceTabs(bundle);
      if (activeResourceByType.has('DiagnosticReport')) {
        inspectResource('DiagnosticReport');
      } else {
        inspectBundle();
      }
    }

    function buildResourceTabs(bundle) {
      const tabsBar = document.getElementById('resource-tabs-bar');
      tabsBar.innerHTML = '';
      tabByResource = new WeakMap();

      const btnAll = document.createElement('button');
      btnAll.type = 'button';
      btnAll.className = 'tab-btn active';
      btnAll.id = 'tab-bundle';
      btnAll.textContent = 'Bundle (Full)';
      btnAll.onclick = () => inspectBundle();
      bundleTabEl = btnAll;
      activeTabEl = btnAll;

      const tabNodes = [btnAll];
      let tabIdx = 0;
      for (const e of bundle.entry) {
        const r = e?.resource;
        if (!r || typeof r !== 'object') continue;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'tab-btn';
        btn.id = `tab-res-${tabIdx++}`;
        btn.textContent = (r.resourceType === 'Observation' && r.code?.text)
          ? `Obs: ${r.code.text.substring(0, 14)}...`
          : (r.resourceType || 'Resource');
        btn.onclick = () => inspectResourceObject(r);
        tabByResource.set(r, btn);
        tabNodes.push(btn);
      }
      appendChildrenBatched(tabsBar, tabNodes);
    }

    function showInInspector(obj, typeLabel, idLabel, tabEl) {
      currentSelectedResource = obj;
      document.getElementById('inspected-resource-type').textContent = typeLabel;
      document.getElementById('inspected-resource-id').textContent = idLabel;
      document.getElementById('json-display').innerHTML = syntaxHighlightJson(obj);
      setActiveTabEl(tabEl);
    }

    function inspectBundle() {
      if (ACTIVE_BUNDLE === currentSelectedResource) return;
      showInInspector(ACTIVE_BUNDLE, 'Bundle', ACTIVE_BUNDLE.id || 'Transaction', bundleTabEl);
      clearActiveCards();
    }

    function inspectResource(type) {
      const resource = activeResourceByType.get(type);
      if (resource) inspectResourceObject(resource);
    }

    function activateOnKeydown(event, action) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        action();
      }
    }

    function handleCardKeydown(event, resourceType) {
      activateOnKeydown(event, () => inspectResource(resourceType));
    }

    function inspectResourceObject(resource) {
      if (resource === currentSelectedResource) return;
      showInInspector(resource, resource.resourceType || 'Resource', resource.id || 'id: N/A', tabByResource.get(resource) || null);
      highlightCard(resource);
    }

    function setActiveTabEl(nextTab) {
      if (activeTabEl === nextTab) return;
      if (activeTabEl) activeTabEl.classList.remove('active');
      if (nextTab) nextTab.classList.add('active');
      activeTabEl = nextTab;
    }

    function highlightCard(resource) {
      clearActiveCards();
      const cardId = CARD_BY_RESOURCE_TYPE[resource.resourceType]
        || (resource.resourceType === 'Observation' && resource.id ? `obs-card-${resource.id}` : null);
      if (!cardId) return;
      const el = document.getElementById(cardId);
      if (el) {
        el.classList.add('active-resource');
        activeCardEl = el;
      }
    }

    function clearActiveCards() {
      if (activeCardEl) {
        activeCardEl.classList.remove('active-resource');
        activeCardEl = null;
      }
    }

    function setViewMode(mode) {
      const main = document.getElementById('main-container');
      for (const m of VIEW_MODES) {
        const btn = document.getElementById(`btn-view-${m}`);
        if (!btn) continue;
        const isActive = mode === m;
        btn.classList.toggle('active', isActive);
        btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      }
      main.className = VIEW_CLASS_BY_MODE[mode] || '';
      if (mode === 'json' && !currentSelectedResource) {
        inspectBundle();
      }
    }

    function fallbackCopyText(text, callback) {
      const textArea = document.createElement('textarea');
      textArea.value = text;
      textArea.style.position = 'fixed';
      textArea.style.top = '-9999px';
      textArea.style.left = '-9999px';
      document.body.appendChild(textArea);
      textArea.focus();
      textArea.select();
      try {
        const successful = document.execCommand('copy');
        if (successful && callback) callback();
      } catch (err) {
        console.error('Fallback copy failed', err);
      }
      document.body.removeChild(textArea);
    }

    function flashButtonFeedback(btn, tempLabel, resetLabel, bgColor = '') {
      if (!btn) return;
      const prevTimer = buttonFeedbackTimers.get(btn);
      if (prevTimer && typeof clearTimeout === 'function') clearTimeout(prevTimer);
      btn.textContent = tempLabel;
      if (bgColor) btn.style.backgroundColor = bgColor;
      const timerId = setTimeout(() => {
        btn.textContent = resetLabel;
        if (bgColor) btn.style.backgroundColor = '';
        buttonFeedbackTimers.delete(btn);
      }, 2000);
      buttonFeedbackTimers.set(btn, timerId);
    }

    function copyActiveJson() {
      const targetObj = currentSelectedResource || ACTIVE_BUNDLE;
      if (!targetObj) return;
      const str = JSON.stringify(targetObj, null, 2);
      const onCopied = () => flashButtonFeedback(document.getElementById('btn-copy-json'), 'Copied!', 'Copy JSON', '#16a34a');

      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(str).then(onCopied).catch(() => {
          fallbackCopyText(str, onCopied);
        });
      } else {
        fallbackCopyText(str, onCopied);
      }
    }

    function downloadBundleJson() {
      const targetObj = ACTIVE_BUNDLE;
      if (!targetObj) return;
      const jsonStr = JSON.stringify(targetObj, null, 2);
      const safeStem = (targetObj.id ? String(targetObj.id).replace(/[^A-Za-z0-9._-]/g, '_') : '') || 'fhir_bundle';
      const filename = `${safeStem}.json`;

      try {
        const blob = new Blob([jsonStr], { type: 'application/json;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.style.display = 'none';
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();

        setTimeout(() => {
          document.body.removeChild(a);
          window.URL.revokeObjectURL(url);
        }, 150);

        flashButtonFeedback(document.getElementById('btn-download-json'), 'Downloaded!', 'Download JSON');
      } catch (e) {
        console.error('Blob download failed, fallback to data URI', e);
        const dataStr = 'data:text/json;charset=utf-8,' + encodeURIComponent(jsonStr);
        const a = document.createElement('a');
        a.href = dataStr;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
      }
    }

    // Drag and Drop & File Upload (JSON, TXT, CSV; PDF rejected with CLI hint)
    function handleFileSelect(e) {
      const file = e.target.files?.[0];
      if (file) processUploadedFile(file);
      if (e.target) e.target.value = '';
    }

    function handleUploadedPayload(payloadText, fileName, isJson) {
      try {
        const cleanText = String(payloadText == null ? '' : payloadText).replace(/^\uFEFF/, '');
        if (isJson) {
          const parsed = JSON.parse(cleanText);
          if (
            !parsed
            || typeof parsed !== 'object'
            || Array.isArray(parsed)
            || typeof parsed.resourceType !== 'string'
            || !parsed.resourceType.trim()
            || (parsed.resourceType === 'Bundle' && !Array.isArray(parsed.entry))
          ) {
            throw new Error('JSON must be a FHIR Bundle or Resource object.');
          }
          renderDashboard(parsed);
          showToast(`Loaded FHIR JSON bundle: ${fileName}`);
          return;
        }
        renderDashboard(parseTextToFhirBundle(cleanText));
        showToast(`Extracted and converted report: ${fileName}`);
      } catch (err) {
        const prefix = isJson ? 'Error parsing uploaded JSON file: ' : 'Error converting report to FHIR: ';
        showToast(prefix + err.message, 6000);
      }
    }

    function processUploadedFile(file) {
      const fileName = (file.name || '').toLowerCase();
      if (fileName.endsWith('.pdf')) {
        showToast('Direct PDF binary parsing requires the Python CLI (scripts/visualize.py). Upload FHIR JSON or plain text.', 6000);
        return;
      }

      showToast(`Processing file: ${file.name}...`);
      const isJson = fileName.endsWith('.json');
      const reader = new FileReader();
      reader.onload = (event) => handleUploadedPayload(event.target.result, file.name, isJson);
      reader.readAsText(file);
    }

    window.addEventListener('dragover', (e) => {
      e.preventDefault();
      document.body.classList.add('drag-active');
    });

    window.addEventListener('dragleave', (e) => {
      if (e.clientX === 0 || e.clientY === 0) {
        document.body.classList.remove('drag-active');
      }
    });

    window.addEventListener('drop', (e) => {
      e.preventDefault();
      document.body.classList.remove('drag-active');
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
        processUploadedFile(e.dataTransfer.files[0]);
      }
    });

    function startApp() {
      initTheme();
      renderDashboard(ACTIVE_BUNDLE);
    }

    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', startApp);
    } else {
      startApp();
    }
  </script>
</body>
</html>
"""


_HTML_PREFIX, _HTML_SUFFIX = HTML_TEMPLATE.split("__ACTIVE_BUNDLE_JSON__", 1)


@contextmanager
def atomic_output_file(
    dest: Path,
    *,
    mode: str = "w",
    encoding: Optional[str] = "utf-8",
) -> Iterator[Any]:
    """Yields an open sibling temp file and atomically replaces `dest` after close (Windows-safe)."""
    if dest.is_dir():
        raise IsADirectoryError(f"Output path is an existing directory: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[str] = None
    file_encoding = None if "b" in mode else encoding
    try:
        with tempfile.NamedTemporaryFile(
            mode=mode,
            encoding=file_encoding,
            dir=dest.parent,
            prefix=f".{dest.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            yield f
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path is not None:
            with suppress(OSError):
                os.unlink(tmp_path)


def generate_html_dashboard(bundle: Dict[str, Any], output_html_path: str = DEFAULT_VIEWER_PATH) -> str:
    """
    Generates a dedicated Web UI Dashboard from an extracted HL7 FHIR Bundle.

    Args:
        bundle: The extracted and converted FHIR R4 Bundle dictionary for this report.
        output_html_path: Relative destination path for the generated HTML file.

    Returns:
        Relative path to the created HTML file.
    """
    if not isinstance(bundle, dict):
        raise ValueError("FHIR bundle must be a JSON object dictionary.")

    # Escape characters that can break out of an inline <script> block or break JS string literals
    bundle_json_str = json.dumps(bundle, separators=(",", ":"), allow_nan=False).translate(_HTML_SCRIPT_JSON_ESCAPE)

    with atomic_output_file(Path(output_html_path)) as f:
        f.writelines((_HTML_PREFIX, bundle_json_str, _HTML_SUFFIX))
    return output_html_path


def sync_default_viewer_mirror(html_path: str) -> Optional[Path]:
    """Syncs `skills/lab-report-to-fhir/ui/fhir_viewer.html` when targeting the default viewer path."""
    src_resolved = Path(html_path).resolve()
    skills_dir = Path("skills") / "lab-report-to-fhir"
    if src_resolved != Path(DEFAULT_VIEWER_PATH).resolve() or not skills_dir.is_dir():
        return None
    skills_ui_path = skills_dir / "ui" / "fhir_viewer.html"
    if skills_ui_path.resolve() == src_resolved:
        return None
    with open(html_path, "rb") as src_f, atomic_output_file(skills_ui_path, mode="wb") as dst_f:
        shutil.copyfileobj(src_f, dst_f)
    return skills_ui_path


def open_in_browser(html_path: str) -> bool:
    """Opens the generated HTML visualizer in the default system web browser."""
    return webbrowser.open(Path(html_path).resolve().as_uri())


def _load_bundle_for_visualizer(input_file: str) -> Dict[str, Any]:
    """Loads a FHIR Bundle from a JSON file or converts a lab report PDF."""
    in_path = Path(input_file)
    if not in_path.is_file():
        raise FileNotFoundError(f"Input file '{input_file}' does not exist.")

    ext = in_path.suffix.lower()
    if ext == ".json":
        with in_path.open("r", encoding="utf-8-sig") as f:
            bundle = json.load(f, parse_constant=reject_json_constant)
        if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle" or not isinstance(bundle.get("entry"), list):
            raise ValueError(f"'{input_file}' is not a valid FHIR Bundle JSON object.")
        print(f"Loaded FHIR JSON bundle from: {input_file}")
        return bundle

    if ext == ".pdf":
        from src.fhir_builder import convert_parsed_data_to_fhir
        from src.parser import parse_lab_report_file

        print(f"Extracting clinical data from: {input_file}")
        parsed_data = parse_lab_report_file(input_file)
        bundle = convert_parsed_data_to_fhir(parsed_data)
        print(f"Converted {input_file} into FHIR Bundle ({len(bundle.get('entry', []))} resources).")
        return bundle

    raise ValueError(f"Unsupported file format '{ext}'. Expected .json or .pdf.")


def main() -> None:
    """CLI entrypoint for generating the report-specific Web UI Dashboard."""
    parser = argparse.ArgumentParser(description="Generate report-specific Web UI Dashboard from a lab report PDF or FHIR JSON.")
    parser.add_argument("input_file", nargs="?", default="reports/synthetic_cancer_lab_report.pdf", help="Path to input lab report PDF or FHIR JSON file (default: reports/synthetic_cancer_lab_report.pdf).")
    parser.add_argument("-o", "--output", default=DEFAULT_VIEWER_PATH, help=f"Path to output HTML dashboard (default: {DEFAULT_VIEWER_PATH}).")
    parser.add_argument("--no-open", action="store_true", help="Generate HTML without launching web browser.")
    args = parser.parse_args()

    try:
        bundle = _load_bundle_for_visualizer(args.input_file)
        html_path = generate_html_dashboard(bundle=bundle, output_html_path=args.output)
        print(f"Generated report-specific Web UI dashboard at: {html_path}")
        sync_default_viewer_mirror(html_path)
    except (OSError, ValueError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if not args.no_open:
        print("Opening in default web browser...")
        open_in_browser(html_path)
