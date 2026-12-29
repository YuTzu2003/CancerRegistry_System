"""比對新舊兩份公告，並和系統目前的指標規則對照。

只產生建議，不會修改任何指標定義。判斷原則是寧可多請人確認，
也不把可能影響計算的更動說成「只改文字」。
"""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import re
import unicodedata

from modules.blueprint.indicators.announcement_parser import FIELD_LABELS
from modules.blueprint.indicators.announcement_rules import (
    CASE_SELECTION_FIELDS, Condition, canonical, compare_with_system, describe_values,
    field_name, read_conditions, system_conditions, tokens,
)
from modules.blueprint.indicators.catalog import CANCER_SPECS, get_cancer_label

RULE, JUDGE, MATCH, TEXT = 'rule', 'judge', 'match', 'text'
STATUS_LABELS = {
    RULE: '可能要改規則', JUDGE: '需要使用者判斷', MATCH: '系統已符合', TEXT: '只改文字',
}
_SEVERITY = {RULE: 3, JUDGE: 2, MATCH: 1, TEXT: 0}

CALCULATION_FIELDS = {'numerator_fields': 'numerator', 'denominator_fields': 'denominator'}
MEANING_FIELDS = ('name', 'numerator_include', 'numerator_exclude',
                  'denominator_include', 'denominator_exclude', 'notes')
# 這些欄位不會影響分子、分母的計算。
DESCRIPTION_FIELDS = ('aspect', 'quality', 'evidence', 'revision', 'reason', 'purpose', 'source', 'references')
# 系統沒有存、也用不到的欄位；畫面上只提一行，不展開內容。
OTHER_FIELDS = ('aspect', 'quality', 'evidence', 'revision', 'purpose', 'source', 'references')
# 決定數字怎麼算的欄位，畫面上排在最前面。
RULE_FIELDS = (*CALCULATION_FIELDS, 'direction')
DIRECTIONS = {'正向指標': 'positive', '負向指標': 'negative', '觀察指標': 'observation'}
SELF_REPORTED = '醫院自行申報'
_NAME_SAME, _NAME_MOVED = 0.6, 0.75


# ---------------------------------------------------------------------------
# 文字處理
# ---------------------------------------------------------------------------
def reflow(text):
    """把 PDF 因為欄寬而斷開的行接回去，保留條列的換行。"""
    lines = []
    for line in str(text or '').split('\n'):
        line = line.strip()
        new_item = re.match(
            r'(?:且|及|以及|或|排除)?\s*(?:\(?\d{1,2}(?:-\d)?\)?|[A-Z](?:-\d)?)\s*[.、:：]\s*(?!\d)|適用於|排除條件|一、|二、', line)
        if not lines or new_item:
            lines.append(line)
            continue
        joint = ' ' if re.search(r'[A-Za-z0-9,;.]$', lines[-1]) and re.match(r'[A-Za-z0-9(]', line) else ''
        lines[-1] += joint + line
    return '\n'.join(line for line in lines if line)


def _pieces(text):
    return re.findall(r'[A-Za-z0-9]+(?:\.\d+)*|\s+|.', text, re.S)


def _is_punctuation(piece):
    return all(unicodedata.category(char)[0] in 'ZPC' for char in piece)


def highlight(old, new):
    """回傳兩邊的片段；changed 表示這段字和另一份不同。標點與空白不標。"""
    before, after = _pieces(reflow(old)), _pieces(reflow(new))
    left = [index for index, piece in enumerate(before) if not _is_punctuation(piece)]
    right = [index for index, piece in enumerate(after) if not _is_punctuation(piece)]

    def plain(piece):
        return unicodedata.normalize('NFKC', piece).casefold()

    matcher = SequenceMatcher(None, [plain(before[i]) for i in left], [plain(after[i]) for i in right], autojunk=False)
    same_left, same_right = set(), set()
    for a, b, size in matcher.get_matching_blocks():
        same_left.update(left[a:a + size])
        same_right.update(right[b:b + size])

    def segments(pieces, meaningful, same):
        flags = {index: index not in same for index in meaningful}
        result = []
        for index, piece in enumerate(pieces):
            # 標點跟著前後文字；兩側都有更動時才一起標。
            changed = flags.get(index)
            if changed is None:
                following = next((flags[i] for i in range(index + 1, len(pieces)) if i in flags), False)
                changed = bool(result and result[-1]['changed'] and following)
            if result and result[-1]['changed'] == changed:
                result[-1]['text'] += piece
            else:
                result.append({'text': piece, 'changed': changed})
        return result

    return segments(before, left, same_left), segments(after, right, same_right)


def _similar(first, second):
    first, second = (''.join(tokens(canonical(text))) for text in (first, second))
    return SequenceMatcher(None, first, second, autojunk=False).ratio()


def _joined(text):
    return ''.join(tokens(canonical(text)))


def _numbers(text):
    return [token for token in tokens(canonical(text)) if token[0].isdigit()]


def _is_empty(text):
    return _joined(text) in ('', '無')


def _same_text(field, old, new):
    """只差標點、空白、換行或修訂年份註記，不算更動。"""
    if _is_empty(old) and _is_empty(new):
        return True
    if field in CALCULATION_FIELDS:
        # 「1、2」和「12」連起來一樣，計算欄位要逐字詞比。
        return tokens(canonical(old)) == tokens(canonical(new))
    return _joined(old) == _joined(new) and (field in DESCRIPTION_FIELDS or _numbers(old) == _numbers(new))


def _is_typo(old, new):
    """occurance → occurrence 這類拼字修正；hyper / hypo 這種不同的字不算。"""
    if not (re.fullmatch(r'[A-Z]{6,}', old) and re.fullmatch(r'[A-Z]{6,}', new)) or old[:4] != new[:4]:
        return False
    changed = sum(max(b - a, d - c) for tag, a, b, c, d in
                  SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if tag != 'equal')
    return changed <= 2


def _wording_only(field, old, new):
    """更動是否只是拼字，或 PDF 把上下標的英文放到別的位置。"""
    before, after = _joined(old), _joined(new)
    removed, added = [], []
    for tag, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag != 'equal':
            removed.append(before[a:b])
            added.append(after[c:d])
    removed, added = [text for text in removed if text], [text for text in added if text]
    if len(removed) == 1 and removed == added and re.fullmatch(r'[A-Z]{2,}', removed[0]):
        return True
    if field != 'notes':
        return False
    before, after = tokens(canonical(old)), tokens(canonical(new))
    for tag, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        if b - a != d - c or not all(map(_is_typo, before[a:b], after[c:d])):
            return False
    return True


# ---------------------------------------------------------------------------
# 逐欄比對
# ---------------------------------------------------------------------------
def _period_text(period):
    if not period:
        return ''
    if period[0] <= 1:
        return f'，{period[1] - 1911} 年以前診斷'
    return f'，{period[0] - 1911} 年起診斷'


def _describe(condition):
    parts = []
    if condition.include:
        parts.append(describe_values(condition.include))
    if condition.exclude:
        parts.append(f'排除 {describe_values(condition.exclude)}')
    if condition.either:
        parts.append(f'排除條件列出 {describe_values(condition.either)}')
    return '；'.join(parts) or '沒有寫明的值'


def _check_field(code, period, before, after, system_tree):
    """一個欄位的條件變了，回傳 (狀態, 說明)。"""
    title = f'{field_name(code) or "欄位"}（{code}{_period_text(period)}）'
    if after is None:
        after = Condition()
        if not (before and before.has_values):
            return JUDGE, f'{title}：新公告沒有再提到這個欄位。'
    if system_tree is None:
        return JUDGE, f'{title}：新公告為 {_describe(after)}。'
    system = system_conditions(system_tree, period).get(code)
    if not system:
        if not after.has_values:
            return MATCH, f'{title}：新公告已移除，系統規則也沒有使用。'
        note = '這個欄位可能已在癌別收案條件中處理，請確認。' if code in CASE_SELECTION_FIELDS else '系統規則目前沒有這個條件。'
        return JUDGE if code in CASE_SELECTION_FIELDS else RULE, f'{title}：新公告為 {_describe(after)}；{note}'
    if not after.has_values:
        return RULE, f'{title}：新公告已移除這個條件，系統目前仍使用 {_describe(system)}。'
    if not system.has_values:
        return JUDGE, f'{title}：新公告為 {_describe(after)}；系統用其他方式判斷，請人工對照。'
    missing, extra, not_excluded = compare_with_system(after, system)
    if before and before.include and not after.include and system.include:
        return RULE, f'{title}：新公告為 {_describe(after)}；系統目前限定 {describe_values(system.include)}。'
    if system.opaque and (missing or extra or not_excluded):
        return JUDGE, f'{title}：新公告為 {_describe(after)}；系統用其他方式判斷，請人工對照。'
    if not (missing or extra or not_excluded):
        return MATCH, f'{title}：新公告為 {_describe(after)}，系統的條件一致。'
    gaps = []
    if missing:
        gaps.append(f'系統少了 {describe_values(missing)}')
    if extra:
        gaps.append(f'系統多了 {describe_values(extra)}')
    if not_excluded:
        gaps.append(f'系統沒有排除 {describe_values(not_excluded)}')
    return RULE, f'{title}：新公告為 {_describe(after)}；{"，".join(gaps)}。'


def _compare_calculation(field, old, new, system_rule):
    """「癌登資料選用欄位」有更動時，逐一對照系統規則。"""
    old_text, new_text = old['fields'][field], new['fields'][field]
    before, rest_before = read_conditions(old_text, old.get('applies_to', ''))
    after, rest_after = read_conditions(new_text, new.get('applies_to', ''))
    tree = system_rule.get(CALCULATION_FIELDS[field]) if system_rule else None
    empty = Condition()
    changed = [key for key in dict.fromkeys((*after, *before))
               if before.get(key, empty).key() != after.get(key, empty).key()]
    findings = [_check_field(code, period, before.get((period, code)), after.get((period, code)), tree)
                for period, code in changed]
    if rest_before != rest_after:
        if not (Counter(rest_before) == Counter(rest_after) and changed):
            findings.append((JUDGE, '條件的文字敘述也有更動，請對照兩邊標示的地方。'))
    if findings:
        return findings
    if sorted(tokens(canonical(old_text))) == sorted(tokens(canonical(new_text))):
        return [(TEXT, '欄位代碼和數值都沒有變。')]
    if _logic_words(old_text) == _logic_words(new_text):
        return [(TEXT, '只調整欄位名稱或標示方式，欄位代碼和數值都沒有變。')]
    # 「及」改成「及且」意思相同，但仍要確認系統的條件一致；「且」和「或」互換一律請人判斷。
    if tree is not None and after and _same_logic(old_text, new_text):
        results = [_check_field(code, period, None, condition, tree)[0]
                   for (period, code), condition in after.items() if condition.has_values]
        if results and set(results) == {MATCH}:
            return [(MATCH, '只調整條件之間的連接詞，欄位和數值沒有變，系統的條件一致。')]
    return [(JUDGE, '條件之間的連接詞（且、或）有更動，請確認組合方式。')]


def _logic_words(text):
    """連接詞的順序；欄位名稱裡的字不算。"""
    return re.findall(r'以及|[且及或]', re.sub(r'\s+', '', canonical(text)))


def _same_logic(old, new):
    before, after = (re.findall('[且或]', re.sub('(?:以及|[且及並])+', '且', re.sub(r'\s+', '', canonical(text))))
                     for text in (old, new))
    return before == after


def _compare_field(field, old, new, system_rule):
    old_text, new_text = old['fields'].get(field, ''), new['fields'].get(field, '')
    if _same_text(field, old_text, new_text):
        return None
    if field in CALCULATION_FIELDS:
        findings = _compare_calculation(field, old, new, system_rule)
    elif field == 'direction':
        expected = DIRECTIONS.get(_joined(new_text))
        if system_rule and expected == system_rule.get('type'):
            findings = [(MATCH, '指標屬性改變，系統目前的設定已經一致。')]
        else:
            findings = [(RULE, '指標屬性（正向、負向、觀察）改變，會影響達標的判斷方向。')]
    elif field in DESCRIPTION_FIELDS:
        findings = [(TEXT, '說明性質的欄位，不影響計算。')]
    elif _wording_only(field, old_text, new_text):
        findings = [(TEXT, '只有拼字或排版位置不同。')]
    else:
        findings = [(JUDGE, '定義或備註的文字有更動，請確認是否影響計算。')]
    status = max((item[0] for item in findings), key=_SEVERITY.get)
    old_parts, new_parts = highlight(old_text, new_text)
    return {'field': field, 'label': FIELD_LABELS[field], 'status': status,
            'findings': [{'status': key, 'text': text} for key, text in findings],
            'old': old_parts, 'new': new_parts}


# ---------------------------------------------------------------------------
# 配對
# ---------------------------------------------------------------------------
def _cancer(item):
    return item['cancer_key'] or item['group']


def _pair(old_items, new_items):
    """先用癌別和編號配對，名稱對不上時再用名稱找，避免編號重排就配錯。"""
    remaining = list(old_items)
    pairs = {}

    def take(new_index, candidate):
        pairs[new_index] = candidate
        remaining.remove(candidate)

    for index, new in enumerate(new_items):
        for old in remaining:
            if (_cancer(old), old['number'], old['variant']) == (_cancer(new), new['number'], new['variant']) \
                    and _similar(old['fields']['name'], new['fields']['name']) >= _NAME_SAME:
                take(index, old)
                break
    for index, new in enumerate(new_items):
        if index in pairs:
            continue
        candidates = [(_similar(old['fields']['name'], new['fields']['name']), old)
                      for old in remaining if _cancer(old) == _cancer(new)]
        best = max(candidates, key=lambda item: item[0], default=(0, None))
        if best[0] >= _NAME_MOVED:
            take(index, best[1])
    for index, new in enumerate(new_items):
        if index in pairs:
            continue
        for old in remaining:
            if (_cancer(old), old['number'], old['variant']) == (_cancer(new), new['number'], new['variant']):
                take(index, old)
                break
    return pairs, remaining


def _cancer_title(item):
    """公告和系統的癌別名稱不同時，兩個都寫出來。"""
    if not item['cancer_key']:
        return item['group']
    label = get_cancer_label(item['cancer_key'])
    return label if label == item['group'] else f"{label}（公告：{item['group']}）"


def _summary(item, definition):
    rule = definition.get(item['cancer_key'] or '', {}).get(item['number'])
    return {
        'cancer_key': item['cancer_key'], 'number': item['number'], 'group': item['group'],
        'cancer': _cancer_title(item),
        'name': reflow(item['fields']['name']), 'applies_to': item.get('applies_to', ''),
        'page': item['page'], 'in_system': rule is not None,
        'self_reported': SELF_REPORTED in item['fields']['numerator_fields'],
    }


def _system_gaps(item, rule):
    """公告沒有更動，但系統條件和公告不同的地方。"""
    gaps = []
    for field, side in CALCULATION_FIELDS.items():
        conditions, _ = read_conditions(item['fields'][field], item.get('applies_to', ''))
        for (period, code), condition in conditions.items():
            if condition.has_values:
                status, text = _check_field(code, period, None, condition, rule.get(side))
                if status == RULE:
                    gaps.append(f"{'分子' if side == 'numerator' else '分母'}｜{text.replace('新公告', '公告')}")
    return gaps


def compare_announcements(old, new, definition):
    """比對兩份 parse_announcement 的結果；definition 是系統的整套指標規則。"""
    pairs, removed = _pair(old['items'], new['items'])
    changes, gaps, unchanged = [], [], 0
    for index, item in enumerate(new['items']):
        entry = _summary(item, definition)
        rule = definition.get(item['cancer_key'] or '', {}).get(item['number'])
        previous = pairs.get(index)
        if previous is None:
            text = ('公告新增的指標，系統已有同編號的指標，請確認內容是否相同。' if rule
                    else '公告新增的指標，系統沒有這項指標。')
            changes.append({**entry, 'kind': 'added', 'status': JUDGE, 'notes': [text], 'fields': []})
            continue
        fields = [result for field in FIELD_LABELS
                  if (result := _compare_field(field, previous, item, rule))]
        notes, floor = [], TEXT
        if previous['number'] != item['number']:
            notes.append(f"指標編號由 {previous['number']} 改為 {item['number']}，請確認系統的編號是否要跟著調整。")
            floor = JUDGE
        elif _similar(previous['fields']['name'], item['fields']['name']) < _NAME_SAME:
            notes.append('編號相同，但指標名稱差很多，可能已換成另一項指標。')
            floor = JUDGE
        if not fields and not notes:
            unchanged += 1
            if rule and (texts := _system_gaps(item, rule)):
                gaps.append({**entry, 'texts': texts})
            continue
        status = max([floor, *(result['status'] for result in fields)], key=_SEVERITY.get)
        fields.sort(key=lambda result: -_SEVERITY[result['status']])
        changes.append({**entry, 'kind': 'changed', 'status': status, 'notes': notes,
                        'old_page': previous['page'], 'fields': fields})
    for item in removed:
        entry = _summary(item, definition)
        changes.append({**entry, 'kind': 'removed', 'status': JUDGE, 'fields': [],
                        'notes': ['新公告沒有這項指標。' + ('系統目前仍有這項指標，請確認是否保留。' if entry['in_system'] else '')]})

    order = {key: index for index, key in enumerate(CANCER_SPECS)}
    changes.sort(key=lambda item: (order.get(item['cancer_key'], len(order)), item['number'] or 0, item['applies_to']))
    announced = {(item['cancer_key'], item['number']) for item in new['items']}
    missing = {}
    for item in new['items']:
        entry = _summary(item, definition)
        if not entry['in_system']:
            missing.setdefault((_cancer(item), item['number']), entry)
    not_announced = [
        {'cancer': get_cancer_label(key), 'cancer_key': key, 'number': number, 'name': rule['name']}
        for key, rules in definition.items() for number, rule in sorted(rules.items())
        if (key, number) not in announced
    ]
    counts = Counter(change['status'] for change in changes)
    return {
        'counts': {key: counts.get(key, 0) for key in STATUS_LABELS},
        'total': new['indicator_count'], 'old_total': old['indicator_count'],
        'unchanged': unchanged, 'changes': changes,
        'missing_in_system': sorted(missing.values(), key=lambda item: (order.get(item['cancer_key'], len(order)), item['number'] or 0)),
        'not_announced': not_announced, 'system_gaps': gaps,
        'warnings': [f'舊公告：{text}' for text in old['warnings']] + [f'新公告：{text}' for text in new['warnings']],
    }
