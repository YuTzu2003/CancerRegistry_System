import os
import io
import html
import zipfile
import base64
from PIL import Image, ImageStat
from bs4 import BeautifulSoup
from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from playwright.sync_api import sync_playwright

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(
    PROJECT_ROOT, "tasks", "playwright-browsers"
)

# Word 圖片寬 10.65 吋；以相同的 CSS 寬度截圖，圖內字級才會與 PDF、網頁一致。
INDICATOR_WORD_CHART_WIDTH = 1022

def _split_tall_chart_at_blank_rows(image_bytes, max_height_ratio=0.62):
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    max_chunk_height = max(1, int(image.width * max_height_ratio))
    if image.height <= max_chunk_height:
        return [image_bytes]

    gray = image.convert("L")
    chunks = []
    top = 0
    while image.height - top > max_chunk_height:
        target = top + max_chunk_height
        search_radius = min(max(40, image.height // 100), max_chunk_height // 8)
        search_start = max(top + max_chunk_height // 2, target - search_radius)
        search_end = min(image.height - 1, target + search_radius)
        best_y = target
        best_score = None
        for y in range(search_start, search_end + 1):
            band = gray.crop((0, max(0, y - 3), gray.width, min(gray.height, y + 4)))
            score = 255 - ImageStat.Stat(band).mean[0]
            if best_score is None or score < best_score:
                best_y, best_score = y, score
        if best_y <= top:
            best_y = min(image.height, top + max_chunk_height)
        chunk = image.crop((0, top, image.width, best_y))
        buffer = io.BytesIO()
        chunk.save(buffer, format="PNG")
        chunks.append(buffer.getvalue())
        top = best_y

    if top < image.height:
        buffer = io.BytesIO()
        image.crop((0, top, image.width, image.height)).save(buffer, format="PNG")
        chunks.append(buffer.getvalue())
    return chunks

def _style_indicator_narrative_cell(cell):
    tc_pr = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), "E9F5F0")
    tc_pr.append(shading)

    borders = OxmlElement("w:tcBorders")
    for edge in ("top", "left", "bottom", "right"):
        border = OxmlElement(f"w:{edge}")
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), "6")
        border.set(qn("w:color"), "A3CFBB")
        borders.append(border)
    tc_pr.append(borders)

    margins = OxmlElement("w:tcMar")
    for edge in ("top", "left", "bottom", "right"):
        margin = OxmlElement(f"w:{edge}")
        margin.set(qn("w:w"), "130")
        margin.set(qn("w:type"), "dxa")
        margins.append(margin)
    tc_pr.append(margins)


def _word_chart_width(image_bytes, max_width=10.65, max_height=6.6):
    """圖表盡量用滿頁寬，讓圖內字級接近表格；太高的圖縮到一頁放得下。"""
    with Image.open(io.BytesIO(image_bytes)) as image:
        return Inches(min(max_width, max_height * image.width / image.height))


def _keep_word_row_on_one_page(row):
    row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))


def _narrow_word_cell_margins(table):
    margins = OxmlElement("w:tblCellMar")
    for edge in ("left", "right"):
        margin = OxmlElement(f"w:{edge}")
        margin.set(qn("w:w"), "30")
        margin.set(qn("w:type"), "dxa")
        margins.append(margin)
    # Word 規定 tblCellMar 必須排在 tblLook 前面。
    table_properties = table._tbl.tblPr
    look = table_properties.find(qn("w:tblLook"))
    if look is None:
        table_properties.append(margins)
    else:
        look.addprevious(margins)


def _render_pdf_and_images(browser, html_content, charts_data, format_pdf, needs_indicator_word_images):
    """Render the PDF (and pixel-identical indicator chart PNGs for Word) on an
    already-launched browser. Only the page is created and closed here; the
    browser/Playwright driver lifecycle is the caller's, so a long-lived worker
    can reuse one driver across many exports (see export_tasks._PersistentBrowser).
    """
    page = browser.new_page(viewport={"width": INDICATOR_WORD_CHART_WIDTH, "height": 1200}, device_scale_factor=2)
    try:
        # For the current annual-report content, "networkidle" adds ~0.5s for no
        # benefit (images are inlined base64, fonts are system sans-serif; verified
        # identical PDF) so "load" is used. The table/chart fragments are inserted
        # verbatim, so if one ever adds a web font or an external/async resource,
        # wait explicitly for it here rather than relying on "load"/"networkidle".
        page.set_content(html_content, wait_until="load")
        page.emulate_media(media="print")
        indicator_word_images = {}
        if needs_indicator_word_images:
            for idx, chart in enumerate(charts_data):
                if chart.get("exportKind") != "indicators" or not chart.get("includeChart", True):
                    continue
                chart_block = page.locator(f"#section-{idx} .indicator-export-chart-block")
                if chart_block.count():
                    # 標題、每張指標卡片、圖說分開截圖，Word 才能在卡片之間換頁。
                    parts = chart_block.locator(
                        ".indicator-export-chart-heading, .indicator-export-card, .indicator-export-chart-caption"
                    )
                    indicator_word_images[str(idx)] = [part.screenshot(type="png") for part in parts.all()]
        pdf_bytes = page.pdf(format="A4", landscape=True, print_background=True) if format_pdf else None
        return pdf_bytes, indicator_word_images
    finally:
        page.close()


def generate_export_files(format_pdf, format_word, charts_data, output_dir, export_language="zh-TW", filename_base="export_report", get_browser=None):
    """``get_browser`` (background worker) is a zero-arg callable returning a live,
    already-launched browser to reuse; it is invoked ONLY when a render actually
    needs a browser (so a Word-only export never launches Chromium). When it is
    None (the legacy synchronous endpoint) a one-shot browser is launched and torn
    down here, exactly as before.
    """
    os.makedirs(output_dir, exist_ok=True)
    insight_heading = "Analysis and description" if export_language == "en" else "分析敘述："
    html_content = """
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body { font-family: sans-serif; margin: 0; }
            .chart-section { margin-bottom: 40px; page-break-after: always; }
            .annual-report-table { 
                border-collapse: collapse; width: 100%; font-size: 13px; margin-bottom: 20px;
            }
            .annual-report-table th, .annual-report-table td { 
                border: 1px solid #ccc; padding: 4px; text-align: center; vertical-align: middle;
            }
            .indicator-export-table { table-layout: fixed; }
            .indicator-export-table th:nth-child(1),
            .indicator-export-table td:nth-child(1) { width: 8%; white-space: nowrap; word-break: keep-all; }
            .indicator-export-table th:nth-child(2),
            .indicator-export-table td:nth-child(2) { width: 6%; white-space: nowrap; }
            .indicator-export-table th:nth-child(3),
            .indicator-export-table td:nth-child(3) { width: 17%; }
            .indicator-export-table th:nth-child(4),
            .indicator-export-table td:nth-child(4),
            .indicator-export-table th:nth-child(5),
            .indicator-export-table td:nth-child(5) { width: 22%; }
            .indicator-export-table th:nth-child(6),
            .indicator-export-table td:nth-child(6),
            .indicator-export-table th:nth-child(7),
            .indicator-export-table td:nth-child(7) { width: 7%; white-space: nowrap; }
            .indicator-export-table th:nth-child(8),
            .indicator-export-table td:nth-child(8) { width: 11%; white-space: nowrap; }
            .indicator-export-table td .indicator-applicability-note {
                color: #b4232c; display: block; font-size: 11px; font-weight: 700; margin-top: 2px;
            }
            /* Keep the histology table consistent in Chinese and English exports. */
            .annual-histology-table { table-layout: fixed; }
            .annual-histology-table .annual-histology-name-col,
            .annual-histology-table th:nth-child(1),
            .annual-histology-table td:nth-child(1) { width: 70%; }
            .annual-histology-table .annual-histology-count-col,
            .annual-histology-table th:nth-child(2),
            .annual-histology-table td:nth-child(2) { width: 15%; }
            .annual-histology-table .annual-histology-percent-col,
            .annual-histology-table th:nth-child(3),
            .annual-histology-table td:nth-child(3) { width: 15%; }
            .annual-histology-table td:nth-child(1) {
                text-align: left;
                overflow-wrap: anywhere;
                word-break: break-word;
            }
            .annual-report-table caption { font-weight: bold; font-size: 16px; margin-bottom: 10px; }
            /* !important 讓先前暫存的報表（來源寫成 0.85em）也一致。 */
            .annual-report-table caption .text-muted, .surgery-table-caption-note { font-size: 12px !important; font-weight: 400; }
            .annual-report-table caption .text-muted { color: #6b7280; }
            .annual-report-table ~ .small { font-size: 12px; }
            .surgery-table-caption { text-align: center; }
            .annual-report-table:has(+ .annual-stage-report-note) { margin-bottom: 4px; }
            #annualHistologyTableNote { color: #dc3545 !important; font-size: 12px !important; margin-top: -14px !important; margin-bottom: 8px !important; }
            #annualAnalyzableConfirmedNote { margin-top: 6px !important; font-size: 12px !important; line-height: 1.45 !important; text-align: left !important; }
            #annualAnalyzableConfirmedNote .annual-analyzable-note-item { margin-left: 12px !important; }
            .annual-stage-report-note { margin-top: 0 !important; margin-bottom: 14px !important; padding-left: 8px !important; box-sizing: border-box; font-size: 12px !important; line-height: 1.45 !important; text-align: left !important; }
            .stage-export-chart-caption { margin-top: 4px; font-size: 13px; font-weight: bold; text-align: center; }
            .stage-export-chart-note { margin-top: 5px; margin-bottom: 12px; font-size: 12px; line-height: 1.45; text-align: left; }
            .chart-img { max-width: 100%; height: auto; margin-bottom: 15px; display: block; }
            .word-only-chart, .word-only-caption { display: none !important; }
            .indicator-export-chart-block {
                break-inside: avoid; page-break-inside: avoid;
            }
            .indicator-export-chart-heading { margin: 0 0 7px; text-align: center; break-after: avoid; }
            .indicator-export-chart-title { color: #111827; font-size: 16px; font-weight: 700; }
            .indicator-export-chart-source { color: #6b7280; font-size: 12px; margin-top: 3px; }
            .indicator-export-chart { margin: 6px 0 4px; }
            .indicator-export-card + .indicator-export-card { margin-top: 6px; }
            .indicator-export-chart-caption { color: #111827; font-size: 13px; font-weight: 700; margin-top: 7px; text-align: center; break-before: avoid; break-inside: avoid; }
            .indicator-export-chart-caption-source { color: #6b7280; font-size: 12px; font-weight: 400; margin-top: 2px; }
            .indicator-export-card {
                border: 1px solid #d1d5db; border-top: 3px solid #64748b; border-radius: 7px;
                box-sizing: border-box; overflow: hidden; break-inside: avoid; page-break-inside: avoid;
            }
            .indicator-export-card.is-success { border-top-color: #45a9a6; }
            .indicator-export-card.is-warning { border-top-color: #b4232c; }
            .indicator-export-head {
                align-items: center; background: #f1f5f9; display: flex; gap: 12px;
                justify-content: space-between; min-height: 40px; padding: 3px 10px;
            }
            .indicator-export-card.is-success .indicator-export-head { background: #e8f6f5; }
            .indicator-export-card.is-warning .indicator-export-head { background: #fdebec; }
            .indicator-export-title { color: #1f2937; font-size: 13px; font-weight: 700; min-width: 0; }
            .indicator-export-title .indicator-applicability-note {
                color: #b4232c; display: inline; font-size: 11px; font-weight: 700; margin-left: 6px; margin-top: 0;
            }
            .indicator-export-meta {
                align-items: center; color: #374151; display: flex; flex: 0 0 auto;
                font-size: 12px; gap: 12px; white-space: nowrap;
            }
            .indicator-export-status { font-weight: 700; }
            .indicator-export-card.is-success .indicator-export-status { color: #15803d; }
            .indicator-export-card.is-warning .indicator-export-status { color: #b4232c; }
            .indicator-export-body { height: 50px; position: relative; }
            .indicator-export-track {
                background: #e5e7eb; height: 10px; left: 8px; overflow: hidden;
                position: absolute; right: 16px; top: 18px;
            }
            .indicator-export-fill { background: #64748b; display: block; height: 100%; }
            .indicator-export-card.is-success .indicator-export-fill { background: #45a9a6; }
            .indicator-export-card.is-warning .indicator-export-fill { background: #dc3545; }
            .indicator-export-threshold-line {
                background: #d89a18; height: 22px; position: absolute; top: 12px;
                transform: translateX(-1px); width: 2px;
            }
            .indicator-export-threshold-label {
                color: #8a6200; font-size: 10px; font-weight: 700; position: absolute;
                top: -1px; transform: translateX(-50%); white-space: nowrap;
            }
            .indicator-export-value {
                color: #111827; font-size: 11px; font-weight: 700; position: absolute;
                top: 31px; transform: translateX(-50%); white-space: nowrap;
            }
            .indicator-export-value.is-zero { left: 13px; top: 0; transform: none; }
            .indicator-export-value.is-full { right: 21px; top: 0; transform: none; }
            .indicator-export-axis { bottom: 2px; color: #6b7280; font-size: 10px; position: absolute; }
            .indicator-export-axis.is-left { left: 8px; }
            .indicator-export-axis.is-right { right: 16px; }
            .indicator-export-axis.is-active { color: #111827; font-weight: 700; }
            .indicator-export-axis.is-left.is-active { left: 13px; }
            .indicator-export-axis.is-right.is-active { right: 21px; }
            .chart-img-wrapper.tall-chart { break-before: page; }
            .tall-chart .chart-img-page {
                height: 18cm;
                box-sizing: border-box;
                padding: 0.35cm 0;
                display: flex;
                align-items: center;
                justify-content: center;
                break-inside: avoid;
                break-after: page;
            }
            .tall-chart .chart-img-page:last-child { break-after: auto; }
            .tall-chart .chart-img {
                width: 100%;
                max-height: 17.3cm;
                object-fit: contain;
                margin: 0;
            }
            .llm-text {
                background: #f8f9fa;
                padding: 15px;
                border-radius: 5px;
                font-size: 14px;
                white-space: pre-wrap;
                margin-top: 15px;
                break-inside: avoid;
                page-break-inside: avoid;
            }
            .indicator-export-narrative {
                background: #e9f5f0; border: 1px solid #a3cfbb; border-radius: 7px;
                box-sizing: border-box; color: #111827; font-size: 14px; line-height: 1.7;
                margin-top: 12px; padding: 11px 14px;
            }
            .indicator-export-narrative-title { font-size: 14px; font-weight: 700; margin-bottom: 5px; }
            .indicator-export-narrative-text { white-space: pre-wrap; }
            .text-center { text-align: center !important; }
            .text-start { text-align: left !important; }
            .text-end { text-align: right !important; }
            .annual-report-table.text-start tbody td:first-child { text-align: left !important; }
            .annual-report-table.text-start tbody tr.table-secondary td:first-child { text-align: center !important; }
            .fw-bold { font-weight: bold !important; }
            .ps-4 { padding-left: 1.5rem !important; }
            .table-light { background-color: #f8f9fa !important; }
            .table-secondary { background-color: #e2e3e5 !important; }
            @page { size: A4 landscape; margin: 1cm; }
        </style>
    </head>
    <body>
    """
    
    image_bytes_map = {}
    
    current_cancer_section = None
    for idx, chart in enumerate(charts_data):
        cancer_section_key = chart.get('cancerSectionKey')
        cancer_section_title = chart.get('cancerSectionTitle')
        if cancer_section_title and cancer_section_key != current_cancer_section:
            html_content += f'<h1 class="cancer-section-title">{html.escape(str(cancer_section_title))}</h1>'
            current_cancer_section = cancer_section_key
        html_content += f'<div class="chart-section" id="section-{idx}">'
        html_content += f'<h2>{chart.get("title", "")}</h2>'
        
        # Table
        if chart.get('includeTable', True):
            table_html = chart.get('tableHtml', '')
            if table_html:
                html_content += table_html
                
        # Image
        if chart.get('includeChart', True):
            chart_html = chart.get('chartHtml', '')
            if chart.get('exportKind') == 'indicators' and chart_html:
                chart_html = chart_html.replace(
                    '<span class="indicator-export-axis is-left">0</span>',
                    '<span class="indicator-export-axis is-left">0%</span>',
                )
            b64_image = chart.get('chartImage', '')
            if b64_image and b64_image.startswith('data:image'):
                header, encoded = b64_image.split(",", 1)
                image_bytes = base64.b64decode(encoded)
                image_parts = (_split_tall_chart_at_blank_rows(image_bytes)
                               if chart.get("sourceId", chart.get("id")) == "chartPane-DiagnosisHistology"
                               else [image_bytes])
                image_bytes_map[str(idx)] = image_parts
                wrapper_class = "chart-img-wrapper tall-chart" if len(image_parts) > 1 else "chart-img-wrapper"
                if chart_html:
                    html_content += chart_html
                    wrapper_class += " word-only-chart"
                html_content += f'<div class="{wrapper_class}">'
                for part_idx, part in enumerate(image_parts):
                    part_b64 = base64.b64encode(part).decode("ascii")
                    image_html = (f'<img src="data:image/png;base64,{part_b64}" '
                                  f'class="chart-img chart-img-part" data-idx="{idx}" data-part="{part_idx}" />')
                    html_content += (f'<div class="chart-img-page">{image_html}</div>'
                                     if len(image_parts) > 1 else image_html)
                html_content += '</div>'
                chart_caption = chart.get('chartCaption', '')
                chart_note = chart.get('chartNote', '')
                if chart_caption:
                    caption_class = "stage-export-chart-caption word-only-caption" if chart_html else "stage-export-chart-caption"
                    html_content += f'<div class="{caption_class}">{chart_caption}</div>'
                if chart_note:
                    html_content += f'<div class="stage-export-chart-note">{chart_note}</div>'
            elif chart_html:
                html_content += chart_html
                
        # LLM text
        if chart.get('includeAi', True):
            llm_text = chart.get('llmText', '')
            if llm_text and str(llm_text).strip() != '定義還沒串接使用。':
                if chart.get('exportKind') == 'indicators':
                    narrative_heading = chart.get('narrativeHeading') or '分析敘述'
                    html_content += (
                        '<div class="llm-text indicator-export-narrative">'
                        f'<div class="indicator-export-narrative-title">{html.escape(str(narrative_heading))}</div>'
                        f'<div class="indicator-export-narrative-text">{html.escape(str(llm_text))}</div>'
                        '</div>'
                    )
                else:
                    html_content += f'<div class="llm-text"><strong>{insight_heading}</strong><br/>{llm_text}</div>'
        html_content += '</div>'    
    html_content += "</body></html>"
    
    pdf_bytes = None
    docx_bytes = None
    indicator_word_images = {}
    needs_indicator_word_images = format_word and any(
        chart.get("exportKind") == "indicators" and chart.get("includeChart", True) and chart.get("chartHtml")
        for chart in charts_data
    )
    
    # 1. Generate PDF and pixel-identical indicator charts for Word.
    #    This branch is the ONLY place that needs a browser, so get_browser is
    #    called here (never for a Word-only export that skips this block).
    if format_pdf or needs_indicator_word_images:
        if get_browser is not None:
            # Background worker: reuse its persistent browser (driver already up).
            pdf_bytes, indicator_word_images = _render_pdf_and_images(
                get_browser(), html_content, charts_data, format_pdf, needs_indicator_word_images
            )
        else:
            # Legacy synchronous path: one-shot browser, launched and torn down here.
            with sync_playwright() as p:
                own_browser = p.chromium.launch(headless=True)
                try:
                    pdf_bytes, indicator_word_images = _render_pdf_and_images(
                        own_browser, html_content, charts_data, format_pdf, needs_indicator_word_images
                    )
                finally:
                    own_browser.close()
            
    # 2. Generate Word
    if format_word:
        try:
            soup = BeautifulSoup(html_content, 'html.parser')
                
            doc = Document()
            section = doc.sections[0]
            section.orientation = WD_ORIENT.LANDSCAPE
            section.page_width = Inches(11.69)
            section.page_height = Inches(8.27)
            section.left_margin = Inches(0.5)
            section.right_margin = Inches(0.5)
            section.top_margin = Inches(0.5)
            section.bottom_margin = Inches(0.5)
            
            sections = soup.find_all('div', class_='chart-section')
            current_cancer_section = None
            for sec_idx, sec in enumerate(sections):
                chart_data = charts_data[sec_idx] if sec_idx < len(charts_data) else {}
                is_indicator_export = chart_data.get('exportKind') == 'indicators'
                if sec_idx > 0:
                    doc.add_page_break()

                cancer_section_key = chart_data.get('cancerSectionKey')
                cancer_section_title = chart_data.get('cancerSectionTitle')
                if cancer_section_title and cancer_section_key != current_cancer_section:
                    doc.add_heading(str(cancer_section_title), level=1)
                    current_cancer_section = cancer_section_key
                    
                title = sec.find('h2')
                if title:
                    doc.add_heading(title.text.strip(), level=1)
                    
                table_node = sec.find('table', class_='annual-report-table')
                if table_node:
                    table_classes = table_node.get('class', [])
                    if isinstance(table_classes, str):
                        table_classes = table_classes.split()
                    is_histology_table = 'annual-histology-table' in table_classes
                    caption = table_node.find('caption')
                    if caption:
                        caption_paragraph = doc.add_paragraph()
                        for line_idx, text_node in enumerate(t for t in caption.find_all(string=True) if t.strip()):
                            if line_idx:
                                caption_paragraph.add_run('\n')
                            is_source = text_node.find_parent(class_=['text-muted', 'surgery-table-caption-note']) is not None
                            caption_run = caption_paragraph.add_run(text_node.strip())
                            caption_run.font.size = Pt(9 if is_source else 12)
                            if is_source:
                                caption_run.font.color.rgb = RGBColor(107, 114, 128)
                        
                    rows = table_node.find_all('tr')
                    if rows:
                        # Determine exact grid dimensions
                        grid = {}
                        max_cols = 0
                        for r_idx, row in enumerate(rows):
                            cells = row.find_all(['th', 'td'])
                            c_idx = 0
                            for cell in cells:
                                # Find first empty spot in this row
                                while (r_idx, c_idx) in grid:
                                    c_idx += 1
                                
                                rowspan = int(cell.get('rowspan', 1))
                                colspan = int(cell.get('colspan', 1))
                                
                                # parse classes and styles
                                cell_classes = cell.get('class', [])
                                if isinstance(cell_classes, str): cell_classes = cell_classes.split()
                                row_classes = row.get('class', [])
                                if isinstance(row_classes, str): row_classes = row_classes.split()
                                all_classes = table_classes + row_classes + cell_classes
                                
                                style_str = (cell.get('style', '') or '') + ';' + (row.get('style', '') or '')
                                is_bold = cell.name == 'th' or 'fw-bold' in all_classes or 'bold' in style_str or '900' in style_str
                                
                                alignment = WD_ALIGN_PARAGRAPH.CENTER
                                if 'text-start' in all_classes or 'ps-4' in cell_classes:
                                    alignment = WD_ALIGN_PARAGRAPH.LEFT
                                if 'text-center' in cell_classes:
                                    alignment = WD_ALIGN_PARAGRAPH.CENTER
                                elif 'text-end' in cell_classes:
                                    alignment = WD_ALIGN_PARAGRAPH.RIGHT
                                
                                font_color = None
                                import re
                                color_match = re.search(r'color:\s*([^;]+)', style_str)
                                if color_match:
                                    font_color = color_match.group(1).strip()

                                applicability_node = (cell.find('small', class_='indicator-applicability-note')
                                                      if is_indicator_export else None)
                                applicability_note = applicability_node.get_text(strip=True) if applicability_node else None
                                cell_text = cell.text.strip()
                                if applicability_note and cell_text.endswith(applicability_note):
                                    cell_text = cell_text[:-len(applicability_note)].rstrip()
                                
                                # Mark the grid
                                for r in range(rowspan):
                                    for c in range(colspan):
                                        grid[(r_idx + r, c_idx + c)] = {
                                            'text': cell_text,
                                            'applicability_note': applicability_note,
                                            'is_head': is_bold,
                                            'alignment': alignment,
                                            'font_color': font_color,
                                            'main_r': r_idx,
                                            'main_c': c_idx,
                                            'rowspan': rowspan,
                                            'colspan': colspan
                                        }
                                
                                c_idx += colspan
                                max_cols = max(max_cols, c_idx)
                                
                        if max_cols > 0:
                            w_table = doc.add_table(rows=len(rows), cols=max_cols)
                            w_table.style = 'Table Grid'
                            for row in w_table.rows:
                                _keep_word_row_on_one_page(row)
                            if max_cols >= 12:
                                # 年齡層等多欄表格縮小留白，避免 100.0% 折成兩行。
                                _narrow_word_cell_margins(w_table)
                            if is_indicator_export and 'indicator-export-table' in table_classes and max_cols == 8:
                                # Reserve space for the three prose columns instead of
                                # giving one-word counts the same width as definitions.
                                w_table.autofit = False
                                available_width = section.page_width - section.left_margin - section.right_margin
                                indicator_percentages = [10, 6, 18, 22, 22, 7, 7, 8]
                                for col_idx, percentage in enumerate(indicator_percentages):
                                    width = int(available_width * percentage / 100)
                                    w_table.columns[col_idx].width = width
                                    for row in w_table.rows:
                                        row.cells[col_idx].width = width
                            elif is_histology_table and max_cols == 3:
                                # 與 PDF、網頁相同的 70 / 15 / 15 欄寬。
                                w_table.autofit = False
                                available_width = section.page_width - section.left_margin - section.right_margin
                                for col_idx, percentage in enumerate([70, 15, 15]):
                                    width = int(available_width * percentage / 100)
                                    w_table.columns[col_idx].width = width
                                    for row in w_table.rows:
                                        row.cells[col_idx].width = width
                            elif is_histology_table and max_cols == 4:
                                # Match the fixed 20 / 50 / 13 / 17 percent layout used in the PDF.
                                w_table.autofit = False
                                histology_widths = [Inches(1.8), Inches(4.5), Inches(1.17), Inches(1.53)]
                                for row in w_table.rows:
                                    for col_idx, width in enumerate(histology_widths):
                                        row.cells[col_idx].width = width
                            
                            # Apply merges
                            merged_cells = set()
                            for (r, c), data in grid.items():
                                if (r, c) in merged_cells:
                                    continue
                                if data['rowspan'] > 1 or data['colspan'] > 1:
                                    main_cell = w_table.cell(data['main_r'], data['main_c'])
                                    target_cell = w_table.cell(data['main_r'] + data['rowspan'] - 1, data['main_c'] + data['colspan'] - 1)
                                    main_cell.merge(target_cell)
                                    for mr in range(data['rowspan']):
                                        for mc in range(data['colspan']):
                                            merged_cells.add((data['main_r'] + mr, data['main_c'] + mc))
                                    
                            # Write text and apply styles to the main cells
                            # Table.cell() rebuilds the whole cell grid on every call.
                            # Build it once after merges so merged coordinates retain
                            # the same mapping without repeatedly traversing the XML.
                            table_cells = w_table._cells
                            written = set()
                            for (r, c), data in grid.items():
                                mr, mc = data['main_r'], data['main_c']
                                if (mr, mc) not in written:
                                    w_cell = table_cells[mr * max_cols + mc]
                                    w_cell.text = data['text']
                                    for paragraph in w_cell.paragraphs:
                                        paragraph.alignment = data['alignment']
                                        for run in paragraph.runs:
                                            run.font.size = Pt(10)
                                            if data['is_head']:
                                                run.font.bold = True
                                            if data['font_color']:
                                                if 'darkred' in data['font_color']: run.font.color.rgb = RGBColor(139, 0, 0)
                                                elif 'red' in data['font_color']: run.font.color.rgb = RGBColor(255, 0, 0)
                                    if data['applicability_note']:
                                        note_paragraph = w_cell.add_paragraph()
                                        note_paragraph.alignment = data['alignment']
                                        note_paragraph.paragraph_format.space_before = Pt(2)
                                        note_paragraph.paragraph_format.space_after = Pt(0)
                                        note_run = note_paragraph.add_run(data['applicability_note'])
                                        note_run.font.size = Pt(8.5)
                                        note_run.font.bold = True
                                        note_run.font.color.rgb = RGBColor(180, 35, 44)
                                    # Ensure minimal padding to prevent overlap
                                    written.add((mr, mc))

                    analyzable_note = table_node.find_next_sibling(id='annualAnalyzableConfirmedNote')
                    if analyzable_note:
                        note_lines = [line.strip() for line in analyzable_note.get_text(separator='\n').split('\n') if line.strip()]
                        for idx, note_line in enumerate(note_lines):
                            note_paragraph = doc.add_paragraph(note_line)
                            note_paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                            note_paragraph.paragraph_format.space_before = Pt(0)
                            note_paragraph.paragraph_format.space_after = Pt(0)
                            if idx > 0:
                                note_paragraph.paragraph_format.left_indent = Inches(0.12)
                            for run in note_paragraph.runs:
                                run.font.size = Pt(9)

                    histology_note = table_node.find_next_sibling(id='annualHistologyTableNote')
                    if histology_note:
                        note_text = histology_note.get_text(separator='\n').strip()
                        if note_text:
                            note_paragraph = doc.add_paragraph(note_text)
                            note_paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                            note_paragraph.paragraph_format.space_before = Pt(0)
                            note_paragraph.paragraph_format.space_after = Pt(0)
                            for run in note_paragraph.runs:
                                run.font.size = Pt(9)
                                run.font.color.rgb = RGBColor(220, 53, 69)

                    stage_note = table_node.find_next_sibling('div', class_='annual-stage-report-note')
                    if stage_note:
                        note_text = stage_note.get_text(separator='\n').strip()
                        if note_text:
                            note_paragraph = doc.add_paragraph(note_text)
                            note_paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                            note_paragraph.paragraph_format.space_before = Pt(0)
                            note_paragraph.paragraph_format.space_after = Pt(0)
                            for run in note_paragraph.runs:
                                run.font.size = Pt(9)
                                            
                indicator_word_image = indicator_word_images.get(str(sec_idx))
                img_nodes = sec.find_all('img', class_='chart-img')
                if indicator_word_image:
                    last_part = len(indicator_word_image) - 1
                    for part_idx, image_part in enumerate(indicator_word_image):
                        image_paragraph = doc.add_paragraph()
                        image_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        image_paragraph.paragraph_format.space_before = Pt(10 if part_idx == 0 else 0)
                        image_paragraph.paragraph_format.space_after = Pt(4)
                        # 標題跟著第一張卡片、圖說跟著最後一張卡片，不拆到兩頁。
                        image_paragraph.paragraph_format.keep_with_next = part_idx == 0 or part_idx == last_part - 1
                        image_paragraph.add_run().add_picture(io.BytesIO(image_part), width=Inches(10.65))
                elif img_nodes:
                    idx_str = img_nodes[0].get('data-idx')
                    image_parts = image_bytes_map.get(idx_str, [])
                    for part_idx, image_part in enumerate(image_parts):
                        if part_idx > 0:
                            doc.add_page_break()
                        doc.add_paragraph()
                        image_paragraph = doc.add_paragraph()
                        image_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        image_paragraph.add_run().add_picture(io.BytesIO(image_part), width=_word_chart_width(image_part))

                chart_caption_node = sec.find('div', class_='stage-export-chart-caption')
                if chart_caption_node and not indicator_word_image:
                    caption_paragraph = doc.add_paragraph(chart_caption_node.get_text(separator=' ').strip())
                    caption_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    caption_paragraph.paragraph_format.space_before = Pt(2)
                    caption_paragraph.paragraph_format.space_after = Pt(2)
                    for run in caption_paragraph.runs:
                        run.font.size = Pt(10)
                        run.font.bold = True

                chart_note_node = sec.find('div', class_='stage-export-chart-note')
                if chart_note_node:
                    note_paragraph = doc.add_paragraph(chart_note_node.get_text(separator=' ').strip())
                    note_paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    note_paragraph.paragraph_format.space_before = Pt(0)
                    note_paragraph.paragraph_format.space_after = Pt(4)
                    for run in note_paragraph.runs:
                        run.font.size = Pt(9)
                        
                llm_node = sec.find('div', class_='llm-text')
                if llm_node:
                    if is_indicator_export:
                        doc.add_paragraph().paragraph_format.space_after = Pt(0)
                        narrative_table = doc.add_table(rows=1, cols=1)
                        narrative_table.autofit = True
                        _keep_word_row_on_one_page(narrative_table.rows[0])
                        narrative_cell = narrative_table.cell(0, 0)
                        _style_indicator_narrative_cell(narrative_cell)
                        title_text = chart_data.get('narrativeHeading') or '分析敘述'
                        title_paragraph = narrative_cell.paragraphs[0]
                        title_paragraph.paragraph_format.space_after = Pt(4)
                        title_run = title_paragraph.add_run(str(title_text))
                        title_run.bold = True
                        title_run.font.size = Pt(10.5)
                        narrative_text = str(chart_data.get('llmText') or '').strip()
                        text_paragraph = narrative_cell.add_paragraph(narrative_text)
                        text_paragraph.paragraph_format.space_before = Pt(0)
                        text_paragraph.paragraph_format.space_after = Pt(0)
                        text_paragraph.paragraph_format.line_spacing = 1.25
                        for run in text_paragraph.runs:
                            run.font.size = Pt(10.5)
                    else:
                        doc.add_paragraph()
                        # Split by newlines so Word formats paragraphs properly
                        lines = llm_node.text.strip().split('\n')
                        for line in lines:
                            if line.strip():
                                doc.add_paragraph().add_run(line.strip()).font.size = Pt(10.5)
                    
            docx_buffer = io.BytesIO()
            doc.save(docx_buffer)
            docx_bytes = docx_buffer.getvalue()
        except Exception as e:
            print(f"Word export failed: {e}")
            
    # Return bytes in io.BytesIO
    if format_pdf and format_word:
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w') as zf:
            if pdf_bytes:
                zf.writestr(f"{filename_base}.pdf", pdf_bytes)
            if docx_bytes:
                zf.writestr(f"{filename_base}.docx", docx_bytes)
        zip_buffer.seek(0)
        return zip_buffer, "application/zip", f"{filename_base}.zip"
    elif format_pdf and pdf_bytes:
        return io.BytesIO(pdf_bytes), "application/pdf", f"{filename_base}.pdf"
    elif format_word and docx_bytes:
        return io.BytesIO(docx_bytes), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", f"{filename_base}.docx"
    return None, None, None
