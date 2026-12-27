"""Check what a narrative claims beyond its figures: stage scope, location, exclusions, wording.

``meaning_conflicts`` lists statements the table contradicts.  ``wording_issues`` lists
matters of style; they justify one rewrite but never a replacement by the fallback text.
"""
import re

from modules.blueprint.dashboard.narrative_facts import GROUP_NAMES, SURGERY_FIELD, _count, stage_group

_ZH_GROUP = {name[1]: group for group, name in GROUP_NAMES.items()}
_BRACKETS = re.compile(r'[（(][^（()）]*[)）]')
_ALL_ZH = re.compile(r'(?:全部|所有|全數|全體)(?!可分析)[^，,。；;]{0,16}?(?:屬於?|[均皆都]為|集中[於在]|落[於在])(?P<claim>[^，,。；;]*)')
_ALL_EN = re.compile(r'(?<![A-Za-z])all\s+(?:(?:the|these|of|\d+|included|registered|recorded|reported|analy[sz]ed|analy[sz]able|cancer|\w+oma)\s+){0,5}?(?:cases|patients|tumou?rs)\s+(?:\w+\s+){0,3}?'
                     r'(?:were|are|fell|belong\w*|had)(?P<claim>[^.;,]*)', re.I)
_MAINLY_ZH = re.compile(r'(?:主要|多|大多|多數|大多數)(?:分[布佈]|集中|見|落|對應|屬|出現)[於在為]?|集中[於在]')
_MAINLY_EN = re.compile(r'(?:mainly|mostly|primarily|predominantly|largely)\s+(?:\w+\s+){0,2}?(?:in|to|among)|concentrated\s+in', re.I)
_HIGHEST_STAGE_ZH = re.compile(r'(?<!數)(?<!比)(?<!例)(?<!率)(?<!數為)(?:最高|最低)(?:的|之)?(?:非零)?(?:的|之)?(?:分期|期別)')
_HIGHEST_STAGE_EN = re.compile(r'(?<![A-Za-z])(?:highest|lowest)\s+(?:(?:overall|non-?zero|recorded|observed)\s+)?'
                               r'(?:AJCC\s+|FIGO\s+)?(?:stages?|staging)(?!\s+(?:count|number|proportion|share|percentage))(?![A-Za-z-])', re.I)
_OF_WHICH_ZH = re.compile(r'(\d+)\s*例[^。；;\d]{0,30}其中[^。；;\d]{0,6}(\d+)\s*例[^。；;\d]{0,24}?(?:不明|不適用|不詳|未納入|未列入|排除)')
_OF_WHICH_EN = re.compile(r'(\d+)\s+(?:[A-Za-z-]+\s+){0,6}?cases[^.;\d]{0,40}?(?:of\s+which|of\s+whom|including|among\s+(?:them|which))\s+'
                          r'(\d+|one|two|three)[^.;\d]{0,40}?(?:unknown|not\s+applicable|non-?applicable|excluded|not\s+included)', re.I)
# "Among 25 included cases, 21 cases with unknown stage were excluded" reads as 21 of the 25.
_AMONG_EN = re.compile(r'(?:^|[.;,:]\s*)(?:among|of|from)\s+(?:the\s+)?(\d+)\s+(?:[A-Za-z-]+\s+){0,4}?cases(?![A-Za-z])[^.;]{0,160}?'
                       r'(?<![\d.–-])(?:\d+|one|two|three)\s+(?!(?:additional|other|further|more)(?![A-Za-z]))[^.;\d]{0,60}?'
                       r'(?:unknown|not\s+applicable|non-?applicable|did\s+not\s+apply|excluded)', re.I)
_AMONG_ZH = re.compile(r'(\d+)\s*例(?:[^，,。；;\d]{0,8})中[^。；;]{0,40}?(?<!另有)(?<!另外)(?<!另)\d+\s*例[^，,。；;\d]{0,10}(?:不明|不適用|不詳|未納入|排除)')
_AUTOPSY_ZH = re.compile(r'(?:僅|只|接受|進行|執行|[限行經]|屍體|死後|遺體)[^，,。；;]{0,4}解剖|解剖(?:診斷|確診|發現|個案)')
_RATIO_ZH = re.compile(r'(?P<reverse>女男比|女(?:性)?(?:[對與：:]|相對於?)男(?:性)?[^，,。；;\d]{0,8}比)|'
                       r'(?:男女(?:性別)?比|性別比|男(?:性)?[對與：:]女(?:性)?[^，,。；;\d]{0,8}比)[^，,。；;\d]{0,14}(?P<value>\d+(?:\.\d+)?)')
_RATIO_EN = re.compile(r'(?P<reverse>(?:female|women)[- ]to[- ](?:male|men)[^.,;\d]{0,12}ratio)|'
                       r'(?:(?<!fe)male[- ]to[- ]female[^.,;\d]{0,12}ratio|sex\s+ratio)[^.,;\d]{0,40}(?P<value>\d+(?:\.\d+)?)', re.I)
_CJK = re.compile('[\u3400-\u9fff]')

_LOADED_WORDS = re.compile(r'絕對(?:優勢|多數|主導|主要)|壓倒性|懸殊|驚人|overwhelming\w*|absolute\s+(?:majority|dominance)', re.I)
_OUTSIDE_TOPICS = re.compile(r'流行病學|臨床病理|病因|(?:危險|風險)因子|epidemiolog\w*|clinicopatholog\w*|aetiolog\w*|etiolog\w*|risk\s+factors?', re.I)
_VAGUE_STAGE = re.compile(r'早期|晚期|(?<![A-Za-z])(?:early|late|advanced)[- ]stages?(?![A-Za-z])', re.I)
_RESPECTIVE = re.compile(r'分別(?:接受|採用|採取|施行|進行)(?P<list>[^。；;]*)')
_BOTH_ENDS = re.compile(r'最多[^，,。；;\d]{0,8}(?:亦|也|且|同時|及|與|和|又)[^，,。；;\d]{0,8}最少|最少[^，,。；;\d]{0,6}[（(為]?\s*0\s*例|'
                        r'both\s+(?:the\s+)?(?:most|largest|highest)[^.;,\d]{0,20}(?:and|as\s+well\s+as)[^.;,\d]{0,12}(?:least|fewest|smallest|lowest)|'
                        r'(?:fewest|least|smallest)[^.;,\d]{0,12}[（(]\s*0\s*(?:cases?)?\s*[)）]', re.I)
_SINGLE_STAGE = re.compile(r'單一|細分|個別|各(?:個)?(?:非零)?(?:細)?(?:分期|期別)[之]?(?:中|而言|來看)|[一二三四]期(?:中|之中|內)|'
                           r'(?:individual|single|specific|separate)\s+(?:sub)?stages?|substages?|within\s+overall', re.I)
_LESSER = re.compile(r'最少|最低|最小|僅見|僅有|只有|僅出現|較少|其餘|其他')

# Organs that are easily confused, with the English that must be in the table.
_ORGANS = {'腮腺': 'parotid', '顎下腺': 'submandibular|submaxillary', '舌下腺': 'sublingual',
           '闌尾': 'append', '盲腸': 'cec|append', '乙狀結腸': 'sigmoid', '網膜': 'oment', '輸卵管': 'salping|tube',
           '膽囊': 'cholecyst|gall', '脾臟': 'splen', '扁桃腺': 'tonsil'}


_RANGE = re.compile(r'(?:stages?\s*)?([0-9IVA-E]+)\s*期?\s*(?:至|到|[-–—~～]|to|through)\s*(?:stages?\s*)?([0-9IVA-E]+)(?![A-Za-z])', re.I)
# A comma ends the place, unless another stage follows it.
_LIST_END = re.compile(r'[，,](?!\s*(?:and\s+)?(?:stages?\s*)?(?:IV|I{1,3}|\d)[A-E]?\d?(?![A-Za-z\d.%]|\s*(?:例|cases?)))', re.I)
_OPEN_ENDED = re.compile(r'以上|以後|or\s+(?:beyond|higher|above|later)', re.I)


def _stages_in(text, columns, patterns):
    """Return the table columns named in ``text``; a whole stage includes its substages."""
    named = set()
    for label in sorted(columns, key=len, reverse=True):
        if re.search(patterns[label], text, re.I if len(label) > 3 else 0):
            named.add(label)
    groups = {_ZH_GROUP[match] for match in re.findall('第([零一二三四])期', text)}
    groups |= {match.upper() for match in re.findall(r'(?<![A-Za-z0-9.])(IV|I{1,3})(?![A-Za-z0-9])', text)}
    if re.search(r'(?<![\d.])0\s*期|stage\s+0(?![\dA-Z])', text, re.I):
        groups.add('0')
    order = list(columns)
    for match in _RANGE.finditer(text):
        low = [label for label in order if label == match[1].upper() or stage_group(label) == match[1].upper()]
        high = [label for label in order if label == match[2].upper() or stage_group(label) == match[2].upper()]
        if low and high:
            named.update(order[order.index(low[0]):order.index(high[-1]) + 1])
    if _OPEN_ENDED.search(text):
        named.update(order)
    return named, {label for label in columns if stage_group(label) in groups}


def _rows_in(text, rows):
    """Find the named rows, longest name first so that a combination wins over its parts."""
    found, taken = [], []
    for row in sorted(rows, key=lambda item: -len(item['name'])):
        for match in row['pattern'].finditer(text):
            if not any(match.start() < end and start < match.end() for start, end in taken):
                taken.append(match.span())
                found.append((match.start(), match.end(), row))
    return sorted(found, key=lambda item: item[:2])


def _table_rows(summary, row_patterns):
    rows = []
    for row in summary.get('rows') or []:
        label = str(row.get('label') or '')
        if label in row_patterns:
            rows.append({'name': label, 'pattern': row_patterns[label], 'total': _count(row.get('row_total')),
                         'cells': {str(key): _count(value) for key, value in (row.get('by_column') or {}).items()}})
    return rows


def _scope_conflicts(text, columns, rows, patterns):
    errors, present = [], {label for label, count in columns.items() if count}
    for expression in (_ALL_ZH, _ALL_EN):
        for match in expression.finditer(_BRACKETS.sub('', text)):
            named, grouped = _stages_in(match['claim'], columns, patterns)
            if not named and not grouped:
                continue
            before = _BRACKETS.sub('', text)[:match.start()]
            before = re.split('[。；;.]', before)[-1]
            if _rows_in(before + match.group(), rows) or re.search(r'男性|女性|\d\s*歲|(?:fe)?males?|aged', before + match.group(), re.I):
                continue  # The statement is about one row, not about every case.
            outside = present - named - grouped
            if outside:
                errors.append(f'not all cases belong to that stage; the table also has {", ".join(sorted(outside))}')
    return errors


def _location_conflicts(text, columns, rows, patterns):
    """"主要分布於IVA期" needs more than half of the row and its most frequent stage."""
    errors = []
    for sentence in re.split(r'[。；;]|(?<!\d)\.(?=\s|$)', text):
        original = sentence
        sentence = _BRACKETS.sub(lambda match: ' ' * len(match.group()), sentence)
        for match in [*_MAINLY_ZH.finditer(sentence), *_MAINLY_EN.finditer(sentence)]:
            tail = _LIST_END.split(sentence[match.end():])[0]
            named, grouped = _stages_in(tail, columns, patterns)
            if not named and not grouped:
                continue
            found = [item for item in _rows_in(sentence[:match.start()], rows)]
            if not found:
                continue
            counts = re.findall(r'(?<![\d.])(\d+)\s*(?:例|cases?|(?=[,，]\s*\d+\.\d%))', original[found[-1][1]:match.start()])
            if any(int(count) != found[-1][2]['total'] for count in counts):
                continue  # Another group, named in words the table does not use, comes in between.
            subjects = [found[-1]]
            for item in reversed(found[:-1]):  # "A與B各7例，主要分布於": both are the subject.
                if not re.fullmatch(r'\s*(?:與|和|及|、|以及|and|,)\s*(?:the\s+)?', sentence[item[1]:subjects[0][0]], re.I):
                    break
                subjects.insert(0, item)
            for _, _, row in subjects:
                if not row['total']:
                    continue
                top = max(row['cells'].values(), default=0)

                def holds(stages):
                    inside = sum(row['cells'].get(stage, 0) for stage in stages)
                    return 2 * inside > row['total'] and any(row['cells'].get(stage) == top for stage in stages)

                if not holds(named) and not holds(named | grouped):
                    cells = ', '.join(f'{stage} {count}' for stage, count in row['cells'].items() if count)
                    errors.append(f'{row["name"]} is not mainly in the stated stages; its cases are: {cells}')
    return errors


_REST_ZH = re.compile(r'(?:其餘|其他)[^，,。；;\d]{0,14}?(?:年齡(?:組別|組|層)|組別|組|療程|術式|手術|治療方式)(?P<claim>[^，,。；;]*)')
_REST_EN = re.compile(r'(?P<none>no\s+cases\s+[^.;,]{0,30}?)?(?<![A-Za-z])(?:other|remaining)\s+(?:[A-Za-z-]+\s+){0,3}?'
                      r'(?:groups?|bands?|procedures?|treatments?|regimens?|combinations?)(?![A-Za-z])(?P<claim>[^.;,]*)', re.I)
_NO_CASE = re.compile(r'(?:無|沒有|未有|未見)[^，,。；;]{0,6}個案|0\s*例|(?<![A-Za-z])(?:no|zero|0)\s+(?:\w+\s+)?cases', re.I)
_EACH = re.compile(r'各[^\d，,]{0,4}(\d+)\s*例|(?<![A-Za-z])each\s+(?:\w+\s+){0,2}?(\d+)\s+cases?', re.I)
_ONLY = re.compile(r'[均皆都僅只]|全部|全數|(?<![A-Za-z])(?:only|exclusively|entirely|solely|all)(?![A-Za-z])', re.I)


def _named_before(text, rows):
    """Return the rows named in ``text``, also in the forms "70–74", "85歲以上" and "19歲及以下至65-69歲"."""
    found = []
    for index, row in enumerate(rows):
        name = re.sub(r'\s|歲', '', row['name'])
        band = re.fullmatch(r'(\d+)-(\d+)', name)
        edge = re.fullmatch(r'(≦|<=|≤|≧|>=|≥)(\d+)', name)
        if band:
            pattern = rf'(?<!\d){band[1]}\s*歲?\s*(?:[-–—~～至到]|to)\s*{band[2]}(?!\d)'
        elif edge:
            low = edge[1] in '≦<=≤'
            pattern = (rf'(?:≦|<=|≤)\s*{edge[2]}|{edge[2]}\s*歲?\s*(?:及|或|\()?\s*以下|{edge[2]}[- ](?:years?\s+)?(?:and|or)[- ](?:under|younger|below)' if low else
                       rf'(?:≧|>=|≥)\s*{edge[2]}|{edge[2]}\s*歲?\s*(?:及|或)?\s*以上|{edge[2]}[- ](?:years?\s+)?(?:and|or)[- ](?:over|older|above)')
        else:
            pattern = row['pattern']
        found.extend((match.start(), match.end(), index) for match in re.finditer(pattern, text))
    found.sort()
    named = {index for _, _, index in found}
    for (_, end, first), (start, _, last) in zip(found, found[1:]):
        if first < last and re.fullmatch(r'\s*歲?\s*(?:至|到|~|to|through)\s*', text[end:start]):
            named.update(range(first, last))
    return named


def rest_conflicts(text, columns, rows, patterns, by_total=False):
    """Check "其餘年齡組均為0A期" against every row that the text has not named before it.

    ``by_total`` also accepts a row whose number of cases was quoted, because an English
    text may write "TURP plus hormone therapy" for a treatment.
    """
    errors = []
    for expression in (_REST_ZH, _REST_EN):
        for match in expression.finditer(text):
            named = _named_before(text[:match.start()], rows)
            quoted = set(map(int, re.findall(r'(?<![\d.])(\d+)\s+cases?', text[:match.start()]))) if by_total else ()
            rest = [row for index, row in enumerate(rows) if index not in named and row['total'] and row['total'] not in quoted]
            claim = _BRACKETS.sub('', match['claim'])
            each = _EACH.search(claim)
            if match.groupdict().get('none') or _NO_CASE.search(claim):
                wrong, said = rest, 'have no cases'
            elif each:
                count = int(each[1] or each[2])
                wrong, said = [row for row in rest if row['total'] != count], f'have {count} each'
            elif _ONLY.search(claim):
                stages, grouped = _stages_in(claim, columns, patterns)
                if not stages and not grouped:
                    continue
                wrong = [row for row in rest if any(count and stage not in stages | grouped for stage, count in row['cells'].items())]
                said = 'are only in the stated stages'
            else:
                continue
            if wrong:
                shown = '; '.join(f'{row["name"]}: ' + ', '.join(f'{stage} {count}' for stage, count in row['cells'].items() if count)
                                  for row in wrong[:4])
                errors.append(f'not all remaining groups {said}; the table shows {shown}')
    return errors


def meaning_conflicts(text, language, field, summary, patterns, row_patterns, names_en, title=''):
    """List statements in one language version that contradict the table."""
    kind, errors = summary.get('summary_type'), []
    zh = language == 'zh-TW'
    if not zh and _CJK.search(text):
        errors.append('the English text contains Chinese characters')
    if kind == 'median_age':
        male, female = _count(summary.get('male_count')), _count(summary.get('female_count'))
        for match in (_RATIO_ZH if zh else _RATIO_EN).finditer(text):
            if match['reverse']:
                errors.append('do not state a female-to-male ratio; the sex ratio is males to females with females fixed at 1')
            elif not female or abs(float(match['value']) - male / female) > 0.0051 + (0.05 if len(match['value'].partition('.')[2]) < 2 else 0):
                errors.append(f'wrong sex ratio; the table shows {f"{male / female:.2f}" if female else "none (no female cases)"}')
    if kind not in ('stage_distribution', 'stage_treatment_distribution'):
        return errors
    columns = {str(label): _count(count) for label, count in (summary.get('column_totals') or {}).items()}
    rows = _table_rows(summary, row_patterns)
    errors.extend(_scope_conflicts(text, columns, rows, patterns))
    if (_HIGHEST_STAGE_ZH if zh else _HIGHEST_STAGE_EN).search(text):
        errors.append('"highest/lowest stage" means severity; say which stage has the most or fewest cases')
    included, analyzable = _count(summary.get('included_count')), _count(summary.get('analyzable_count'))
    for match in (_OF_WHICH_ZH if zh else _OF_WHICH_EN).finditer(text):
        if int(match.group(1)) == included != analyzable:
            errors.append(f'the excluded cases are not among the {included} included cases; they are additional')
    if kind == 'stage_distribution':
        errors.extend(rest_conflicts(text, columns, rows, patterns))
    if kind == 'stage_treatment_distribution':
        errors.extend(_location_conflicts(text, columns, rows, patterns))
        if SURGERY_FIELD in str(field):
            if _AUTOPSY_ZH.search(text) if zh else re.search('autops', text, re.I):
                errors.append('do not mention autopsy; those cases had no surgery of the primary site')
            if zh:
                known = f'{" ".join(names_en)} {field}'
                for organ, english in _ORGANS.items():
                    if organ in text and organ not in str(title) and not re.search(english, known, re.I):
                        errors.append(f'mistranslated procedure: the table has no operation on {organ}')
    return errors


def _skipped_rows(text, rows, columns, patterns):
    """Find larger groups left out although a smaller one is quoted with its total."""
    mentioned, quoted = set(), []
    for sentence in re.split('[。；;]', text):
        for start, end, row in _rows_in(sentence, rows):
            mentioned.add(row['name'])
            after = re.match(r'[^\d，,]{0,16}?(\d+)\s*例', re.sub('[)）]', '', sentence[end:]))
            clause = re.split('[，,]', sentence[:start])[-1] + re.split('[，,]', sentence[end:])[0]
            stage_first = any(_stages_in(re.split('[，,]', _BRACKETS.sub('', sentence[:start]))[-1], columns, patterns))
            if after and int(after.group(1)) == row['total'] and not _LESSER.search(clause) and not stage_first:
                quoted.append(row)
    if not quoted:
        return []
    least = min(row['total'] for row in quoted)
    # A procedure may be named only in translation; its total then still appears in the text.
    # Treatments are always recognised, so "其中8例屬I期" must not stand for 手術 with 8 cases.
    return [row for row in rows if row['total'] > least and row['name'] not in mentioned
            and not (re.search(r'[a-z]{4}', row['name']) and re.search(rf'(?<![\d.]){row["total"]}\s*例', text))]


def _mixes_stage_levels(text, summary, columns, patterns):
    """Find "I期最多，19例；第四期共26例": one is a single stage and the other a sum, which must be said."""
    groups = summary.get('stage_group_totals') or []
    largest = max(groups, key=lambda item: item['count'], default=None)
    top = max(columns.values(), default=0)
    if not largest or largest['count'] <= top or _SINGLE_STAGE.search(text):
        return False
    leading = [label for label, count in columns.items() if count == top]
    if any(label in largest['includes'] for label in leading):
        return False
    named = '|'.join(patterns[label] for label in leading)
    highest = r'最多|為主|最高|most|largest|highest|predominant'
    claim = re.compile(rf'(?:{named})[^，,。；;]{{0,16}}(?:{highest})|(?:{highest})[^，,。；;]{{0,10}}(?:{named})', re.I)
    one_row = re.compile(r'男性|女性|\d\s*歲|(?<![A-Za-z])(?:fe)?males?|aged', re.I)  # "男性以I期最多" is no claim about all cases.
    claims = [match for sentence in re.split(r'[。；;]|(?<!\d)\.(?=\s|$)', text) for match in claim.finditer(sentence)
              if not one_row.search(sentence[:match.start()])]
    return bool(claims and re.search(rf'(?<![\d.]){largest["count"]}\s*(?:例|cases|[（(,])', text))


def wording_issues(text, language, field, summary, patterns, row_patterns, title=''):
    """List style matters that are worth one rewrite."""
    issues = []
    match = _LOADED_WORDS.search(text)
    if match:
        issues.append(f'overstated wording: {match.group()}')
    match = _OUTSIDE_TOPICS.search(text)
    if match:
        issues.append(f'topic that the table does not cover: {match.group()}')
    if _BOTH_ENDS.search(text):
        issues.append('do not call one group both the most and the fewest, and do not rank groups with 0 cases as the fewest; '
                      'just state which group has the cases')
    if summary.get('summary_type') not in ('stage_distribution', 'stage_treatment_distribution'):
        return issues
    columns = {str(label): _count(count) for label, count in (summary.get('column_totals') or {}).items()}
    included, analyzable = _count(summary.get('included_count')), _count(summary.get('analyzable_count'))
    among = (_AMONG_ZH if language == 'zh-TW' else _AMONG_EN).finditer(_BRACKETS.sub('', text))
    if included != analyzable and any(int(match[1]) == included for match in among):
        issues.append(f'the excluded cases are not among the {included} included cases; write that {included} cases were included '
                      'and that the others were excluded in addition')
    if _mixes_stage_levels(text, summary, columns, patterns):
        issues.append('a single stage is called the largest beside a larger whole-stage sum; name the largest whole stage first, '
                      'then say 就單一期別而言 / "among individual stages" before the single stage')
    match = _VAGUE_STAGE.search(text)
    if match:
        issues.append(f'undefined wording "{match.group()}"; name the stages instead')
    if summary.get('summary_type') != 'stage_treatment_distribution':
        return issues
    # Only a rewrite here: a treatment may be named in words that the check does not know.
    issues.extend(rest_conflicts(text, columns, _table_rows(summary, row_patterns), patterns, by_total=language == 'en'))
    if language != 'zh-TW':
        return issues
    rows = [row for row in _table_rows(summary, row_patterns) if row['total']]
    skipped = _skipped_rows(text, rows, columns, patterns)
    if skipped:
        issues.append('larger groups were skipped before a smaller one: '
                      + ', '.join(f'{row["name"]} ({row["total"]} cases)' for row in skipped))
    for sentence in re.split('[。；;]', text):
        for match in _RESPECTIVE.finditer(sentence):
            named, grouped = _stages_in(_BRACKETS.sub('', sentence[:match.start()]), columns, patterns)
            stages = named or grouped
            listed = {row['name'] for _, _, row in _rows_in(match['list'], rows)}
            missing = [row['name'] for row in rows
                       if any(row['cells'].get(stage) for stage in stages) and row['name'] not in listed]
            if listed and missing:
                issues.append(f'"分別" must list every item; missing: {", ".join(missing)}')
    if SURGERY_FIELD in str(field) and any(re.search('[A-Za-z]{4}', row['name']) for row in rows):
        if not re.search('[A-Za-z]{5}', text) and re.search('切除|手術|切片|燒灼|消融', text.replace('未接受原發部位手術', '')):
            issues.append('put the English procedure name from the table in brackets after each Chinese name')
    return issues


def unify_terms(text):
    """Use one spelling throughout the Chinese report."""
    text = text.replace('佔', '占').replace('分布', '分佈')
    return re.sub(r'(?<=\d)(\s*)(?:件|宗)(?![數號])', r'\1例', text)
