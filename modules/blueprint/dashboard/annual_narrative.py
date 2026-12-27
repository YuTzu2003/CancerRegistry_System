"""Deterministic narratives from the values already used by annual-report tables."""
import re

from modules.blueprint.dashboard.narrative_facts import share

# Match the labels in DashboardRenderer.renderDiagnosisClassificationTable.
# Same definitions as the case class table (annual_report_renderer.js).
CLASS_NAMES = {
    '0': ('本院診斷，未於本院接受首次治療', 'Diagnosed at our hospital, no first course treatment at our hospital'),
    '1': ('本院診斷，並於本院接受全部或部分首次治療', 'Diagnosed and first course treatment at our hospital'),
    '2': ('他院診斷，於本院接受全部或部分首次治療', 'Diagnosed elsewhere, first course treatment at our hospital'),
    '3': ('他院診斷，未於本院接受首次治療，或因復發/持續癌症問題至本院就診',
          'Diagnosed elsewhere, no first course treatment at our hospital'),
}
_CLASS_DETAILS = {
    '0_1_0': ('治療前死亡或病危', 'Died or critically ill before treatment'),
    '0_1_2': ('他院首次療程/本院僅提供諮詢', 'First course treatment elsewhere / Consultation only'),
    '0_1_5': ('另類治療', 'Alternative Therapy'),
    '0_1_6': ('拒絕治療', 'Treatment Refused'),
    '0_1_9': ('個案失聯', 'Lost to Follow-up'),
    '1_1_1': ('首次療程僅於本院完成', 'First Course Completed at Our Hospital'),
    '1_1_3': ('首次療程由本院與他院共同完成', 'Shared First Course Treatment with another hospital'),
    '1_1_4': ('首次療程為觀察、支持性或緩和治療', 'Observation / Supportive / Palliative Care'),
    '2_2_1': ('首次療程僅於本院完成', 'First Course Completed at Our Hospital'),
    '2_2_3': ('首次療程由本院與他院共同完成', 'Shared First Course Treatment with another hospital'),
    '2_2_4': ('首次療程為觀察、支持性或緩和治療', 'Observation / Supportive / Palliative Care'),
    '3_2_0': ('轉診至本院後死亡或病危出院', 'Died or Critically ill Before Treatment'),
    '3_2_2': ('本院後續追蹤治療/部分放療或維持治療', 'Follow-up or Subsequent Treatment / Partial Radiotherapy or Maintenance Therapy'),
    '3_2_5': ('他院另類治療，至本院追蹤治療', 'Alternative Therapy Elsewhere / Follow-up or Treatment'),
    '3_2_6': ('他院拒絕治療，至本院追蹤治療', 'Treatment Refused Elsewhere / Follow-up or Treatment'),
    '3_2_7': ('因癌症或治療併發症至本院就診', 'Cancer or Treatment-Related Complications'),
    '3_2_9': ('首次療程或既往治療狀況不明', 'Unknown First Course or Prior Treatment Status'),
    '3_3_0': ('他院首次療程，復發或惡化後轉診至本院死亡或病危出院', 'First Course Treatment Elsewhere /Died or Critically ill Before Treatment'),
    '3_3_2': ('他院首次療程，復發或惡化後至本院追蹤或治療', 'First Course Treatment Elsewhere / Follow-up or Treatment'),
    '3_3_4': ('他院未治療/密切觀察/僅緩和治療，復發或惡化後至本院追蹤或治療', 'No Treatment / Close Observation / Palliative Treatment Only Elsewhere; Follow-up or Treatment'),
    '3_3_5': ('他院另類治療，復發或惡化後至本院追蹤或治療', 'Alternative Therapy Elsewhere / Follow-up or Treatment'),
    '3_3_6': ('他院拒絕治療，復發或惡化後至本院追蹤或治療', 'Treatment Refused Elsewhere / Follow-up or Treatment'),
    '3_3_7': ('復發或惡化後，因癌症或治療併發症至本院就診', 'Cancer or Treatment-Related Complications'),
    '3_3_9': ('首次療程不詳，復發或惡化後至本院追蹤或治療', 'Unknown First Course Treatment / Follow-up or Treatment'),
}

# Balanced style shows the top-N rows; concise shows only ties at the maximum;
# formal shows every row supplied.
_BALANCED_TOP_N = 3
# Naming more tied runners-up than this would turn the sentence back into a list.
_MAX_NAMED_RUNNERS_UP = 4
# What the rows of a stage cross-tabulation stand for.
_ROW_SUBJECTS = {'手術術式': ('手術術式', 'procedure'), '首次療程': ('首次療程', 'first course of treatment')}


def _number(value):
    try:
        number = float(value)
        return int(number) if number.is_integer() else number
    except (TypeError, ValueError, OverflowError):
        return 0


def _pair(zh, en):
    return {'zh-TW': zh, 'en': en}


def _select_rows(rows, count_key, style):
    """Pick the rows to list for the current style, ordered by count descending.

    concise keeps every row tied with the top value (so balanced ties survive),
    balanced keeps the top _BALANCED_TOP_N, formal keeps every row.
    """
    if not rows:
        return []
    sorted_rows = sorted(rows, key=lambda row: -_number(row.get(count_key)))
    if style == 'concise':
        top = _number(sorted_rows[0].get(count_key))
        return [row for row in sorted_rows if _number(row.get(count_key)) == top]
    if style == 'formal':
        return sorted_rows
    return sorted_rows[:_BALANCED_TOP_N]


def _join(labels, language, gap=''):
    if len(labels) == 1:
        return labels[0]
    if language == 'zh':
        return '、'.join(labels[:-1]) + '及' + gap + labels[-1]
    # Histology names contain commas ("Carcinoma, NOS"), so separate them clearly.
    separator = '; ' if any(',' in label for label in labels) else ', '
    return separator.join(labels[:-1]) + (separator if separator == '; ' else ' ') + 'and ' + labels[-1]


def age_labels(label, gap=''):
    """Return the Chinese and English wording of an age band such as 50-54 or >=85."""
    text = str(label).strip().rstrip('歲').strip()
    match = re.fullmatch(r'(>=|≧|≥|<=|≦|≤)\s*(\d+)', text)
    if not match:
        return f'{text}{gap}歲', f'{text} years'
    if match.group(1) in ('>=', '≧', '≥'):
        return f'{match.group(2)}{gap}歲以上', f'{match.group(2)} years and older'
    return f'{match.group(2)}{gap}歲以下', f'{match.group(2)} years and younger'


def stage_labels(label, gap=''):
    """Add the stage wording to codes such as IIA; keep names such as Limited as is."""
    text = str(label).strip()
    if re.fullmatch(r'(?:0|IV|I{1,3}|[1-4]|[A-D])[A-Z0-9]*', text):
        return f'{text}{gap}期', f'stage {text}'
    return text, text


def describe_ranking(rows, style='balanced', gap='', total=None):
    """Describe the largest groups, and the runners-up unless the style is concise.

    ``rows`` holds (Chinese label, English label, count).  Ties are always kept.
    ``total`` adds each group's share, except in the concise style.
    ``gap`` is the spacing the surrounding Chinese text puts around numbers.
    Returns a Chinese and an English clause without closing punctuation, or two
    empty strings when no group has a case.
    """
    ranked = sorted(((zh, en, _number(count)) for zh, en, count in rows if _number(count) > 0),
                    key=lambda row: -row[2])
    if not ranked:
        return '', ''

    def tier(count):
        return [row for row in ranked if row[2] == count]

    def names(group):
        return _join([row[0] for row in group], 'zh', gap), _join([row[1] for row in group], 'en')

    def amount(count, tied):
        cases = 'case' if count == 1 else 'cases'
        zh = f'{"各" + gap if tied else ""}{count}{gap}例'
        en = f'{count} {cases}{" each" if tied else ""}'
        if total and style != 'concise':
            percentage = share(count, total)
            zh += f'，{"各" if tied else ""}占{gap}{percentage}'
            en += f', {percentage}{" each" if tied else ""}'
        return zh, en

    top = tier(ranked[0][2])
    tied = len(top) > 1
    (zh_names, en_names), (zh_count, en_count) = names(top), amount(top[0][2], tied)
    if len(ranked) == 1:
        return (f'有個案的組別僅{gap}{zh_names}（{zh_count}）', f'the only group with cases was {en_names} ({en_count})')
    if len(top) == len(ranked):
        return f'{zh_names}個案數相同（{zh_count}）', f'{en_names} had equal counts ({en_count})'
    zh = f'以{gap}{zh_names}個案數{"並列" if tied else ""}最多（{zh_count}）'
    en = f'the largest {"groups were" if tied else "group was"} {en_names} ({en_count})'
    if style == 'concise':
        return zh, en
    second = tier(ranked[len(top)][2])
    zh_count, en_count = amount(second[0][2], len(second) > 1)
    if len(second) > _MAX_NAMED_RUNNERS_UP:
        return (f'{zh}，其次有{gap}{len(second)}{gap}組並列（{zh_count}）',
                f'{en}, followed by {len(second)} tied groups ({en_count})')
    zh_names, en_names = names(second)
    return f'{zh}，其次為{gap}{zh_names}（{zh_count}）', f'{en}, followed by {en_names} ({en_count})'


def build_annual_narrative(field, summary, source, style='balanced'):
    """Return bilingual table-bound text, or None for an unsupported report.

    No language model is allowed to rewrite these factual sentences.  The three
    styles share the same facts but differ in verbosity: concise names only the
    largest group (ties kept), balanced adds the runners-up, and formal adds
    exclusion / table-row detail.
    """
    summary = summary if isinstance(summary, dict) else {}
    source = source if isinstance(source, dict) else {}
    style = style if style in ('balanced', 'formal', 'concise') else 'balanced'
    kind = summary.get('summary_type')
    zh, en = [], []

    if kind == 'median_age':
        for name, eng, prefix in [('男性', 'Male', 'male'), ('女性', 'Female', 'female')]:
            count = _number(summary.get(prefix + '_count'))
            median = summary.get(prefix + '_median_age')
            zh.append(f'{name}{count}例，年齡中位數' + (f'{median}歲' if count and median is not None else '無法計算'))
            en.append(f'{eng}: {count} cases; median age ' + (f'{median} years' if count and median is not None else 'not calculable'))
    elif kind == 'gender_age_distribution':
        total = _number(summary.get('total_count'))
        zh.append(f'共{total}例，其中男性{_number(summary.get("male_count"))}例、女性{_number(summary.get("female_count"))}例')
        en.append(f'{total} cases: {_number(summary.get("male_count"))} male and {_number(summary.get("female_count"))} female')
        groups = [g for g in summary.get('age_groups', []) if _number(g.get('total_count')) > 0]
        shown = _select_rows(groups, 'total_count', style)
        if shown:
            zh.append('年齡組別人數：' + '、'.join(f'{g.get("label")}歲 {g.get("total_count")}例' for g in shown))
            en.append('Age groups (years): ' + '; '.join(f'{g.get("label")}: {g.get("total_count")} cases' for g in shown))
    elif kind == 'histology_distribution':
        total = _number(summary.get('total_count'))
        zh.append(f'本組織型態表共{total}例')
        en.append(f'This histology table includes {total} cases')
        rank_zh, rank_en = describe_ranking([
            (str(r.get('label') or r.get('code') or ''), str(r.get('label_en') or r.get('label') or r.get('code') or ''), r.get('count')) for r in summary.get('rows', [])
        ], style, total=total)
        if rank_zh:
            zh.append('組織型態方面，' + rank_zh)
            en.append('By histology, ' + rank_en)
    elif kind in ('stage_distribution', 'stage_treatment_distribution'):
        included = _number(summary.get('included_count'))
        analyzable = _number(summary.get('analyzable_count'))
        unknown = _number(summary.get('excluded_unknown'))
        na = _number(summary.get('excluded_not_applicable'))
        if style != 'concise' and 'analyzable_count' in summary:
            zh.append(f'本表可分析個案{analyzable}例')
            en.append(f'This table has {analyzable} analyzable cases')
        if style != 'concise' and 'excluded_unknown' in summary and 'excluded_not_applicable' in summary:
            zh.append(f'分期不明{unknown}例、不適用{na}例')
            en.append(f'{unknown} {"case has" if unknown == 1 else "cases have"} unknown stage; {na} {"has" if na == 1 else "have"} non-applicable stage')
        zh.append(f'納入本表{included}例')
        en.append(f'{included} cases were included in this table')
        if style == 'formal':
            for key, label, label_en in [('excluded_unmapped_surgery', '手術術式未對應', 'unmapped surgery'), ('excluded_unclassified_treatment', '療程未分類', 'unclassified treatment')]:
                if _number(summary.get(key)):
                    zh.append(f'{label}{_number(summary[key])}例')
                    en.append(f'{label_en}: {_number(summary[key])} cases')
        rank_zh, rank_en = describe_ranking([
            (*stage_labels(label), count) for label, count in (summary.get('column_totals') or {}).items()
        ], style, total=included)
        if rank_zh:
            zh.append('期別方面，' + rank_zh)
            en.append('By stage, ' + rank_en)
        elif not included:
            zh.append('本表無納入個案')
            en.append('No cases were included in this table')
        # Age/sex/treatment cross-tabulations: report their exact row totals;
        # do not infer new age bands, subgroup percentages, or treatment meanings.
        rank_zh, rank_en = describe_ranking([
            # "TURP+荷爾蒙及手術" names two treatments; "TURP、荷爾蒙及手術" could be read as three.
            (str(r['label']).replace('、', '+') if '首次療程' in str(field) else str(r['label']),
             str(r.get('label_en') or r['label']), r.get('row_total')) for r in summary.get('rows', []) if r.get('label')
        ], style, total=included)
        if rank_zh and (style == 'formal' or kind == 'stage_treatment_distribution'):
            # Every style names the leading treatments or procedures; they are what the table is about.
            subject_zh, subject_en = next((names for part, names in _ROW_SUBJECTS.items() if part in str(field)), ('表列組別', 'table row'))
            zh.append(f'{subject_zh}方面，{rank_zh}')
            en.append(f'By {subject_en}, {rank_en}')
    elif field == '癌症登記可分析個案與確診個案' and 'total_count' in source:
        total, analyzable, confirmed = (_number(source.get(k)) for k in ('total_count', 'analyzable_count', 'confirmed_count'))
        zh.append(f'癌症總數{total}例，可分析個案{analyzable}例，顯微鏡檢確診個案{confirmed}例')
        en.append(f'{total} total cases, {analyzable} analyzable cases, and {confirmed} microscopically confirmed cases')
        if style != 'concise' and total and analyzable:
            zh.append(f'可分析個案占總數{source.get("analyzable_percent")}；確診個案占可分析個案{source.get("confirmed_percent")}')
            en.append(f'Analyzable cases: {source.get("analyzable_percent")} of all cases; confirmed cases: {source.get("confirmed_percent")} of analyzable cases')
    elif field == '個案分類' and 'total_count' in source:
        # Case-class table: tests require every style to list all classes and
        # the matching subcategory labels, so the detail stays the same across
        # styles and only the prefix differs.
        zh.append(f'本表共{_number(source.get("total_count"))}例')
        en.append(f'This table includes {_number(source.get("total_count"))} cases')
        classes = [(str(i), _number(source.get(f'class{i}_total'))) for i in range(4)]
        classes = [(label, count) for label, count in classes if count]
        if classes:
            zh.append('個案分類：' + '、'.join(f'Class {label} {count}例' for label, count in classes))
            en.append('Case class: ' + '; '.join(f'Class {label}: {count}' for label, count in classes))
        if _number(source.get('5_5_0')):
            zh.append(f'Class 5 屍體解剖時才診斷為癌症 {_number(source["5_5_0"])}例')
            en.append(f'Class 5 cancer diagnosed at autopsy only: {_number(source["5_5_0"])} cases')
        details = [(code, labels, _number(source.get(code))) for code, labels in _CLASS_DETAILS.items()
                   if _number(source.get(code)) > 0]
        if details:
            zh.append('細分類：' + '；'.join(f'{labels[0]}（{code.replace("_", ".")}）{count}例' for code, labels, count in details))
            en.append('Subcategories: ' + '; '.join(f'{labels[1]} ({code.replace("_", ".")}): {count} cases' for code, labels, count in details))
    else:
        return None

    if style == 'formal':
        zh.insert(0, '依本表資料統計')
        en.insert(0, 'According to the displayed table')
    elif style == 'concise':
        zh.insert(0, '重點摘要')
        en.insert(0, 'Summary')
    return _pair('；'.join(zh) + '。', '. '.join(en) + '.')
