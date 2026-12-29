"""用同一份癌登資料試算新舊規則，列出分子、分母各差多少。"""
from __future__ import annotations

from modules.blueprint.indicators.analysis import build_indicators_export_frame, run_indicators_analysis

MAX_LISTED = 20
_COUNTS = ('numerator', 'denominator', 'percentage', 'calculation_error')


def _flags(frame, rules, first, last):
    """每筆資料是否算進分子、分母；結果欄位依「分子、分母」的順序加在最後面。"""
    result = build_indicators_export_frame(frame, list(rules), first, last, rules_by_cancer=rules)
    columns = iter(range(len(frame.columns), len(result.columns)))
    return {(cancer, number, side): result.iloc[:, next(columns)].eq('V')
            for cancer, numbers in rules.items() for number in sorted(numbers) for side in ('numerator', 'denominator')}


def _counts(frame, rules, first, last):
    result = run_indicators_analysis(frame, list(rules), first, last, rules_by_cancer=rules)
    if not result['ok']:
        raise ValueError(result['error'])
    return {(report['cancer_key'], item['id']): {key: item[key] for key in _COUNTS}
            for report in result['reports'] for item in report['indicators']}


def _rows(mask):
    """資料的第幾筆（不含標題列）。"""
    positions = [index + 1 for index, selected in enumerate(mask) if selected]
    return {'count': len(positions), 'rows': positions[:MAX_LISTED]}


def compare_rules(frame, before, after, targets, first, last):
    frame = frame.reset_index(drop=True)
    chosen = {}
    for item in targets:
        chosen.setdefault(item['cancer_key'], []).append(item['number'])

    def pick(definition):
        return {cancer: {number: definition[cancer][number] for number in numbers} for cancer, numbers in chosen.items()}

    rules = pick(before), pick(after)
    old_counts, new_counts = (_counts(frame, item, first, last) for item in rules)
    old_flags, new_flags = (_flags(frame, item, first, last) for item in rules)
    return [{
        'key': item['key'], 'title': item['title'], 'name': after[item['cancer_key']][item['number']]['name'],
        'old': old_counts[item['cancer_key'], item['number']], 'new': new_counts[item['cancer_key'], item['number']],
        'moves': {side: {'added': _rows(new_flags[item['cancer_key'], item['number'], side]
                                        & ~old_flags[item['cancer_key'], item['number'], side]),
                         'removed': _rows(old_flags[item['cancer_key'], item['number'], side]
                                          & ~new_flags[item['cancer_key'], item['number'], side])}
                  for side in ('denominator', 'numerator')},
    } for item in targets]
