"""把公告比對結果匯出成 Excel。"""
from __future__ import annotations

from io import BytesIO
import re

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

_FONT = 'Microsoft JhengHei'
_EDGE = Side(style='thin', color='D9E0E7')
_BORDER = Border(left=_EDGE, right=_EDGE, top=_EDGE, bottom=_EDGE)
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


def _excerpt(segments, around=40):
    """只留下更動附近的字；這一邊沒有更動的字時，保留全文方便對照。"""
    if not any(segment['changed'] for segment in segments):
        return segments
    result = []
    for index, segment in enumerate(segments):
        text = segment['text']
        first, last = index == 0, index == len(segments) - 1
        if not segment['changed'] and len(text) > around * (1 if first or last else 2) + 10:
            text = ('' if first else text[:around]) + ' … ' + ('' if last else text[-around:])
        result.append({**segment, 'text': text})
    return result


def _row_height(cells, widths):
    """依字數估計列高；Excel 不一定會自動調整有格式的文字。中文字佔兩格。"""
    lines = max(sum(-(-sum(2.1 if ord(char) > 0x2e7f else 1.1 for char in line) // (width - 1)) or 1
                    for line in str(cell.value if cell.value is not None else '').split('\n'))
                for cell, width in zip(cells, widths))
    return min(lines * 15 + 6, 409)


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
            cell.alignment = Alignment(vertical='top', wrap_text=True, horizontal='center' if isinstance(cell.value, int) else None)
            cell.border = _BORDER
    for cells in sheet.iter_rows(min_row=2):
        sheet.row_dimensions[cells[0].row].height = _row_height(cells, widths)
    for cell in sheet[1]:
        cell.fill = PatternFill('solid', fgColor='E7EDF2')
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'A2'
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.auto_filter.ref = sheet.dimensions
    return sheet


def _name(item):
    return _text(item['name'] + (f"（適用於{item['applies_to']}）"
                                 if item['applies_to'] and '適用於' not in item['name'] else ''))


def _title(item):
    """癌別只寫系統的名稱；括號裡的公告用語在表格裡太長。"""
    return _text(re.sub(r'（公告：.*?）$', '', item['cancer']))


def _joined_fields(sources, side):
    """同一項指標的更動放在同一格，每段前面寫是哪個欄位。"""
    segments = []
    for source in sources:
        fields = [field for field in source['fields'] if field['status'] in ('rule', 'judge')]
        period = f"適用於{source['applies_to']}｜" if source['applies_to'] and len(sources) > 1 else ''
        for field in fields:
            gap = '\n\n' if segments else ''
            segments.append({'text': f"{gap}【{period}{field['label']}】\n", 'changed': False})
            segments += field[side] or [{'text': '（空白）', 'changed': False}]
    return _rich(segments)


def _pages(sources):
    return '、'.join(dict.fromkeys(str(source['page']) for source in sources))


def _decision_rows(record, items, check):
    """要確認的指標，一項一列；內容和頁面上的一致。"""
    noted = {note['cancer_key'] for note in check['notes']}
    rows = []
    for item in items:
        what = [*item['edits'], *item['problems'], *(f'請留意：{text}' for text in item['cautions'])]
        if item['cancer_key'] in noted:
            what.append('請留意：公告在表格外也有提到這個癌別，請看「其他更動（參考）」。')
        rows.append([_title(item), item['number'], _text(item['name']), _text('\n'.join(what)),
                     _joined_fields(item['sources'], 'old'), _joined_fields(item['sources'], 'new'), _pages(item['sources'])])
    for change in record['result']['changes']:
        if change['kind'] == 'added' and not change['in_system'] and not change['self_reported']:
            rows.append([_title(change), change['number'], _name(change),
                         '公告新增的指標，系統沒有，需要時請到「指標定義維護」新增。', '（沒有這一項）', '（請看公告）', str(change['page'])])
    return rows


def _reference_rows(record, items, check):
    """不用決定的更動，用第一欄的類別分開。"""
    decided = {(item['cancer_key'], item['number']) for item in items}
    rows = [['表格以外的說明', _title({'cancer': note['title']}), '', '', '指標表格以外的說明', '不會存進系統；如果影響某項指標的條件，要另外修改。',
             _rich(note['old_text']), _rich(note['new_text']), str(note['page'] or f"舊 {note['old_page']}")] for note in check['notes']]
    for table in check['tables']:
        if table['state'] != 'slight':
            continue
        marked = any(segment['changed'] for segment in (*table['old_text'], *table['new_text']))
        rows.append(['有小差異', _title(table), table['number'], _name(table), '',
                     '逐字比對時不一樣，系統判斷不是更動。' if marked else '只有英文大小寫或標點不同，請看網頁上的截圖。',
                     *((_rich(_excerpt(table['old_text'])), _rich(_excerpt(table['new_text']))) if marked else ('', '')),
                     str(table['page'])])
    groups = {'系統已符合': [], '系統沒有這項指標': [], '只改文字': []}
    for change in record['result']['changes']:
        base = [_title(change), change['number'], _name(change)]
        shown = (change['cancer_key'], change['number']) in decided
        listed = change['kind'] == 'added' and not change['in_system'] and not change['self_reported']
        if change['notes'] and not shown and not listed:
            groups['系統沒有這項指標'].append([*base, '整項指標', _text('\n'.join(change['notes'])), '', '', str(change['page'])])
        for field in change['fields']:
            if shown and field['status'] in ('rule', 'judge'):
                continue
            group = {'match': '系統已符合', 'text': '只改文字'}.get(field['status'], '系統沒有這項指標')
            groups[group].append([*base, field['label'], _text('\n'.join(item['text'] for item in field['findings'])),
                                  _rich(_excerpt(field['old'])), _rich(_excerpt(field['new'])), str(change['page'])])
    rows += [[group, *row] for group, values in groups.items() for row in values]
    rows += [['公告沒變但系統不同', _title(item), item['number'], _name(item), '', _text('\n'.join(item['texts'])), '', '', str(item['page'])]
             for item in record['result']['system_gaps']]
    return rows


def build_comparison_workbook(record, items, check):
    """items 是頁面上要決定的指標（build_draft），check 是逐字檢查的結果。"""
    result = record['result']
    workbook = Workbook()
    workbook.remove(workbook.active)
    decisions = _decision_rows(record, items, check)
    _sheet(workbook, '要確認的指標', ['癌別', '編號', '指標名稱', '改了什麼', '舊公告', '新公告', '新公告頁碼'],
           [14, 7, 32, 44, 54, 54, 11], decisions or [['沒有需要確認的指標', '', '', '', '', '', '']])
    _sheet(workbook, '其他更動（參考）', ['類別', '癌別', '編號', '指標名稱', '更動的地方', '說明', '舊公告', '新公告', '頁碼'],
           [18, 14, 7, 32, 22, 32, 48, 48, 8], _reference_rows(record, items, check))

    info = [['舊公告', f"{record['old']['period_text']}（{record['old']['filename']}）"],
            ['新公告', f"{record['new']['period_text']}（{record['new']['filename']}）"],
            ['對照的系統版本', record['version']['name']],
            ['比對時間', record['created_at']],
            ['怎麼看', '「要確認的指標」是可能影響計算、需要決定的項目；其他更動放在參考，不用決定。紅色粗體是新舊公告不一樣的字，… 代表省略沒有更動的內容。'],
            ['提醒', '這份檔案只供參考，下載後不會修改系統的指標定義。調整規則前請對照公告原文。']]
    if check['image_pages']:
        info.append(['圖片有更動', f"新公告第 {'、'.join(map(str, check['image_pages']))} 頁的圖片和舊公告不同，圖片裡的字無法比對，請自己看。"])
    info += [['讀取提醒', text] for text in result['warnings']]
    info += [['系統沒有的指標', f"{_title(item)} {item['number']}：{_name(item)}（{'醫院自行申報，' if item['self_reported'] else ''}公告第 {item['page']} 頁）"]
             for item in result['missing_in_system']]
    info += [['公告沒有列出的指標', f"{_title(item)} {item['number']}：{item['name']}"] for item in result['not_announced']]
    _sheet(workbook, '比對說明', ['項目', '內容'], [20, 120], [[_text(a), _text(b)] for a, b in info])

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer
