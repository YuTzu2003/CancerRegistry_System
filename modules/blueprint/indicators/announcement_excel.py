"""把公告比對結果匯出成 Excel。"""
from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from modules.blueprint.indicators.announcement_compare import STATUS_LABELS

_FONT = 'Microsoft JhengHei'
_EDGE = Side(style='thin', color='D9E0E7')
_BORDER = Border(left=_EDGE, right=_EDGE, top=_EDGE, bottom=_EDGE)
_STATUS_FILL = {'rule': 'FDE2E2', 'judge': 'FEF3C7', 'match': 'DCFCE7', 'text': 'E2E8F0'}
_MAX_CELL = 32000


def _text(value):
    return ILLEGAL_CHARACTERS_RE.sub('', str(value if value is not None else ''))[:_MAX_CELL]


def _rich(segments):
    """更動的字用紅色粗體，和頁面一致。"""
    if sum(len(segment['text']) for segment in segments) > _MAX_CELL:
        return _text(''.join(segment['text'] for segment in segments))
    parts = []
    for segment in segments:
        text = _text(segment['text'])
        if text:
            parts.append(TextBlock(InlineFont(rFont=_FONT, sz=10, b=True, color='C00000'), text)
                         if segment['changed'] else TextBlock(InlineFont(rFont=_FONT, sz=10), text))
    return CellRichText(parts) if parts else ''


def _sheet(workbook, title, headers, widths, rows):
    sheet = workbook.create_sheet(title)
    sheet.append(headers)
    for row in rows:
        sheet.append(['' for _ in headers])
        for column, value in enumerate(row, 1):
            cell = sheet.cell(row=sheet.max_row, column=column)
            cell.value = value
            if isinstance(value, str):
                # 公告文字可能以 = 開頭，一律當文字，不當公式。
                cell.data_type = 's'
    for cells in sheet.iter_rows():
        for cell in cells:
            cell.font = Font(name=_FONT, size=10, bold=cell.row == 1)
            cell.alignment = Alignment(vertical='top', wrap_text=True)
            cell.border = _BORDER
    for cell in sheet[1]:
        cell.fill = PatternFill('solid', fgColor='E7EDF2')
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    return sheet


def _name(item):
    return _text(item['name'] + (f"（適用於{item['applies_to']}）"
                                 if item['applies_to'] and '適用於' not in item['name'] else ''))


def build_comparison_workbook(record):
    result = record['result']
    workbook = Workbook()
    workbook.remove(workbook.active)

    rows, statuses = [], []
    for change in result['changes']:
        base = [_text(change['cancer']), change['number'], _name(change), '有' if change['in_system'] else '沒有這項指標']
        if change['notes']:
            rows.append([*base, STATUS_LABELS[change['status']], '整項指標', _text('\n'.join(change['notes'])), '', '', change['page']])
            statuses.append(change['status'])
        for field in change['fields']:
            rows.append([*base, STATUS_LABELS[field['status']], field['label'],
                         _text('\n'.join(item['text'] for item in field['findings'])),
                         _rich(field['old']), _rich(field['new']), change['page']])
            statuses.append(field['status'])
    sheet = _sheet(workbook, '比對結果',
                   ['癌別', '指標編號', '指標名稱', '系統有沒有', '判斷結果', '更動欄位', '說明', '舊公告', '新公告', '公告頁碼'],
                   [14, 9, 38, 12, 14, 24, 52, 52, 52, 9], rows)
    for index, status in enumerate(statuses, 2):
        sheet.cell(row=index, column=5).fill = PatternFill('solid', fgColor=_STATUS_FILL[status])

    _sheet(workbook, '系統沒有的指標', ['癌別', '指標編號', '指標名稱', '備註', '公告頁碼'], [14, 9, 70, 20, 9],
           [[_text(item['cancer']), item['number'], _name(item),
             '醫院自行申報' if item['self_reported'] else '', item['page']] for item in result['missing_in_system']])
    _sheet(workbook, '公告沒變但系統不同', ['癌別', '指標編號', '指標名稱', '不同的地方', '公告頁碼'], [14, 9, 50, 70, 9],
           [[_text(item['cancer']), item['number'], _name(item), _text('\n'.join(item['texts'])), item['page']]
            for item in result['system_gaps']])
    counts = '、'.join(f"{label} {result['counts'][key]} 項" for key, label in STATUS_LABELS.items())
    info = [['舊公告', f"{record['old']['period_text']}（{record['old']['filename']}）"],
            ['新公告', f"{record['new']['period_text']}（{record['new']['filename']}）"],
            ['對照的系統版本', record['version']['name']],
            ['比對時間', record['created_at']], ['比對結果', counts],
            ['提醒', '這是輔助比對的結果，沒有修改系統的任何指標定義。調整規則前請對照公告原文。'],
            *[['讀取提醒', text] for text in result['warnings']]]
    _sheet(workbook, '比對說明', ['項目', '內容'], [18, 100], [[_text(a), _text(b)] for a, b in info])

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer
