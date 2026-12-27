"""Compare the figures and rankings quoted in a narrative with the report table.

Each count, percentage and median age is tied to the label it describes ("50-54歲
最多（11例）") and compared with that label's values.  When the wording does not show
which label is meant, the figure must at least exist somewhere in the table.
"""
import re
from typing import NamedTuple

from modules.blueprint.dashboard.narrative_facts import GROUP_NAMES, NO_SURGERY, round_half_up, settled_parts
from modules.blueprint.dashboard.narrative_scope import (
    _AGE_BAND, _Chain, _FEMALE_WORDS, _LOOSE_MAXIMUM, _MALE_WORDS, _MAX_DISTANCE, _ORDINAL_BEFORE, _PAIRED,
    _POINTS_FORWARD, _RANGE, _RUNNER_UP, _SENTENCE_BREAK, _age_key, _clauses, _label_key, _link_chains,
    _may_return_to_total,
)

ROW, COLUMN, NAME, UNKNOWN = 'row', 'column', 'name', 'unknown'

_NUMBER = r'(?<![\d.,\-–~～至])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_ADJECTIVES = (r'(?:(?:total|new|newly|diagnosed|analy[sz]able|microscopically|confirmed|included|excluded|eligible|'
               r'cancer|oral|additional|male|female)\s+){0,4}')
_COUNT_UNIT = (r'(?:例(?!如)|筆|件|個(?=個案|病例)|人(?![數口次])|名(?![為稱])|位(?![數於置居])|'
               rf'{_ADJECTIVES}(?:cases?|patients?|individuals?|people|persons?)(?![A-Za-z])|'
               r'(?:were\s+|are\s+)?(?:males?|females?|men|women)(?![A-Za-z]))')
_QUANTITY = re.compile(
    rf'(?P<percent>{_NUMBER})\s*(?:%|％|percent)|(?P<count>{_NUMBER})\s*{_COUNT_UNIT}|'
    rf'(?P<age>{_NUMBER})\s*(?:歲|years?)|[（(]\s*(?:n\s*=\s*)?(?P<bracket>\d+)\s*(?=[)）,，])|'
    r'(?<![一二兩三四五六七八九十百每任單])(?P<zh>[一二兩三四五六七八九十]{1,3})例(?!如)|'
    rf'(?<![A-Za-z])(?P<en>one|two|three|four|five|six|seven|eight|nine|ten)\s+{_ADJECTIVES}(?:cases?|patients?)', re.I)
# A bare comma does not join a list: "In 2023, 127 cases" and "(88, 69.3%)" hold two separate figures.
_LISTED_BEFORE = re.compile(rf'({_NUMBER})\s*(?:、|及|與|和|,?\s*and)\s*$')
_THRESHOLD_BEFORE = re.compile(r'(?:少於|低於|不足|未達|不到|超過|逾|多於|高於|至少|(?:fewer|less|more|greater)\s+than|over|under|below|above|at\s+least)\s*$', re.I)
_DIFFERENCE = re.compile(r'[高低差大小長]|higher|lower|older|younger|differ', re.I)
_RESPECTIVELY = re.compile(rf'({_NUMBER})\s+and\s+({_NUMBER}),?\s+respectively', re.I)
_EN_NUMBERS = {word: value for value, word in enumerate(
    'one two three four five six seven eight nine ten'.split(), 1)}
_ZH_DIGITS = {char: value for value, char in enumerate('一二三四五六七八九', 1)} | {'兩': 2}

# "50-54歲最多，共11例": the figure opening a clause still belongs to the label before it.
_CONTINUES = re.compile(r'\s*(?:均|皆|各|共|計|有|為|約|占|佔|with|accounting\s+for|comprising|at|each|\s)*$', re.I)
_WHOLE_BEFORE = re.compile(r'(?:共|總計|總數|全部|全體|整體|合計|(?:out\s+)?of(?:\s+the|\s+all)?|among(?:\s+the)?|total(?:\s+of)?)'
                           r'[有為計]?\s*$', re.I)
_WHOLE_AFTER = re.compile(r'\s*(?:個案|病例)?\s*(?:中|之中|裡)')
_NEW_ITEM = re.compile(r'[、，,;；]|及|與|和|其次|另|(?<![A-Za-z])(?:and|followed|while)(?![A-Za-z])', re.I)
_FOLLOWS = re.compile(r'\s*(?:[為是屬的因]|屬於)?\s*(?:分期|期別)?\s*$')
_FOLLOWS_EN = re.compile(r'(?:(?!\band\b|\bwhile\b)[^，,:：（(）)\d]){0,30}$', re.I)
_NAMES_WHERE = re.compile(r'(?<![A-Za-z])(?:in|among|for|aged|were|was)(?![A-Za-z])', re.I)
_JOINS = re.compile(r'(?<![A-Za-z])(?:and|while|whereas)(?![A-Za-z])', re.I)
_DENOMINATOR = re.compile(r'(?:占|佔|(?<![A-Za-z])of(?:\s+all|\s+the)?)\s*$', re.I)
_SECOND = re.compile(r'其次|(?<!再)次之|居次|次多|次高|第二多|(?<![A-Za-z])(?:followed\s+by|second\s+(?:most|largest|highest))', re.I)


_STAGE_FOLLOWS = re.compile(r'\s*(?:(?:number\s+of\s+)?(?:cases|patients)\s+)?(?:(?:were|was|being)\s+)?in\s+(?:overall\s*)?stages?(?![A-Za-z])|'
                            r'\s*(?:overall\s+|single\s+)?stages?\s+(?:for|of|in|was|is|being)(?![A-Za-z])', re.I)
_COMBINED = r'\s*(?:[+＋/、]|合併|併用?|加上?)\s*'
_COMBINED_LAST = r'\s*(?:[+＋/、]|合併|併用?|加上?|以?及|與|和)\s*'
# "TURP plus hormone therapy" is another treatment than TURP; "TURP with 33 cases" is not.
_COMBINED_AFTER = (r'(?:\s*(?:[+＋/]|合併|併用?|加上?)\s*|\s+(?:plus|(?:combined\s+|together\s+)?with)\s+'
                   r'(?:surgery|radi|chemo|immuno|target|hormon|steroid))')
_NO_SURGERY = (r'無原發[^，,。；;\d]{0,6}手術|未(?:曾)?(?:接受|進行|施行|行|對|針對)[^，,。；;\d]{0,4}原發[^，,。；;\d]{0,10}(?:手術|切除)|'
               r'(?:no|without|did\s+not\s+(?:undergo|receive|have))\s+(?:any\s+)?(?:primary[- ]site\s+)?surgery(?:\s+(?:of|to|at)\s+(?:the\s+)?primary\s+site)?')
_SURGICAL = re.compile('切除|切片|手術|消融|燒灼|剝離')
_CODE = r'(?<![A-Za-z0-9])(?:(?:0|IV|I{1,3})(?:[A-E]\d?|S)?|[0-4][A-E]\d?)(?![A-Za-z0-9])'
_ZH_GROUPS = {name[1]: group for group, name in GROUP_NAMES.items()}
_GROUP_CODES = rf'(?:(?:stages?\s*)?{_CODE}\s*期?\s*(?:(?:、|以?及|與|和|,|，|and|&)\s*)*)+'
_GROUP_LIST = re.compile(
    r'(?:第(?P<zh>[零一二三四])期|(?:overall\s+)?(?:stage\s+)?(?P<roman>IV|I{1,3})\s*期?|(?:overall\s+)?(?:stage\s+)?(?P<zero>0)\s*期?)'
    rf'(?:\s+group)?\s*[（(]\s*(?:(?:包含|包括|含|including|includes|comprising)\s*(?P<list>{_GROUP_CODES})|(?P<combined>{_GROUP_CODES})(?:combined|合計)|(?P<plain>{_GROUP_CODES})(?=[)）]))'
    r'(?P<rest>[^（()）]*)[)）]', re.I)


class _Label(NamedTuple):
    start: int
    end: int
    key: tuple  # (axis, table key)


class _Quantity(NamedTuple):
    start: int
    end: int
    kind: str  # count, percent or age
    value: float
    decimals: int


class _Table:
    """One report table reduced to labelled rows, labelled columns and totals."""

    def __init__(self):
        self.rows, self.columns, self.cells = {}, {}, {}  # Totals per label, then single cells.
        self.names, self.wholes, self.ages = {}, set(), {}
        self.members = {}       # Whole stages and the columns they consist of.
        self.whole_stages = {}  # Whole stages and their number of cases.
        self.finders = []       # (axis, compiled pattern, key)
        self.age_axis = False   # Rows are age bands, recognised by value and not by wording.
        self.free_text = False  # Labels may be translated or shortened, so tie figures cautiously.
        self.check_maximum = False

    def add_words(self, axis, key, pattern, flags=re.I):
        self.finders.append((axis, re.compile(pattern, flags), key))

    def labels(self, text, quantities):
        found = []
        if self.age_axis:
            for match in _AGE_BAND.finditer(text):
                key = _age_key(match)
                found.append(_Label(match.start(), match.end(), (ROW, key) if key in self.rows else (UNKNOWN, None)))
        for axis, pattern, key in self.finders:
            found.extend(_Label(match.start(), match.end(), (axis, key)) for match in pattern.finditer(text))
        found.sort(key=lambda label: (label.start - label.end, label.start))
        kept = []
        for label in found:  # Longest first, so "手術+放療" wins over "手術".
            if not any(label.start < other.end and other.start < label.end for other in kept):
                if not any(q.start < label.end and label.start < q.start + 1 for q in quantities):
                    kept.append(label)
        return sorted(kept)

    def total(self, key):
        axis, name = key
        return {ROW: self.rows, COLUMN: self.columns, NAME: self.names}.get(axis, {}).get(name)

    def cell(self, first, second):
        if {first[0], second[0]} != {ROW, COLUMN}:
            return None
        row, column = (first, second) if first[0] == ROW else (second, first)
        return self.cells.get((row[1], column[1]))

    def percentages(self, value, others=()):
        bases = set(self.wholes) | {base for base in others if base}
        return {value / base * 100 for base in bases if base}


def _integer(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _escape(name):
    """Escape a table name; _mask() may have replaced its commas and full stops by spaces."""
    return re.sub(r'\\\.|[，,;；]', lambda match: '[，,.;； ]', re.escape(name))


def _literal(label):
    """Match a treatment or histology name that is not part of a longer combination."""
    parts = [_escape(part.strip()) for part in re.split('[+＋、]', label) if part.strip()]
    # "手術、放療及化療" may name one combination of three; "手術及化療" is usually two groups.
    last = _COMBINED_LAST if len(parts) > 2 else _COMBINED
    name = last.join([_COMBINED.join(parts[:-1]), parts[-1]]) if len(parts) > 1 else parts[0] if parts else '(?!)'
    ending = 'A-Za-z0-9' if re.search('[A-Za-z0-9]$', label.strip()) else 'A-Za-z'  # "化療5例" names 化療.
    return rf'(?<![A-Za-z0-9未無非+＋併加])(?:{name})(?![{ending}]|{_COMBINED_AFTER})'


_EN_TREATMENTS = {
    'surgery': r'surger(?:y|ies)(?:\s+alone)?', 'radiotherapy': r'radiotherapy|radiation(?:\s+therapy)?',
    'chemotherapy': 'chemotherapy', 'targeted therapy': r'targeted\s+therap(?:y|ies)', 'immunotherapy': 'immunotherapy',
    'hormone therapy': r'hormon(?:e|al)\s+therapy', 'steroid therapy': r'steroid\s+therapy'}
# Two spaces stand for a comma that _mask() removed.
_EN_JOIN = r'\s*(?:\+|/|,\s*and|,|and|with|plus|(?:combined|together)\s+with|\s{2})\s*'
_EN_ANY = r'(?:surgery|radi|chemo|immuno|target|hormon|steroid)'


def _english_treatment(name):
    """Match "surgery with chemotherapy" as one treatment and never "chemotherapy" inside it."""
    parts = [f'(?:{_EN_TREATMENTS.get(part, re.escape(part))})' for part in name.split(' + ')]
    if name == 'chemotherapy + immunotherapy':
        parts = [rf'(?:chemo-?immunotherapy|{_EN_JOIN.join(parts)})']
    elif name == 'radiotherapy + chemotherapy':
        parts = [rf'(?:chemo-?radiotherapy|chemo-?radiation(?:\s+therapy)?|{_EN_JOIN.join(parts)})']
    return (r'(?<![A-Za-z-])(?<![A-Za-z]  )(?<!with )(?<!plus )(?<!and )(?<!, )(?<!\+ )(?<!/)' + _EN_JOIN.join(parts)
            + rf'(?![A-Za-z])(?!{_EN_JOIN}{_EN_ANY})(?!\s*(?:\+|plus|with|combined\s+with)\s*(?!the\s)[A-Za-z])'
            # "Surgery and radiotherapy are tied" names two treatments.
            + (r'(?!(?<=[a-z])[^.;]{0,30}(?<![A-Za-z])(?:tied|each|both|respectively)(?![A-Za-z]))' if len(name.split(' + ')) == 2 else ''))


def _specific(name):
    """"Invasive carcinoma, NOS" is another histology than the row "Carcinoma, NOS"."""
    if not re.match('carcinoma', name, re.I):
        return ''
    return ''.join(rf'(?<!{word} )' for word in ('invasive', 'infiltrating', 'specified', 'cell', 'urothelial', 'lobular', 'ductal', 'mucinous', 'metaplastic'))


def _histology_names(label, labels):
    """Match "腺癌(原位癌)" with either kind of bracket, without brackets and as "原位腺癌"."""
    match = re.fullmatch(r'(.+?)\s*[（(]([^（()）]+)[)）]', label)
    if not match:
        return [_specific(label) + _literal(label) + r'(?![\s，,]*[（(]?\s*(?:原位|in[- ]situ))']  # Another row of the table.
    base, inner = match[1].strip(), match[2].strip()
    names = [rf'{_escape(base)}\s*[（(]\s*{_escape(inner)}\s*[)）]']
    if re.fullmatch('原位癌|in[- ]situ', inner, re.I):
        names.append(rf'{_escape(base)}[\s，,]*{_escape(inner)}')
        if base.endswith('癌'):
            names.append(f'原位{_escape(base)}|{_escape(base[:-1])}原位癌')
        elif re.search('[A-Za-z]$', base):
            names.append(rf'in[- ]situ\s+{_escape(base)}')
    if base.lower() not in labels:
        names.append(rf'{_escape(base)}(?!\s*[（(]\s*(?:原位|in[- ]situ))')
    return [_specific(base) + rf'(?<![A-Za-z0-9])(?:{name})(?![A-Za-z])' for name in names]


# "咽切除術（Pharyngectomy, NOS）> 部分咽切除術" names a subtype in translation, not the operation as a whole.
_NO_SUBTYPE = r'(?!\s*[)）]?\s*(?:>|–\s|之[^，,。；;]{0,16}[術除]))'


_EXPLANATION = re.compile(r'\s*(?:\([^()]{12,}\)|\[[^\[\]]{12,}\])\s*')


def _without_explanation(label):
    """Match "Partial colectomy [but less than hemicolectomy] segmental resection" without its remark."""
    parts = [part for part in _EXPLANATION.split(label) if part]
    return r'\s*[,，/–-]?\s*'.join(map(_escape, parts)) if ' > ' not in label and _EXPLANATION.search(label) else None


def _abbreviation(label):
    match = re.search(r'\(([A-Z]{3,6})\)\s*$', label)
    return match[1] if match else None


def row_patterns(rows):
    """Return one pattern per labelled row, covering its Chinese and English names."""
    # A heading that is a row itself, with cases of its own, does not stand for its subtypes.
    result = {}
    headings = {str(row.get('label')).strip() for row in rows if _integer(row.get('row_total')) and row.get('label')}
    endings = [str(row.get('label') or '').split(' > ')[-1].strip() for row in rows]
    known = {str(row.get(key) or '').strip().lower() for row in rows for key in ('label', 'label_en')}
    labels = [str(row.get('label') or '').strip() for row in rows]
    shortened = [_without_explanation(label) for label in labels]
    for row in sorted(rows, key=lambda item: -_integer(item.get('row_total', item.get('count')))):
        label = str(row.get('label') or '').strip()
        if not label:
            continue
        if label == NO_SURGERY[0]:
            result[label] = re.compile(_NO_SURGERY, re.I)
            continue
        names = []
        for name in dict.fromkeys((label, str(row.get('label_en') or '').strip())):
            parts = [part.strip() for part in name.split(' > ') if part.strip()]
            if len(parts) > 1:
                for variant in dict.fromkeys((tuple(parts), tuple(settled_parts(parts)))):
                    names.append(r'\s*(?:>|[,，:：–—-]|\s)\s*'.join(map(_escape, variant)))
                if parts[0] not in headings:  # The heading alone means its largest procedure.
                    headings.add(parts[0])
                    names.append(rf'(?<![A-Za-z]){_escape(parts[0])}{_NO_SUBTYPE}')
                if len(parts[-1]) > 4 and endings.count(parts[-1]) == 1:
                    names.append(rf'(?<![A-Za-z]){_escape(parts[-1])}(?![A-Za-z])')
                    short = parts[-1].split(';')[0].strip()
                    if short != parts[-1] and len(short) > 8:
                        names.append(rf'(?<![A-Za-z]){_escape(short)}(?![A-Za-z])')
            elif name != label and re.fullmatch(r'[\x20-\x7e]+', name) and not row.get('count'):
                names.append(_english_treatment(name))
            elif name:
                headings.add(name)
                # "原位腺癌" is another histology than "腺癌".
                whole = r'(?:(?<![一-鿿])|(?<=[以為是及與和的之中於較而如即係]))' if 'count' in row else ''
                if 'count' in row:
                    names.extend(whole + pattern for pattern in _histology_names(name, known))
                else:
                    names.append(_literal(name) + _NO_SUBTYPE)
                short = name.split(';')[0].strip()
                if short != name and len(short) > 8:
                    names.append(_literal(short))
        # Shorter forms count only when they cannot mean another row.
        short, abbreviation = _without_explanation(label), _abbreviation(label)
        if short and shortened.count(short) == 1:
            names.append(rf'(?<![A-Za-z/]){short}(?![A-Za-z]){_NO_SUBTYPE}')
        if abbreviation and sum(bool(re.search(rf'(?<![A-Za-z]){abbreviation}(?![A-Za-z])', other)) for other in labels) == 1:
            names.append(rf'(?<![A-Za-z]){abbreviation}(?![A-Za-z])')
        result[label] = re.compile('|'.join(names), re.I)
    return result


_FORMER_LATTER = re.compile(r'前者|後者|(?<![A-Za-z])(?:the\s+)?(?:former|latter)(?![A-Za-z])', re.I)


def _name_translations(text, patterns):
    """After "節段切除術（Partial colectomy）", let a later 節段切除術 stand for that row as well."""
    for match in list(re.finditer(r'(?<![\u4e00-\u9fff])([\u4e00-\u9fff]{3,24})[（(]([^（()）\u4e00-\u9fff]{6,})[)）]', text)):
        term = re.sub('^(?:其次為|分別為|[與和及而以為])+', '', match[1])
        if len(term) < 3 or not any(pattern.fullmatch(match[2].strip()) for pattern in patterns):
            continue
        start = text.index(match.group()) + len(match.group())
        later = re.sub(rf'(?:(?<![\u4e00-\u9fff])|(?<=[與和及而以為中])){term}(?!\s*[（(]|[\u4e00-\u9fff]{{0,4}}術|\s*[之的])',
                       lambda _, name=match[2].strip(): name, text[start:])
        text = text[:start] + later
    return text


def name_former_latter(text, rows):
    """Replace 前者／後者 by the two row names they stand for, so that their figures can be checked."""
    patterns = list(row_patterns([row for row in rows or [] if isinstance(row, dict)]).values())
    text = _name_translations(text, patterns)

    def replace(match):
        word = match.group().lower()
        first = next(item for item in _FORMER_LATTER.finditer(text) if not _new_pair(text, item.end(), match.start()))
        hits = [hit for pattern in patterns for hit in pattern.finditer(text, 0, first.start())]
        found = sorted((hit.end(), hit.group()) for hit in hits if not any(  # 化療 inside 手術、化療 is no name.
            other.start() <= hit.start() and hit.end() <= other.end() and len(other.group()) > len(hit.group()) for other in hits))
        names = []
        for _, name in reversed(found):
            if name.lower() not in map(str.lower, names):
                names.append(name)
        if len(names) < 2:
            return match.group()
        return names[1] if '前' in word or 'former' in word else names[0]

    return _FORMER_LATTER.sub(replace, text)


def _new_pair(text, start, end):
    """Tell whether a full stop separates two mentions, which then refer to different pairs."""
    return bool(re.search(r'。|(?<!\d)\.\s', text[start:end]))


def mark_stage_groups(text, groups):
    """Replace "第一期（含I、IA期）" by a mark, so that its substages are not read as claims.

    Returns the marked text and the problems found in the listed substages.
    """
    problems = []
    by_group = {item['group']: item for item in groups or []}

    def replace(match):
        group = match['roman'].upper() if match['roman'] else match['zero'] or _ZH_GROUPS.get(match['zh'])
        if group not in by_group:
            return match.group()
        listed = {code.upper() for code in re.findall(_CODE, match['list'] or match['combined'] or match['plain'], re.I)}
        members = {code.upper() for code in by_group[group]['includes']}
        if match['plain'] and (listed != members or not (len(members) > 1 or match['zh'] or match.group().lower().startswith('overall'))):
            return match.group()  # "第一期（IA期）" may point at one substage.
        if listed != members:
            problems.append(f'overall stage {group} consists of {", ".join(by_group[group]["includes"])}')
        mark = f'第{match["zh"]}期' if match['zh'] else f'overallstage{group}'
        rest = match['rest'].strip('，,、；; ')
        return f'{mark}（{rest}）' if rest else mark

    return _GROUP_LIST.sub(replace, re.sub(r'overall\s+stage\s+(0|IV|I{1,3})(?![A-Za-z0-9])(?!\s*[（(])', r'overallstage\1', text)), problems


def _build_table(field, summary, source, stage_patterns):
    kind, table = summary.get('summary_type'), _Table()
    if kind == 'gender_age_distribution':
        table.age_axis = True
        for group in summary.get('age_groups') or []:
            key = _label_key(group.get('label', ''))
            if key:
                table.rows[key] = _integer(group.get('total_count'))
                for sex in ('male', 'female'):
                    if group.get(f'{sex}_count') is not None:
                        table.cells[key, sex] = _integer(group[f'{sex}_count'])
        table.columns = {sex: _integer(summary.get(f'{sex}_count')) for sex in ('male', 'female')}
        table.wholes = {_integer(summary.get('total_count'))}
    elif kind == 'median_age':
        table.columns = {sex: _integer(summary.get(f'{sex}_count')) for sex in ('male', 'female')}
        table.wholes = {_integer(summary.get('total_count')) or sum(table.columns.values())}
        table.ages = {sex: float(summary[f'{sex}_median_age']) for sex in ('male', 'female')
                      if summary.get(f'{sex}_median_age') is not None}
    elif kind == 'histology_distribution':
        table.free_text = table.check_maximum = True
        patterns = row_patterns(summary.get('rows') or [])
        for row in summary.get('rows') or []:
            name = str(row.get('label') or '').strip()
            if name:
                table.rows[name] = _integer(row.get('count'))
                table.add_words(ROW, name, patterns[name].pattern)
        table.wholes = {_integer(summary.get('total_count'))}
    elif kind in ('stage_distribution', 'stage_treatment_distribution'):
        table.columns = {str(key): _integer(value) for key, value in (summary.get('column_totals') or {}).items()}
        for label in table.columns:
            # Short codes are case-sensitive: stage "A" is not the article "a".
            table.add_words(COLUMN, label, stage_patterns[label], re.I if len(label) > 3 else 0)
        rows = [row for row in summary.get('rows') or [] if row.get('label')]
        patterns = row_patterns(rows)
        ages = kind == 'stage_distribution' and any(_label_key(row['label']) for row in rows)
        sexes = {'男性': 'male', '女性': 'female'}
        for row in rows:
            label = str(row['label']).strip()
            key = _label_key(label) if ages else sexes.get(label, label)
            if key is None:
                continue
            table.rows[key] = _integer(row.get('row_total'))
            table.cells.update({(key, str(column)): _integer(value) for column, value in (row.get('by_column') or {}).items()})
            if not ages and label not in sexes:
                table.add_words(ROW, key, patterns[label].pattern)
                table.free_text = True
        table.age_axis = ages
        table.check_maximum = bool(rows and not ages) or kind == 'stage_treatment_distribution'
        table.wholes = {_integer(summary.get(key)) for key in ('total_count', 'included_count', 'analyzable_count')}
        for key, pattern in (('excluded_unknown', r'不明|不詳|未知|(?<![A-Za-z])unknown'), ('excluded_not_applicable', r'不適用|non?t?-?\s*applicable'),
                             ('excluded_unmapped_surgery', r'未對應|unmapped'), ('excluded_unclassified_treatment', r'未分類|(?:療程|治療)(?:方式)?(?:不詳|不明|未知)|unclassified|unknown\s+treatment')):
            if key in summary:
                table.names[key] = _integer(summary[key])
                table.add_words(NAME, key, pattern)
        if _integer(summary.get('analyzable_count')):
            table.names['analyzable'] = _integer(summary['analyzable_count'])
            table.add_words(NAME, 'analyzable', r'可分析(?:之)?(?:個案|病例|紀錄)?(?:數)?')
        for item in summary.get('stage_group_totals') or []:
            table.members[item['group']] = [str(label) for label in item['includes']]
            table.whole_stages[item['group']] = item['count']
            if len(item['includes']) > 1:
                table.names[f'overall stage {item["group"]}'] = item['count']
                table.add_words(NAME, f'overall stage {item["group"]}', rf'{item["name_zh"]}|overallstage{item["group"]}(?![A-Za-z])')
        # The exclusions concern the stage; nothing in the table has an unknown age or sex.
        table.names['unknown age or sex'] = 0
        table.add_words(NAME, 'unknown age or sex', r'(?:年齡|性別)(?:不詳|不明|未知)|unknown\s+(?:age|sex)')
    elif field == '個案分類' and 'total_count' in source:
        from modules.blueprint.dashboard.annual_narrative import _CLASS_DETAILS
        table.free_text = True
        for index in range(4):
            table.rows[f'Class {index}'] = _integer(source.get(f'class{index}_total'))
            table.add_words(ROW, f'Class {index}', rf'Class\s*{index}(?![\d.])|第\s*{index}\s*類')
        table.names['5_5_0'] = _integer(source.get('5_5_0'))
        for code in _CLASS_DETAILS:
            table.names[code] = _integer(source.get(code))
            table.add_words(NAME, code, rf'(?<![\d.]){re.escape(code.replace("_", "."))}(?![\d.])')
        table.wholes = {_integer(source.get('total_count'))}
    elif field == '癌症登記可分析個案與確診個案' and 'total_count' in source:
        total, analyzable, confirmed = (_integer(source.get(key)) for key in ('total_count', 'analyzable_count', 'confirmed_count'))
        table.free_text = True
        table.names = {'analyzable': analyzable, 'confirmed': confirmed}
        table.add_words(NAME, 'analyzable', r'可分析(?:之)?(?:個案|病例)?(?:數)?')
        table.add_words(NAME, 'confirmed', r'(?:顯微鏡檢)?確診(?:之)?(?:個案|病例)?(?:數)?')
        table.wholes = {total, analyzable}
    else:
        return None
    if set(table.columns) == {'male', 'female'} or set(table.rows) & {'male', 'female'}:
        axis = COLUMN if 'male' in table.columns else ROW
        table.add_words(axis, 'male', _MALE_WORDS)
        table.add_words(axis, 'female', _FEMALE_WORDS)
    return table


def _zh_number(text):
    tens, separator, units = text.partition('十')
    if not separator:
        return _ZH_DIGITS.get(text)
    return 10 * _ZH_DIGITS.get(tens, 1) + _ZH_DIGITS.get(units, 0)


def _quantities(text, with_ages):
    found = []

    def add(start, end, kind, digits):
        value = digits.replace(',', '')
        found.append(_Quantity(start, end, kind, float(value), len(value.partition('.')[2])))

    for match in _QUANTITY.finditer(text):
        kind, digits = match.lastgroup, match.group(match.lastgroup)
        if re.search(r'(?:[第前]|(?<![A-Za-z])class(?:es)?(?:\s+\d\s*(?:,|and|&|及|與|、))*)\s*$', text[:match.start()], re.I) or (kind == 'age' and not with_ages) or _THRESHOLD_BEFORE.search(text[:match.start()]):
            continue
        if kind in ('zh', 'en'):
            value = _zh_number(digits) if kind == 'zh' else _EN_NUMBERS[digits.lower()]
            if value is not None:
                found.append(_Quantity(match.start(), match.end(), 'count', float(value), 0))
            continue
        kind = 'count' if kind == 'bracket' else kind
        start = match.start(match.lastgroup)
        add(start, match.end(), kind, digits)
        while listed := _LISTED_BEFORE.search(text, 0, start):  # "9、8及5例" shares one unit.
            start = listed.start(1)
            if re.fullmatch(r'(?:19|20)\d\d', listed.group(1)):
                break
            add(start, listed.end(1), kind, listed.group(1))
    for match in _RESPECTIVELY.finditer(text):
        for index in (1, 2):
            if not any(q.start <= match.start(index) < q.end for q in found):
                add(match.start(index), match.end(index), 'age' if with_ages else 'count', match.group(index))
    return sorted(set(found))


def _mask(text, table):
    """Keep commas and semicolons inside names or brackets from splitting a sentence."""
    text = re.sub(r'[（(][^（()）]*[)）]', lambda match: re.sub('[；;]', ',', match.group()), text)
    for _, pattern, _ in table.finders:
        if table.free_text:
            text = pattern.sub(lambda match: re.sub('[，,.;；]', ' ', match.group()) if re.search('[A-Za-z]{4}', match.group())
                               else match.group(), text)
    return text


def _accepts(quantity, values):
    if quantity.kind == 'percent':
        values = [round_half_up(value, quantity.decimals) for value in values]
    return any(abs(quantity.value - value) <= 1e-6 for value in values)


def _table_values(table, kind):
    """Every figure of this kind that the table can support."""
    if kind == 'age':
        ages = list(table.ages.values())
        return set(ages) | ({abs(ages[0] - ages[1])} if len(ages) == 2 else set())
    totals = {*table.rows.values(), *table.columns.values(), *table.names.values(), *table.wholes}
    if kind == 'count':
        return totals | set(table.cells.values())
    result = {value for total in totals for value in table.percentages(total)}
    for (row, column), value in table.cells.items():
        result |= table.percentages(value, (table.rows.get(row), table.columns.get(column)))
    return result


def _label_values(table, key, kind, partners, only_cells):
    """Figures that may be quoted for one label, given the other labels already named."""
    if kind == 'age':
        return {table.ages[key[1]]} if key[1] in table.ages else set()
    cells = [(partner, table.cell(key, partner)) for partner in partners]
    cells = [(partner, value) for partner, value in cells if value is not None]
    total = table.total(key)
    totals = [] if total is None or (only_cells and cells) else [total]
    if kind == 'count':
        return {*totals, *(value for _, value in cells)}
    result = {value for item in totals for value in table.percentages(item)}
    for partner, value in cells:
        result |= table.percentages(value, (total, table.total(partner)))
    return result


def _describe(quantity):
    number = f'{quantity.value:.{quantity.decimals}f}'
    return {'count': f'{number} cases', 'percent': f'{number}%', 'age': f'{number} years'}[quantity.kind]


def _expected(values, kind):
    if not values or len(values) > 3:
        return ''
    suffix = {'count': '', 'percent': '%', 'age': ' years'}[kind]
    return '; the table shows ' + ' or '.join(f'{round_half_up(value):.1f}{suffix}' if kind != 'count' else str(int(value)) for value in sorted(values))


def _figure_conflicts(sentence, table, seen):
    quantities = _quantities(sentence, bool(table.ages))
    labels = table.labels(sentence, quantities)
    chains = _link_chains(labels, sentence)
    clauses = list(_clauses(sentence))
    errors = []

    def partners_of(key, position):
        return [label.key for label in labels if label.end <= position and label.key != key] + list(seen)

    def fits(quantity, label):
        previous = [other for other in labels if other.end <= label.start and {other.key[0], label.key[0]} == {ROW, COLUMN}]
        # "50-54歲以II期最多（5例）" quotes one cell unless a figure separates both labels.
        only_cells = bool(previous) and not any(previous[-1].end <= q.start < label.start for q in quantities) and any(
            offset <= previous[-1].start and label.end <= offset + len(clause) for offset, clause in clauses)
        near = [previous[-1].key] if only_cells else partners_of(label.key, max(quantity.start, label.end))
        if table.free_text and re.search('[A-Za-z]{4}', sentence) and not re.search('[\u4e00-\u9fff]{4}', sentence):
            # English text translates treatment names, so any cell of this stage may be meant.
            near += [(ROW, row) for row in table.rows]
        elif table.free_text and label.key[0] == COLUMN and _SURGICAL.search(sentence) and not any(
                other.key[0] == ROW for other in labels) and any(re.search('[A-Za-z]{5}', str(row)) for row in table.rows):
            near += [(ROW, row) for row in table.rows]  # The procedure is named only in translation.
        values = _label_values(table, label.key, quantity.kind, near, only_cells)
        # "IVA及IVB期以化療為主（8例）" adds the cells of both stages.
        joint = next((chain for chain in chains if only_cells and previous[-1] in chain.items and len(chain.items) > 1), None)
        if joint and not joint.is_range and quantity.kind != 'age':
            together = sum(table.cell(item.key, label.key) or 0 for item in joint.items)
            values |= {together} if quantity.kind == 'count' else table.percentages(together, (table.total(label.key),))
        return values

    paired = {}
    marker = _PAIRED.search(sentence)
    if marker:
        limit = marker.start() if marker.group().lower() != 'respectively' else min((q.start for q in quantities), default=0)
        named = [chain for chain in chains if chain.end <= limit and len(chain.items) > 1 and not chain.is_range]
        for kind in ('count', 'percent', 'age'):
            listed = [q for q in quantities if q.kind == kind and named and q.start >= named[-1].end]
            if named and len(listed) == len(named[-1].items):
                paired.update(zip(listed, named[-1].items))

    for quantity in quantities:
        def reject(values, name):
            errors.append(f'{_describe(quantity)} stated for {name}{_expected(values, quantity.kind)}')

        if quantity in paired:
            label = paired[quantity]
            values = fits(quantity, label)
            if values and not _accepts(quantity, values):
                reject(values, _name(label.key))
            continue
        everywhere = _table_values(table, quantity.kind)
        if not _accepts(quantity, everywhere):
            # The one sum that can be verified: bands or stages named together.
            chain = next((c for c in reversed(chains) if c.end <= quantity.start), None)
            if not (chain and quantity.kind == 'count' and _accepts(quantity, {_chain_sum(table, chain)})):
                errors.append(f'{_describe(quantity)} does not appear in the table')
            continue
        if marker:
            continue
        named = next((label for label in labels if label.start >= quantity.end), None)
        if named and named.key == (NAME, 'analyzable') and quantity.kind == 'count' and _FOLLOWS.fullmatch(
                sentence[quantity.end:named.start]):
            # "78例可分析個案" must not pass just because 78 is another total of the table.
            # "納入78例可分析個案" is right: it counts the analyzable cases that were included.
            included = re.search(r'納入(?:分析)?(?:的|者)?(?:共|計|共計)?\s*$', sentence[:quantity.start])
            allowed = {table.names['analyzable']} | (set(table.wholes) if included else set())
            if not _accepts(quantity, allowed):
                reject({table.names['analyzable']}, 'analyzable')
            continue
        if quantity.kind == 'count' and _accepts(quantity, table.wholes) and (
                _WHOLE_BEFORE.search(sentence[:quantity.start]) or _WHOLE_AFTER.match(sentence, quantity.end)):
            continue
        own = next((label for label in labels if quantity.start <= label.start and label.end <= quantity.end), None)
        if own:  # "24 female cases" names its own label.
            values = fits(quantity, own)
            if values and not _accepts(quantity, values):
                reject(values, _name(own.key))
            continue
        if quantity.kind == 'age' and len(table.ages) == 2 and _DIFFERENCE.search(sentence[:quantity.end + 10]) and (
                _accepts(quantity, {abs(table.ages['male'] - table.ages['female'])})):
            continue
        offset = max(start for start, _ in clauses if start <= quantity.start)
        # "化療（8例）及標靶（7例）": the first figure belongs to the part of the list before it.
        parts = [chain if chain.end <= quantity.start else chain._replace(items=[i for i in chain.items if i.end <= quantity.start])
                 for chain in chains if chain.end <= quantity.start or not chain.is_range]
        before = max((part for part in parts if part.items), key=lambda part: part.end, default=None)
        after = next((label for label in labels if label.start >= quantity.end), None)
        follows = False
        if after and after.key[0] != UNKNOWN:
            between = sentence[quantity.end:after.start]
            follows = bool(_FOLLOWS.fullmatch(between) or (_FOLLOWS_EN.fullmatch(between) and _NAMES_WHERE.search(between)))
        if (before is None or before.end <= offset) and follows and not (quantity.kind == 'count' and _accepts(quantity, table.wholes)):
            values = fits(quantity, after)
            if values and not _accepts(quantity, values):
                reject(values, _name(after.key))
            continue
        if before is None or before.is_range or before.items[-1].key[0] == UNKNOWN:
            continue
        gap = sentence[before.end:quantity.start]
        if before.end <= offset:
            if not _CONTINUES.match(sentence[offset:quantity.start]) or not gap[:offset - before.end].strip():
                continue
            if re.search('[A-Za-z]', sentence) and sentence[offset:quantity.start].strip() == '':
                continue
            if any(before.end <= q.start < offset and q.kind == quantity.kind for q in quantities):
                continue
        elif any(before.end <= q.start < quantity.start and q.kind == quantity.kind for q in quantities):
            continue
        if (table.free_text and _NEW_ITEM.search(gap)) or _JOINS.search(gap):
            continue
        if table.free_text and len(re.findall('[A-Za-z]{3,}|[\u4e00-\u9fff]{4}', gap)) > 2:
            continue  # The words in between probably name something the table labels differently.
        if before.items[-1].key[0] == NAME and re.match(r'\s*(?:中|之中|裡|[（(]?\s*(?:另|已)?(?:排除|扣除))', gap):
            continue  # "可分析個案中99例" counts a part of the named group.
        if quantity.kind == 'percent' and _DENOMINATOR.search(sentence[:before.start]):
            continue  # "占可分析個案95.0%" names the denominator.
        if follows and _accepts(quantity, fits(quantity, after)):
            continue
        each = re.search(r'[各均皆]', gap) or re.match(r'\s*each', sentence[quantity.end:], re.I)
        for label in before.items if each else before.items[-1:]:
            values = fits(quantity, label)
            if values and not _accepts(quantity, values):
                if quantity.kind == 'count' and len(before.items) > 1:
                    # "手術主要分佈於I期及IIA期（共5例）" adds the cells of one row.
                    others = {other.key for other in labels if other.end <= before.start and other.key[0] != label.key[0]}
                    sums = {sum(table.cell(item.key, key) or 0 for item in before.items) for key in others}
                    if _accepts(quantity, {_chain_sum(table, before)} | sums):
                        continue
                reject(values, _name(label.key))
    seen.extend(label.key for label in labels if label.key[0] in (ROW, COLUMN))
    return errors


def _chain_sum(table, chain):
    if not chain.is_range:
        return sum(table.total(item.key) or 0 for item in chain.items)
    axis, first, last = chain.items[0].key[0], chain.items[0].key[1], chain.items[-1].key[1]
    order = list(table.rows if axis == ROW else table.columns)
    if first not in order or last not in order:
        return -1
    return sum(table.total((axis, key)) for key in order[order.index(first):order.index(last) + 1])


def _name(key):
    if isinstance(key[1], tuple):
        low, high = key[1]
        return f'ages {low}-{high}' if low is not None and high is not None else f'ages {low}+' if high is None else f'ages up to {high}'
    return {'male': 'males', 'female': 'females'}.get(key[1], str(key[1]).replace('_', ' '))


def _rank_conflicts(sentence, table, maximum_tokens, minimum_tokens):
    quantities = _quantities(sentence, bool(table.ages))
    labels = [label for label in table.labels(sentence, quantities) if label.key[0] in (ROW, COLUMN, UNKNOWN)]
    chains = _link_chains(labels, sentence)
    # Bands and stages, or males and stages, are never one list.
    chains = [chain for chain in chains if len({item.key[0] for item in chain.items}) == 1]
    errors = []

    def readings(axis, position, clause_end):
        """Yield the rankings the claim may refer to: one row, one column or the totals."""
        others = [chain for chain in chains if chain.items[0].key[0] in ({ROW, COLUMN} - {axis})]
        before = [chain for chain in others if chain.end <= position]
        whole = {key: total for key, total in (table.rows if axis == ROW else table.columns).items()}
        if before and re.search(r'整體|全體|總體|overall', sentence[before[-1].end:position], re.I):
            return [whole]
        # "among males (23), whereas Stage I was the most common among females" names the sex last.
        scoped = before[-1:] + [chain for chain in others if position <= chain.start < clause_end][:1]
        result = [{key: table.cell((axis, key), item.key) or 0 for key in whole} for chain in scoped for item in chain.items]
        if not before or _may_return_to_total(sentence, before[-1].start, before[-1].end, position):
            result.append(whole)
        return result

    def whole_stages(items):
        """Read "第一期" as a whole stage even where one column makes it up, and give the table by stage."""
        if items[0].key[0] != COLUMN or not table.members:
            return {}
        group_of = {stages[0]: group for group, stages in table.members.items() if len(stages) == 1}
        zh = re.search('[\u4e00-\u9fff]', sentence)
        if any(item.key[1] not in group_of or (zh and not sentence[item.start:item.end].startswith('第')) for item in items):
            return {}
        names = {group: stage for stage, group in group_of.items()}
        return {names.get(group, group): count for group, count in table.whole_stages.items()}

    def pick_chain(start, end, clause, offset):
        inside = [chain for chain in chains if offset <= chain.start and chain.end <= offset + len(clause)]
        before = [chain for chain in inside if chain.end <= start]
        after = [chain for chain in inside if chain.start >= end]
        nearest = before[-1] if before and start - before[-1].end <= _MAX_DISTANCE else None
        if nearest and _POINTS_FORWARD.match(sentence, end) and after:
            nearest = None
        if nearest is None and after and after[0].start - end <= 2 * _MAX_DISTANCE:
            # Text between may name something the table does not know, such as a translation.
            between = sentence[end:after[0].start]
            nearest = None if table.free_text and (_NEW_ITEM.search(between) or len(between) > 12) else after[0]
        if nearest and nearest.items[0].key[0] == ROW and _STAGE_FOLLOWS.match(sentence, end):
            # "Lobectomy had the most cases in stage I" ranks the stages of that row.
            stage = next((label for label in labels if label.start >= end and label.key[0] == COLUMN), None)
            nearest = next((chain for chain in after if chain.items[0] == stage), None) or (_Chain([stage], False) if stage else None)
        return nearest

    for offset, clause in _clauses(sentence):
        end = offset + len(clause)
        for match in _SECOND.finditer(clause):
            forward = match.group().lower().startswith(('其次', 'followed'))
            position = offset + match.end()
            if match.group() in ('次多', '次高') and re.search('次之|居次|其次', sentence[:offset + match.start()]):
                continue  # Another group was called the second already; this one comes next.
            if forward:
                chain = next((c for c in chains if position <= c.start < end), None)
                if chain and (len(sentence[position:chain.start].strip()) > 8 and table.free_text
                              or any(label.key[0] == NAME and position <= label.start < chain.start for label in table.labels(sentence, quantities))):
                    chain = None  # "其次為第二期、第三期及第四期": the first name is the second-ranked one.
            elif match.group() in ('次之', '居次'):
                chain = next((c for c in reversed(chains) if offset <= c.start and c.end <= offset + match.start()), None)
            else:
                chain = pick_chain(offset + match.start(), position, clause, offset)
            if chain is None or chain.is_range or chain.items[0].key[0] == UNKNOWN or _PAIRED.search(sentence):
                continue
            axis, claimed = chain.items[0].key[0], [item.key[1] for item in chain.items]
            if not forward:
                claimed = claimed[-1:]

            def is_second(values):
                rest = {key: value for key, value in values.items() if value < max(values.values())}
                if not rest or any(key not in rest for key in claimed):
                    return False
                return max(rest.values()) == max(rest[key] for key in claimed) and all(
                    value <= min(rest[key] for key in claimed) for key, value in rest.items() if key not in claimed)

            if not any(is_second(values) for values in [*readings(axis, offset + match.start(), end), whole_stages(chain.items)] if values):
                errors.append(f'incorrect second-ranked group: {", ".join(_name((axis, key)) for key in claimed)}')

        if not table.check_maximum:
            continue
        for tokens, pick, name in ((maximum_tokens, max, 'maximum'), (minimum_tokens, min, 'minimum')):
            for match in re.finditer(tokens, clause, re.I):
                chain = pick_chain(offset + match.start(), offset + match.end(), clause, offset)
                if (chain is None or chain.is_range or chain.items[0].key[0] == UNKNOWN or _PAIRED.search(sentence)
                        or _ORDINAL_BEFORE.search(clause[:match.start()])):
                    continue
                items = chain.items[:1] if _RUNNER_UP.match(sentence, chain.end) else chain.items
                axis = items[0].key[0]
                options = readings(axis, min(items[0].start, offset + match.start()), end)
                options += [values for values in [whole_stages(items)] if values]

                def is_extreme(key, values):
                    present = [value for value in values.values() if value > 0]
                    return values[key] == pick(values.values()) or (bool(present) and values[key] == pick(present))

                def are_leading(values):
                    rest = [value for key, value in values.items() if key not in {item.key[1] for item in items}]
                    return pick is max and min(values[item.key[1]] for item in items) >= max(rest, default=0)

                if len(items) > 1 and any(are_leading(values) for values in options):
                    continue  # "Stage I (10) and Stage IV (9) were the highest" names the top two.
                wrong = [item.key for item in items if not any(is_extreme(item.key[1], values) for values in options)]
                if wrong and not (_LOOSE_MAXIMUM.search(match.group()) and len(wrong) < len(items)):
                    errors.extend(f'incorrect {name}: {_name(key)}' for key in wrong)
    return errors


def _group_rank_conflicts(sentence, table, maximum_tokens, minimum_tokens):
    """Check "以第一期為主" and "第一期個案數最多": the whole stage must be the largest one.

    A whole stage may consist of a single table column; it still competes with the sums of
    the other whole stages (第一期 19 cases is not the most when 第四期 has 26).
    """
    errors = []
    for offset, clause in _clauses(sentence):
        rows = [label.key[1] for label in table.labels(sentence[:offset + len(clause)], []) if label.key[0] == ROW]
        options = [table.whole_stages] + [
            {group: sum(table.cells.get((row, stage), 0) for stage in stages) for group, stages in table.members.items()}
            for row in rows]
        for group in table.whole_stages:
            name = rf'(?:{GROUP_NAMES[group]}|overallstage{group}(?![A-Za-z]))(?:\s*[（(][^（()）]*[)）])?'
            for tokens, pick, kind in ((maximum_tokens, max, 'maximum'), (minimum_tokens, min, 'minimum')):
                claim = (rf'以\s*{name}[^，,\d]{{0,8}}(?:{tokens})|{name}\s*(?:之|的)?(?:個案)?(?:數|占比)?(?:均|皆)?為?(?:{tokens})|'
                         rf'(?:{tokens})(?:者|的)?(?:分期|期別)?[為是]\s*{name}|overallstage{group}\s+(?:\w+\s+){{0,3}}(?:{tokens})|'
                         rf'(?:{tokens})[^.,;\d]{{0,20}}(?:was|is|were|in|for)\s+overallstage{group}(?![A-Za-z])')
                found = re.search(claim, clause, re.I)
                if not found or _ORDINAL_BEFORE.search(clause[:found.end()].replace(found.group(), '')):
                    continue
                if not any(values[group] == pick([value for value in values.values() if value] or [0]) for values in options):
                    errors.append(f'incorrect {kind}: overall stage {group}; the whole stages have '
                                  + ', '.join(f'{key} {value}' for key, value in table.whole_stages.items()))
    return errors


_BOTH_SEXES = re.compile(r'(?:兩性(?:別)?|男女(?:兩性|雙方|性)?)(?:個案)?(?:之中)?\s*(?:[均皆都同]|分別均)|'
                         r'(?<![A-Za-z])both\s+(?:sexes|genders|males\s+and\s+females|men\s+and\s+women)', re.I)
_EVERY_AGE = re.compile(r'(?:各|每個?|所有)年齡(?:組別|層別|組|層|別)?\s*[均皆都]|(?:every|each|all)\s+age\s+(?:groups?|bands?)', re.I)


def _every_row_conflicts(sentence, table, maximum_tokens, minimum_tokens):
    """"兩性別均以I期最多" must hold for males and for females, not only for the total."""
    errors = []
    labels = table.labels(sentence, _quantities(sentence, False))
    sex_axis = ROW if 'male' in table.rows else COLUMN if 'male' in table.columns else None
    for offset, clause in _clauses(sentence):
        subject = _BOTH_SEXES.search(clause)
        axis = sex_axis if subject else ROW if table.age_axis and _EVERY_AGE.search(clause) else None
        if axis is None:
            continue
        other = COLUMN if axis == ROW else ROW
        claimed = [label for label in labels if offset <= label.start and label.end <= offset + len(clause)]
        claimed = {(label.key[1],) for label in claimed if label.key[0] == other} | {
            tuple(table.members[group]) for group in table.members
            if re.search(rf'{GROUP_NAMES[group]}|overallstage{group}(?![A-Za-z])', clause)}
        if not claimed:
            continue
        whole = any(len(stages) > 1 for stages in claimed)
        for tokens, pick, kind in ((maximum_tokens, max, 'maximum'), (minimum_tokens, min, 'minimum')):
            if not re.search(tokens, clause, re.I):
                continue
            for row in table.rows if axis == ROW else table.columns:
                choices = [tuple(stages) for stages in table.members.values()] if whole else [
                    (key,) for key in (table.columns if axis == ROW else table.rows)]
                values = {stages: sum(table.cell((axis, row), (other, stage)) or 0 for stage in stages) for stages in choices}
                present = [value for value in values.values() if value]
                if not present:
                    continue
                named = [values[stages] for stages in claimed if stages in values]
                rest = [value for stages, value in values.items() if stages not in claimed and value]
                holds = named and (min(named) >= max(rest, default=0) if pick is max else max(named) <= min(rest, default=max(named)))
                if not holds:
                    errors.append(f'incorrect {kind} for {_name((axis, row))}; the claim about every group does not hold')
    return errors


_INCLUSIVE_BAND = re.compile(
    r'(?P<low>\d{1,3})\s*[-–~～至]\s*(?P<high>\d{1,3})\s*(?:'
    r'歲?\s*(?:年齡)?(?:組|層)?\s*[及含或]?(?P<zh>以下|以上)|'
    r'(?:years?\s*)?(?:age\s+groups?\s*)?(?:and|or)\s+(?P<en>below|younger|under|above|older|over))', re.I)
_NO_CASES = re.compile(r'[無沒](?:有)?(?:任何)?(?:登記|納入|確診)?(?:個案|病例|紀錄|記錄)|未(?:有|見)(?:登記|任何)?(?:個案|病例)|'
                       r'(?:均|皆|都)?為\s*0\s*例|(?<![A-Za-z])no\s+(?:registered\s+|included\s+)?cases|zero\s+cases', re.I)
_BEYOND = re.compile(r'(?:低於|小於|未滿|不到|早於|高於|大於|超過|(?<![A-Za-z])(?:below|under|above|over|beyond|before|than))\s*(?:the\s+)?(?:ages?\s+)?$', re.I)
_PART_OF_ROW = re.compile(rf'{_MALE_WORDS}|{_FEMALE_WORDS}|其餘|其他|除|期|(?<![A-Za-z])(?:stage|except|other|remaining|besides)', re.I)


def _empty_age_conflicts(sentence, table):
    """"40-44歲以下均無個案" includes the band 40-44 itself, which must then be empty too."""
    errors = []
    if not table.age_axis:
        return errors
    order = list(table.rows)
    bands = [label for label in table.labels(sentence, []) if label.key[0] == ROW]
    for offset, clause in _clauses(sentence):
        end = offset + len(clause)
        if not _NO_CASES.search(clause) or _PART_OF_ROW.search(clause):
            continue
        claimed = set()
        for match in _INCLUSIVE_BAND.finditer(clause):
            key = int(match['low']), int(match['high'])
            if key in order:
                index, word = order.index(key), (match['zh'] or match['en']).lower()
                claimed.update(order[:index + 1] if word in ('以下', 'below', 'younger', 'under') else order[index:])
        previous = None
        for band in bands:
            if not (offset <= band.start and band.end <= end) or _BEYOND.search(sentence[offset:band.start]):
                continue
            claimed.add(band.key[1])
            if previous and _RANGE.fullmatch(sentence[previous.end:band.start]):  # "19歲以下至35-39歲"
                claimed.update(order[order.index(previous.key[1]):order.index(band.key[1])])
            previous = band
        wrong = [key for key in order if key in claimed and table.rows[key]]
        if wrong:
            errors.append('not without cases: ' + ', '.join(f'{_name((ROW, key))} has {table.rows[key]}' for key in wrong))
    return errors


def number_conflicts(text, field, summary, source, stage_patterns, maximum_tokens, minimum_tokens):
    """List figures and rankings in ``text`` that the report table does not support."""
    table = _build_table(field, summary, source if isinstance(source, dict) else {}, stage_patterns)
    if table is None:
        return []
    errors, seen = [], []
    for sentence in _SENTENCE_BREAK.split(_mask(text, table)):
        if sentence.strip():
            errors.extend(_figure_conflicts(sentence, table, seen))
            errors.extend(_rank_conflicts(sentence, table, maximum_tokens, minimum_tokens))
            errors.extend(_group_rank_conflicts(sentence, table, maximum_tokens, minimum_tokens))
            errors.extend(_every_row_conflicts(sentence, table, maximum_tokens, minimum_tokens))
            errors.extend(_empty_age_conflicts(sentence, table))
    return errors
