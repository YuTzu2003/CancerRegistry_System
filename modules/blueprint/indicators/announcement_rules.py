"""把「癌登資料選用欄位」的文字，和系統的計算規則，換成可以互相比較的條件。

公告文字與規則樹都整理成：每個癌登欄位代碼允許哪些值、排除哪些值。
看不懂的文字會留在 residual，交給人判斷，不自行猜測。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata

from modules.blueprint.indicators.indicator_definitions import RULE_FIELD_LABELS
from modules.blueprint.indicators.rule import normalize_stage

STAGE_FIELDS = frozenset({'3.7', '3.13', '3.19', '3.21', 'SUMMARY_STAGE'})
# 收案時已依癌別篩選過的欄位；規則裡沒寫不代表系統沒有處理。
CASE_SELECTION_FIELDS = frozenset({'2.3', '2.6', '2.8', '2.9'})
_MAX_RANGE = 1000

_FIELD_NAMES = {**{code: re.sub(r'\s+|\(.*?\)', '', unicodedata.normalize('NFKC', label))
                   for code, label in RULE_FIELD_LABELS.items()},
                '4.2.1.4': '放射治療結束日期', '4.2.1.6': '區域治療與全身性治療順序'}
FIELD_CODES = frozenset(code for code in _FIELD_NAMES if re.fullmatch(r'\d+(?:\.\d+)+', code))

# 同一件事的不同寫法。左邊的寫法一律換成右邊。
_PHRASES = (
    ('≦', '≤'), ('≧', '≥'), ('∼', '~'), ('−', '-'), ('–', '-'), ('—', '-'),
    ('大於或等於', '≥'), ('大於等於', '≥'), ('小於或等於', '≤'), ('小於等於', '≤'),
    ('不能等於', '≠'), ('不等於', '≠'), ('>=', '≥'), ('<=', '≤'), ('大於', '>'), ('小於', '<'),
)
_REVISION_NOTE = re.compile(
    r'[(]?\d{2,4}\s*年度?[^()\d,;。]{0,10}(?:修訂|修改|修正|新增|更新|修)(?:文字)?[)]?')
# 日期欄位的「不明、未做」代碼；系統的日期運算一律視為無效日期。
INVALID_DATES = frozenset({'0', '88888888', '99999999'})
# 期別欄位的「不明、不適用」代碼；規則用來判斷要不要改看另一個期別欄位，不是期別條件。
UNUSABLE_STAGES = frozenset({'0000', '8888', '9999'})
_CONNECTIVES = '且及或並和'


def field_name(code):
    return re.sub(r'\s+', '', RULE_FIELD_LABELS.get(code, _FIELD_NAMES.get(code, '')))


def canonical(text):
    """統一全半形、比較符號與修訂註記；不改變條件的意思。"""
    text = unicodedata.normalize('NFKC', str(text or '')).upper()
    text = re.sub(r'["\'“”‘’＂]', ' ', text)
    for old, new in _PHRASES:
        # PDF 會在欄寬處換行，詞的中間可能有空白。
        text = re.sub(r'\s*'.join(map(re.escape, old)), new, text)
    text = re.sub(r'([≤≥≠<>])\s*[(]\s*\1\s*[)]', r'\1', text)
    text = _REVISION_NOTE.sub('', text)
    text = re.sub(r'(AJCC)\s*(\d+)\s*TH(?:\s*EDITION)?', r'\1\2TH', text)
    # 「3 個月內(90 天內)」與「3 個月(90 天內)」是同一句話。
    text = re.sub(r'([月週年])內\s*(\(\s*\d+\s*天內\s*\))', r'\1\2', text)
    # 日期相減的各種寫法：(減)-、減(-)、(減)。
    text = re.sub(r'\(\s*減\s*\)\s*-?|減\s*\(\s*-\s*\)|(?<=\))\s*-\s*', ' ⊖ ', text)
    text = re.sub(r'(\d)\s*(?:C?GY|DAYS?)\b', r'\1 ', text)
    # 20-29 和 20~29 都是範圍。
    text = re.sub(r'(?<=\d)\s*-\s*(?=\d{2,}\b)', '~', text)
    return text


def tokens(text):
    """有意義的字詞；標點、空白、換行、引號與等號不算。"""
    return re.findall(r'⟦[^⟧]+⟧|[0-9A-Z]+(?:\.\d+)*|[≤≥≠<>~+%⊖]|[\u3400-\u9fff]', text)


@dataclass
class Condition:
    """一個欄位的條件。值加上 * 代表開頭符合即可，≤30 之類代表上下限。"""
    include: set = field(default_factory=set)
    exclude: set = field(default_factory=set)
    joint: set = field(default_factory=set)  # 規則：需和其他欄位一起成立才排除
    either: set = field(default_factory=set)  # 公告：寫在「排除條件」下，可能是要排除或要符合的值
    opaque: bool = False

    def merge(self, other):
        self.include |= other.include
        self.exclude |= other.exclude
        self.joint |= other.joint
        self.either |= other.either
        self.opaque |= other.opaque

    @property
    def has_values(self):
        return bool(self.include or self.exclude or self.joint or self.either)

    def key(self):
        return frozenset(self.include), frozenset(self.exclude), frozenset(self.either)


def _value(code, raw, prefix=False):
    text = str(raw).strip().upper()
    if code in STAGE_FIELDS:
        text = normalize_stage(text) or ''
    elif re.fullmatch(r'C\d{2}(?:\.\d)?', text):
        prefix = prefix or '.' not in text
        text = text.replace('.', '')
    elif text.isdigit():
        text = str(int(text))
    return text + '*' if prefix else text


def _range(code, first, last, prefix=False):
    first, last = (_value(code, item).rstrip('*') for item in (first, last))
    if first.isdigit() and last.isdigit() and 0 <= int(last) - int(first) <= _MAX_RANGE:
        return {str(number) + ('*' if prefix else '') for number in range(int(first), int(last) + 1)}
    match_first, match_last = (re.fullmatch(r'C?(\d{2})', item) for item in (first, last))
    if match_first and match_last:
        return {f'C{number:02d}*' for number in range(int(match_first[1]), int(match_last[1]) + 1)}
    return {f'{first}~{last}'}


def _limit(operator, number):
    number = int(number)
    if operator == '<':
        return f'≤{number - 1}'
    if operator == '>':
        return f'≥{number + 1}'
    return f'{operator}{number}'


# ---------------------------------------------------------------------------
# 公告文字 → 條件
# ---------------------------------------------------------------------------
def _mark_fields(text):
    """把「申報醫院原發部位手術方式(4.1.4)」換成 ⟦4.1.4⟧。"""
    codes = '|'.join(re.escape(code) for code in sorted(FIELD_CODES, key=len, reverse=True))
    text = re.sub(rf'[\[(]\s*({codes})(?![\d.]\d)\s*\.?\s*(?:FIGO\s*期別|AJCC\d+TH)?\s*[\])]', r'⟦\1⟧', text)
    text = re.sub(rf'(?<=[\u4e00-\u9fff])\s*({codes})(?![\d.]\d)\s*(?:FIGO\s*期別)?\s*(?=\))', r'⟦\1⟧', text)
    text = re.sub(r'[\[(]*\s*SSF\s*(\d+)\s*[\])]', lambda m: f'⟦8.{m[1]}⟧', text)
    for code, name in sorted(_FIELD_NAMES.items(), key=lambda item: -len(item[1])):
        if len(name) < 3 and code not in ('3.4', '3.5', '3.6'):
            continue
        letters = r'\s*'.join(map(re.escape, name.replace('/', '').replace('／', '')))
        qualifier = r'(?:\s*\(\s*(?:FIGO|臨床|病理|臨床期別|病理期別|臨床分期|病理分期|BCLC)\s*\))*'
        text = re.sub(rf'{letters}{qualifier}\s*(?=⟦{re.escape(code)}⟧)', '', text)
    text = re.sub(r'(\d+)\s*≤([^≤⟦\n]*⟦[^⟧]+⟧)\s*≤\s*(\d+)', r'\2 = \1~\3', text)
    text = re.sub(r'(?:原發)?部位\s*=?\s*(?:COLON|直腸|結腸)?\s*(?=\(?C\d\d)', '⟦2.6⟧=', text)
    return text


_ENUMERATOR = r'(?:\d{1,2}(?:-\d{1,2})?|[A-Z](?:-\d)?)\s*[.:、]\s*(?!\d)'
_VALUE = re.compile(
    r'(?P<limit>[≤≥<>])\s*(?P<number>\d+)'
    r'|(?<![0-9A-Z])(?:STAGE\s*)?(?P<first>[0-9A-Z]+)\s*~\s*(?:STAGE\s*)?(?P<last>[0-9A-Z]+)(?!\s*年)'
    r'|(?P<code>C\d{2}(?:\.\d)?(?!\d))'
    r'|(?<![0-9A-Z])(?P<item>\d[0-9A-Z]*|[IVX]+(?:[A-C]\d?I*)?|BBB|[A-Z])(?![0-9A-Z]|\s*年)'
)
# 兩個值之間只能是標點或這些字；出現其他敘述就表示這個欄位的值已經列完。
_BETWEEN_VALUES = re.compile(
    r'(?:[\s,、;:.()\[\]=≠/]|不包括|不包含|排除|以及|或|及|和|與|且|但|含|登錄|第一碼為|\d+\s*年新診斷|[A-Z]{2,})*')
_NEGATIVE = re.compile(r'≠|不包含|不包括|不能為|排除|扣除')


def _period(text):
    """「112年12月31日以前」→ 到 2023；「113年1月1日起」→ 2024 起。"""
    compact = re.sub(r'\s+', '', text)
    before = re.search(r'(\d{2,3})年\d{1,2}月\d{1,2}日(?:以前|前|止)', compact)
    after = re.search(r'(\d{2,3})年\d{1,2}月\d{1,2}日(?:起|以後|後)', compact)
    if before:
        return 1, int(before[1]) + 1911
    if after:
        return int(after[1]) + 1911, 9999
    return None


def _segments(text, default_period):
    """公告會在同一格裡分「適用於 112 年以前」「適用於 113 年起」兩段。"""
    parts = re.split(r'(適用於[^:\n]*(?:新診斷)[^:\n]*:?)', text)
    if len(parts) == 1:
        return [(default_period, text)]
    result = [(default_period, parts[0])] if parts[0].strip() else []
    for heading, body in zip(parts[1::2], parts[2::2]):
        result.append((_period(heading) or default_period, body))
    return result


def _split_exclusions(text):
    parts = re.split(r'(?:分母|分子)?\s*排除\s*條件\s*:', text)
    return [(index > 0, part) for index, part in enumerate(parts)]


def _split_clauses(text):
    text = re.sub(rf'排除\s*{_ENUMERATOR}', '¶排除', text)
    text = re.sub(rf'(?:^|(?<=[\n{_CONNECTIVES}以:,]))\s*{_ENUMERATOR}', '¶', text)
    return [clause for clause in text.split('¶') if clause.strip()]


def read_conditions(text, applies_to=''):
    """回傳 ({(期間, 欄位): Condition}, 剩下沒有解讀的字詞)。"""
    found = {}
    residual = []
    marked = _mark_fields(canonical(text))
    for period, body in _segments(marked, _period(applies_to)):
        for uncertain, part in _split_exclusions(body):
            for clause in _split_clauses(part):
                residual.extend(_read_clause(clause, period, found, uncertain))
    return found, [token for token in residual if token not in _CONNECTIVES and token != '以']


def _read_clause(clause, period, found, uncertain):
    pieces = re.split(r'⟦([^⟧]+)⟧', clause)
    residual = tokens(pieces[0])
    lead = pieces[0]
    pending = []
    for code, text in zip(pieces[1::2], pieces[2::2]):
        residual.append(f'⟦{code}⟧')
        pending.append(code)
        condition, rest, lead_next = _read_values(code, text, bool(_NEGATIVE.search(lead)))
        residual.extend(rest)
        lead = lead_next
        if uncertain:
            condition = Condition(either=condition.include | condition.exclude)
        # 「(3.21)優先或(3.13)=…」和「(5.3)減(4.1.2)≤30」：前後欄位共用同一組值。
        if not condition.has_values and re.search(r'優先\s*或?\s*$|⊖\s*[(\[]*\s*$', text):
            continue
        for item in pending:
            found.setdefault((period, item), Condition()).merge(condition)
        pending = []
    for item in pending:
        found.setdefault((period, item), Condition())
    return residual


def _read_values(code, text, negative):
    """讀出欄位後面列的值；回傳 (條件, 沒有解讀的字詞, 最後一個值之後的文字)。"""
    condition = Condition()
    prefix = bool(re.search(r'第一碼|第一個字母', text))
    body = re.sub(r'AJCC\d+TH|\(\s*註\s*\d+\s*\)|FIGO', ' ', text)
    residual = []
    position = 0
    for match in _VALUE.finditer(body):
        between = body[position:match.start()]
        if position and not _BETWEEN_VALUES.fullmatch(between):
            break
        residual.extend(tokens(between))
        if _NEGATIVE.search(between):
            negative = True
        if match['limit']:
            values = {_limit(match['limit'], match['number'])}
            lowest = next(iter(values))
            if code == '2.14' and lowest[0] == '≥':
                # 淋巴結數只到 90；95～99 是顆數不詳等代碼，「≥12」等於 12~90。
                values = _range(code, lowest[1:], '90')
        elif match['first']:
            values = _range(code, match['first'], match['last'], prefix)
            if re.match(r'\s*天', body[match.end():]):
                values = {f"≤{int(match['last'])}"}
        else:
            values = {_value(code, match['code'] or match['item'], prefix)}
        (condition.exclude if negative else condition.include).update(values)
        position = match.end()
    trailing = body[position:]
    residual.extend(tokens(trailing))
    ignore = {'第', '一', '碼', '個', '字', '母', '期', '為', '優', '先', '天', '≠', '~'}
    return condition, [token for token in residual if token not in ignore], trailing


# ---------------------------------------------------------------------------
# 系統規則 → 條件
# ---------------------------------------------------------------------------
_LIST_OPERATIONS = {'in', 'text_in', 'code_in', 'stage_in', 'text_in_without_prefix', 'zero_fill_text_in'}
_PREFIX_OPERATIONS = {'text_starts_with', 'first_char_in', 'stage_first_char_in', 'code_prefix_in'}
_EXCLUDE_OPERATIONS = {'not_in', 'text_not_in', 'all_fields_not_in'}
_DAY_OPERATIONS = {'date_interval', 'earliest_after_within', 'earliest_on_or_after_within', 'earliest_date_interval'}


_DATE_OPERATIONS = {'valid_date', 'date_after', 'date_on_or_after', 'any_date_on_or_after', 'dates_equal'}


def rule_fields(rule):
    names = []
    for key, value in rule.items():
        if key.endswith('field') and isinstance(value, str):
            names.append(value)
        elif key.endswith('fields') and isinstance(value, list):
            names.extend(value)
    for course in rule.get('courses', []):
        names.extend(course.values())
    return names


def system_conditions(tree, period=None):
    """整理規則樹在指定診斷期間內，每個欄位的條件。"""
    found = {}
    _walk_rule(tree or {}, period, found, 'include')
    return found


def _overlaps(node, period):
    return period is None or not (node['max'] < period[0] or node['min'] > period[1])


def _walk_rule(node, period, found, target):
    operation = node.get('op')
    if operation in ('all', 'any'):
        children = node.get('rules', [])
        if operation == 'all' and any(
            child.get('op') == 'date_year_between' and child.get('field') == '2.5' and not _overlaps(child, period)
            for child in children
        ):
            return
        for child in children:
            _walk_rule(child, period, found, target)
        return
    if operation == 'not':
        inner = system_conditions(node['rule'], period)
        # 「不可同時符合 A 和 B」不能拆成「不可 A」「不可 B」，另外記錄。
        for code, condition in inner.items():
            bucket = 'exclude' if len(inner) == 1 else 'joint'
            entry = found.setdefault(code, Condition())
            getattr(entry, bucket).update(condition.include)
        return
    condition = Condition()
    fields = rule_fields(node)
    code = fields[0] if fields else ''
    if operation == 'date_year_between':
        return
    if operation == 'text_in' and code in STAGE_FIELDS and set(node['values']) <= UNUSABLE_STAGES:
        return
    if operation in ('equals', 'text_equals'):
        condition.include = {_value(code, node['value'])}
    elif operation in _LIST_OPERATIONS or operation == 'preferred_stage_in':
        condition.include = {_value(code, value) for value in node['values']}
    elif operation in _PREFIX_OPERATIONS:
        condition.include = {_value(code, value, prefix=True) for value in node['values']}
    elif operation in _EXCLUDE_OPERATIONS:
        condition.exclude = {_value(code, value) for value in node['values']}
    elif operation == 'text_not_equals':
        condition.exclude = {_value(code, node['value'])}
    elif operation == 'between':
        condition.include = _range(code, node['min'], node['max'])
    elif operation in _DAY_OPERATIONS:
        condition.include = {f"≤{node['max_days']}"}
        condition.exclude = set(INVALID_DATES)
    elif operation in _DATE_OPERATIONS:
        condition.exclude = set(INVALID_DATES)
    elif operation in ('greater_than', 'greater_than_or_equal', 'less_than', 'less_than_or_equal'):
        symbol = {'greater_than': '>', 'greater_than_or_equal': '≥',
                  'less_than': '<', 'less_than_or_equal': '≤'}[operation]
        condition.include = {_limit(symbol, node['value'])}
    else:
        condition.opaque = True
    if target == 'exclude':
        condition.include, condition.exclude = condition.exclude, condition.include
    for name in fields:
        found.setdefault(name, Condition()).merge(condition)


# ---------------------------------------------------------------------------
# 比較與說明文字
# ---------------------------------------------------------------------------
def _covered(value, allowed):
    if value in allowed or value.rstrip('*') + '*' in allowed:
        return True
    if any(item.endswith('*') and value.startswith(item[:-1]) for item in allowed):
        return True
    limits = [(item[0], int(item[1:])) for item in allowed if item[0] in '≤≥' and item[1:].isdigit()]
    if value.isdigit():
        return any(int(value) <= number if sign == '≤' else int(value) >= number for sign, number in limits)
    if value[0] == '≤' and value[1:].isdigit():
        # 「<040」和「0~39」是同一個條件。
        return all(str(number) in allowed for number in range(1, int(value[1:]) + 1)) and value != '≤0'
    return False


def compare_with_system(announced, system):
    """回傳公告有而系統沒有的值、系統有而公告沒有的值，以及系統沒有排除的值。"""
    allowed = {value for value in announced.include if not _covered(value, announced.exclude)}
    current = {value for value in system.include if not _covered(value, system.exclude)}
    known = system.exclude | system.joint
    missing = {value for value in allowed if not _covered(value, current)}
    extra = set()
    if allowed:
        extra = {value for value in current - {'≤0'}
                 if not _covered(value, allowed) and not (value.endswith('*') and value[:-1] in allowed)}
    not_excluded = {value for value in announced.exclude
                    if not _covered(value, known) and (_covered(value, current) or not current)}
    missing |= {value for value in announced.either
                if not _covered(value, known) and not _covered(value, current)}
    return missing, extra, not_excluded


def describe_values(values):
    """依序列出值，連續的數字縮成範圍。"""
    numbers = sorted(int(value) for value in values if value.isdigit())
    parts = []
    while numbers:
        end = 0
        while end + 1 < len(numbers) and numbers[end + 1] == numbers[end] + 1:
            end += 1
        parts.append(str(numbers[0]) if end == 0 else
                     f'{numbers[0]}、{numbers[1]}' if end == 1 else f'{numbers[0]}~{numbers[end]}')
        numbers = numbers[end + 1:]
    for value in sorted(value for value in values if not value.isdigit()):
        if re.fullmatch(r'C\d{3}\*?', value):
            value = f'{value[:3]}.{value[3]}'
        # 公告的次分期用小寫，例如 IIIC1i。
        value = re.sub(r'(?<=\d[A-C]\d)I+$', lambda match: match.group().lower(), value)
        parts.append(f'{value[:-1]} 開頭' if value.endswith('*') else value)
    return '、'.join(parts)
