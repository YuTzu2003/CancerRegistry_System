"""依公告的更動擬出建議規則，並把使用者逐項確認的結果套用成一套新定義。

只處理格式固定的條件（代碼清單、數值範圍、期別、天數上限）。每個建議都會再和公告
核對一次，核對不過就不提供，改請使用者自己改。這裡不寫入資料庫。
"""
from __future__ import annotations

import copy
import os

from modules.blueprint.indicators.announcement_compare import (
    CALCULATION_FIELDS, JUDGE, MATCH, RULE, _check_field, _joined, _same_logic, compare_announcements, reflow,
)
from modules.blueprint.indicators.announcement_rules import (
    STAGE_FIELDS, UNUSABLE_STAGES, Condition, _covered, compare_with_system, describe_values, field_name,
    read_conditions, rule_fields, system_conditions,
)
from modules.blueprint.indicators.rule_versions import validate_rule_tree

ADOPT, CUSTOM, SKIP = 'adopt', 'custom', 'skip'
ACTION_LABELS = {ADOPT: '採用建議', CUSTOM: '自行修改', SKIP: '不用改'}
SIDE_LABELS = {'denominator': '分母', 'numerator': '分子'}
_TEXT_FIELDS = (('name', 'name', '指標名稱'), ('numerator_include', 'numerator_definition', '分子說明'),
                ('denominator_include', 'denominator_definition', '分母說明'),
                ('reason', 'selection_reason', '選取理由'), ('notes', 'notes', '備註'))

_EXACT_LISTS = {'in', 'text_in', 'code_in', 'stage_in', 'zero_fill_text_in'}
_PREFIX_LISTS = {'text_starts_with', 'code_prefix_in', 'first_char_in', 'stage_first_char_in'}
_NUMBERS = {'between', 'equals', 'greater_than', 'greater_than_or_equal', 'less_than', 'less_than_or_equal'}
_DAYS = {'date_interval', 'earliest_after_within', 'earliest_on_or_after_within', 'earliest_date_interval'}


class NoSuggestion(ValueError):
    """這項更動不能自動擬出規則；訊息會顯示給使用者。"""


# ---------------------------------------------------------------------------
# 找出規則樹裡要改的條件
# ---------------------------------------------------------------------------
def _date_branch(node):
    """「診斷年在某段期間，而且……」這組條件的期間。"""
    for child in node.get('rules', []):
        if node['op'] == 'all' and child.get('op') == 'date_year_between' and child.get('field') == '2.5':
            return child['min'], child['max']
    return None


def _leaves(node, code, period, path=(), branch=None):
    """回傳 [(路徑, 條件, 所在期間)]；不含排除條件，也不含其他期間的條件。"""
    operation = node.get('op')
    if operation == 'not':
        return []
    if operation in ('all', 'any'):
        years = _date_branch(node)
        if years and period and (years[1] < period[0] or years[0] > period[1]):
            return []
        return [found for index, child in enumerate(node['rules'])
                for found in _leaves(child, code, period, (*path, index), years or branch)]
    if code not in rule_fields(node) or system_conditions(node).get(code) is None:
        return []
    return [(path, node, branch)]


def _get(tree, path):
    for index in path:
        tree = tree['rules'][index]
    return tree


def _replace(tree, path, node):
    if not path:
        return node
    _get(tree, path[:-1])['rules'][path[-1]] = node
    return tree


def _usable_leaves(tree, code, period):
    kinds = _EXACT_LISTS | _PREFIX_LISTS | _NUMBERS | _DAYS | {'preferred_stage_in'}
    leaves = [leaf for leaf in _leaves(tree, code, period)
              if leaf[1]['op'] in kinds and system_conditions(leaf[1])[code].include]
    if not leaves:
        raise NoSuggestion(f'系統規則裡沒有可以直接調整的「{field_name(code)}」條件')
    for _, _, branch in leaves:
        if branch != (period and tuple(period)) and not (period and branch and period[0] <= branch[0]
                                                         and branch[1] <= period[1]):
            raise NoSuggestion(f'「{field_name(code)}」的適用年度和系統規則的分法不同')
    return leaves


# ---------------------------------------------------------------------------
# 值 → 規則
# ---------------------------------------------------------------------------
def _raw(code, value, node):
    """把比對用的值換回規則的寫法，補零的位數沿用原本的寫法。"""
    value = value.rstrip('*')
    kept = {}
    for item in node.get('values', []):
        for name in system_conditions({**node, 'values': [item]}).get(code, Condition()).include:
            kept[name.rstrip('*')] = item
    if value in kept:
        return kept[value]
    if node['op'] in ('in', *_NUMBERS):
        return int(value)
    widths = {len(str(item)) for item in node.get('values', []) if str(item).isdigit()}
    if value.isdigit() and code not in STAGE_FIELDS:
        width = node.get('width') or (widths.pop() if len(widths) == 1 else 0)
        return value.zfill(width)
    return value


def _runs(numbers):
    runs = []
    for number in sorted(numbers):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return runs


def _condition(code, values, node):
    """做出「欄位為這些值」的規則；node 是原本的條件，用來沿用寫法。"""
    order = {item: index for index, item in enumerate(node.get('values', []))}
    prefixes = {value for value in values if value.endswith('*')}
    limits = {value for value in values if value[0] in '≤≥'}
    exact = values - prefixes - limits
    built = []
    if exact:
        if node['op'] in _NUMBERS:
            if not all(value.isdigit() for value in exact):
                raise NoSuggestion(f'「{field_name(code)}」同時有數字範圍和文字代碼')
            built += [{'op': 'equals', 'field': code, 'value': first} if first == last else
                      {'op': 'between', 'field': code, 'min': first, 'max': last}
                      for first, last in _runs(map(int, exact))]
        else:
            raw = sorted((_raw(code, value, node) for value in exact),
                         key=lambda item: (order.get(item, len(order)), str(item)))
            leaf = {'op': node['op'] if node['op'] in _EXACT_LISTS else 'stage_in' if code in STAGE_FIELDS else 'text_in',
                    'field': code, 'values': raw}
            if leaf['op'] == 'zero_fill_text_in':
                leaf['width'] = node['width']
            built.append(leaf)
    if prefixes:
        built.append(_prefix_condition(code, prefixes, node, order))
    for limit in sorted(limits):
        built.append({'op': 'less_than_or_equal' if limit[0] == '≤' else 'greater_than_or_equal',
                      'field': code, 'value': int(limit[1:])})
    return built[0] if len(built) == 1 else {'op': 'any', 'rules': built}


def _prefix_condition(code, prefixes, node, order=None):
    values = [_raw(code, value, node if node['op'] in _PREFIX_LISTS else {'op': 'text_starts_with'})
              for value in sorted(prefixes)]
    if code in STAGE_FIELDS:
        if any(len(value) != 1 for value in values):
            raise NoSuggestion(f'「{field_name(code)}」的期別寫法無法換成系統規則')
        return {'op': 'stage_first_char_in', 'field': code, 'values': values}
    if node['op'] in _PREFIX_LISTS:
        order = order or {}
        operation = node['op']
        if operation == 'first_char_in' and any(len(str(value)) != 1 for value in values):
            operation = 'text_starts_with'
        return {'op': operation, 'field': code,
                'values': sorted(values, key=lambda item: (order.get(item, len(order)), str(item)))}
    return {'op': 'text_starts_with', 'field': code, 'values': values}


def _exclusion(code, values, node):
    """要另外排除的值。癌登資料的部位代碼有 C18.1 和 C181 兩種寫法，兩種都列。"""
    if code == '2.6':
        codes = [value.rstrip('*') for value in sorted(values)]
        return {'op': 'not', 'rule': {'op': 'text_starts_with', 'field': code, 'values': [
            text for value in codes
            for text in ((f'{value[:3]}.{value[3:]}', value) if len(value) > 3 else (value,))]}}
    return {'op': 'not', 'rule': _condition(code, values, node)}


def _preferred(node, targets):
    """「3.21 優先，否則 3.13」。兩個欄位的清單不同時，拆成兩組條件。"""
    first, second = node['preferred_field'], node['fallback_field']
    if targets[first] == targets[second] and not any(value.endswith('*') for value in targets[first]):
        listed = _condition(first, targets[first], {**node, 'op': 'stage_in'})
        return {**node, 'values': listed['values']}
    codes = [value for value in node['invalid_values'] if value]
    if not codes or not set(codes) <= UNUSABLE_STAGES:
        raise NoSuggestion(f'「{field_name(first)}」無效時的處理方式較特殊')
    source = {**node, 'op': 'stage_in'}
    return {'op': 'any', 'rules': [
        _condition(first, targets[first], source),
        {'op': 'all', 'rules': [{'op': 'text_in', 'field': first, 'values': codes},
                                _condition(second, targets[second], source)]},
    ]}


# ---------------------------------------------------------------------------
# 擬出一側（分子或分母）的建議規則
# ---------------------------------------------------------------------------
def _nearest(value, leaves, code):
    """同一欄位有好幾組條件時，新的值要放進哪一組；例如 2A 放進原本列 2 的那組。"""
    def shared(leaf):
        return max((len(os.path.commonprefix([value.rstrip('*'), known.rstrip('*')]))
                    for known in system_conditions(leaf[1])[code].include), default=0)
    ranked = sorted(leaves, key=shared, reverse=True)
    if code not in STAGE_FIELDS | {'2.6'} or not shared(ranked[0]) or shared(ranked[0]) == shared(ranked[1]):
        raise NoSuggestion(f'「{field_name(code)}」在規則裡有好幾組條件，無法確定要改哪一組')
    return ranked[0]


def _edit_field(tree, code, period, after, targets, exclusions):
    """算出這個欄位每個條件改完後的值，先記在 targets，最後再一起改。"""
    if not after.has_values:
        raise NoSuggestion(f'新公告移除了「{field_name(code)}」的條件')
    system = system_conditions(tree, period).get(code)
    if not system:
        raise NoSuggestion(f'系統規則目前沒有「{field_name(code)}」的條件')
    missing, extra, not_excluded = compare_with_system(after, system)
    if after.either and missing:
        raise NoSuggestion(f'「{field_name(code)}」寫在排除條件裡，無法確定是要排除還是要符合')
    leaves = _usable_leaves(tree, code, period)
    if any(leaf[1]['op'] in _DAYS for leaf in leaves):
        limit = next(iter(after.include), '')
        if len(leaves) != 1 or len(after.include) != 1 or limit[0] != '≤' or not_excluded:
            raise NoSuggestion(f'「{field_name(code)}」的天數條件較特殊')
        targets.setdefault(leaves[0][0], {})[code] = {limit}
        return
    values = {path: set(system_conditions(node)[code].include) for path, node, _ in leaves}
    for known in values.values():
        known -= extra
    for value in missing:
        path = leaves[0][0] if len(leaves) == 1 else _nearest(value, leaves, code)[0]
        values[path].add(value)
    for path, known in values.items():
        known -= {value for value in known if _covered(value, known - {value})}
        if not known:
            raise NoSuggestion(f'「{field_name(code)}」改完後會有一組條件沒有任何值')
        if missing or extra:
            targets.setdefault(path, {})[code] = known
    if not_excluded:
        exclusions.append((leaves[0][0], leaves[0][1], period, code, not_excluded))


def _exclusion_group(tree, path, period):
    """排除條件要加在哪一組：整體，或指定診斷期間的那一組。"""
    groups = [path[:length] for length in range(len(path) + 1)]
    for group in groups:
        node = _get(tree, group)
        if node.get('op') == 'all' and (period is None or _date_branch(node)):
            return group
    if period is None:
        return None
    raise NoSuggestion('找不到這個診斷期間對應的條件')


def _build(tree, wanted):
    tree = copy.deepcopy(tree)
    targets, exclusions = {}, []
    for (period, code), after in wanted.items():
        _edit_field(tree, code, period, after, targets, exclusions)
    # 先加排除條件（只加在最後面，不影響其他條件的位置）。
    wrap = []
    for path, node, period, code, values in exclusions:
        group = _exclusion_group(tree, path, period)
        extra = _exclusion(code, values, node)
        if group is None:
            wrap.append(extra)
        else:
            _get(tree, group)['rules'].append(extra)
    for path, changed in targets.items():
        node = _get(tree, path)
        if node['op'] in _DAYS:
            tree = _replace(tree, path, {**node, 'max_days': int(next(iter(next(iter(changed.values()))))[1:])})
        elif node['op'] == 'preferred_stage_in':
            fields = node['preferred_field'], node['fallback_field']
            full = {code: changed.get(code) or set(system_conditions(node)[code].include) for code in fields}
            tree = _replace(tree, path, _preferred(node, full))
        else:
            (code, values), = changed.items()
            tree = _replace(tree, path, _condition(code, values, node))
    return {'op': 'all', 'rules': [tree, *wrap]} if wrap else tree


def _describe_edit(code, period, before, after):
    years = '' if not period else f'，{period[1] - 1911} 年以前診斷' if period[0] <= 1 else f'，{period[0] - 1911} 年起診斷'
    old = {value for value in before.include if not _covered(value, before.exclude)}
    new = {value for value in after.include if not _covered(value, after.exclude)}
    parts = []
    if added := {value for value in new if not _covered(value, old)}:
        parts.append(f'加上 {describe_values(added)}')
    if dropped := {value for value in old if not _covered(value, new)}:
        gone = {value for value in dropped if not _covered(value, after.exclude)}
        if gone:
            parts.append(f'拿掉 {describe_values(gone)}')
    if excluded := after.exclude - before.exclude:
        parts.append(f'排除 {describe_values(excluded)}')
    return f'{field_name(code)}（{code}{years}）：{"，".join(parts)}' if parts else ''


def suggest_side(tree, old, new, field):
    """回傳 (建議規則, 改了什麼, 要留意的事)。沒有要改時規則為 None；無法擬出時丟出 NoSuggestion。"""
    old_text, new_text = old['fields'][field], new['fields'][field]
    before, rest_before = read_conditions(old_text, old.get('applies_to', ''))
    after, rest_after = read_conditions(new_text, new.get('applies_to', ''))
    empty, wanted = Condition(), {}
    for key in dict.fromkeys((*after, *before)):
        if before.get(key, empty).key() == after.get(key, empty).key():
            continue
        period, code = key
        status, text = _check_field(code, period, before.get(key), after.get(key), tree)
        if status == RULE:
            wanted[key] = after.get(key, empty)
        elif status == JUDGE:
            raise NoSuggestion(text.rstrip('。'))
    if not wanted:
        return None, [], []
    built = validate_rule_tree(_build(tree, wanted), tree)
    # 再核對一次：改過的欄位要和公告一致，沒改的欄位不能跟著變。
    notes = []
    for period, code in dict.fromkeys((*after, *wanted)):
        current = system_conditions(tree, period).get(code, empty)
        result = system_conditions(built, period).get(code, empty)
        if (period, code) in wanted:
            if _check_field(code, period, None, wanted[period, code], built)[0] != MATCH:
                raise NoSuggestion(f'「{field_name(code)}」擬出的規則和公告對不上')
            notes.append(_describe_edit(code, period, current, result))
        elif current != result and after[period, code].has_values:
            # 公告沒寫值的欄位，是和別的欄位共用條件，例如日期相減的另一個日期。
            raise NoSuggestion(f'改動會影響沒有更動的「{field_name(code)}」')
    cautions = []
    if sorted(rest_before) != sorted(rest_after):
        cautions.append(f'公告{SIDE_LABELS[CALCULATION_FIELDS[field]]}的文字敘述也有更動，請對照公告原文裡標示的地方。')
    if not _same_logic(old_text, new_text):
        cautions.append(f'公告{SIDE_LABELS[CALCULATION_FIELDS[field]]}的「且、或」寫法有變，請確認條件的組合方式沒有改。')
    return built, [note for note in notes if note], cautions


# ---------------------------------------------------------------------------
# 逐項確認清單
# ---------------------------------------------------------------------------
def _find(content, change, page):
    for item in content['items']:
        if (item['cancer_key'], item['number'], item.get('applies_to', '')) == \
                (change['cancer_key'], change['number'], change['applies_to']):
            return item
    # 指標改過編號時，用頁碼找。
    return next((item for item in content['items'] if item['cancer_key'] == change['cancer_key'] and item['page'] == page), None)


def _text_updates(change, old, new, rule):
    """系統的說明文字原本就和舊公告相同時，才建議換成新公告的文字。"""
    changed = {field['field'] for field in change['fields']}
    return [{'key': target, 'label': label, 'old': rule[target], 'new': reflow(new['fields'][source])[:3000]}
            for source, target, label in _TEXT_FIELDS
            if source in changed and new['fields'][source].strip() and rule.get(target)
            and _joined(rule[target]) == _joined(old['fields'][source])]


def build_draft(old, new, definition):
    """列出需要使用者決定的指標；同一項指標的多張表會合併成一項。"""
    items = {}
    for change in compare_announcements(old, new, definition)['changes']:
        if change['status'] not in (RULE, JUDGE) or not change['in_system']:
            continue
        rule = definition[change['cancer_key']][change['number']]
        item = items.setdefault(f"{change['cancer_key']}:{change['number']}", {
            'key': f"{change['cancer_key']}:{change['number']}", 'cancer_key': change['cancer_key'],
            'number': change['number'], 'cancer': change['cancer'], 'name': rule['name'],
            'current': {side: rule[side] for side in SIDE_LABELS},
            'suggestion': {}, 'edits': [], 'cautions': [], 'problems': [], 'texts': [], 'sources': [],
        })
        item['sources'].append({key: change[key] for key in ('applies_to', 'page', 'status', 'notes', 'fields')})
        before = _find(old, change, change.get('old_page'))
        after = _find(new, change, change['page'])
        if change['kind'] != 'changed' or before is None or after is None:
            item['problems'] += change['notes']
            continue
        item['problems'] += change['notes']
        for field, side in CALCULATION_FIELDS.items():
            if not any(entry['field'] == field and entry['status'] in (RULE, JUDGE) for entry in change['fields']):
                continue
            try:
                # 同一項指標有兩張表時，第二張接著改第一張的結果。
                built, edits, cautions = suggest_side(item['suggestion'].get(side, rule[side]), before, after, field)
            except NoSuggestion as error:
                item['problems'].append(f'{SIDE_LABELS[side]}：{error}。')
                continue
            if built is None:
                item['problems'].append(f'{SIDE_LABELS[side]}：公告的寫法有更動，請對照後決定要不要改。')
                continue
            item['suggestion'][side] = built
            item['edits'] += [f'{SIDE_LABELS[side]}｜{text}' for text in edits]
            item['cautions'] += [text for text in cautions if text not in item['cautions']]
        if any(entry['status'] == JUDGE and entry['field'] not in CALCULATION_FIELDS for entry in change['fields']):
            names = '、'.join(entry['label'] for entry in change['fields']
                             if entry['status'] == JUDGE and entry['field'] not in CALCULATION_FIELDS)
            item['cautions'].append(f'公告的「{names}」也有更動，請確認是否影響計算。')
        item['texts'] += [text for text in _text_updates(change, before, after, rule)
                          if text['key'] not in {known['key'] for known in item['texts']}]
    for item in items.values():
        # 有一部分無法擬出時，不提供只改一半的建議。
        item['can_adopt'] = bool(item['suggestion']) and not item['problems']
        if not item['can_adopt']:
            item['suggestion'] = {}
            item['edits'] = []
            if not item['problems']:
                item['problems'], item['cautions'] = item['cautions'], []
                item['problems'].append('公告改的是文字說明，系統無法自動判斷計算規則要不要跟著改。')
    return list(items.values())


def apply_decisions(definition, items, decisions, *, complete):
    """套用決定，回傳 (新定義, 每項的紀錄)。complete 為真時，每一項都要有決定。"""
    if not isinstance(decisions, dict) or set(decisions) - {item['key'] for item in items}:
        raise ValueError('確認內容和目前的比對結果不同，請重新整理頁面。')
    result, records = copy.deepcopy(definition), []
    for item in items:
        title = f"{item['cancer']} {item['number']}"
        decision = decisions.get(item['key'])
        if decision is None:
            if complete:
                raise ValueError(f'「{title}」還沒有決定。')
            continue
        if not isinstance(decision, dict) or decision.get('action') not in ACTION_LABELS:
            raise ValueError(f'「{title}」的決定不正確，請重新選擇。')
        action = decision['action']
        reason = str(decision.get('reason') or '').strip()
        if len(reason) > 200:
            raise ValueError(f'「{title}」的原因最多 200 字。')
        rule = result[item['cancer_key']][item['number']]
        if action == ADOPT:
            if not item['can_adopt']:
                raise ValueError(f'「{title}」沒有建議規則，請選擇自己改或不用改。')
            rule.update(copy.deepcopy(item['suggestion']))
        elif action == CUSTOM:
            trees = decision.get('trees')
            if not isinstance(trees, dict) or not trees or set(trees) - set(SIDE_LABELS):
                raise ValueError(f'「{title}」選了自己改，但還沒有修改條件。')
            for side, tree in trees.items():
                original = {'op': 'all', 'rules': [item['current'][side], item['suggestion'].get(side, item['current'][side])]}
                try:
                    rule[side] = validate_rule_tree(tree, original)
                except ValueError as error:
                    raise ValueError(f'「{title}」{SIDE_LABELS[side]}：{error}') from None
            if all(rule[side] == item['current'][side] for side in SIDE_LABELS):
                raise ValueError(f'「{title}」選了自己改，但條件和目前相同。')
        texts = item['texts'] if decision.get('update_texts') is True else []
        for text in texts:
            rule[text['key']] = text['new']
        records.append({'key': item['key'], 'title': title, 'action': action, 'reason': reason,
                        'texts': [text['label'] for text in texts],
                        'changed': action != SKIP, 'cancer_key': item['cancer_key'], 'number': item['number']})
    return result, records


def summarize(records):
    """寫進版本歷史的說明。"""
    parts = []
    for record in records:
        text = f"{record['title']} {ACTION_LABELS[record['action']]}"
        if record['texts']:
            text += f"，更新{'、'.join(record['texts'])}"
        parts.append(text + (f"（{record['reason']}）" if record['reason'] else ''))
    return '；'.join(parts)
