import re
import json
import logging
from modules.services.llm_service import request_llm_chat
from modules.services.db import get_conn
from modules.blueprint.dashboard.annual_narrative import _CLASS_DETAILS, build_annual_narrative

STYLE_PROMPTS = {
    "balanced": """
            Use a calm, neutral, and objective style for a general reader.
            Write one natural paragraph, normally two to three sentences: introduce the
            table's population or scope, then explain two or three meaningful findings
            or comparisons supported by its data. Select highlights rather than listing
            every row. Use natural professional language without causal speculation.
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
            Write one or two short sentences. State the included table population and the
            most important finding only; retain all groups tied for that finding. If the
            table supplies exclusion counts, do not call the included count the total
            analyzable population. Omit secondary findings, background, speculation and
            generic closing remarks. Keep professional and objective wording.
            """
}

INSIGHT_LANGUAGES = ("zh-TW", "en")

# Synonym bags for overall superlative claims.  Each alternation lists the
# wordings the regex detector treats as equivalent to 最高/最低; keep in sync
# across languages so zh and en checks run symmetrically.
_HIGHEST_ZH = (r'最多|最高|最大|最常見|最普遍|最普及|居首|居冠|佔大宗|占大宗|'
               r'佔首位|占首位|佔多數|占多數|佔比最高|占比最高|人數最眾|'
               r'數量最多|為主|位居第一|排名第一')
_HIGHEST_EN = (r'most\s+common|most\s+frequent|most\s+prevalent|predominant|'
               r'the\s+largest|the\s+highest|the\s+most|'
               r'accounts?\s+for\s+the\s+majority|leading|ranks?\s+first|'
               r'the\s+greatest|highest\s+number|highest\s+count')
_LOWEST_ZH = (r'最少|最低|最小|最罕見|最少見|最不常見|居末|佔比最低|占比最低|'
              r'人數最少|數量最少|最稀少')
_LOWEST_EN = (r'least\s+common|least\s+frequent|the\s+smallest|the\s+lowest|'
              r'the\s+fewest|the\s+least|rarest|the\s+rarest|'
              r'lowest\s+number|lowest\s+count')

# Roman-numeral stage labels also appear as "第四期", "四期" and "Stage IV".
_ROMAN_STAGE_ZH = {'0': '零', 'I': '一', 'II': '二', 'III': '三', 'IV': '四'}


def _stage_pattern(label):
    """Match a stage label plus its Chinese and English wording variants."""
    text = str(label).strip()
    aliases = [rf'(?<![A-Za-z0-9]){re.escape(text)}(?![A-Za-z0-9])\s*期?']
    upper = text.upper()
    if upper in _ROMAN_STAGE_ZH:
        zh = _ROMAN_STAGE_ZH[upper]
        aliases.append(rf'第?{zh}期')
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


def _mentions_overall_maximum(text, label_pattern, tokens=None):
    """Recognize simple overall maximum claims, excluding subgroup comparisons."""
    tokens = tokens or _HIGHEST_ZH
    for sentence in re.split(r'[。！？；;，,.\n]', text):
        if re.search(r'男性|女性|男生|女生|該性別|各性別|male|female|men|women', sentence, re.I):
            continue
        if re.search(rf'(?:{label_pattern}).{{0,24}}(?:{tokens})', sentence, re.I) or re.search(
            rf'(?:{tokens}).{{0,24}}(?:{label_pattern})', sentence, re.I
        ):
            return True
    return False


def _mentions_overall_minimum(text, label_pattern, tokens=None):
    """Recognize simple overall minimum claims, excluding subgroup comparisons."""
    tokens = tokens or _LOWEST_ZH
    for sentence in re.split(r'[。！？；;，,.\n]', text):
        if re.search(r'男性|女性|男生|女生|該性別|各性別|male|female|men|women', sentence, re.I):
            continue
        if re.search(rf'(?:{label_pattern}).{{0,24}}(?:{tokens})', sentence, re.I) or re.search(
            rf'(?:{tokens}).{{0,24}}(?:{label_pattern})', sentence, re.I
        ):
            return True
    return False


def _annual_narrative_conflicts(insights, summary):
    """Catch explicit, unambiguous high-risk claims; not a full semantic audit."""
    if not isinstance(summary, dict):
        return []
    zh, en = insights.get('zh-TW', ''), insights.get('en', '')
    errors = []
    if re.search(r'發生率|发病率|發病率|incidence rate|statistically significant|no significant|顯著|显著', zh + ' ' + en, re.I):
        errors.append('unsupported incidence or statistical significance')
    if summary.get('summary_type') == 'stage_distribution':
        unknown = summary.get('excluded_unknown') or 0
        not_applicable = summary.get('excluded_not_applicable') or 0
        if re.search(r'(?:占|佔).{0,4}(?:該|各自|各)(?:性別|年齡(?:組|層)?|分期|期別).{0,20}(?:%|％|百分之)', zh):
            errors.append('unsupported subgroup percentage denominator')
        if unknown and re.search(r'(?:沒有|沒有任何|無|未有|未發生).{0,15}(?:未知|不明)|(?:未知|不明).{0,10}(?:皆為|為|共)?\s*0\s*(?:例|人)', zh):
            errors.append('unknown-stage exclusion contradiction')
        if not_applicable and re.search(r'(?:沒有|沒有任何|無|未有).{0,12}不適用|不適用.{0,8}(?:為|共)?\s*0\s*(?:例|人)', zh):
            errors.append('not-applicable exclusion contradiction')
        minimum = summary.get('minimum_nonzero_stages') or []
        totals = summary.get('column_totals') or {}
        maximum = max(totals.values()) if totals else None
        minimum_count = min((item['count'] for item in minimum), default=None)
        for label, value in totals.items():
            stage_pattern = _stage_pattern(label)
            if minimum_count is not None and value > minimum_count:
                if _mentions_overall_minimum(zh, stage_pattern, _LOWEST_ZH):
                    errors.append('incorrect minimum stage')
                if _mentions_overall_minimum(en, stage_pattern, _LOWEST_EN):
                    errors.append('incorrect minimum stage')
            if maximum is not None and value < maximum:
                if _mentions_overall_maximum(zh, stage_pattern, _HIGHEST_ZH):
                    errors.append('incorrect maximum stage')
                if _mentions_overall_maximum(en, stage_pattern, _HIGHEST_EN):
                    errors.append('incorrect maximum stage')
    if summary.get('summary_type') == 'median_age':
        if re.search(r'(?:整體|整體的|全體|全部|總體|总体|overall|combined|all patients).{0,30}(?:中位數|中位年龄|median)', zh + ' ' + en, re.I):
            errors.append('overall median is not displayed in the table')
        for gender, key in (('男性', 'male_count'), ('女性', 'female_count')):
            if summary.get(key) == 0 and re.search(rf'{gender}.{{0,12}}中位數.{{0,8}}(?:為|是)\s*0\s*歲', zh):
                errors.append('median claimed as zero without cases')
    if summary.get('summary_type') == 'gender_age_distribution':
        groups = summary.get('age_groups', [])
        maximum = max((group.get('total_count', 0) for group in groups), default=None)
        for group in groups:
            label = str(group.get('label', ''))
            match = re.fullmatch(r'\s*(\d+)\s*[-～~–]\s*(\d+)\s*歲?\s*', label)
            if not match:
                continue
            first, last = map(re.escape, match.groups())
            age_pattern_zh = rf'(?<!\d){first}\s*[-～~–至]\s*{last}\s*歲(?:年齡)?(?:組|層)?'
            age_pattern_en = rf'(?<!\d){first}\s*[-–]\s*{last}'
            if maximum is not None and group.get('total_count', 0) < maximum:
                if _mentions_overall_maximum(zh, age_pattern_zh, _HIGHEST_ZH):
                    errors.append('incorrect maximum age group')
                if _mentions_overall_maximum(en, age_pattern_en, _HIGHEST_EN):
                    errors.append('incorrect maximum age group')
            pattern = rf'(?<!\d){first}\s*[-～~–至]\s*{last}\s*歲(?:年齡)?(?:組|層)?\s*(?:有|為|共|：|:)\s*(\d+)\s*(?:例|人)'
            for stated in re.findall(pattern, zh):
                if int(stated) != group.get('total_count'):
                    errors.append('age-group count mismatch')
    if summary.get('summary_type') == 'histology_distribution':
        rows = summary.get('rows') or []
        counts = []
        for row in rows:
            try:
                counts.append(int(row.get('count') or 0))
            except (TypeError, ValueError):
                counts.append(0)
        maximum = max(counts) if counts else None
        if maximum is not None and maximum > 0:
            for row, count in zip(rows, counts):
                if count == maximum:
                    continue
                label = str(row.get('label', '')).strip()
                if not label:
                    continue
                label_pattern = rf'(?<![A-Za-z0-9一-鿿]){re.escape(label)}(?![A-Za-z0-9])'
                if _mentions_overall_maximum(zh, label_pattern, _HIGHEST_ZH):
                    errors.append('incorrect maximum histology')
                if _mentions_overall_maximum(en, label_pattern, _HIGHEST_EN):
                    errors.append('incorrect maximum histology')
    return errors


def _annual_safe_fallback(summary, style='balanced'):
    """Provide a concise bilingual report using program-supplied counts only.

    balanced returns the baseline wording the test-suite pins to; concise and
    formal rephrase that same data without inventing new numbers.
    """
    kind = summary.get('summary_type')
    if kind == 'stage_distribution':
        total = int(summary.get('included_count') or 0)
        unknown = int(summary.get('excluded_unknown') or 0)
        not_applicable = int(summary.get('excluded_not_applicable') or 0)
        stages = summary.get('column_totals') or {}
        sorted_stages = sorted(stages.items(), key=lambda kv: -int(kv[1] or 0))
        zh_rows = '、'.join(f'{label}：{count}例' for label, count in stages.items())
        en_rows = '; '.join(f'{label}: {count}' for label, count in stages.items())
        if style == 'concise' and sorted_stages:
            top_label, top_count = sorted_stages[0]
            top_label_count = int(top_count or 0)
            tied = [kv for kv in sorted_stages if int(kv[1] or 0) == top_label_count]
            tied_zh = '、'.join(f'{label} {count}例' for label, count in tied)
            tied_en = '; '.join(f'{label}: {count}' for label, count in tied)
            return {'zh-TW': f'重點摘要：納入期別統計 {total} 例；人數最多：{tied_zh}。',
                    'en': f'Summary: {total} cases were included; highest: {tied_en}.'}
        if style == 'formal':
            return {'zh-TW': f'依本表資料統計：納入期別統計 {total} 例；分期不明 {unknown} 例，分期不適用 {not_applicable} 例。各期人數：{zh_rows}。',
                    'en': f'According to the displayed table: {total} cases were included in the stage distribution; {unknown} had unknown stage and {not_applicable} had non-applicable stage. Counts by stage: {en_rows}.'}
        return {'zh-TW': f'納入期別統計 {total} 例；分期不明 {unknown} 例，分期不適用 {not_applicable} 例。各期人數：{zh_rows}。',
                'en': f'{total} cases were included in the stage distribution; {unknown} had unknown stage and {not_applicable} had non-applicable stage. Counts by stage: {en_rows}.'}
    if kind == 'median_age':
        zh_parts, en_parts = [], []
        for zh_label, en_label, count_key, median_key in [('男性', 'Male', 'male_count', 'male_median_age'), ('女性', 'Female', 'female_count', 'female_median_age')]:
            count, median = summary.get(count_key, 0), summary.get(median_key)
            zh_parts.append(f'{zh_label}{count}例，年齡中位數{str(median) + "歲" if count and median is not None else "無法計算"}')
            en_parts.append(f'{en_label}: {count} cases; median age {str(median) + " years" if count and median is not None else "not calculable"}')
        body_zh = '；'.join(zh_parts) + '。'
        body_en = '; '.join(en_parts) + '.'
        if style == 'formal':
            return {'zh-TW': '依本表資料統計：' + body_zh, 'en': 'According to the displayed table: ' + body_en}
        if style == 'concise':
            return {'zh-TW': '重點摘要：' + body_zh, 'en': 'Summary: ' + body_en}
        return {'zh-TW': body_zh, 'en': body_en}
    if kind == 'gender_age_distribution':
        count = summary.get('total_count', 0)
        groups = [group for group in summary.get('age_groups', []) if group.get('total_count', 0) > 0]
        sorted_groups = sorted(groups, key=lambda g: -int(g.get('total_count') or 0))
        zh = '、'.join(f'{group["label"]}：{group["total_count"]}例' for group in groups)
        en = '; '.join(f'{group["label"]}: {group["total_count"]}' for group in groups)
        if style == 'concise' and sorted_groups:
            top_count = int(sorted_groups[0].get('total_count') or 0)
            tied = [g for g in sorted_groups if int(g.get('total_count') or 0) == top_count]
            tied_zh = '、'.join(f'{g["label"]}歲 {g["total_count"]}例' for g in tied)
            tied_en = '; '.join(f'{g["label"]}: {g["total_count"]}' for g in tied)
            return {'zh-TW': f'重點摘要：共 {count} 例；人數最多年齡層：{tied_zh}。',
                    'en': f'Summary: {count} cases; most populous age group: {tied_en}.'}
        if style == 'formal':
            return {'zh-TW': f'依本表資料統計：共有 {count} 例，其中男性 {summary.get("male_count", 0)} 例、女性 {summary.get("female_count", 0)} 例。各年齡層人數：{zh}。',
                    'en': f'According to the displayed table: there were {count} cases, including {summary.get("male_count", 0)} male and {summary.get("female_count", 0)} female cases. Counts by age group: {en}.'}
        return {'zh-TW': f'共有 {count} 例，其中男性 {summary.get("male_count", 0)} 例、女性 {summary.get("female_count", 0)} 例。各年齡層人數：{zh}。',
                'en': f'There were {count} cases, including {summary.get("male_count", 0)} male and {summary.get("female_count", 0)} female cases. Counts by age group: {en}.'}
    return None


def get_chart_insight_logic(data):
    field_key = data.get("field_key", "")
    report_title = str(data.get("report_title") or data.get("cancer") or "").strip()
    report_key = str(data.get("report_key") or "").strip()
    chart_data = data.get("data", {})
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
    if isinstance(verified_summary, dict):
        data_label = "Program-Calculated Authoritative Summary"
        prompt_data = verified_summary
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
                'class_totals': {str(i): raw.get(f'class{i}_total', 0) for i in range(4)},
                'class_5_autopsy_only': raw.get('5_5_0', 0),
                'subcategories': [
                    {'code': code.replace('_', '.'), 'label_zh': labels[0],
                     'label_en': labels[1], 'count': raw.get(code, 0)}
                    for code, labels in _CLASS_DETAILS.items()
                ],
            }
            data_label = 'Program-Calculated Case Classification Table'
    treatment_instruction = ""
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
    if isinstance(verified_summary, dict) and verified_summary.get('summary_type') == 'median_age':
        treatment_instruction += """
            The displayed table has male and female columns only. Do not mention an
            overall, combined, or all-patients median age, even if inferable. When a
            sex has zero cases, its displayed zero is a placeholder; say its median
            cannot be calculated and never call it zero years old.
        """
    prompt = f"""
                You are a professional medical and oncology data analysis expert.
                Produce matching Traditional Chinese and English narratives from the same
                cancer-registry chart data. Both versions must contain exactly the same
                facts, numbers, percentages, trends, level of certainty, and conclusions.
                [Chart Topic]{field_key}
                [Cancer / Report]{report_title or report_key or 'Not specified'}
                [Definition]{def_section}
                [Selected Year Range]{selected_year_range}
                [{data_label}]{_dump_chart_data(prompt_data)}
                [Writing Style]{style_instruction}
                [Topic Specific Requirements]{treatment_instruction}

                [Analysis Requirements]
                The content should include:
                1. The principal trends shown by the data.
                2. Important population distribution characteristics.
                3. Relevant clinical, epidemiological.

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

                Notes:
                1. without opening remarks or greetings.
                2. Base all conclusions strictly on the supplied data.
                3. The narrative must strictly match the displayed chart and table data.
                   Before replying, verify that every count, percentage, age group, stage,
                   treatment, and sex-specific statement is directly supported by the supplied
                   summary or display data.
                   Do not output internal field names, placeholders, or technical variable names
                   such as total_count. If a value cannot be confirmed, omit that statement.
                4. Do not infer causes that cannot be supported by the data.
                5. Do not include irrelevant background information.
                6. Treat the selected year range as the scope of the analysis.
                7. Keep each language version within 130 words.
                8. When regenerating, vary sentence structure and presentation order while
                   preserving every number, percentage, trend, and conclusion supported by the data.
                9. Use Traditional Chinese for zh-TW and professional medical English for en.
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
        """

    try:
        content = request_llm_chat(
            [
                {"role": "system", "content": "You are a professional cancer-registry data analyst. Return valid bilingual JSON only."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.2,
        )
        insights = _parse_bilingual_insights(content)
        problems = _annual_narrative_conflicts(insights, verified_summary)
        if problems:
            fallback = _annual_safe_fallback(verified_summary, mode_ai)
            if fallback is None and isinstance(chart_data, dict):
                fallback = build_annual_narrative(field_key, verified_summary, chart_data.get("display_data"), mode_ai)
            if fallback is None:
                raise ValueError('分析敘述包含無法由資料支持的統計說法，請重新產生或人工核對。')
            logging.warning('Annual narrative replaced by calculated summary: %s', ', '.join(problems))
            insights = fallback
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
