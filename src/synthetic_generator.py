"""
Synthetic Lab Report Generator.
Generates clinical synthetic laboratory PDF reports for early cancer detection panels.
All data is synthetic and contains zero real Protected Health Information (PHI).
"""

from dataclasses import dataclass
import os
from typing import List, Sequence, Tuple
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle


@dataclass(frozen=True)
class _SyntheticReportSpec:
    lab_name: str
    lab_meta: str
    title: str
    subtitle: str
    patient_html: str
    provider_html: str
    specimen_html: str
    banner_result: str
    banner_meta_html: str
    summary_html: str
    obs_heading: str
    obs_headers: Tuple[str, ...]
    obs_rows: Tuple[Tuple[str, ...], ...]
    obs_col_widths_in: Tuple[float, ...]
    interpretation_intro: str
    recommendations_html: str
    methodology_html: str
    limitations_html: str
    authorization_html: str
    primary_color: str
    section_color: str
    demo_bg: str
    demo_border: str
    banner_text_color: str
    banner_bg: str
    banner_border: str


def get_synthetic_footer_flowables():
    """Returns running synthetic disclaimer footer elements for PDF documents."""
    footer_style = ParagraphStyle(
        'SynFooter', fontName='Helvetica-Bold', fontSize=7.5, leading=10,
        textColor=colors.HexColor("#C53030")
    )
    disclaimer_text = (
        "SYNTHETIC LABORATORY REPORT - FOR TESTING PURPOSES ONLY - ZERO REAL PATIENT DATA / NO PHI | Page 1 of 1"
    )
    return [
        Spacer(1, 8),
        HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#CBD5E0"), spaceAfter=4),
        Paragraph(disclaimer_text, footer_style)
    ]


def _render_synthetic_report_pdf(output_path: str, spec: _SyntheticReportSpec) -> None:
    """Renders a standardized synthetic clinical lab report PDF from a declarative spec."""
    doc = SimpleDocTemplate(
        output_path,
        pagesize=letter,
        leftMargin=0.5 * inch,
        rightMargin=0.5 * inch,
        topMargin=0.4 * inch,
        bottomMargin=0.45 * inch,
    )
    styles = getSampleStyleSheet()
    primary = colors.HexColor(spec.primary_color)

    lab_name_style = ParagraphStyle('LabName', fontName='Helvetica-Bold', fontSize=12, textColor=primary)
    title_style = ParagraphStyle('RepTitle', parent=styles['Heading1'], fontName='Helvetica-Bold', fontSize=14, leading=17, textColor=primary, spaceAfter=2)
    sub_title_style = ParagraphStyle('RepSubTitle', parent=styles['Normal'], fontName='Helvetica', fontSize=8.5, textColor=colors.HexColor("#4A5568"), spaceAfter=5)
    sec_heading = ParagraphStyle('SecHead', parent=styles['Heading2'], fontName='Helvetica-Bold', fontSize=9.5, leading=12, textColor=colors.HexColor(spec.section_color), spaceBefore=5, spaceAfter=2)
    body_style = ParagraphStyle('RepBody', parent=styles['Normal'], fontName='Helvetica', fontSize=8.0, leading=11.0, textColor=colors.HexColor("#2D3748"))
    body_bold = ParagraphStyle('RepBodyBold', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=8.0, leading=11.0, textColor=colors.HexColor("#2D3748"))
    banner_style = ParagraphStyle('BannerTitle', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=11, leading=14, textColor=colors.HexColor(spec.banner_text_color))

    demo_table = Table(
        [
            [
                Paragraph("<b>Patient Demographics</b>", sec_heading),
                Paragraph("<b>Ordering Clinician</b>", sec_heading),
                Paragraph("<b>Specimen Chain of Custody</b>", sec_heading),
            ],
            [
                Paragraph(spec.patient_html, body_style),
                Paragraph(spec.provider_html, body_style),
                Paragraph(spec.specimen_html, body_style),
            ],
        ],
        colWidths=[2.5 * inch, 2.5 * inch, 2.5 * inch],
    )
    demo_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor(spec.demo_bg)),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor(spec.demo_border)),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))

    banner_table = Table(
        [[Paragraph(spec.banner_result, banner_style), Paragraph(spec.banner_meta_html, body_style)]],
        colWidths=[5.2 * inch, 2.3 * inch],
    )
    banner_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor(spec.banner_bg)),
        ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor(spec.banner_border)),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))

    obs_data: List[Sequence[Paragraph]] = [
        [Paragraph(f"<b>{header}</b>", body_bold) for header in spec.obs_headers],
        *([Paragraph(cell, body_style) for cell in row] for row in spec.obs_rows),
    ]
    obs_table = Table(obs_data, colWidths=[w * inch for w in spec.obs_col_widths_in])
    obs_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))

    story = [
        Paragraph(spec.lab_name, lab_name_style),
        Paragraph(spec.lab_meta, sub_title_style),
        HRFlowable(width="100%", thickness=1.5, color=primary, spaceAfter=5),
        Paragraph(spec.title, title_style),
        Paragraph(spec.subtitle, sub_title_style),
        demo_table,
        Spacer(1, 6),
        banner_table,
        Spacer(1, 5),
        Paragraph(spec.summary_html, body_style),
        Spacer(1, 6),
        Paragraph(spec.obs_heading, sec_heading),
        obs_table,
        Spacer(1, 6),
        Paragraph("Clinical Interpretation & Recommended Next Steps", sec_heading),
        Paragraph(spec.interpretation_intro, body_style),
        Paragraph(spec.recommendations_html, body_style),
        Spacer(1, 5),
        Paragraph("Methodology & Limitations", sec_heading),
        Paragraph(spec.methodology_html, body_style),
        Spacer(1, 2),
        Paragraph(spec.limitations_html, body_style),
        Spacer(1, 4),
        Paragraph(spec.authorization_html, sub_title_style),
        *get_synthetic_footer_flowables(),
    ]
    doc.build(story)


_MCED_POSITIVE_SPEC = _SyntheticReportSpec(
    lab_name="CLINICAL REFERENCE DIAGNOSTICS LABORATORY (SYNTHETIC CLINICAL LABORATORY)",
    lab_meta="888 Synthetic Way, Suite 100, Fictional Heights, CA 90210 | CLIA ID: 00D1234567 | CAP Accr: 8923412 | Lab Director: Dr. Eleanor Hayes, MD, PhD, FCAP (Synthetic)",
    title="Multi-Cancer Early Detection Screening Report",
    subtitle="Next-Generation Sequencing cfDNA Methylation Profiling (Synthetic Demonstration)",
    patient_html="Name: Jane Q. Sample<br/>DOB: 05/12/1972 (Age 54)<br/>Sex: Female<br/>Patient ID: P-44556677",
    provider_html="Provider: Dr. Avery Sterling, MD<br/>Facility: Regional Medical Clinic<br/>NPI: 1234567890<br/>Location: Silver City, NM",
    specimen_html="Specimen ID: SYN-992834-X<br/>Specimen Type: Blood / Plasma<br/>Tube: Cell-Free DNA BCT (10.0 mL)<br/>Collection Date: Aug 7, 2026<br/>Received Date: Aug 8, 2026<br/>Report Date: Aug 14, 2026",
    banner_result="Result: Cancer Signal Detected",
    banner_meta_html="<b>Status:</b> Final<br/><b>Assay:</b> cfDNA Bisulfite NGS",
    summary_html="<b>Test Result Summary:</b> A cancer signal was detected in this synthetic blood sample. This result indicates that cell-free DNA (cfDNA) methylation patterns associated with cancer were identified. Further clinical evaluation, such as imaging or other diagnostic tests, is required to confirm the presence of cancer and determine the location.",
    obs_heading="Laboratory Observations & Biomarkers",
    obs_headers=("Test / Analyte", "LOINC", "Result", "Reference Range", "Interpretation"),
    obs_rows=(
        ("Cancer Signal Status", "94076-7", "Cancer Signal Detected", "Cancer Signal Not Detected", "Abnormal (A)"),
        ("Predicted Cancer Signal Origin 1", "94077-5", "Lung (85%)", "None", "Abnormal (A)"),
        ("Predicted Cancer Signal Origin 2", "94077-5", "Pancreas (12%)", "None", "Abnormal (A)"),
        ("cfDNA Concentration", "Local", "14.2 ng/mL", "5.0 - 25.0 ng/mL", "Normal"),
        ("Sequencing Coverage Depth", "Local", "32,500x", ">= 20,000x", "Normal"),
        ("Sequencing QC Pass Rate", "Local", "99.7%", ">= 95.0%", "Normal"),
    ),
    obs_col_widths_in=(2.2, 0.9, 1.9, 1.5, 1.0),
    interpretation_intro="The 'Cancer Signal Detected' result is not a diagnosis of cancer. It means that genomic signals often associated with malignancy were found. The predicted origins (Lung 85% and Pancreas 12%) should guide subsequent diagnostic workup. Recommended next steps include:",
    recommendations_html="- <b>High-resolution imaging:</b> Low-dose or contrast-enhanced chest CT and dedicated abdominal MRI / endoscopic ultrasound (EUS).<br/>- <b>Specialist consultation:</b> Prompt referral to thoracic oncology and gastroenterology / surgical oncology teams.<br/>- <b>Diagnostic tissue biopsy:</b> If a suspicious lesion is identified on diagnostic imaging.",
    methodology_html="<b>Methodology:</b> Plasma cfDNA undergoes targeted bisulfite conversion followed by deep Next-Generation Sequencing (NGS) on high-throughput sequencing instruments. Epigenetic methylation patterns are classified using statistical classification algorithms calibrated across 50+ cancer tissue types.",
    limitations_html="<b>Limitations:</b> This test is an early detection screening tool and is not a definitive histological diagnosis. A negative result does not completely exclude malignancy.",
    authorization_html="<b>Laboratory Director Authorization:</b> Dr. Eleanor Hayes, MD, PhD, FCAP | Electronically Signed | Date: Aug 14, 2026 | CLIA ID: 00D1234567",
    primary_color="#1A365D",
    section_color="#2B6CB0",
    demo_bg="#F7FAFC",
    demo_border="#E2E8F0",
    banner_text_color="#9B2C2C",
    banner_bg="#FED7D7",
    banner_border="#E53E3E",
)

_MCED_NEGATIVE_SPEC = _SyntheticReportSpec(
    lab_name="MOLECULAR GENOMICS REFERENCE LABORATORY (SYNTHETIC CLINICAL LABORATORY)",
    lab_meta="1000 Synthetic Innovation Way, Suite 400, Fictional City, CA 94000 | CLIA ID: 00D9981245 | CAP Accr: 7748123 | Lab Director: Dr. Eleanor Hayes, MD, PhD, FCAP (Synthetic)",
    title="Multi-Cancer Early Detection Screening Report",
    subtitle="Next-Generation Sequencing cfDNA Methylation Profiling (Synthetic Demonstration)",
    patient_html="Name: Robert T. Sample<br/>DOB: 11/23/1968 (Age 57)<br/>Sex: Male<br/>Patient ID: SYN-MRN-8849102",
    provider_html="Provider: Dr. Marcus Vance, MD<br/>Facility: Comprehensive Medical Clinic<br/>NPI: 9982736450<br/>Location: Fictional City, CA",
    specimen_html="Specimen ID: SYN-SPEC-MCED-4491<br/>Specimen Type: Blood / Plasma<br/>Tube: Cell-Free DNA BCT (10.0 mL)<br/>Collection Date: Aug 1, 2026<br/>Received Date: Aug 2, 2026<br/>Report Date: Aug 6, 2026",
    banner_result="Result: Cancer Signal Not Detected",
    banner_meta_html="<b>Status:</b> Final<br/><b>Assay:</b> cfDNA Methylation NGS",
    summary_html="<b>Test Result Summary:</b> No cancer signal was detected in this synthetic cell-free DNA (cfDNA) blood sample. Methylation patterns analyzed across target genomic regions are consistent with non-malignant profiles. This result does not completely rule out the presence of all types of malignancy.",
    obs_heading="Laboratory Observations & Biomarkers",
    obs_headers=("Test / Analyte", "LOINC", "Result", "Reference Range", "Interpretation"),
    obs_rows=(
        ("Cancer Signal Status", "94076-7", "Cancer Signal Not Detected", "Cancer Signal Not Detected", "Normal"),
        ("Predicted Cancer Signal Origin 1", "94077-5", "None Detected", "None", "Normal"),
        ("cfDNA Concentration", "Local", "8.4 ng/mL", "5.0 - 25.0 ng/mL", "Normal"),
        ("Bisulfite Conversion Efficiency", "Local", "99.8%", ">= 99.0%", "Normal"),
        ("Sequencing Coverage Depth", "Local", "31,200x", ">= 20,000x", "Normal"),
        ("Sequencing QC Pass Rate", "Local", "99.4%", ">= 95.0%", "Normal"),
    ),
    obs_col_widths_in=(2.2, 0.9, 1.9, 1.5, 1.0),
    interpretation_intro="A 'Cancer Signal Not Detected' result indicates that the targeted cell-free DNA methylation signatures associated with 50+ cancer types were not identified at actionable thresholds in this specimen. Recommended next steps include:",
    recommendations_html="- <b>Routine screening:</b> Continue age-appropriate standard preventative screening guidelines (such as colonoscopy, mammography, and prostate screening) as medically indicated.<br/>- <b>Follow-up:</b> Regular annual wellness examinations with primary care physician.",
    methodology_html="<b>Methodology:</b> Plasma cfDNA is extracted and treated with targeted bisulfite conversion followed by deep Next-Generation Sequencing (NGS) on high-throughput sequencing instruments. Epigenetic methylation patterns are evaluated using classification models calibrated across multi-organ tissue datasets.",
    limitations_html="<b>Limitations:</b> A negative result does not eliminate the risk of cancer. Certain indolent tumors or cancers shedding low levels of cfDNA may not be detected.",
    authorization_html="<b>Laboratory Director Authorization:</b> Dr. Eleanor Hayes, MD, PhD, FCAP | Electronically Signed | Date: Aug 6, 2026 | CLIA ID: 00D9981245",
    primary_color="#1A365D",
    section_color="#2B6CB0",
    demo_bg="#F7FAFC",
    demo_border="#E2E8F0",
    banner_text_color="#22543D",
    banner_bg="#C6F6D5",
    banner_border="#38A169",
)

_COLORECTAL_CTDNA_SPEC = _SyntheticReportSpec(
    lab_name="ONCOLOGY MOLECULAR REFERENCE LABORATORY (SYNTHETIC CLINICAL LABORATORY)",
    lab_meta="450 Synthetic Technology Parkway, Cambridge, MA 02100 | CLIA ID: 00D8874123 | CAP Accr: 6639102 | Director: Dr. Arthur Sterling, MD, FCAP (Synthetic)",
    title="Liquid Biopsy Colorectal ctDNA Early Screening Report",
    subtitle="Circulating Tumor DNA Methylation & Somatic Mutation Targeted Panel (Synthetic Demonstration)",
    patient_html="Name: Harold K. Sample<br/>DOB: 04/18/1964 (Age 62)<br/>Sex: Male<br/>Patient ID: SYN-MRN-5529184",
    provider_html="Provider: Dr. Sophia Alvarez, MD<br/>Facility: Regional Cancer Center<br/>NPI: 9457896321<br/>Location: Boston, MA",
    specimen_html="Specimen ID: SYN-SPEC-CRC-7731<br/>Specimen Type: Blood / Plasma<br/>Tube: Cell-Free DNA BCT (10.0 mL)<br/>Collection Date: Jul 28, 2026<br/>Received Date: Jul 29, 2026<br/>Report Date: Aug 4, 2026",
    banner_result="Result: Positive (Elevated Risk for Colorectal Malignancy)",
    banner_meta_html="<b>Status:</b> Final<br/><b>Panel:</b> Colorectal ctDNA Multi-Marker",
    summary_html="<b>Test Result Summary:</b> Elevated circulating tumor DNA (ctDNA) markers detected in synthetic sample. Aberrant SEPT9 promoter hypermethylation and somatic mutations in KRAS and TP53 were identified in plasma cfDNA.",
    obs_heading="Quantitative and Qualitative Biomarker Findings",
    obs_headers=("Target Marker", "LOINC", "Result", "Reference Range", "Interpretation"),
    obs_rows=(
        ("SEPT9 Methylation", "77983-5", "Positive", "Negative", "Abnormal (Positive)"),
        ("KRAS Mutation Analysis", "48018-6", "p.G12D (VAF: 1.8%)", "Not Detected (< 0.05% VAF)", "Abnormal"),
        ("BRAF Mutation Analysis", "48018-6", "Not Detected", "Not Detected (< 0.05% VAF)", "Normal"),
        ("TP53 Mutation Analysis", "48018-6", "p.R273H (VAF: 2.3%)", "Not Detected (< 0.05% VAF)", "Abnormal"),
        ("Total ctDNA Fraction", "Local", "2.1%", "< 0.1%", "Abnormal"),
        ("Microsatellite Instability (MSI)", "81695-9", "MSI-Stable (MSS)", "MSI-Stable", "Normal"),
        ("Tumor Mutational Burden (TMB)", "Local", "4.2 mut/Mb", "< 10.0 mut/Mb", "Normal"),
    ),
    obs_col_widths_in=(2.2, 0.9, 1.9, 1.5, 1.0),
    interpretation_intro="The presence of circulating tumor DNA with SEPT9 promoter methylation and concurrent KRAS p.G12D and TP53 p.R273H variants strongly indicates shed colorectal neoplastic DNA. Recommended next steps include:",
    recommendations_html="- <b>Diagnostic colonoscopy:</b> High-definition mucosal inspection with targeted biopsy of any identified lesions.<br/>- <b>Staging radiology:</b> Contrast-enhanced CT of abdomen and pelvis.<br/>- <b>Therapeutic note:</b> The KRAS p.G12D mutation confers resistance to anti-EGFR antibody therapies (e.g. cetuximab, panitumumab).",
    methodology_html="<b>Methodology:</b> Plasma ctDNA undergoes dual-chemistry extraction. Methylation of Septin 9 is quantified using real-time PCR. Somatic variant profiling across hotspot exons of KRAS, BRAF, and TP53 is performed using deep amplicon NGS (minimum 25,000x coverage depth) on high-throughput sequencing systems.",
    limitations_html="<b>Limitations:</b> False-positive methylation or mutations may rarely occur due to clonal hematopoiesis of indeterminate potential (CHIP). Liquid biopsy results should be verified by endoscopic visualization and tissue histology.",
    authorization_html="<b>Laboratory Director Authorization:</b> Dr. Arthur Sterling, MD, FCAP | Electronically Signed | Date: Aug 4, 2026 | CLIA ID: 00D8874123",
    primary_color="#742A2A",
    section_color="#9B2C2C",
    demo_bg="#FFF5F5",
    demo_border="#FEB2B2",
    banner_text_color="#9B2C2C",
    banner_bg="#FED7D7",
    banner_border="#E53E3E",
)

_HEREDITARY_NGS_SPEC = _SyntheticReportSpec(
    lab_name="GENOMIC PATHOLOGY DIAGNOSTIC LABORATORY (SYNTHETIC CLINICAL LABORATORY)",
    lab_meta="3600 Synthetic Boulevard, Suite 500, Philadelphia, PA 19100 | CLIA ID: 00D7654321 | CAP Accr: 5519823 | Director: Dr. Sarah Jenkins, MD, FCAP (Synthetic)",
    title="Hereditary Cancer Risk 15-Gene NGS Panel",
    subtitle="Germline Sequence and Deletion/Duplication Analysis (Synthetic Demonstration)",
    patient_html="Name: Brenda S. Sample<br/>DOB: 09/30/1985 (Age 40)<br/>Sex: Female<br/>Patient ID: SYN-MRN-9912048",
    provider_html="Provider: Dr. Ethan Ross, MD<br/>Facility: Clinical Genetics Department<br/>NPI: 9847392015<br/>Location: Philadelphia, PA",
    specimen_html="Specimen ID: SYN-SPEC-NGS-2098<br/>Specimen Type: Whole Blood<br/>Tube: EDTA Lavender Top (4.0 mL)<br/>Collection Date: Jul 15, 2026<br/>Received Date: Jul 16, 2026<br/>Report Date: Jul 24, 2026",
    banner_result="Result: Pathogenic Variant Identified",
    banner_meta_html="<b>Status:</b> Final<br/><b>Gene:</b> BRCA1 (Heterozygous)",
    summary_html="<b>Test Result Summary:</b> A heterozygous pathogenic frameshift variant was identified in the BRCA1 gene in this synthetic sample. No other pathogenic alterations or copy number variants were detected in the remaining 14 genes tested.",
    obs_heading="Detailed Genetic Variant Findings",
    obs_headers=("Gene Tested", "LOINC", "Classification & HGVS Variant", "Zygosity", "Interpretation"),
    obs_rows=(
        ("BRCA1 Genetic Analysis", "69548-6", "Pathogenic - c.5266dupC\n(p.Gln1756Profs*74)", "Heterozygous", "Abnormal (Pathogenic)"),
        ("BRCA2 Genetic Analysis", "69548-6", "Negative / No Pathogenic Variant", "N/A", "Normal"),
        ("PALB2 Genetic Analysis", "69548-6", "Negative / No Pathogenic Variant", "N/A", "Normal"),
        ("TP53 Genetic Analysis", "69548-6", "Negative / No Pathogenic Variant", "N/A", "Normal"),
        ("CHEK2 Genetic Analysis", "69548-6", "Negative / No Pathogenic Variant", "N/A", "Normal"),
        ("CDH1 Genetic Analysis", "69548-6", "Negative / No Pathogenic Variant", "N/A", "Normal"),
        ("ATM Genetic Analysis", "69548-6", "Negative / No Pathogenic Variant", "N/A", "Normal"),
        ("MLH1 Genetic Analysis", "69548-6", "Negative / No Pathogenic Variant", "N/A", "Normal"),
    ),
    obs_col_widths_in=(1.8, 0.9, 2.6, 1.1, 1.1),
    interpretation_intro="The BRCA1 c.5266dupC (p.Gln1756Profs*74) variant is a well-characterized founder mutation in the BRCA1 tumor suppressor gene that results in premature protein truncation, confirming Hereditary Breast and Ovarian Cancer (HBOC) syndrome. Recommended next steps include:",
    recommendations_html="- <b>High-risk breast surveillance:</b> Annual contrast-enhanced breast MRI starting at age 25-30, alternating with annual mammography.<br/>- <b>Ovarian cancer risk reduction:</b> Consultation regarding risk-reducing bilateral salpingo-oophorectomy (RRSO) between ages 35-40.<br/>- <b>Cascade genetic testing:</b> Inform and offer targeted variant testing to all at-risk first-degree relatives.",
    methodology_html="<b>Methodology:</b> Genomic DNA is extracted from whole blood. Target enrichment of all coding exons and +/- 20bp flanking intronic boundaries of 15 hereditary cancer predisposition genes is performed using custom hybridization capture probes, followed by paired-end Next-Generation Sequencing. Copy number variations (CNVs) are called using normalized read-depth algorithms.",
    limitations_html="<b>Limitations:</b> This assay does not detect deep intronic mutations outside the targeted regions, complex chromosomal rearrangements, or low-level somatic mosaicism.",
    authorization_html="<b>Laboratory Director Authorization:</b> Dr. Sarah Jenkins, MD, FCAP | Electronically Signed | Date: Jul 24, 2026 | CLIA ID: 00D7654321",
    primary_color="#2C5282",
    section_color="#2B6CB0",
    demo_bg="#EBF8FF",
    demo_border="#BEE3F8",
    banner_text_color="#9B2C2C",
    banner_bg="#FED7D7",
    banner_border="#E53E3E",
)

_PROSTATE_PHI_SPEC = _SyntheticReportSpec(
    lab_name="UROLOGIC BIOMARKER REFERENCE LABORATORY (SYNTHETIC CLINICAL LABORATORY)",
    lab_meta="7700 Synthetic Parkway, Suite 300, Minneapolis, MN 55400 | CLIA ID: 00D1122334 | CAP Accr: 4428901 | Director: Dr. Keith Carlson, MD, FCAP (Synthetic)",
    title="Prostate Health Index and Early Cancer Biomarker Panel",
    subtitle="Multi-Analyte Immunoassay Panel for Prostate Cancer Risk Stratification (Synthetic Demonstration)",
    patient_html="Name: Arthur B. Sample<br/>DOB: 02/14/1959 (Age 67)<br/>Sex: Male<br/>Patient ID: SYN-MRN-3341890",
    provider_html="Provider: Dr. David Reynolds, MD<br/>Facility: Urologic Specialty Clinic<br/>NPI: 9092837465<br/>Location: Minneapolis, MN",
    specimen_html="Specimen ID: SYN-SPEC-PHI-8821<br/>Specimen Type: Serum<br/>Tube: SST Gold Top (5.0 mL)<br/>Collection Date: Aug 10, 2026<br/>Received Date: Aug 11, 2026<br/>Report Date: Aug 12, 2026",
    banner_result="Result: Elevated Risk (High Risk for Prostate Cancer)",
    banner_meta_html="<b>Status:</b> Final<br/><b>Index (phi):</b> 47.8",
    summary_html="<b>Test Result Summary:</b> Patient has an elevated Prostate Health Index (phi = 47.8) in this synthetic test result, indicating an elevated probability (36.0% - 55.0%) of clinically significant prostate cancer (Gleason Score >= 7) on biopsy.",
    obs_heading="Quantitative Immunoassay Biomarkers",
    obs_headers=("Biomarker / Assay", "LOINC", "Result", "Units", "Reference Range", "Flag"),
    obs_rows=(
        ("Total PSA", "2857-1", "5.6", "ng/mL", "0.0 - 4.0", "High (H)"),
        ("Free PSA", "10886-0", "0.58", "ng/mL", "N/A", "Normal"),
        ("% Free PSA", "19195-7", "10.4", "%", "> 25.0 %", "Low (L)"),
        ("[-2]proPSA", "72304-9", "19.2", "pg/mL", "N/A", "Normal"),
        ("Prostate Health Index (phi)", "72305-6", "47.8", "{score}", "< 27.0 (Low Risk)", "High (H)"),
    ),
    obs_col_widths_in=(1.9, 0.8, 0.9, 0.8, 1.8, 1.3),
    interpretation_intro="The Prostate Health Index is calculated via the formula: phi = ([-2]proPSA / Free PSA) * sqrt(Total PSA). A phi value >= 36.0 is associated with a 36.0% to 55.0% probability of cancer on biopsy. In men aged 50 and older with total PSA in the 4.0 to 10.0 ng/mL diagnostic gray zone, this elevated score provides clinical justification for mpMRI and targeted prostate biopsy.",
    recommendations_html="- <b>Multiparametric prostate MRI (mpMRI):</b> 3-Tesla pelvic mpMRI with PI-RADS scoring.<br/>- <b>Urology consult:</b> Referral for MRI-fusion targeted and systematic transperineal or transrectal prostate biopsy.",
    methodology_html="<b>Methodology:</b> Total PSA, Free PSA, and [-2]proPSA are quantitatively measured in serum using automated chemiluminescent immunoassay analyzers calibrated against WHO standards. The phi score is derived mathematically.",
    limitations_html="<b>Limitations:</b> phi results should be evaluated in conjunction with digital rectal examination (DRE), prostate volume, family history, and clinical risk factors.",
    authorization_html="<b>Laboratory Director Authorization:</b> Dr. Keith Carlson, MD, FCAP | Electronically Signed | Date: Aug 12, 2026 | CLIA ID: 00D1122334",
    primary_color="#234E52",
    section_color="#285E61",
    demo_bg="#E6FFFA",
    demo_border="#B2F5EA",
    banner_text_color="#9C4221",
    banner_bg="#FEEBC8",
    banner_border="#DD6B20",
)


def build_synthetic_cancer_lab_report_pdf(output_path: str):
    """Generates a Multi-Cancer Early Detection (MCED) Positive Synthetic Report PDF."""
    _render_synthetic_report_pdf(output_path, _MCED_POSITIVE_SPEC)


def build_synthetic_mced_negative_pdf(output_path: str):
    """Generates a Multi-Cancer Early Detection (MCED) Negative Synthetic Report PDF."""
    _render_synthetic_report_pdf(output_path, _MCED_NEGATIVE_SPEC)


def build_synthetic_colorectal_ctdna_pdf(output_path: str):
    """Generates a Liquid Biopsy Colorectal ctDNA Screening Synthetic Report PDF."""
    _render_synthetic_report_pdf(output_path, _COLORECTAL_CTDNA_SPEC)


def build_synthetic_hereditary_ngs_pdf(output_path: str):
    """Generates a Hereditary Cancer Multi-Gene NGS Panel Synthetic Report PDF."""
    _render_synthetic_report_pdf(output_path, _HEREDITARY_NGS_SPEC)


def build_synthetic_prostate_phi_pdf(output_path: str):
    """Generates a Prostate Health Index (phi) Early Cancer Detection Panel Synthetic Report PDF."""
    _render_synthetic_report_pdf(output_path, _PROSTATE_PHI_SPEC)


def generate_all_synthetic_reports(output_dir: str) -> List[str]:
    """Generates all 5 synthetic PDF test reports in the target directory."""
    os.makedirs(output_dir, exist_ok=True)
    
    reports = [
        ("synthetic_cancer_lab_report.pdf", build_synthetic_cancer_lab_report_pdf),
        ("synthetic_mced_negative.pdf", build_synthetic_mced_negative_pdf),
        ("synthetic_colorectal_ctdna.pdf", build_synthetic_colorectal_ctdna_pdf),
        ("synthetic_hereditary_ngs_panel.pdf", build_synthetic_hereditary_ngs_pdf),
        ("synthetic_prostate_phi_panel.pdf", build_synthetic_prostate_phi_pdf),
    ]
    
    created_paths = []
    for fname, builder_fn in reports:
        full_path = os.path.join(output_dir, fname)
        builder_fn(full_path)
        created_paths.append(full_path)
        
    return created_paths


if __name__ == "__main__":
    out = "reports"
    paths = generate_all_synthetic_reports(out)
    print(f"Generated {len(paths)} synthetic reports in {out}:")
    for p in paths:
        print(" -", p)
