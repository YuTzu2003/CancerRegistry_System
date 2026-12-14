"""Deterministic narratives from the values already used by annual-report tables."""

# Match the labels in DashboardRenderer.renderDiagnosisClassificationTable.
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


def build_annual_narrative(field, summary, source, style='balanced'):
    """Return bilingual table-bound text, or None for an unsupported report.

    No language model is allowed to rewrite these factual sentences.  The three
    styles share the same facts but differ in verbosity: concise lists only the
    top (ties kept), balanced lists the top three, formal lists every row and
    adds exclusion / table-row detail.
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
        rows = [r for r in summary.get('rows', []) if _number(r.get('count')) > 0]
        total = _number(summary.get('total_count'))
        zh.append(f'本組織型態表共{total}例')
        en.append(f'This histology table includes {total} cases')
        shown = _select_rows(rows, 'count', style)
        if shown:
            zh.append('組織型態：' + '、'.join(f'{r.get("label")} {r.get("count")}例' for r in shown))
            en.append('Histology: ' + '; '.join(f'{r.get("label")}: {r.get("count")} cases' for r in shown))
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
            en.append(f'{unknown} cases have unknown stage; {na} have non-applicable stage')
        zh.append(f'納入本表{included}例')
        en.append(f'{included} cases were included in this table')
        if style == 'formal':
            for key, label, label_en in [('excluded_unmapped_surgery', '手術術式未對應', 'unmapped surgery'), ('excluded_unclassified_treatment', '療程未分類', 'unclassified treatment')]:
                if _number(summary.get(key)):
                    zh.append(f'{label}{_number(summary[key])}例')
                    en.append(f'{label_en}: {_number(summary[key])} cases')
        stage_rows = [{'label': str(k), 'count': _number(v)} for k, v in (summary.get('column_totals') or {}).items() if _number(v) > 0]
        shown_stages = _select_rows(stage_rows, 'count', style)
        if shown_stages:
            zh.append('期別人數：' + '、'.join(f'{s["label"]} {s["count"]}例' for s in shown_stages))
            en.append('Stage counts: ' + '; '.join(f'{s["label"]}: {s["count"]}' for s in shown_stages))
        elif not included:
            zh.append('本表無納入個案')
            en.append('No cases were included in this table')
        # Age/sex/treatment cross-tabulations: report their exact row totals;
        # do not infer new age bands, subgroup percentages, or treatment meanings.
        table_rows = [r for r in summary.get('rows', []) if r.get('label') and _number(r.get('row_total')) > 0]
        if style == 'formal' and table_rows:
            zh.append('表列組別人數：' + '、'.join(f'{r["label"]} {r["row_total"]}例' for r in table_rows))
            en.append('Table row counts: ' + '; '.join(f'{r["label"]}: {r["row_total"]}' for r in table_rows))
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
