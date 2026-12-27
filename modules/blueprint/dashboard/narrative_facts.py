"""Prepare the figures and names a narrative may use, all derived from the report table.

The model writes the sentences, but sums, leading stages and full procedure names are
worked out here so that it does not have to calculate or guess them.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

SURGERY_FIELD = '期別與手術術式'
NO_SURGERY = ('未接受原發部位手術', 'no surgery of the primary site')
GROUP_NAMES = {'0': '第零期', 'I': '第一期', 'II': '第二期', 'III': '第三期', 'IV': '第四期'}
_ARABIC = {'1': 'I', '2': 'II', '3': 'III', '4': 'IV'}
_STAGE_CODE = re.compile(r'(?:stage\s+)?(?:(0|IV|I{1,3})(?:[A-E]\d?|S)?|([0-4])[A-E]?\d?)', re.I)

# Same wording as the English treatment table (treatmentEnglish in dashboard.js).
_TREATMENTS = {
    '手術': 'surgery', '放療': 'radiotherapy', '化療': 'chemotherapy', '標靶': 'targeted therapy',
    '荷爾蒙': 'hormone therapy', '類固醇治療': 'steroid therapy', '免疫': 'immunotherapy',
    '骨髓/幹細胞移植': 'hematopoietic stem cell transplantation',
    '血液幹細胞移植': 'hematopoietic stem cell transplantation',
    '內分泌處置': 'endocrine procedure', '其他治療': 'other treatment',
    '密切觀察或不予治療': 'observation or no treatment', '待確認': 'treatment pending confirmation',
    'RFA/TAE/PEI混合治療': 'combined RFA/TAE/PEI treatment', '男性': 'males', '女性': 'females',
}

# Dictionary of body parts and operations: (English word, Chinese name).  Only the
# entries that occur in the table are sent to the model.
MEDICAL_TERMS = [
    ('wide excision', '廣泛切除術'), ('radical excision', '根治性切除術'), ('local tumor excision', '局部腫瘤切除術'),
    ('local tumor destruction', '局部腫瘤破壞術'), ('laser excision', '雷射切除術'), ('re-excision', '再次切除術'),
    ('abdominal perineal resection', '腹會陰切除術'), ('radio-frequency ablation', '射頻燒灼術'),
    ('TURP', '經尿道攝護腺切除術'),
    ('parotid', '腮腺'), ('submandibular', '顎下腺'), ('sublingual', '舌下腺'), ('facial nerve', '顏面神經'),
    ('appendi|appendectomy', '闌尾'), ('cecum|cecectomy', '盲腸'), ('sigmoid', '乙狀結腸'),
    ('proctosigmoidectomy', '直腸乙狀結腸切除術'), ('proctocolectomy', '直腸結腸切除術'),
    ('proctectomy', '直腸切除術'), ('hemicolectomy', '半結腸切除術'), ('omentectomy', '網膜切除術'),
    ('laser', '雷射'), ('electrocautery|fulguration', '電燒'), ('cryosurgery', '冷凍手術'),
    ('photodynamic', '光動力治療'), ('polypectomy', '息肉切除術'), ('excisional biopsy', '切除性切片'),
    ('mucosal resection', '內視鏡黏膜切除術'), ('submucosa', '內視鏡黏膜下剝離術'),
    ('partial mastectomy', '部分乳房切除術'), ('total .*mastectomy', '全乳房切除術'),
    ('gastrectomy', '胃切除術'), ('esophagectomy', '食道切除術'), ('lobectomy', '葉切除術'),
    ('bilobectomy', '雙肺葉切除術'), ('segmental resection|segmentectomy', '節段切除術'),
    ('wedge', '楔狀切除術'), ('pneumonectomy', '全肺切除術'), ('hepatectomy', '肝切除術'),
    ('pancreatectomy', '胰臟切除術'), ('pancreatoduodenectomy|whipple', '胰十二指腸切除術'),
    ('salpingo', '輸卵管'), ('oophorectomy', '卵巢切除術'), ('radical hysterectomy', '根除性子宮切除術'),
    ('hysterectomy', '子宮切除術'), ('debulking|cytoreductive', '腫瘤減積手術'),
    ('cystectomy', '膀胱切除術'), ('prostatectomy', '攝護腺切除術'), ('exenteration', '臟器摘除術'),
    ('laryngectomy', '喉切除術'), ('pharyngectomy', '咽切除術'), ('mandibulectomy', '下頜骨切除術'),
    ('glossectomy', '舌切除術'), ('tonsillectomy', '扁桃腺切除術'),
]


def _count(value):
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def round_half_up(value, decimals=1):
    """Round like toFixed() on the website, so that 31.25 becomes 31.3 and not 31.2."""
    return float(Decimal(value).quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP))


def share(count, total):
    """Return the percentage exactly as the report table shows it."""
    return f'{round_half_up(count / total * 100):.1f}%' if total else '0.0%'


def _without_stage_prefix(summary):
    """Name the stages as the report shows them: "Stage IB" in the raw data is displayed as IB."""
    def name(label):
        return re.sub(r'^Stage\s+(?=\S)', '', str(label).strip(), flags=re.I)

    columns = summary.get('column_totals') or {}
    if len({name(label) for label in columns}) != len(columns):
        return summary
    result = dict(summary)
    for key in ('column_totals', 'column_percentages'):
        if isinstance(result.get(key), dict):
            result[key] = {name(label): value for label, value in result[key].items()}
    if isinstance(result.get('stage_columns'), list):
        result['stage_columns'] = [name(label) for label in result['stage_columns']]
    for key in ('minimum_nonzero_stages', 'maximum_stages'):
        if isinstance(result.get(key), list):
            result[key] = [{**item, 'label': name(item.get('label'))} for item in result[key]]
    if isinstance(result.get('rows'), list):
        result['rows'] = [{**row, 'by_column': {name(label): value for label, value in row['by_column'].items()}}
                          if isinstance(row, dict) and isinstance(row.get('by_column'), dict) else row
                          for row in result['rows']]
    return result


def stage_group(label):
    """Return 0, I, II, III or IV for codes such as IA1, IIC and 3B, otherwise None."""
    match = _STAGE_CODE.fullmatch(str(label).strip())
    if not match:
        return None
    return match.group(1).upper() if match.group(1) else _ARABIC.get(match.group(2), match.group(2))


def _stage_groups(columns, total):
    """Add up the substages, or return [] when that is unsafe or adds nothing."""
    members = {}
    for label, count in columns.items():
        group = stage_group(label)
        if group is None:
            return []
        if _count(count) > 0:
            members.setdefault(group, []).append((str(label), _count(count)))
    if all(len(items) < 2 for items in members.values()):
        return []
    groups = [{'group': group, 'name_zh': GROUP_NAMES[group], 'name_en': f'overall stage {group}',
               'includes': [label for label, _ in members[group]],
               'count': sum(count for _, count in members[group])}
              for group in GROUP_NAMES if group in members]
    if sum(item['count'] for item in groups) != total:
        return []
    return [{**item, 'percentage': share(item['count'], total)} for item in groups]


def treatment_name_en(label):
    parts = [part.strip() for part in re.split('[、+＋]', str(label)) if part.strip()]
    names = [_TREATMENTS.get(part, part) for part in parts]
    return ' + '.join(names)


def _procedure_name(row, by_key):
    """Put the parent headings in front: "WITHOUT removal..." alone does not name an operation."""
    names, seen = [], set()
    while row and row.get('row_key') not in seen:
        seen.add(row.get('row_key'))
        names.insert(0, str(row.get('procedure') or '').strip())
        row = by_key.get(str(row.get('parent_row_key') or ''))
    return ' > '.join(name for name in names if name)


# A subtype with one of these words names an operation on its own ("Laser excision").
_OPERATION = re.compile(r'ectomy|excision|resection|biopsy|curett|dissection|exenteration|ablation|surgery|cautery|therapy'
                        r'|embolization|transplant|TURP|LEEP', re.I)
_NEEDS_HEADING = re.compile(r'(?:with|without|plus|any|other|combination|combined)\b', re.I)


def settled_parts(parts):
    """Drop "; unknown if hysterectomy done" from a heading whose subtype says WITH or WITHOUT hysterectomy.

    "OMENTECTOMY, NOS; partial or total" goes with it: beside the subtype it reads as a partial or total hysterectomy.
    """
    subtypes = ' '.join(parts[1:])
    if subtypes:
        parts = [re.sub(r'(?<=NOS)\s*;\s*partial or total(?![A-Za-z])', '', parts[0], flags=re.I), *parts[1:]]
    return [re.sub(r'\s*;\s*unknown if (\w+) done', lambda match: (
        '' if re.search(rf'\bwith(?:out)?\s+{match[1]}', subtypes, re.I) else match.group()), part, flags=re.I)
            for part in parts[:1]] + list(parts[1:])


def _report_name(label, repeated):
    """Write "A > B" the way a report does: B alone when it is a complete name, else A and B."""
    parts = settled_parts(label.split(' > '))
    last = parts[-1]
    if (len(parts) == 1 or repeated or not _OPERATION.search(last) or _NEEDS_HEADING.match(last)
            # "Partial gastrectomy" below "Esophagectomy WITH gastrectomy" is only a part of the operation.
            or any(re.search(r'\bwith\b', part, re.I) for part in parts[:-1])):
        name = parts[0]
        for before, part in zip(parts, parts[1:]):
            joined = ' ' if re.search(r'\bwith$', before, re.I) else ', ' if re.match(r'(?:with|without|plus)\b', part, re.I) else ' – '
            name += joined + part
        return name
    return last


def report_names(rows):
    """Map each hierarchical procedure label ("A > B") to the name used in the report text."""
    labels = [str(row.get('label') or '') for row in rows or [] if isinstance(row, dict)]
    endings = [label.split(' > ')[-1] for label in labels]
    return {label: _report_name(label, endings.count(ending) > 1)
            for label, ending in zip(labels, endings) if ' > ' in label}


def use_report_names(value, names):
    """Replace the hierarchical labels anywhere in a text, list or dictionary."""
    if isinstance(value, dict):
        return {key: use_report_names(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [use_report_names(item, names) for item in value]
    if isinstance(value, str):
        for label in sorted(names, key=len, reverse=True):
            value = value.replace(label, names[label])
    return value


def without_arrows(text, names):
    """Remove the ">" of the table hierarchy from a narrative; "> 85" and "p>0" stay as they are."""
    text = use_report_names(text, names)
    text = re.sub(r'(?<=[A-Za-z\u4e00-\u9fff.）)\]])\s*[>＞]\s*(?=[\u4e00-\u9fff])', '之', text)
    return re.sub(r'(?<=[A-Za-z\u4e00-\u9fff.）)\]])\s*[>＞]\s*(?=[A-Za-z])', ' – ', text)


_ONE_OPERATION = re.compile(r'ectomy|excision|resection|removal|surgery|procedure|curettage|debulking', re.I)
_REMARK = re.compile(r'(?:unknown|example|e\.g\.|includ|may)', re.I)


def _alternatives(rows, names):
    """Map each procedure name with a semicolon to its operations; one code covers any one of them.

    In "Debulking; ..., WITH colon resection" the operations after WITH do belong together,
    and "; unknown if hysterectomy done" or "; example: bladder" is only a remark.
    Such names are left alone.
    """
    result = {}
    for row in rows or []:
        label = str(row.get('label_en') or row.get('label') or '') if isinstance(row, dict) else ''
        name = names.get(label, label)
        if ';' not in name or re.search(r'\bwith\b', name, re.I):
            continue
        if any(_REMARK.match(part) or not _ONE_OPERATION.search(part) for part in re.split(r'\s*;\s*', name)):
            continue
        parts = []
        for part in re.split(r'\s*[;,]\s*', name):
            if parts and not _ONE_OPERATION.search(part):
                parts[-1] += f', {part}'  # The "NOS" of the operation before it.
            else:
                parts.append(part)
        if len(parts) > 1:
            result[name] = parts
    return result


def restore_alternatives(text, rows, names):
    """Undo "A with B" for the English name "A; B", so that the draft can be compared with the table."""
    for name, parts in _alternatives(rows, names).items():
        pattern = r'\s*(?:[;,/]|,?\s(?:combined\s+with|together\s+with|with|and|or|plus))\s*'.join(
            re.escape(re.sub(r',\s*NOS', '', part)) + (r'(?:,?\s*NOS)?' if 'NOS' in part else '') for part in parts)
        text = re.sub(rf'(?<![A-Za-z]){pattern}(?![A-Za-z])',
                      lambda match, name=name: name[0].lower() + name[1:] if match.group()[0].islower() else name, text, flags=re.I)
    return text


_ZH_JOIN = r'\s*(?:以?及|合併|併|與|和|或|[；;、／/])\s*'


def write_alternatives(text, language, rows, names):
    """Write the operations of one code as alternatives: "A或B（A; B）" and "A or B"."""
    for name, parts in _alternatives(rows, names).items():
        if language == 'en':
            joined = ', '.join(parts[:-1]) + ' or ' + parts[-1]
            text = re.sub(re.escape(name), lambda match, joined=joined: (
                joined[0].lower() + joined[1:] if match.group()[0].islower() else joined), text, flags=re.I)
            continue

        def alternatives(match):
            joins = list(re.finditer(rf'(?<=[術除片])(?<!原發部位手術){_ZH_JOIN}(?=[\u4e00-\u9fff])', match['zh']))
            result = match['zh']
            for index, join in reversed(list(enumerate(joins))):
                result = result[:join.start()] + ('或' if index == len(joins) - 1 else '、') + result[join.end():]
            return result + match['name']

        # "葉切除術與咽切除術（...）各3例" names two rows of the table.
        text = re.sub(rf'(?P<zh>[\u4e00-\u9fff；;、／/\s]+)(?P<name>[（(]\s*{re.escape(name)}\s*[)）])(?!\s*各)', alternatives, text, flags=re.I)
    return text


def untranslated_names(text, rows, names):
    """List procedures that a Chinese text names in English only, without a Chinese name in front."""
    outside = text
    while re.search(r'[（(][^（()）]*[)）]', outside):
        outside = re.sub(r'[（(][^（()）]*[)）]', '', outside)
    found = []
    for row in rows or []:
        label = str(row.get('label') or '') if isinstance(row, dict) else ''
        name = names.get(label, label)
        start = re.split(r'[;,(\[]| – ', name)[0].strip()
        if re.fullmatch(r'[\x20-\x7e—–]{4,}', start) and start.lower() in outside.lower():
            found.append(name)
    return found


_OPERATION_ZH = re.compile(r'[\u4e00-\u9fff／/、]*(?:切除術?|切片術?|刮除術?|電燒|電灼術?|燒灼術?|摘除術?|減積手術|移植術?)')
_ENGLISH_NAME = re.compile(r'[（(](?![^（()）]*期)[^（()）]*(?<![A-Za-z])(?![IVX]+[A-E]?\d?(?![A-Za-z]))[A-Za-z][A-Za-z-]{2,}')


def names_without_english(text):
    """List procedures that a Chinese text names in Chinese only, without the English name behind."""
    found, explained = [], []
    for sentence in re.split(r'[。；;](?![^（(]*[)）])', text):
        for match in _OPERATION_ZH.finditer(sentence):
            before = sentence[:match.start()]
            if len(re.findall(r'[（(]', before)) > len(re.findall(r'[)）]', before)):
                continue  # Part of a remark in brackets.
            # The bracket follows the name, possibly after "，未另說明" or the rest of "A或B".
            rest = re.split(r'\d+(?:\.\d+)?\s*[例%％]', sentence[match.end():])[0]
            name = re.sub(r'^(?:.*(?:術式|手術方式|手術|最多的?|次)(?:以|為)|[以為及與和或、])', '', match.group())
            if _ENGLISH_NAME.search(rest):
                explained.append(name)
            elif not any(name[-5:] in known for known in explained) and name not in found:
                found.append(name)
    return found


def heading_only_issues(text, rows):
    """Find "Local tumor excision, NOS: 1 case" when the case belongs to its subtype "Laser excision"."""
    labels = [str(row.get('label') or '') for row in rows or [] if isinstance(row, dict)]
    subtypes = {}
    for label in labels:
        parts = label.split(' > ')
        if len(parts) > 1 and parts[0] not in labels and not re.match(r'(?:with|without)\b', parts[1], re.I):
            subtypes.setdefault(parts[0], []).append(parts[-1])
    issues = []
    for sentence in re.split(r'。|(?<!\d)\.\s', text):
        for heading, names in subtypes.items():
            if heading.lower() in sentence.lower() and not any(
                    name.split(';')[0].split(' (')[0].strip().lower() in sentence.lower().replace(heading.lower(), '') for name in names):
                issues.append(f'"{heading}" is only a heading without cases of its own; name the procedure itself: {"; ".join(names)}')
    return list(dict.fromkeys(issues))


def _surgery_rows(rows, source):
    raw = source.get('surgery_rows') if isinstance(source, dict) else None
    raw = raw if isinstance(raw, list) and len(raw) == len(rows) else [{}] * len(rows)
    by_key = {str(row.get('row_key')): row for row in raw if row.get('row_key')}
    result = []
    for row, details in zip(rows, raw):
        if not _count(row.get('row_total')):
            continue
        name = _procedure_name(details, by_key) or str(row.get('label') or '')
        if re.search(r'no\s+surgery', name, re.I):
            result.append({**row, 'label': NO_SURGERY[0], 'label_en': NO_SURGERY[1]})
        else:
            result.append({**row, 'label': name, 'label_en': name})
    return result


def _leading_stages(row):
    cells = {str(stage): _count(count) for stage, count in (row.get('by_column') or {}).items()}
    top = max(cells.values(), default=0)
    return {stage: count for stage, count in cells.items() if count == top and top}


def prepare_summary(field, summary, source):
    """Return a copy of the verified summary with the derived facts added."""
    if not isinstance(summary, dict):
        return summary
    result, kind = dict(summary), summary.get('summary_type')
    if kind == 'median_age':
        # The report fixes females at 1; the second value is that constant, not a ratio.
        result.pop('female_to_male_ratio', None)
        result.pop('male_to_female_ratio', None)
        male, female = _count(summary.get('male_count')), _count(summary.get('female_count'))
        result['sex_ratio_male_to_female_1'] = f'{male / female:.2f}' if female else None
    elif kind in ('stage_distribution', 'stage_treatment_distribution'):
        result = _without_stage_prefix(result)
        total = _count(summary.get('included_count') or summary.get('total_count'))
        groups = _stage_groups(result.get('column_totals') or {}, total)
        if groups:
            result['stage_group_totals'] = groups
        rows = [row for row in result.get('rows') or [] if isinstance(row, dict)]
        if kind == 'stage_distribution' and rows:
            result['rows'] = [{**row, 'most_common_stages': _leading_stages(row)} for row in rows]
        elif rows:
            if SURGERY_FIELD in str(field):
                rows = _surgery_rows(rows, source)
            else:
                rows = [{**row, 'label_en': treatment_name_en(row.get('label', ''))} for row in rows]
            rows = [{**row, 'most_common_stages': _leading_stages(row)} for row in rows]
            result['rows'] = sorted(rows, key=lambda row: -_count(row.get('row_total')))
    return result


def table_cancer(field, source):
    """Return the Chinese and English cancer of one surgery table, or None for other tables.

    A report on "結腸、直腸及肛門癌" has separate surgery tables for each of the three.
    """
    source = source if isinstance(source, dict) else {}
    zh = str(source.get('cancer') or '').strip()
    if SURGERY_FIELD not in str(field) or not re.search('[\u4e00-\u9fff]', zh):
        return None
    if not re.search('[癌瘤病症]', zh):  # The table of 肝癌 is headed 肝.
        zh += '癌'
    return zh, str(source.get('cancer_en') or '').strip()


def wider_cancer(text, report_title, cancer):
    """Return the part of the report title that ``text`` adds to the cancer of a surgery table."""
    parts = {re.sub('癌症?$', '', part.strip()) for part in re.split(r'[（()）、及與和,，]|包?含', str(report_title))}
    for part in sorted(parts, key=len, reverse=True):
        if not part or part in cancer:
            continue
        name = re.escape(part)
        if re.search(rf'{name}(?:(?:、|以?及|與|和)[^，,。、；;]{{1,6}}){{0,3}}癌|[（(]包?含[^）)]*{name}', text):
            return part
    return ''


def topic_name(field, source):
    """Name a table for the model without the internal key ("Rectum::MAC::4")."""
    if SURGERY_FIELD not in str(field) or '|' not in str(field):
        return field
    source = source if isinstance(source, dict) else {}
    system = str(source.get('stage_system') or '')
    return f'{(table_cancer(field, source) or ("",))[0]}{f"（{system}期別）與手術術式" if system else SURGERY_FIELD}'


def terms_in(names):
    """List the dictionary entries that occur in the English names of a table."""
    text = ' '.join(names)
    return [(pattern, zh) for pattern, zh in MEDICAL_TERMS if re.search(pattern, text, re.I)]
