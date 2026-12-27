import re
import json
import logging
from modules.services.llm_service import request_llm_chat
from modules.services.db import get_conn
from modules.blueprint.dashboard.annual_narrative import (
    _CLASS_DETAILS, CLASS_NAMES, age_labels, build_annual_narrative, describe_ranking, stage_labels,
)
from modules.blueprint.dashboard.narrative_facts import (
    SURGERY_FIELD, heading_only_issues, prepare_summary, report_names, restore_alternatives, share, stage_group,
    names_without_english, table_cancer, terms_in, topic_name, untranslated_names, use_report_names, wider_cancer, without_arrows,
    write_alternatives,
)
from modules.blueprint.dashboard.narrative_meaning import meaning_conflicts, unify_terms, wording_issues
from modules.blueprint.dashboard.narrative_numbers import (
    mark_stage_groups, name_former_latter, number_conflicts, row_patterns,
)
from modules.blueprint.dashboard.narrative_ranking import absent_stage_conflicts, ranking_issues
from modules.blueprint.dashboard.narrative_scope import (
    age_group_conflicts, overall_clauses, stage_age_conflicts, stage_rows_by_age,
)

STYLE_PROMPTS = {
    "balanced": """
            Use a calm, neutral, and objective style for a general reader.
            Write one natural paragraph, normally two to three sentences: introduce the
            table's population or scope, then explain two or three meaningful findings
            or comparisons supported by its data. Cover the largest and second-largest
            groups and add one or two comparisons or notable features. Select highlights
            rather than listing every row. Use natural professional language without causal speculation.
            """,

    "formal": """
            Use a formal cancer registry annual-report style.
            The writing must be rigorous, objective, and precise, and suitable for direct
            inclusion in a cancer registry annual report or formal medical report.
            Write a more complete, structured paragraph, normally three to five sentences.
            First state the reporting period and table population; when the supplied table
            includes analyzable, excluded and included counts, distinguish them explicitly.
            Then present the principal distribution and relevant comparisons, with counts,
            percentages and their denominators when provided. Use formal, precise wording,
            without repeating every row, adding outside comparisons or inferring causes.
            """,

    "concise": """
            Use a concise and direct medical summary style.
            Write one or two short sentences with these facts only:
            - the number of cases in the table;
            - for a table with one dimension: the largest group, and either the
              second-largest or the smallest nonzero group;
            - for a table with two dimensions (stage by treatment, by surgery, by sex or
              by age): the stage with the most cases, then the largest treatment,
              procedure, sex or age group and the second-largest one.
            Give each group its count and percentage once and stop there. Leave out the
            excluded cases, the breakdown of a group into stages, denominators, other
            comparisons, background, speculation and closing remarks. Retain tied groups,
            but do not list more than three groups tied for the smallest.
            """
}

INSIGHT_LANGUAGES = ("zh-TW", "en")

# Synonym bags for overall superlative claims.  Each alternation lists the
# wordings the regex detector treats as equivalent to 最高/最低; keep in sync
# across languages so zh and en checks run symmetrically.
_HIGHEST_ZH = (r'最多|最高|最大|最常見|最普遍|最普及|居首|居冠|佔大宗|占大宗|'
               r'佔首位|占首位|佔多數|占多數|佔比最高|占比最高|人數最眾|'
               r'數量最多|為主|位居第一|排名第一')
_HIGHEST_EN = (r'most\s+common|most\s+frequent|most\s+prevalent|predominant(?!ly)|'
               r'the\s+largest|the\s+highest|the\s+most|'
               r'accounts?\s+for\s+the\s+majority|leading|ranks?\s+first|'
               r'the\s+greatest|(?<!next )(?<!second )(?<!third )(?<!second-)(?<!third-)highest\s+(?:number|count)')
_LOWEST_ZH = (r'最少|最低|最小|最罕見|最少見|最不常見|居末|佔比最低|占比最低|'
              r'人數最少|數量最少|最稀少')
_LOWEST_EN = (r'least\s+common|least\s+frequent|the\s+smallest|the\s+lowest|'
              r'the\s+fewest|the\s+least|rarest|the\s+rarest|'
              r'lowest\s+number|lowest\s+count')

# Roman-numeral stage labels also appear as "第四期", "四期" and "Stage IV".
_ROMAN_STAGE_ZH = {'0': '零', 'I': '一', 'II': '二', 'III': '三', 'IV': '四'}


# "A total of" and "a higher share" are not stage A.
_NOT_A_STAGE = (r'(?!\s+(?:total|further|single|similar|majority|minority|small|large|high|low|great|marked|notable|clear|'
                r'substantial|predominan|combined|case|combination|relative)\w*)')
_NEXT_STAGE = r'(?=\s*(?:、|以?及|與|和|至|–|-|,|and|to)\s*(?:stage\s+)?(?:IV|I{1,3}|[1-4])[A-E]?\d?(?![A-Za-z0-9.%]))'


def _stage_pattern(label, groups=(), whole=True):
    """Match a stage label plus its Chinese and English wording variants.

    ``whole=False`` leaves out 第一期 where it means the sum of a whole stage, whose rank
    is compared with the other whole stages by number_conflicts().
    """
    text = str(label).strip()
    # The lookbehind excludes "." so that the end of "40.0%" is not read as stage 0.
    aliases = [rf'(?:(?<![A-Za-z])Stages?\s*)?(?<![A-Z0-9.]){re.escape(text)}(?![A-Za-z0-9])\s*期?' if re.match('[0-9IV]', text)
               else rf'(?<![A-Za-z0-9.]){re.escape(text)}(?![A-Za-z0-9])\s*期?']
    if re.fullmatch(r'\d', text):  # A bare digit is a stage only when the wording says so.
        aliases = [rf'(?<![A-Za-z0-9.,]){text}\s*期', rf'(?<![A-Za-z])[Ss]tages?\s+{text}(?![A-Za-z0-9.])',
                   rf'(?<![A-Za-z0-9.,]){text}{_NEXT_STAGE}']
    elif re.fullmatch('[A-D]', text):
        aliases = [rf'(?<![A-Za-z0-9.])(?-i:{text})(?![A-Za-z0-9]){_NOT_A_STAGE}\s*期?']
    upper = text.upper()
    members = next((item['includes'] for item in groups or () if item['group'] == stage_group(text)), None)
    if whole and members and len(members) == 1 and upper not in _ROMAN_STAGE_ZH and members[0] == text:
        aliases.append(rf'第{_ROMAN_STAGE_ZH[stage_group(text)]}期')
    if upper in _ROMAN_STAGE_ZH:
        zh = _ROMAN_STAGE_ZH[upper]
        # With several substages, "第一期" means their sum and is checked as such.
        # The "一期" of 單一期別 or 任一期別 is no stage I.
        aliases.append(rf'(?<![第非單同任某每]){zh}期' if members and (len(members) > 1 or not whole) else rf'(?:第|(?<![非單同任某每])){zh}期')
        aliases.append(rf'Stage\s+{re.escape(upper)}(?![A-Za-z0-9])')
    return '(?:' + '|'.join(aliases) + ')'


def _clean_insight_text(value):
    text = re.sub(r'[*#`\n\t]+', '', str(value or '')).strip()
    return text.replace(r'\ge', '>=').replace(r'\le', '<=').replace(r'\neq', '!=').replace('$', '')


def _escape_invalid_json_backslashes(raw):
    return re.sub(r'\\(?!["\\\\/bfnrtu])', r'\\\\', raw)


def _parse_bilingual_insights(content):
    raw = str(content or '').strip()
    if raw.startswith('```'):
        raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw, flags=re.IGNORECASE)
    start, end = raw.find('{'), raw.rfind('}')
    if start < 0 or end <= start:
        raise ValueError('AI response does not contain bilingual JSON')
    json_text = raw[start:end + 1]
    try:
        payload = json.loads(json_text)
    except json.JSONDecodeError as exc:
        if 'Invalid \\escape' not in str(exc):
            raise
        payload = json.loads(_escape_invalid_json_backslashes(json_text))
    insights = {language: _clean_insight_text(payload.get(language)) for language in INSIGHT_LANGUAGES}
    if not all(insights.values()):
        raise ValueError('AI response is missing a Chinese or English narrative')
    return insights

_STAGE_ROW_KEYS = ("rows", "treatment_rows", "surgery_rows")
def _expand_gender_age(node):
    categories = node.get("categories")
    series_keys = [key for key in ("male", "female", "total") if isinstance(node.get(key), list)]
    if not isinstance(categories, list) or not series_keys:
        return None
    rows = []
    for index, category in enumerate(categories):
        row = {"age_group": category}
        for key in series_keys:
            values = node[key]
            row[key] = values[index] if index < len(values) else 0
        rows.append(row)
    result = {"per_age_group": rows}
    for key, value in node.items():
        if key not in {"categories", "male", "female", "total"}:
            result[key] = value
    return result


def _expand_stage_table(node):
    columns = node.get("stage_columns")
    if not isinstance(columns, list):
        return None
    rows_key = next(
        (key for key in _STAGE_ROW_KEYS
         if isinstance(node.get(key), list)
         and any(isinstance(row, dict) and isinstance(row.get("values"), list) for row in node[key])),
        None,
    )
    if rows_key is None:
        return None

    def label_by_stage(values):
        return {columns[index]: (values[index] if index < len(values) else 0) for index in range(len(columns))}

    result = dict(node)
    new_rows = []
    for row in node[rows_key]:
        if isinstance(row, dict) and isinstance(row.get("values"), list):
            new_row = {key: value for key, value in row.items() if key != "values"}
            new_row["by_stage"] = label_by_stage(row["values"])
            new_rows.append(new_row)
        else:
            new_rows.append(row)
    result[rows_key] = new_rows
    if isinstance(node.get("totals"), list):
        result["totals_by_stage"] = label_by_stage(node["totals"])
    if isinstance(node.get("percentages"), list):
        result["percentages_by_stage"] = label_by_stage(node["percentages"])
    return result


def _expand_parallel_arrays(value):
    if isinstance(value, dict):
        value = _expand_gender_age(value) or _expand_stage_table(value) or value
        return {key: _expand_parallel_arrays(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand_parallel_arrays(item) for item in value]
    return value


def _dump_chart_data(value):
    return json.dumps(_expand_parallel_arrays(value), ensure_ascii=False)


# "第二期最少，僅1例，IVA期2例": the count ends the claim, so IVA is not called the least.
_SAME_CLAIM = r'(?:(?!\d\s*(?:例|cases?)).){0,24}'


def _mentions_overall_maximum(text, label_pattern, tokens=None, known_ages=()):
    """Recognize simple overall maximum claims, excluding subgroup comparisons."""
    tokens = tokens or _HIGHEST_ZH
    for sentence in overall_clauses(text, known_ages):
        if re.search(rf'(?:{label_pattern}).{{0,24}}(?:{tokens})', sentence, re.I) or re.search(
            rf'(?:{tokens}){_SAME_CLAIM}(?:{label_pattern})', sentence, re.I
        ):
            return True
    return False


# "Stage I had the most cases and stage II the fewest" makes two separate claims.
_AND_THE_FEWEST = re.compile(
    r'\s+(?:and|while|whereas)(?=\s+(?:stages?\s+)?[0-9IV]+[A-E]?\d?(?:\s*\([^()]*\))?\s+(?:had\s+|has\s+|with\s+)?'
    r'the\s+(?:fewest|least|smallest|lowest))', re.I)


def _drop_leading_pairs(text, totals, groups):
    """Leave out "以IA及IB期為主" when these are the largest stages; it names both, not one maximum."""
    labels = {label: _stage_pattern(label, groups, whole=False) for label in totals}
    any_label = '(?:' + '|'.join(sorted(labels.values(), key=len, reverse=True)) + ')'
    joiner = r'\s*(?:[（(][^（()）]*[)）]\s*)?(?:、|以?及|與|和|,?\s*and|,)\s*'

    def replace(match):
        named = {label for label, pattern in labels.items() if re.search(pattern, match.group())}
        rest = [count for label, count in totals.items() if label not in named]
        top = max(totals.values())
        leads = any(totals[label] == top for label in named) and min(totals[label] for label in named) >= max(rest, default=0)
        return ' ' if leads else match.group()

    return re.sub(rf'{any_label}(?:{joiner}{any_label})+', replace, text) if labels else text


def _mentions_overall_minimum(text, label_pattern, tokens=None, known_ages=()):
    """Recognize simple overall minimum claims, excluding subgroup comparisons."""
    tokens = tokens or _LOWEST_ZH
    for sentence in overall_clauses(text, known_ages):
        if re.search(rf'(?:{label_pattern}).{{0,24}}(?:{tokens})', sentence, re.I) or re.search(
            rf'(?:{tokens}){_SAME_CLAIM}(?:{label_pattern})', sentence, re.I
        ):
            return True
    return False


def _annual_narrative_conflicts(insights, summary, field='', source=None, title=''):
    """Catch explicit, unambiguous high-risk claims; not a full semantic audit."""
    if not isinstance(summary, dict):
        return []
    groups = summary.get('stage_group_totals')
    originals = {language: name_former_latter(insights.get(language, ''), summary.get('rows')) for language in INSIGHT_LANGUAGES}
    originals['en'] = _AND_THE_FEWEST.sub(';', originals['en'])
    (zh, zh_problems), (en, en_problems) = (mark_stage_groups(originals[language], groups) for language in INSIGHT_LANGUAGES)
    errors = [f'zh-TW: {problem}' for problem in zh_problems] + [f'en: {problem}' for problem in en_problems]
    if summary.get('summary_type') in ('stage_distribution', 'stage_treatment_distribution'):
        errors += [f'{language}: {problem}' for language, text in (('zh-TW', zh), ('en', en)) for problem in absent_stage_conflicts(text, summary)]
    if re.search(r'發生率|发病率|發病率|incidence rate|statistically significant|no significant|顯著|显著', zh + ' ' + en, re.I):
        errors.append('unsupported incidence or statistical significance')
    if summary.get('summary_type') == 'stage_distribution':
        unknown = summary.get('excluded_unknown') or 0
        not_applicable = summary.get('excluded_not_applicable') or 0
        if re.search(r'(?:占|佔).{0,4}(?:該|各自|各)(?:性別|年齡(?:組|層)?|分期|期別).{0,20}(?:%|％|百分之)', zh):
            errors.append('unsupported subgroup percentage denominator')
        # Stay inside one phrase and do not skip digits: "不明10例，不適用0例" is not "不明0例".
        if unknown and re.search(r'(?:沒有|沒有任何|無|未有|未發生)[^，,、。；;\d]{0,15}(?:未知|不明)|(?:未知|不明)[^，,、。；;\d]{0,10}(?:皆為|為|共)?\s*0\s*(?:例|人)', zh):
            errors.append('unknown-stage exclusion contradiction')
        if not_applicable and re.search(r'(?:沒有|沒有任何|無|未有)[^，,、。；;\d]{0,12}不適用|不適用[^，,、。；;\d]{0,8}(?:為|共)?\s*0\s*(?:例|人)', zh):
            errors.append('not-applicable exclusion contradiction')
        minimum = summary.get('minimum_nonzero_stages') or []
        totals = summary.get('column_totals') or {}
        maximum = max(totals.values()) if totals else None
        minimum_count = min((item['count'] for item in minimum), default=None)
        age_rows = stage_rows_by_age(summary.get('rows'))
        zh_leading, en_leading = (_drop_leading_pairs(text, totals, groups) for text in (zh, en))
        leading_by_sex = {label for row in summary.get('rows') or [] if row.get('label') in ('男性', '女性')
                          for label in row.get('most_common_stages') or ()}
        for label, value in totals.items():
            stage_pattern = _stage_pattern(label, groups, whole=False)
            if minimum_count is not None and value > minimum_count:
                if _mentions_overall_minimum(zh, stage_pattern, _LOWEST_ZH, age_rows):
                    errors.append(f'incorrect minimum stage: {label}')
                if _mentions_overall_minimum(en, stage_pattern, _LOWEST_EN, age_rows):
                    errors.append(f'incorrect minimum stage: {label}')
            # A stage that leads among males or females is checked with its sex by number_conflicts().
            if maximum is not None and value < maximum and label not in leading_by_sex:
                if _mentions_overall_maximum(zh_leading, stage_pattern, _HIGHEST_ZH, age_rows):
                    errors.append(f'incorrect maximum stage: {label}')
                if _mentions_overall_maximum(en_leading, stage_pattern, _HIGHEST_EN, age_rows):
                    errors.append(f'incorrect maximum stage: {label}')
        if age_rows and totals:
            patterns = {label: _stage_pattern(label, groups, whole=False) for label in totals}
            for text, tokens, pick in ((zh, _HIGHEST_ZH, max), (en, _HIGHEST_EN, max),
                                       (zh, _LOWEST_ZH, min), (en, _LOWEST_EN, min)):
                errors.extend(stage_age_conflicts(text, age_rows, totals, patterns, tokens, pick))
    if summary.get('summary_type') == 'median_age':
        if re.search(r'(?:整體|整體的|全體|全部|總體|总体|overall|combined|all patients).{0,30}(?:中位數|中位年龄|median)', zh + ' ' + en, re.I):
            errors.append('overall median is not displayed in the table')
        for gender, key in (('男性', 'male_count'), ('女性', 'female_count')):
            if summary.get(key) == 0 and re.search(rf'{gender}.{{0,12}}中位數.{{0,8}}(?:為|是)\s*0\s*歲', zh):
                errors.append('median claimed as zero without cases')
    if summary.get('summary_type') == 'gender_age_distribution':
        groups = summary.get('age_groups', [])
        errors.extend(age_group_conflicts(zh, groups, _HIGHEST_ZH))
        errors.extend(age_group_conflicts(en, groups, _HIGHEST_EN))
    if summary.get('summary_type') == 'histology_distribution':
        rows = summary.get('rows') or []
        counts = []
        for row in rows:
            try:
                counts.append(int(row.get('count') or 0))
            except (TypeError, ValueError):
                counts.append(0)
        maximum = max(counts) if counts else None
        # The English names are ranked by number_conflicts(), which sees the whole clause.
        names = row_patterns([{**row, 'label_en': ''} for row in rows])
        if maximum is not None and maximum > 0:
            for row, count in zip(rows, counts):
                if count == maximum:
                    continue
                label = str(row.get('label', '')).strip()
                if not label:
                    continue
                label_pattern = names[label].pattern
                if _mentions_overall_maximum(zh, label_pattern, _HIGHEST_ZH):
                    errors.append(f'incorrect maximum histology: {label}')
                if _mentions_overall_maximum(en, label_pattern, _HIGHEST_EN):
                    errors.append(f'incorrect maximum histology: {label}')
    patterns, rows, names_en = _name_patterns(summary)
    for language, text, highest, lowest in (('zh-TW', zh, _HIGHEST_ZH, _LOWEST_ZH), ('en', en, _HIGHEST_EN, _LOWEST_EN)):
        errors.extend(f'{language}: {problem}' for problem in number_conflicts(
            text, field, summary, source, patterns, highest, lowest))
        errors.extend(f'{language}: {problem}' for problem in meaning_conflicts(
            originals[language], language, field, summary, patterns, rows, names_en, title))
    return errors


def _name_patterns(summary):
    groups = summary.get('stage_group_totals')
    rows = [row for row in summary.get('rows') or [] if isinstance(row, dict)]
    return ({str(label): _stage_pattern(label, groups) for label in summary.get('column_totals') or {}},
            row_patterns(rows), [str(row.get('label_en') or row.get('label') or '') for row in rows])


def _annual_wording_issues(insights, summary, field=''):
    """List style matters; they ask for a rewrite but never for the calculated summary."""
    if not isinstance(summary, dict):
        return []
    patterns, rows, _ = _name_patterns(summary)
    return [f'{language}: {issue}' for language in INSIGHT_LANGUAGES for issue in wording_issues(
        insights.get(language, ''), language, field, summary, patterns, rows)
        + ([f'write a Chinese name before "{name}" and put the English name in brackets' for name in untranslated_names(
            insights.get(language, ''), summary.get('rows'), report_names(summary.get('rows')))]
            + [f'write the English name from the table in brackets directly after "{name}"'
               for name in names_without_english(insights.get(language, ''))]
           if SURGERY_FIELD in str(field) and language == 'zh-TW' else [])
        + (heading_only_issues(insights.get(language, ''), summary.get('rows')) if SURGERY_FIELD in str(field) else [])
        + ranking_issues(insights.get(language, ''), field, summary, patterns, *(
            (_HIGHEST_ZH, _LOWEST_ZH) if language == 'zh-TW' else (_HIGHEST_EN, _LOWEST_EN)))]


def _annual_safe_fallback(summary, style='balanced'):
    """Describe the main findings of a table using program-supplied counts only."""
    kind = summary.get('summary_type')
    if kind == 'stage_distribution':
        total = int(summary.get('included_count') or 0)
        unknown = int(summary.get('excluded_unknown') or 0)
        not_applicable = int(summary.get('excluded_not_applicable') or 0)
        zh, en = describe_ranking([
            (*stage_labels(label, ' '), count) for label, count in (summary.get('column_totals') or {}).items()
        ], style, gap=' ', total=total)
        if style == 'concise' and zh:
            return {'zh-TW': f'重點摘要：納入期別統計 {total} 例，{zh}。',
                    'en': f'Summary: {total} cases were included; {en}.'}
        body_zh = (f'納入期別統計 {total} 例；分期不明 {unknown} 例，分期不適用 {not_applicable} 例。'
                   f'{zh or "本表無納入個案"}。')
        body_en = (f'{total} cases were included in the stage distribution; {unknown} had unknown stage and '
                   f'{not_applicable} had non-applicable stage. {_sentence(en or "no cases were included in this table")}')
        if style == 'formal':
            if zh:
                body_zh += f'百分比以納入本表之 {total} 例為分母。'
                body_en += f' Percentages are based on the {total} cases included.'
            return {'zh-TW': '依本表資料統計：' + body_zh, 'en': 'According to the displayed table: ' + body_en}
        return {'zh-TW': body_zh, 'en': body_en}
    if kind == 'median_age':
        zh_parts, en_parts = [], []
        for zh_label, en_label, count_key, median_key in [('男性', 'Male', 'male_count', 'male_median_age'), ('女性', 'Female', 'female_count', 'female_median_age')]:
            count, median = summary.get(count_key, 0), summary.get(median_key)
            zh_parts.append(f'{zh_label}{count}例，年齡中位數{str(median) + "歲" if count and median is not None else "無法計算"}')
            en_parts.append(f'{en_label}: {count} cases; median age {str(median) + " years" if count and median is not None else "not calculable"}')
        body_zh = '；'.join(zh_parts) + '。'
        body_en = '; '.join(en_parts) + '.'
        medians = [summary.get(f'{sex}_median_age') if summary.get(f'{sex}_count') else None for sex in ('male', 'female')]
        if style != 'concise' and None not in medians:
            male, female = map(float, medians)
            if male == female:
                body_zh += '兩性的年齡中位數相同。'
                body_en += ' The two medians are equal.'
            else:
                body_zh += f'{"男性" if male > female else "女性"}的年齡中位數較高，兩者相差{abs(male - female):g}歲。'
                body_en += f' The median was higher in {"males" if male > female else "females"}, a difference of {abs(male - female):g} years.'
        if style == 'formal':
            return {'zh-TW': '依本表資料統計：' + body_zh, 'en': 'According to the displayed table: ' + body_en}
        if style == 'concise':
            return {'zh-TW': '重點摘要：' + body_zh, 'en': 'Summary: ' + body_en}
        return {'zh-TW': body_zh, 'en': body_en}
    if kind == 'gender_age_distribution':
        count = summary.get('total_count', 0)
        groups = summary.get('age_groups', [])

        def ranking(count_key, detail):
            return describe_ranking([
                (*age_labels(group.get('label', ''), ' '), group.get(count_key)) for group in groups
            ], detail, gap=' ', total=count)

        zh, en = ranking('total_count', style)
        if style == 'concise' and zh:
            return {'zh-TW': f'重點摘要：共 {count} 例，{zh}。', 'en': f'Summary: {count} cases; {en}.'}
        male, female = summary.get('male_count') or 0, summary.get('female_count') or 0
        shares = [share(value, count) for value in (male, female)]
        body_zh = f'共有 {count} 例，其中男性 {male} 例（{shares[0]}）、女性 {female} 例（{shares[1]}）'
        body_en = f'{count} cases were included: {male} male ({shares[0]}) and {female} female ({shares[1]})'
        if male != female:
            body_zh += f'，{"男性" if male > female else "女性"}個案較多'
            body_en += f', with more {"males" if male > female else "females"}'
        body_zh, body_en = body_zh + '。', body_en + '.'
        if zh:
            body_zh += f'{zh}。'
            body_en += f' {_sentence(en)}'
        if style == 'formal':
            for name_zh, name_en, key in (('男性', 'males', 'male_count'), ('女性', 'females', 'female_count')):
                sex_zh, sex_en = ranking(key, 'concise')
                if sex_zh:
                    body_zh += f'{name_zh}{sex_zh}。'
                    body_en += f' Among {name_en}, {sex_en}.'
            if zh:
                body_zh += f'百分比以全體 {count} 例為分母。'
                body_en += f' Percentages are based on all {count} cases.'
            return {'zh-TW': '依本表資料統計：' + body_zh, 'en': 'According to the displayed table: ' + body_en}
        return {'zh-TW': body_zh, 'en': body_en}
    return None


def _sentence(text):
    return text[:1].upper() + text[1:] + '.'


def _add_chinese_names(text, rows, names, is_correct):
    """Put a Chinese name before each English procedure name of the calculated summary."""
    labels = {names.get(label, label) for label in (str(row.get('label') or '') for row in rows or [] if isinstance(row, dict))}
    used = sorted((name for name in labels if re.fullmatch(r'[\x20-\x7e—–]{4,}', name) and name in text), key=len, reverse=True)
    if not used:
        return text
    # A long explanation in brackets stays in the English name only.
    short = {name: re.sub(r'\s*(?:\([^()]{16,}\)|\[[^\[\]]{16,}\])', '', name) for name in used}
    try:
        content = request_llm_chat([
            {"role": "system", "content": "You translate surgical procedure names for a cancer registry. Return valid JSON only."},
            {"role": "user", "content": f"""Translate each English procedure name into Traditional Chinese as used in Taiwan.
                Return one JSON object with every English name, unchanged, as key and its Chinese
                name as value. Translate every part of the name and add nothing. A semicolon
                between two operations means 或. Use Chinese only, without English or brackets.
                Required translations (English = Chinese): {'; '.join(f'{pattern} = {name}' for pattern, name in terms_in(used)) or 'none'}
                Names: {json.dumps(list(short.values()), ensure_ascii=False)}"""},
        ], temperature=0)
        found = json.loads(content[content.index('{'):content.rindex('}') + 1])
    except Exception as e:
        logging.warning('Procedure names could not be translated: %s', e)
        return text
    chinese = {name: re.sub(r'\s+', '', str(found.get(short[name]) or '')) for name in used}
    chinese = {name: value for name, value in chinese.items() if re.fullmatch(r'[\u4e00-\u9fff／/、，－–—-]{2,80}', value)}
    if not chinese:
        return text
    result = re.sub('|'.join(map(re.escape, used)), lambda match: (
        f'{chinese[match.group()]}（{match.group()}）' if match.group() in chinese else match.group()), text)
    return result if is_correct(result) else text


def _annual_rewrite_prompt(prompt, insights, problems):
    """Ask for one corrected draft.

    The rejected draft goes into the same user message because the Azure path
    sends every message as ``input_text``, which is not valid for an assistant turn.
    """
    problem_lines = '\n'.join(f'                - {problem}' for problem in dict.fromkeys(problems))
    return f"""{prompt}

                [Rewrite Required]
                An automatic check against the supplied data rejected the draft below.
                [Rejected Draft]{json.dumps(insights, ensure_ascii=False)}
                [Detected Problems]
{problem_lines}
                Rewrite both language versions and correct every detected problem. Omit a
                statement that the supplied data cannot confirm. When a figure belongs to
                one sex only, name that sex in the same clause as the figure. Do not use
                發生率, 顯著, "incidence rate" or "significant". Keep every requirement above,
                do not mention this check, and return the same JSON format.
        """


def get_chart_insight_logic(data):
    field_key = data.get("field_key", "")
    report_title = str(data.get("report_title") or data.get("cancer") or "").strip()
    report_key = str(data.get("report_key") or "").strip()
    chart_data = data.get("data", {})
    # Each surgery table covers one cancer, which may be only a part of the report.
    surgery_cancer = table_cancer(data.get("field_key", ""), chart_data.get("display_data") if isinstance(chart_data, dict) else None)
    cancer_label = report_title
    if surgery_cancer:
        cancer_label = surgery_cancer[0] + (f' (English site name: {surgery_cancer[1]})' if surgery_cancer[1] else '')
    fields = data.get("fields", [])
    mode_ai = data.get("mode_ai", "balanced")
    insight_language = data.get("language", "zh-TW")
    if insight_language not in INSIGHT_LANGUAGES:
        insight_language = "zh-TW"
    year_start = data.get("year_start", "")
    year_end = data.get("year_end", "")
    selected_year_range = f"{year_start}-{year_end}" if year_start and year_end else year_start or year_end or "Not specified"
    definitions = []

    if fields:
        conn = None
        try:
            conn = get_conn()
            cursor = conn.cursor()
            placeholders = ','.join(['?'] * len(fields))
            query = f"""SELECT [中文欄位名稱], [define] FROM [CancerRegistry_FieldMap] WHERE [中文欄位名稱] IN ({placeholders})"""
            cursor.execute(query, fields)
            rows = cursor.fetchall()
            for row in rows:
                col_name = row[0]
                col_def = row[1]
                if col_def and str(col_def).strip():
                    definitions.append(f"- {col_name}: {str(col_def).strip()}")
        except Exception as e:
            logging.warning(f"Unable to load chart field definitions: {e}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as e:
                    logging.warning(f"Unable to close chart field definition connection: {e}")

    if definitions:
        def_section = f"[Related Field Definitions]:\n" + "\n".join(definitions)
    else:
        def_section = ""
    style_instruction = STYLE_PROMPTS.get(mode_ai, STYLE_PROMPTS["balanced"])
    verified_summary = chart_data.get("verified_summary") if isinstance(chart_data, dict) else None
    names = {}
    if isinstance(verified_summary, dict):
        verified_summary = prepare_summary(field_key, verified_summary, chart_data.get('display_data'))
        if SURGERY_FIELD in str(field_key):
            names = report_names(verified_summary.get('rows'))
        data_label = "Program-Calculated Authoritative Summary"
        prompt_data = verified_summary
        if mode_ai == 'concise':
            # The short style names single stages and leaves out exclusions, so it does not
            # receive those facts.  The checks below still use the complete summary.
            prompt_data = {key: value for key, value in verified_summary.items() if key not in (
                'stage_group_totals', 'analyzable_count') and not key.startswith('excluded_')}
        prompt_data = use_report_names(prompt_data, names)
        numeric_authority_instruction = """
            This item contains a Program-Calculated Authoritative Summary. It is the
            only authority for numeric statements. Use its totals, row counts,
            percentages, age groups, stages, and exclusions exactly as supplied.
            Do not add rows together, recompute a percentage, infer a denominator,
            or replace an authoritative total with a value calculated from another
            field. If a consistency check is false, preserve the supplied values and
            do not try to correct them yourself.
        """
    else:
        data_label = "Data Content"
        prompt_data = chart_data
        numeric_authority_instruction = """
            No program-calculated summary is available for this request. Use only
            values explicitly present in the supplied data and do not perform new
            totals or percentage calculations when a value is not provided.
        """
    if field_key == '個案分類' and isinstance(chart_data, dict):
        raw = chart_data.get('display_data')
        if isinstance(raw, dict):
            prompt_data = {
                'total_count': raw.get('total_count', 0),
                'classes': [
                    {'class': code, 'definition_zh': names[0], 'definition_en': names[1],
                     'count': raw.get(f'class{code}_total', 0), 'percentage': share(raw.get(f'class{code}_total') or 0, raw.get('total_count') or 0)}
                    for code, names in CLASS_NAMES.items()
                ],
                'class_5_autopsy_only': raw.get('5_5_0', 0),
                'subcategories': [
                    {'code': code.replace('_', '.'), 'label_zh': labels[0],
                     'label_en': labels[1], 'count': raw.get(code, 0)}
                    for code, labels in _CLASS_DETAILS.items()
                ],
            }
            data_label = 'Program-Calculated Case Classification Table'
    if field_key == '癌症登記可分析個案與確診個案' and isinstance(chart_data, dict):
        raw = chart_data.get('display_data')
        if isinstance(raw, dict) and 'total_count' in raw:
            prompt_data = {
                'total_count': raw.get('total_count', 0),
                'analyzable_count': raw.get('analyzable_count', 0),
                'analyzable_percent_of_total': raw.get('analyzable_percent'),
                'microscopically_confirmed_count': raw.get('confirmed_count', 0),
                'confirmed_percent_of_analyzable': raw.get('confirmed_percent'),
            }
            data_label = 'Program-Calculated Analyzable and Confirmed Case Table'
    treatment_instruction = ""
    if field_key == '個案分類':
        treatment_instruction = """
            Describe a class only by its supplied definition: where the cancer was diagnosed
            and where the first course of treatment was given. Class 0 is not "untreated",
            and Class 2 is not "referred". Copy the supplied percentages.
        """
    if field_key == '癌症登記可分析個案與確診個案':
        treatment_instruction = """
            Confirmed cases are 顯微鏡檢確診個案 (microscopically confirmed cases). Use
            these terms; do not call them histologically or pathologically confirmed.
            State each supplied percentage together with its denominator.
        """
    if "期別與首次療程" in field_key or "Stage and First Course Treatment" in field_key:
        treatment_instruction = """
            This is a stage-by-treatment cross-tabulation. State the denominator and any
            excluded cases when supplied. Describe only the largest treatment combinations
            and meaningful stage patterns. Do not interpret an excluded case as having no
            treatment, and do not infer treatment effectiveness.
        """
    if "期別與手術術式" in field_key:
        treatment_instruction = """
            Analyze only the supplied cancer and stage-by-surgery table. If the table
            has zero included cases, explicitly state that there are no cases available
            for this table and do not describe surgery or stage trends. Do not interpret
            excluded or unmapped cases as patients who had no surgery.
        """
    if isinstance(verified_summary, dict) and verified_summary.get('summary_type') in (
            'stage_distribution', 'stage_treatment_distribution'):
        treatment_instruction += """
            If supplied, excluded_unknown counts cases whose STAGE is unknown (分期不明), and
            excluded_not_applicable counts cases for which staging does not apply
            (分期不適用). Never describe them as unknown treatment, age or sex, and
            do not add them to another count. The excluded cases are NOT part of
            included_count: write "納入47例，另有1例分期不明未納入", never "納入47例，
            其中1例未納入".
            Compare numbers of cases with 個案數最多／個案數最少 (most／fewest cases).
            Never write 最高分期／最低分期 or highest／lowest stage, because that means
            severity. Name the stages instead of writing 早期 or 晚期.
            Say that all cases belong to one stage only when no other stage has a case;
            for example IIC belongs to stage II, not to stage I.
            most_common_stages gives the leading stage of each row. Say 兩性別均以 or "both
            sexes" only when it is the same stage in both rows.
            Before writing 其餘…均 or "all other groups", check every remaining row that has cases.
        """
        if verified_summary.get('stage_group_totals') and mode_ai != 'concise':
            treatment_instruction += """
            stage_group_totals adds up the substages of each whole stage. You may use it to
            summarise the distribution. Copy its count and percentage, and always list the
            substages: "第一期（含I、IA、IB期）共7例（87.5%）" and "overall stage I
            (including I, IA and IB)". Use 第一期 only for this sum; a single table column
            is written I期. Do not add up stages in any other way. 第一期 is the most only when
            its sum is the largest of all whole stages. A single stage and a sum are different
            levels: when you mention both, rank the whole stages first and introduce the single
            stage with 就單一期別而言 ("among individual stages").
        """
    if isinstance(verified_summary, dict) and verified_summary.get('summary_type') == 'stage_treatment_distribution':
        treatment_instruction += """
            The rows are sorted from most to fewest cases. When naming several rows, follow
            this order and never skip a larger group before a smaller one, unless you call
            the smaller one the least common. most_common_stages gives the leading stage of
            each row. Say that a row is mainly in certain stages only when they include its
            leading stage and hold more than half of its cases, and describe rows with
            different stage patterns separately. After 分別 or "respectively" list every
            item; otherwise write 包括 or "including".
        """
        if SURGERY_FIELD in str(field_key):
            terms = '; '.join(f'{pattern} = {name}' for pattern, name in terms_in(
                [use_report_names(row.get('label_en', ''), names) for row in verified_summary.get('rows') or []]))
            treatment_instruction += f"""
            In Chinese, name each procedure in Chinese followed by its English name from the
            table in brackets, for example 部分乳房切除術（Partial mastectomy, NOS）. Always put
            a Chinese name first, also in a short text; never write the English name alone. When
            there is no fixed Chinese name, translate it literally. Name exactly the
            procedure in the row: "Laser excision" must not become 局部腫瘤切除術, and a name
            such as "A – B" or "A, WITHOUT B" keeps both parts. You may leave out a long
            explanation in brackets. Never write the sign ">". English text uses English only.
            A semicolon means OR: "A; B" is one code for patients who had A or B. Write A或B in
            Chinese and copy "A; B" with its semicolon in English; the Chinese text also needs
            the English name behind it: A或B（A; B）. Never write 合併, 及, "with"
            or "and" between them, because that would say that a patient had both. A remark
            after a semicolon ("unknown if hysterectomy done", "partial or total",
            "example: ...") is not another operation; never join it with 或.
            未接受原發部位手術 / no surgery of the primary site is a fixed name; these cases
            may still have had other treatment. Do not mention autopsy.
            Required translations (English = Chinese): {terms or 'none'}
        """
    if isinstance(verified_summary, dict) and verified_summary.get('summary_type') == 'median_age':
        treatment_instruction += """
            The displayed table has male and female columns only. Do not mention an
            overall, combined, or all-patients median age, even if inferable. When a
            sex has zero cases, its displayed zero is a placeholder; say its median
            cannot be calculated and never call it zero years old.
            sex_ratio_male_to_female_1 is the number of males per female, with females
            fixed at 1. State it once, for example 性別比（男：女）為0.69：1. Never state
            a female-to-male ratio (女男比). When it is null, omit it or say that it cannot
            be calculated.
        """
    concise_reminder = '' if mode_ai != 'concise' else """14. The concise writing style limits the content: state only the facts it lists,
                    even where the topic requirements describe more."""
    prompt = f"""
                You are a professional medical and oncology data analysis expert.
                Produce matching Traditional Chinese and English narratives from the same
                cancer-registry chart data. Both versions must contain exactly the same
                facts, numbers, percentages, trends, level of certainty, and conclusions.
                [Chart Topic]{topic_name(field_key, chart_data.get('display_data') if isinstance(chart_data, dict) else None)}
                [Cancer / Report]{cancer_label or report_key or 'Not specified'}
                [Definition]{def_section}
                [Selected Year Range]{selected_year_range}
                [{data_label}]{_dump_chart_data(prompt_data)}
                [Writing Style]{style_instruction}
                [Topic Specific Requirements]{treatment_instruction}

                [Analysis Requirements]
                The content should include:
                1. The principal trends shown by the data.
                2. Important population distribution characteristics.

                Select a few meaningful findings instead of listing every table row.
                When explicitly supported by the supplied values, use natural descriptive
                comparisons such as "個案數較多", "占比較高", or "並列" and identify
                the compared groups and denominator. For an age distribution, highlight
                the largest age group or tied groups using the exact age bands supplied.
                You may introduce a supported finding with "數據顯示". Do not invent
                an age range or calculate an aggregate such as "65歲以上" unless that
                exact aggregate and its count are supplied. Do not infer cancer risk or
                population incidence from the number of cases. Avoid generic closing
                remarks that add no information, such as "可供進一步研究參考".
                When only one group has cases, just say so; do not call it both the most and
                the fewest, and do not rank groups with 0 cases. "40-44歲以下" includes the
                band 40-44 itself: to say that younger groups are empty, name the empty bands.
                When groups share the most or the fewest cases, or when you write 各1例 or
                "1 case each", name every group with that count. When you rank age bands, never
                skip a larger band before a smaller one. 半數以上, 多數 and "majority" need more
                than 50%; exactly half is 半數 or "half".

                Notes:
                1. without opening remarks or greetings.
                2. Base all conclusions strictly on the supplied data.
                3. The narrative must strictly match the displayed chart and table data.
                   Before replying, verify that every count, percentage, age group, stage,
                   treatment, and sex-specific statement is directly supported by the supplied
                   summary or display data.
                   Do not output internal field names, placeholders, or technical variable names
                   such as total_count. If a value cannot be confirmed, omit that statement.
                4. Do not infer causes that cannot be supported by the data. Do not refer to
                   epidemiology, clinicopathology or risk factors, and avoid strong wording
                   such as 絕對優勢, 絕對多數 or overwhelming.
                   In Chinese write 占, 分佈 and 例 for these words.
                5. Do not include irrelevant background information.
                6. Treat the selected year range as the scope of the analysis.
                7. Keep each language version within 130 words.
                8. When regenerating, vary sentence structure and presentation order while
                   preserving every number, percentage, trend, and conclusion supported by the data.
                9. Use Traditional Chinese for zh-TW and professional medical English for en.
                   Translate the cancer name and every treatment in the en version; it must
                   not contain a single Chinese character.
                10. Return valid JSON only, without markdown or explanatory text, using exactly:
                   {{"zh-TW":"中文分析敘述","en":"English analysis narrative"}}
                11. This is an annual analysis, not a year-to-year comparison. Describe only
                    the selected year's data (or the selected range as a whole). Do not
                    compare different years or mention changes from previous years.
                12. {numeric_authority_instruction}
                Compare counts only with counts and percentages only with percentages.
                State the precise denominator for each percentage; do not substitute a
                sex, age or stage subgroup denominator for the total. Use only supplied
                age bands; do not invent aggregates or describe cases outside their band.
                For stage minima and maxima use supplied program-calculated results,
                state whether zero categories were excluded, and retain ties. If a group
                has no age data, its median is unavailable, not zero. Distinguish unknown
                and non-applicable exclusions; do not claim zero if the count is nonzero.
                Do not infer population incidence or statistical significance without
                population denominators or statistical tests in the supplied data.
                13. [Sex category rule — STRICT]
                    The supplied data only contains counts for male (男) and female (女).
                    Treat sex analysis as a male/female-only topic by default.
                    You MUST NOT mention, list, enumerate, or reference any of the following
                    categories unless the supplied data explicitly contains a numeric field
                    for that category with a value strictly greater than zero:
                      - 雙性人 / 雙性人或其他 / intersex / other
                      - 變性人 / transgender
                      - 性別不詳 / 不詳 / unknown
                    Specifically forbidden phrases (never output these or any paraphrase):
                      "雙性人或其他、變性人及性別不詳的數據在本年度未記錄"
                      "雙性人、變性人、性別不詳未記錄"
                      "沒有雙性人／變性人／性別不詳的個案"
                      "intersex / transgender / unknown ... not recorded"
                      "no cases of intersex / transgender / unknown"
                    Do NOT state that these categories are absent, zero, not recorded,
                    未記錄, 無資料, 無個案, or any equivalent. Simply omit them entirely.
                    Write as if these categories do not exist in the dataset.
                {concise_reminder}
        """

    def clean(drafts):
        if SURGERY_FIELD not in str(field_key):
            return drafts
        rows = verified_summary.get('rows') if isinstance(verified_summary, dict) else []
        return {language: restore_alternatives(without_arrows(text, names), rows, names)
                if language == 'en' and isinstance(text, str) else without_arrows(text, names) if isinstance(text, str) else text
                for language, text in drafts.items()}

    system_message = {"role": "system", "content": "You are a professional cancer-registry data analyst. Return valid bilingual JSON only."}
    try:
        content = request_llm_chat([system_message, {"role": "user", "content": prompt}], temperature=0.2)
        insights = clean(_parse_bilingual_insights(content))
        display_data = chart_data.get('display_data') if isinstance(chart_data, dict) else None
        problems = _annual_narrative_conflicts(insights, verified_summary, field_key, display_data, report_title)
        issues = _annual_wording_issues(insights, verified_summary, field_key)
        wider = wider_cancer(insights['zh-TW'], report_title, surgery_cancer[0]) if surgery_cancer else ''
        if wider:
            issues.append(f'this table covers {surgery_cancer[0]} only; do not name {wider} as part of it')
        if problems or issues:
            logging.warning('Annual narrative rejected, requesting one rewrite: %s', ', '.join(problems + issues))
            try:
                content = request_llm_chat(
                    [system_message, {"role": "user", "content": _annual_rewrite_prompt(prompt, insights, use_report_names(problems + issues, names))}],
                    temperature=0.2,
                )
                rewritten = clean(_parse_bilingual_insights(content))
                remaining = _annual_narrative_conflicts(rewritten, verified_summary, field_key, display_data, report_title)
                if remaining and not problems:
                    # The first draft was correct and only its wording was criticised.
                    logging.warning('Annual narrative rewrite discarded: %s', ', '.join(remaining))
                else:
                    insights, problems = rewritten, remaining
            except Exception as e:
                # The calculated summary below still gives the user a usable result.
                logging.warning('Annual narrative rewrite failed: %s', e)
        if problems:
            fallback = _annual_safe_fallback(verified_summary, mode_ai)
            if fallback is None and isinstance(chart_data, dict):
                fallback = build_annual_narrative(field_key, verified_summary, chart_data.get("display_data"), mode_ai)
            if fallback is None:
                raise ValueError('分析敘述包含無法由資料支持的統計說法，請重新產生或人工核對。')
            logging.warning('Annual narrative replaced by calculated summary (%s, %s, %s): %s',
                            report_title, field_key, mode_ai, ', '.join(problems))
            insights = clean(fallback)
            if SURGERY_FIELD in str(field_key):
                known = set(_annual_narrative_conflicts(insights, verified_summary, field_key, display_data, report_title))
                insights = {**insights, 'zh-TW': _add_chinese_names(
                    insights['zh-TW'], verified_summary.get('rows'), names, lambda text: not set(_annual_narrative_conflicts(
                        {**insights, 'zh-TW': text}, verified_summary, field_key, display_data, report_title)) - known)}
        if names or SURGERY_FIELD in str(field_key):
            # Done last, because the checks above compare the names with those of the table.
            rows = verified_summary.get('rows') if isinstance(verified_summary, dict) else []
            insights = {**insights, **{language: write_alternatives(insights[language], language, rows, names)
                                       for language in INSIGHT_LANGUAGES}}
        insights = {**insights, 'zh-TW': unify_terms(insights['zh-TW'])}
        return {"success": True, "insight": insights[insight_language], "insights": insights}
    
    except Exception as e:
        logging.error(f"Error in AI analysis: {e}")
        return {"success": False, "error": str(e)}


def get_compare_insight_logic(data):
    analysis_item = str(data.get("analysis_item", "")).strip()
    comparison_direction = str(data.get("comparison_direction", "")).strip()
    selected_conditions = data.get("selected_conditions", {})
    baseline_data = data.get("baseline", {})
    comparison_data = data.get("comparison", {})
    total_difference = data.get("total_difference", {})
    verified_difference = data.get("verified_difference", {})
    mode_ai = data.get("mode_ai", "balanced")
    insight_language = data.get("language", "zh-TW")
    if insight_language not in INSIGHT_LANGUAGES:
        insight_language = "zh-TW"

    if not analysis_item or not isinstance(baseline_data, dict) or not isinstance(comparison_data, dict):
        return {"success": False, "error": "比較分析資料不完整"}

    baseline_analysis = baseline_data.get("analysis", {})
    comparison_analysis = comparison_data.get("analysis", {})
    baseline_summary = baseline_analysis.get("verified_summary") if isinstance(baseline_analysis, dict) else None
    comparison_summary = comparison_analysis.get("verified_summary") if isinstance(comparison_analysis, dict) else None
    has_verified_summaries = isinstance(baseline_summary, dict) and isinstance(comparison_summary, dict)
    if has_verified_summaries:
        # Keep the period metadata, but send only the program-calculated summary for
        # the selected comparison item. Raw display arrays remain available in the
        # stored task payload for audit/debugging and are not a second numeric source.
        baseline_prompt_data = {
            "year": baseline_data.get("year"),
            "total_count": baseline_data.get("total_count"),
            "annual_average": baseline_data.get("annual_average"),
            "yearly_counts": baseline_data.get("yearly_counts"),
            "verified_summary": baseline_summary,
        }
        comparison_prompt_data = {
            "year": comparison_data.get("year"),
            "total_count": comparison_data.get("total_count"),
            "annual_average": comparison_data.get("annual_average"),
            "yearly_counts": comparison_data.get("yearly_counts"),
            "verified_summary": comparison_summary,
        }
        numeric_authority_instruction = """
                [Program-Calculated Comparison Summary — Numeric Authority]
                The verified_summary in both periods was calculated by the application
                for the selected comparison item and is the sole numeric authority.
                Use its totals, row counts, percentages, stage columns, treatment rows,
                and exclusions exactly as supplied. Do not add rows together, recompute
                a percentage, infer a denominator, or replace a supplied total with a
                value calculated from another field. The baseline and comparison values
                already represent the intended aggregation for their own period. Use the
                supplied Calculated Differences for overall changes when applicable.
                The period-level total_count is the overall filtered case count; the
                verified_summary total_count is the denominator for the selected item
                and must not be substituted for the other one.
                If a value is zero, missing, excluded, or a consistency check is false,
                report that state without trying to correct or reinterpret it.
            """
    else:
        baseline_prompt_data = baseline_data
        comparison_prompt_data = comparison_data
        numeric_authority_instruction = """
                No program-calculated comparison summary is available for this request.
                Use only values explicitly present in the supplied period data and do not
                perform new totals or percentage calculations when a value is not provided.
            """

    style_instruction = STYLE_PROMPTS.get(mode_ai, STYLE_PROMPTS["balanced"])
    histology_no_data_instruction = ""
    if analysis_item == "組織型態":
        histology_no_data_instruction = """
                [Histology No-Data Rule]
                This rule overrides any general requirement to compare both datasets.
                Evaluate the baseline and comparison histology datasets separately. Keep a
                normal factual narrative for every side that contains valid histology data.
                For a side whose histology data is empty or has zero cases, use only that
                side's no_data_reason to explain the absence of data. If its reason is that
                the records do not meet the case-classification criteria, state that no
                eligible cases are available for that side. When only one side has data,
                describe that side's distribution but do not claim a difference, trend, or
                comparison against the side with no data. If both sides have no data, report
                their reasons only. Never generate clinical explanations or unsupported
                inferences for a side with no eligible cases.
            """
    if analysis_item == "期別與手術術式":
        histology_no_data_instruction = """
                [Surgery table no-data rule]
                Evaluate the selected surgery table separately for each period. If a
                table is missing or has zero included cases, say that no cases are
                available for that table; do not infer surgery or stage distributions.
                Do not compare a period with no table cases as though its distribution
                were meaningful. Overall cancer case totals are not surgery table totals;
                clearly distinguish them if mentioned. Do not infer why cases are absent.
            """
    prompt = f"""
                You are a professional medical and oncology data comparison expert.
                Compare the baseline and comparison cancer registry datasets below.
                [Analysis Item]{analysis_item}
                [Comparison Direction]{comparison_direction}
                [Selected Conditions]{json.dumps(selected_conditions, ensure_ascii=False)}
                [Baseline Data]{_dump_chart_data(baseline_prompt_data)}
                [Comparison Data]{_dump_chart_data(comparison_prompt_data)}
                [Calculated Differences]{_dump_chart_data(verified_difference if isinstance(verified_difference, dict) and verified_difference else total_difference)}
                [Writing Style]{style_instruction}

                [Comparison Requirements]
                1. State the principal difference between the comparison and baseline data.
                2. Describe the most important distribution or trend differences supported by both datasets.
                3. Use the baseline as the reference and keep the comparison direction consistent.
                4. Mention zero counts or missing values when they materially limit comparison.

                Notes:
                1. Reply without an opening remark or greeting.
                2. Base every conclusion strictly on the two supplied datasets.
                3. Do not infer unsupported causes or clinical outcomes.
                4. Do not confuse absolute differences with percentage differences.
                5. Keep each language version within 160 words.
                6. Return valid JSON only, without markdown or explanatory text, using exactly:
                   {{"zh-TW": "Traditional Chinese narrative", "en": "English narrative"}}
                7. {numeric_authority_instruction}
                8. [Sex category rule — STRICT]
                   Sex analysis in the supplied datasets only contains male (男) and
                   female (女) counts. You MUST NOT mention 雙性人、雙性人或其他、變性人、
                   性別不詳, intersex, transgender, other, or unknown unless BOTH datasets
                   explicitly supply a numeric field for that category and at least one
                   side's value is strictly greater than zero. Never state that these
                   categories are absent, zero, 未記錄, 無資料, 無個案, "not recorded", or
                   "no cases". Simply omit them entirely — write as if they do not exist.
                9. sex_ratio_male_to_female_1 is the number of males per female, with females fixed
                   at 1. Never state a female-to-male ratio (女男比).
                {histology_no_data_instruction}
            """

    try:
        content = request_llm_chat(
            [
                {"role": "system", "content": "You are a professional cancer registry data comparison expert. Return professional Traditional Chinese and English narratives as valid JSON."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
        )
        insights = _parse_bilingual_insights(content)
        return {"success": True, "insight": insights[insight_language], "insights": insights}
    except Exception as e:
        logging.error(f"Error in AI comparison analysis: {e}")
        return {"success": False, "error": str(e)}
