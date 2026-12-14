import base64
import io
import tempfile
import unittest
from unittest.mock import patch

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from PIL import Image

from modules.blueprint.dashboard.export_report import generate_export_files


class WordExportTableTests(unittest.TestCase):
    def test_annual_chart_images_are_centered_including_split_parts(self):
        image = io.BytesIO()
        Image.new('RGB', (20, 20), 'white').save(image, format='PNG')
        image_bytes = image.getvalue()
        chart = {'title': '年報', 'sourceId': 'chartPane-DiagnosisHistology',
                 'chartImage': 'data:image/png;base64,' + base64.b64encode(image_bytes).decode(),
                 'includeTable': False, 'includeAi': False}
        with tempfile.TemporaryDirectory() as directory, patch(
            'modules.blueprint.dashboard.export_report._split_tall_chart_at_blank_rows',
            return_value=[image_bytes, image_bytes],
        ):
            file_obj, _, _ = generate_export_files(False, True, [chart], directory)
            self.assertIsNotNone(file_obj)
            doc = Document(io.BytesIO(file_obj.getvalue()))
        image_paragraphs = [p for p in doc.paragraphs if p._p.xpath('.//w:drawing')]
        self.assertEqual(len(image_paragraphs), 2)
        self.assertTrue(all(p.alignment == WD_ALIGN_PARAGRAPH.CENTER for p in image_paragraphs))

    def test_indicator_table_preserves_merges_text_and_styles(self):
        html = '''<table class="annual-report-table indicator-export-table">
          <caption>表格說明</caption><tr><th colspan="2">合併標題</th>
          <th>三</th><th>四</th><th>五</th><th>六</th><th>七</th><th>八</th></tr>
          <tr><td rowspan="2" class="text-start" style="color: darkred">跨列</td>
          <td>數值<small class="indicator-applicability-note">適用</small></td>
          <td>3</td><td>4</td><td>5</td><td>6</td><td>7</td><td>8</td></tr>
          <tr><td>第二列</td><td>3</td><td>4</td><td>5</td><td>6</td><td>7</td><td>8</td></tr>
          </table>'''
        charts = [{'title': '指標', 'tableHtml': html, 'exportKind': 'indicators',
                   'includeChart': False, 'includeAi': False}]
        with tempfile.TemporaryDirectory() as directory:
            file_obj, _, _ = generate_export_files(False, True, charts, directory)
            self.assertIsNotNone(file_obj)
            doc = Document(io.BytesIO(file_obj.getvalue()))
        table = doc.tables[0]
        self.assertEqual(len(table.columns), 8)
        self.assertFalse(table.autofit)
        self.assertEqual(table.cell(0, 0).text, '合併標題')
        self.assertEqual(table.cell(0, 0)._tc, table.cell(0, 1)._tc)
        self.assertEqual(table.cell(1, 0)._tc, table.cell(2, 0)._tc)
        self.assertEqual(table.cell(1, 0).text, '跨列')
        self.assertEqual(table.cell(1, 0).paragraphs[0].alignment, WD_ALIGN_PARAGRAPH.LEFT)
        self.assertEqual(str(table.cell(1, 0).paragraphs[0].runs[0].font.color.rgb), '8B0000')
        self.assertEqual(table.cell(1, 1).text, '數值\n適用')
        self.assertEqual(table.cell(2, 1).text, '第二列')
        self.assertIn('表格說明', [p.text for p in doc.paragraphs])


if __name__ == '__main__':
    unittest.main()
