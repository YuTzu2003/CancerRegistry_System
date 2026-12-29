"""讀取國健署「癌症診療核心測量指標」公告 PDF，切成一項一項的指標。

公告的每項指標是一張表格，表格會跨頁，標籤文字固定。這裡只負責讀取，
不判斷差異，也不接觸系統的指標定義。
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

import pdfplumber

# 各欄位的顯示順序與名稱。
FIELD_LABELS = {
    'name': '指標名稱',
    'direction': '指標屬性',
    'aspect': '評估面',
    'quality': '品質面',
    'evidence': '證據等級',
    'revision': '修訂註記',
    'numerator_include': '分子定義（納入條件）',
    'numerator_exclude': '分子定義（排除條件）',
    'denominator_include': '分母定義（納入條件）',
    'denominator_exclude': '分母定義（排除條件）',
    'reason': '選取理由',
    'purpose': '適用目的',
    'source': '資料來源',
    'numerator_fields': '癌登資料選用欄位（分子）',
    'denominator_fields': '癌登資料選用欄位（分母）',
    'references': '參考文獻',
    'notes': '備註',
}

# 公告用語和系統癌別的對照。公告換了寫法時，在這裡加一個別名即可。
CANCER_ALIASES = {
    'Oral_Cavity': ('口腔癌',),
    'Esophagus': ('食道癌', '食管癌'),
    'Stomach': ('胃癌',),
    'Colon_Rectum': ('大腸癌', '大腸直腸癌', '結直腸癌', '結腸直腸癌', '結腸、直腸癌'),
    'Liver': ('肝癌', '肝細胞癌'),
    'Pancreas': ('胰臟癌', '胰腺癌', '胰癌'),
    'Cervix_Uteri': ('子宮頸癌',),
    'Lung': ('肺癌',),
    'Breast': ('乳癌', '女性乳癌'),
    'Ovary': ('卵巢癌',),
    'Prostate': ('攝護腺癌', '前列腺癌'),
    'Bladder': ('膀胱癌',),
    'Corpus_Uteri': ('子宮體癌', '子宮內膜癌'),
}
_CANCER_BY_ALIAS = {
    alias: key for key, aliases in CANCER_ALIASES.items() for alias in aliases
}

_SECTIONS = {
    '指標群組': 'header', '指標編號': 'header', '指標名稱': 'name',
    '指標定義': 'definition', '選取理由': 'reason', '適用目的': 'purpose',
    '資料來源': 'source', '癌登資料選用欄位': 'fields', '癌登資料': 'fields',
    '選用欄位': 'fields', '參考文獻': 'references', '備註': 'notes',
}
_HEADER_FIELDS = {
    '指標群組': 'group', '指標編號': 'number', '評估面': 'aspect',
    '品質面': 'quality', '指標屬性': 'direction', '證據等級': 'evidence',
}
_CHECKBOXES = str.maketrans({'\uf0fe': '☑', '\uf0a3': '☐', '\uf052': '☑', '\uf06f': '☐'})
_MIN_TABLE_WIDTH = 400
MAX_PAGES = 300


class AnnouncementError(ValueError):
    """公告無法讀取；訊息可以直接給使用者看。"""


def _standard_ideographs(text):
    """PDF 字型常把「理、例、不」輸出成外觀相同的相容字，換回一般的字。"""
    return re.sub(r'[\u2e80-\u2fdf\uf900-\ufaff]',
                  lambda match: unicodedata.normalize('NFKC', match.group()), text)


def _compact(text):
    return re.sub(r'\s+', '', str(text or ''))


def _clean(text):
    return _standard_ideographs(str(text or '').translate(_CHECKBOXES)).strip()


def _group_name(text):
    """「肝癌(肝細胞癌)」「卵巢癌(112年修正)」只取前面的癌別名稱。"""
    return re.split(r'[(（]', _compact(text))[0]


def cancer_key_for(group):
    return _CANCER_BY_ALIAS.get(_group_name(group))


def _read_period(text):
    """從封面讀「115 年 4 月修訂」；讀不到就回傳 None，由使用者指定。"""
    match = re.search(r'(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(?:修訂|修正|公告|版)', text)
    if match and 1 <= int(match.group(2)) <= 12:
        return int(match.group(1)), int(match.group(2))
    return None


def _join(parts):
    return '\n'.join(part for part in parts if part)


class _Builder:
    """依序吃進每一列表格，組出指標清單。"""

    def __init__(self):
        self.items = []
        self.current = None
        self.section = None
        self.side = None
        self.scope = None
        self.repeated = None
        self.warnings = []

    def _append(self, field, text):
        if self.current is not None and text and field:
            self.current['parts'].setdefault(field, []).append(text)

    def _field(self):
        if self.section == 'definition':
            if self.side:
                return f"{self.side}_{self.scope or 'include'}"
            return None
        if self.section == 'fields':
            return f'{self.side}_fields' if self.side else None
        return self.section

    def _header(self, cells, page):
        pairs = {}
        label = None
        for cell in cells:
            key = _HEADER_FIELDS.get(_compact(cell))
            if key:
                label = key
                pairs.setdefault(label, '')
            elif label and cell:
                pairs[label] = (pairs[label] + ' ' + cell).strip()
        if 'group' in pairs:
            self.current = {'group': _group_name(pairs['group']), 'number': None,
                            'page': page, 'parts': {}}
            self.items.append(self.current)
        if self.current is None:
            return
        if 'number' in pairs:
            match = re.match(r'\s*(\d+)\s*(.*)$', pairs['number'], re.S)
            if match:
                self.current['number'] = int(match.group(1))
                self._append('revision', _clean(match.group(2)).strip('()（） '))
        for key in ('aspect', 'quality', 'direction', 'evidence'):
            if pairs.get(key):
                self._append(key, _clean(pairs[key]))

    def row(self, cells, page):
        cells = [_clean(cell) for cell in cells if cell is not None and _clean(cell)]
        if not cells:
            return
        section = _SECTIONS.get(_compact(cells[0]))
        if section == 'header':
            self.section = 'header'
            self._header(cells, page)
            return
        if section:
            if section != self.section:
                self.side = self.scope = self.repeated = None
            self.section = section
            cells = cells[1:]
        if self.section in ('definition', 'fields'):
            while cells:
                label = _compact(cells[0])
                if label in ('分子', '分母'):
                    side = 'numerator' if label == '分子' else 'denominator'
                    # 標題再出現一次，可能是「分母排除」被分頁切開，先記下這一段從哪裡開始。
                    self.repeated = (len(self.current['parts'].get(f'{side}_fields', []))
                                     if self.section == 'fields' and side == self.side and self.current else None)
                    self.side = side
                    self.scope = None
                elif label in ('納入條件', '排除條件') and self.section == 'definition':
                    self.scope = 'include' if label == '納入條件' else 'exclude'
                elif self.section == 'fields' and label in ('醫院可參考', '國衛院版本'):
                    pass
                elif self.section == 'fields' and label == '排除' and len(cells) > 1 and self.repeated is not None:
                    self.current['parts'].setdefault(self._field(), []).insert(self.repeated, '排除條件：')
                    self.repeated = None
                elif self.section == 'fields' and label in ('排除條件', '分母排除條件', '分子排除條件', '分母排除', '分子排除'):
                    if label != '排除條件':
                        self.side = 'numerator' if label.startswith('分子') else 'denominator'
                    self._append(self._field(), '排除條件：')
                else:
                    break
                cells = cells[1:]
            if self.section == 'fields' and self.side is None:
                # 「醫院自行申報」的指標沒有分成分子、分母兩格。
                for side in ('numerator', 'denominator'):
                    self._append(f'{side}_fields', _join(cells))
                return
        if self.section and self.section != 'header':
            self._append(self._field(), _join(cells))


def chars_in(chars, box):
    """框內的字，依閱讀順序（由上到下、由左到右）排好。"""
    x0, top, x1, bottom = box
    inside = [char for char in chars if x0 <= (char['x0'] + char['x1']) / 2 < x1
              and top <= (char['top'] + char['bottom']) / 2 < bottom]
    lines = []
    for char in sorted(inside, key=lambda char: char['top'] + char['bottom']):
        middle = (char['top'] + char['bottom']) / 2
        # 上下標和同一行的字高度略有不同，仍算同一行。
        if lines and middle - lines[-1][0] <= 4:
            lines[-1][1].append(char)
        else:
            lines.append((middle, [char]))
    return [char for _, line in lines for char in sorted(line, key=lambda char: char['x0'])]


def _area(chars, box, page):
    return [page, *(round(value, 1) for value in box), ''.join(char['text'] for char in chars_in(chars, box))]


_CHAPTER = re.compile(r'[一二三四五六七八九十]+、\s*([^\s(（]*癌)')


class _Notes:
    """指標表格以外的文字（各癌別的說明、編碼參考表），依章節分開。"""

    def __init__(self):
        self.chapters = [{'group': '收錄資料說明', 'cancer_key': None, 'areas': []}]

    def add(self, page, chars, boxes, number):
        if number == 1:
            return  # 封面只有標題和修訂年月。
        outside = page.filter(lambda item: item['object_type'] != 'char' or not any(
            x0 - 1 <= (item['x0'] + item['x1']) / 2 <= x1 + 1 and top - 1 <= (item['top'] + item['bottom']) / 2 <= bottom + 1
            for x0, top, x1, bottom in boxes))
        for line in outside.extract_text_lines(return_chars=False):
            text = line['text'].strip()
            # 目錄的頁碼和每頁下方的頁碼會跟著排版改變。
            if not text or '.....' in text or (line['top'] > page.height * 0.9 and re.fullmatch(r'[ivx]+|\d+', text)):
                continue
            match = _CHAPTER.match(_standard_ideographs(text))
            key = cancer_key_for(match.group(1).removesuffix('診療')) if match else None
            if key:
                self.chapters.append({'group': _group_name(match.group(1)), 'cancer_key': key, 'areas': []})
            self.chapters[-1]['areas'].append(
                [number, *(round(line[side], 1) for side in ('x0', 'top', 'x1', 'bottom')), text])


def _images(page, number):
    return [[number, hashlib.sha256(image['stream'].get_rawdata() or b'').hexdigest()] for image in page.images]


def _tables(page):
    tables = [t for t in page.find_tables() if t.bbox[2] - t.bbox[0] >= _MIN_TABLE_WIDTH]
    return sorted(tables, key=lambda table: table.bbox[1])


def parse_announcement(path):
    """讀一份公告，回傳期別、每項指標的欄位內容，以及讀取時的提醒。"""
    try:
        document = pdfplumber.open(path)
    except Exception as error:
        raise AnnouncementError('無法開啟這份 PDF，請確認檔案沒有損壞或加密。') from error
    builder, notes, images = _Builder(), _Notes(), []
    with document:
        if len(document.pages) > MAX_PAGES:
            raise AnnouncementError(f'這份 PDF 超過 {MAX_PAGES} 頁，請確認是不是核心測量指標公告。')
        cover = []
        characters = 0
        for number, page in enumerate(document.pages, 1):
            if number <= 2:
                cover.append(page.extract_text() or '')
            characters += len(page.chars)
            tables = _tables(page)
            for table in tables:
                for position, row in zip(table.rows, table.extract()):
                    builder.row(row, number)
                    # 另外記下每一格的位置和原文，用來截圖，也用來檢查有沒有漏標。
                    if builder.current is not None:
                        builder.current.setdefault('areas', []).extend(
                            _area(page.chars, cell, number) for cell in position.cells if cell)
            notes.add(page, page.chars, [table.bbox for table in tables], number)
            images += _images(page, number)
            page.close()
    if not characters:
        raise AnnouncementError('這份 PDF 是掃描的圖片，沒有文字可以讀取，請改用原始的電子檔。')
    items = [_finish(item) for item in builder.items]
    if not items:
        raise AnnouncementError('這份 PDF 裡找不到指標表格，請確認是不是「癌症診療核心測量指標」公告。')

    warnings = []
    counts = {}
    for item in items:
        identity = (item['group'], item['number'])
        counts[identity] = counts.get(identity, 0) + 1
        # 同一個編號可能依診斷年度分成兩張表（例如 112 年以前、113 年起）。
        item['variant'] = counts[identity]
        applies = re.search(r'適用於([^)）]*)', re.sub(r'\s+', '', item['fields']['name']))
        item['applies_to'] = applies.group(1) if applies else ''
    for item in items:
        title = f"{item['group'] or '（癌別不明）'} {item['number'] or '（編號不明）'}"
        if item['number'] is None:
            warnings.append(f"第 {item['page']} 頁有一項指標讀不到編號（{item['group']}）。")
        if not item['cancer_key']:
            warnings.append(f'{title}：系統沒有這個癌別名稱。')
        if counts[(item['group'], item['number'])] > 1 and not item['applies_to']:
            warnings.append(f'{title}：同一份公告出現兩次，請確認。')
        missing = [FIELD_LABELS[key] for key in
                   ('name', 'numerator_fields', 'denominator_fields') if not item['fields'].get(key)]
        if missing:
            warnings.append(f"{title}（第 {item['page']} 頁）：讀不到{'、'.join(missing)}。")
    indicator_count = len({(item['group'], item['number']) for item in items})
    return {'indicator_count': indicator_count, 'period': _read_period(unicodedata.normalize('NFKC', '\n'.join(cover))),
            'items': items, 'warnings': warnings, 'notes': notes.chapters, 'images': images}


def _finish(item):
    return {
        'group': item['group'], 'cancer_key': cancer_key_for(item['group']),
        'number': item['number'], 'page': item['page'], 'areas': item.get('areas', []),
        'fields': {key: _join(item['parts'].get(key, [])) for key in FIELD_LABELS},
    }
