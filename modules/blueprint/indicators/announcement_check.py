"""逐字檢查兩份公告，並產生標出更動的截圖。

這裡不看欄位、也不看系統規則，只比 PDF 上的字，和 announcement_compare 的判斷各自獨立。
欄位沒讀到、或寫在表格以外的更動，才不會被漏掉。
"""
from __future__ import annotations

from difflib import SequenceMatcher
from functools import lru_cache
from io import BytesIO
import re
from threading import Lock
import unicodedata

from PIL import Image, ImageDraw
import pdfplumber

from modules.blueprint.indicators.announcement_compare import _pair, _summary, compare_announcements, highlight
from modules.blueprint.indicators.announcement_parser import _CHECKBOXES, AnnouncementError, chars_in
from modules.blueprint.indicators.announcement_store import announcement_path, load_announcement
from modules.blueprint.indicators.catalog import get_cancer_label

# 表格左邊的標題會因為分頁而重複或切開；分子、分母放錯邊由欄位比對檢查。
_HEADINGS = frozenset({'分子', '分母', '排除', '分子排除', '分母排除'})
_IGNORED = set(',、。.;:"\'“”‘’')
_RESOLUTION = 150
_MARGIN = 4
_RED = (220, 38, 38)
# PDF 轉圖片的元件不能同時由多個要求使用。
_render_lock = Lock()


# ---------------------------------------------------------------------------
# 逐字比對
# ---------------------------------------------------------------------------
def _normal(text):
    """只統一全半形和破折號；空白、逗號、句號、引號與字型的裝飾符號不比。"""
    text = unicodedata.normalize('NFKC', text.translate(_CHECKBOXES))
    text = re.sub('[‐‑‒–—−]', '-', text)
    return ''.join(char for char in text if not char.isspace() and char not in _IGNORED
                   and unicodedata.category(char) not in ('Co', 'Cc', 'Cf'))


def _plain(areas):
    return ''.join(text for area in areas if (text := _normal(area[5])) not in _HEADINGS)


def _chapters(content):
    result = {}
    for chapter in content['notes']:
        known = result.setdefault(chapter['cancer_key'] or chapter['group'], {**chapter, 'areas': []})
        known['areas'] = known['areas'] + chapter['areas']
    return result


def _units(old, new):
    """每張表、每個有更動的章節各是一個單位；順序固定，截圖網址用順序指定。"""
    pairs, removed = _pair(old['items'], new['items'])
    units = [{'kind': 'table', 'old': pairs.get(index), 'new': item} for index, item in enumerate(new['items'])]
    units += [{'kind': 'table', 'old': item, 'new': None} for item in removed]
    before, after = _chapters(old), _chapters(new)
    for key in dict.fromkeys((*after, *before)):
        first, second = before.get(key), after.get(key)
        if _plain(first['areas'] if first else []) != _plain(second['areas'] if second else []):
            units.append({'kind': 'note', 'old': first, 'new': second})
    return units


def check_announcements(old, new, definition=None):
    """回傳所有表格的判斷結果，以及表格以外的更動。"""
    status = {}
    for change in compare_announcements(old, new, definition or {})['changes']:
        side = 'old' if change['kind'] == 'removed' else 'new'
        status[side, change['cancer_key'] or change['group'], change['number'], change['page']] = change['status']
    tables, notes = [], []
    for index, unit in enumerate(_units(old, new)):
        item = unit['new'] or unit['old']
        pages = {'page': _first_page(unit['new']), 'old_page': _first_page(unit['old'])}
        if unit['kind'] == 'note':
            old_text, new_text = highlight(*('\n'.join(area[5] for area in unit[side]['areas']) if unit[side] else ''
                                             for side in ('old', 'new')))
            pages = {'page': _changed_page(unit, 'new'), 'old_page': _changed_page(unit, 'old')}
            key = item['cancer_key']
            notes.append({'unit': index, 'title': get_cancer_label(key) if key else item['group'], 'cancer_key': key,
                          'old_text': old_text, 'new_text': new_text, **pages})
            continue
        entry = _summary(item, definition or {})
        found = status.get(('new' if unit['new'] else 'old', item['cancer_key'] or item['group'], item['number'], item['page']))
        if found is None and unit['old'] and unit['new'] \
                and _plain(unit['old']['areas']) != _plain(unit['new']['areas']):
            found = 'slight'
            old_text, new_text = _changed_cells(unit['old']['areas'], unit['new']['areas'])
            pages.update(old_text=old_text, new_text=new_text)
        tables.append({'unit': index, 'state': found or 'same', 'has_old': bool(unit['old']), 'has_new': bool(unit['new']),
                       **{key: entry[key] for key in ('cancer', 'cancer_key', 'number', 'name', 'applies_to')}, **pages})
    known = {digest for _, digest in old.get('images', [])}
    images = [page for page, digest in new.get('images', []) if page > 1 and digest not in known]
    return {'tables': tables, 'notes': notes, 'image_pages': sorted(set(images))}


def _changed_cells(old, new):
    """兩邊不一樣的格子的文字，不一樣的字另外標出。"""
    matcher = SequenceMatcher(None, [_normal(area[5]) for area in old], [_normal(area[5]) for area in new], autojunk=False)
    before, after = [], []
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag != 'equal':
            before += [area[5] for area in old[a:b]]
            after += [area[5] for area in new[c:d]]
    return highlight('\n'.join(before), '\n'.join(after))


def _first_page(item):
    return item['areas'][0][0] if item and item['areas'] else None


def _changed_page(unit, side):
    """這個章節第一個有更動的頁碼。"""
    if not unit[side] or not unit[side]['areas']:
        return None
    other = unit['new' if side == 'old' else 'old']
    known = {_normal(area[5]) for area in (other['areas'] if other else [])}
    return next((area[0] for area in unit[side]['areas'] if _normal(area[5]) not in known), _first_page(unit[side]))


# ---------------------------------------------------------------------------
# 截圖
# ---------------------------------------------------------------------------
def _pieces(document, areas):
    """每個詞（英數字連在一起、中文單字）的文字和位置。"""
    pieces = []
    for number, area in enumerate(areas):
        if _normal(area[5]) in _HEADINGS:
            continue
        page = document.pages[area[0] - 1]
        for char in chars_in(page.chars, area[1:5]):
            text = _normal(char['text'])
            box = [char['x0'], char['top'], char['x1'], char['bottom']]
            if not text:
                # 空白和逗號會把前後的詞分開；小數點不會。
                if pieces and char['text'] != '.':
                    pieces[-1]['open'] = False
                continue
            last = pieces[-1] if pieces else None
            if last and last['open'] and last['area'] == number and re.fullmatch('[0-9A-Za-z]+', text) \
                    and abs(last['box'][1] - box[1]) < 4:
                last['text'] += text
                last['box'] = [min(last['box'][0], box[0]), min(last['box'][1], box[1]),
                               max(last['box'][2], box[2]), max(last['box'][3], box[3])]
            else:
                pieces.append({'text': text, 'box': box, 'area': number, 'open': bool(re.fullmatch('[0-9A-Za-z]+', text))})
    return pieces


def _differences(first, second):
    """回傳兩邊要框的詞，以及有更動的格子（含只有另一邊多字的位置）。"""
    marks, touched = ([], []), (set(), set())
    matcher = SequenceMatcher(None, [piece['text'] for piece in first], [piece['text'] for piece in second], autojunk=False)
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag == 'equal':
            continue
        for index, (pieces, start, stop) in enumerate(((first, a, b), (second, c, d))):
            marks[index].extend(pieces[start:stop])
            near = pieces[start:stop] or pieces[max(start - 1, 0):start] or pieces[:1]
            touched[index].update(piece['area'] for piece in near)
    return marks, touched


def _merged(marks):
    """同一行相鄰的更動合成一個框。"""
    boxes = []
    for mark in marks:
        last = boxes[-1] if boxes else None
        x0, top, x1, bottom = mark['box']
        if last and last[0] == mark['area'] and abs(last[1][1] - top) < 5 and -2 <= x0 - last[1][2] < 10:
            last[1] = [min(last[1][0], x0), min(last[1][1], top), max(last[1][2], x1), max(last[1][3], bottom)]
        else:
            boxes.append([mark['area'], [x0, top, x1, bottom]])
    return boxes


def _draw(document, areas, chosen, boxes, gap=12):
    """把選到的格子依頁裁下來，畫上紅框，再由上往下接成一張。"""
    pictures = []
    for number in sorted({areas[index][0] for index in chosen}):
        page = document.pages[number - 1]
        cells = [areas[index] for index in chosen if areas[index][0] == number]
        x0, x1 = min(cell[1] for cell in cells) - _MARGIN, max(cell[3] for cell in cells) + _MARGIN
        # 上下相鄰的格子接在一起裁，中間沒有更動的列略過。
        spans = []
        for top, bottom in sorted((cell[2], cell[4]) for cell in cells):
            if spans and top <= spans[-1][1] + gap:
                spans[-1][1] = max(spans[-1][1], bottom)
            else:
                spans.append([top, bottom])
        image = page.to_image(resolution=_RESOLUTION).original.convert('RGB')
        scale = image.width / float(page.width)
        draw = ImageDraw.Draw(image)
        for index, (left, top, right, bottom) in boxes:
            if areas[index][0] == number:
                draw.rectangle([(left - 1.5) * scale, (top - 1.5) * scale, (right + 1.5) * scale, (bottom + 1.5) * scale],
                               outline=_RED, width=3)
        for top, bottom in spans:
            pictures.append(image.crop([int(max(value, 0) * scale) for value in
                                        (x0, top - _MARGIN, min(x1, float(page.width)), min(bottom + _MARGIN, float(page.height)))]))
    space = 10
    result = Image.new('RGB', (max(picture.width for picture in pictures),
                               sum(picture.height for picture in pictures) + space * (len(pictures) - 1)), (148, 163, 184))
    top = 0
    for picture in pictures:
        result.paste(Image.new('RGB', (result.width, picture.height), 'white'), (0, top))
        result.paste(picture, (0, top))
        top += picture.height + space
    return result


def render_unit(old_id, new_id, index, side, full=False):
    """一張表或一段說明的截圖（PNG）；兩邊一起產生，第二張直接沿用。"""
    with _render_lock:
        picture = _render(old_id, new_id, index, full)[side]
    if picture is None:
        raise AnnouncementError('這份公告沒有這項內容。')
    return picture


@lru_cache(maxsize=64)
def _render(old_id, new_id, index, full):
    units = _units(*(load_announcement(file_id)['content'] for file_id in (old_id, new_id)))
    if index >= len(units):
        raise AnnouncementError('這份公告沒有這項內容。')
    unit = units[index]
    areas = {key: unit[key]['areas'] if unit[key] else [] for key in ('old', 'new')}
    pictures = {'old': None, 'new': None}
    with pdfplumber.open(announcement_path(old_id)) as old, pdfplumber.open(announcement_path(new_id)) as new:
        documents = {'old': old, 'new': new}
        # 只有一邊有的指標整張都是新的（或刪除的），不必框。
        marks, touched = _differences(*(_pieces(documents[key], areas[key]) for key in ('old', 'new'))) \
            if all(areas.values()) else (([], []), (set(), set()))
        for position, side in enumerate(('old', 'new')):
            if not areas[side]:
                continue
            chosen = touched[position]
            if unit['kind'] == 'note':
                # 說明沒有格線，前後各多截一行，才看得出上下文。
                chosen = {near for number in chosen for near in range(number - 1, number + 2) if 0 <= near < len(areas[side])}
            if full or not chosen:
                pages = {areas[side][number][0] for number in chosen} or {areas[side][0][0]}
                chosen = {number for number, area in enumerate(areas[side]) if unit['kind'] == 'table' or area[0] in pages}
            buffer = BytesIO()
            _draw(documents[side], areas[side], sorted(chosen), _merged(marks[position]),
                  40 if unit['kind'] == 'note' else 12).save(buffer, 'PNG', optimize=True)
            pictures[side] = buffer.getvalue()
    return pictures
