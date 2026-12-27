"""Compare rankings, ties, halves and stage names in a narrative with the report table.

``absent_stage_conflicts`` lists statements the table contradicts.  ``ranking_issues``
lists incomplete or imprecise statements; they ask for one rewrite and never lead to the
calculated fallback text.
"""
import re

from modules.blueprint.dashboard.narrative_facts import GROUP_NAMES, stage_group
from modules.blueprint.dashboard.narrative_numbers import (
    COLUMN, NAME, ROW, _accepts, _build_table, _mask, _name, _quantities, mark_stage_groups,
)
from modules.blueprint.dashboard.narrative_scope import (
    _ORDINAL_BEFORE, _PAIRED, _RUNNER_UP, _SENTENCE_BREAK, _clauses, _link_chains,
)

_ROMAN = r'(?:IV|I{1,3})(?:[A-E]\d?)?'
_STAGE_NAME = re.compile(rf'(?<![A-Za-z0-9])(?P<zh>{_ROMAN})\s*期|(?<![A-Za-z])[Ss]tages?\s+(?P<en>{_ROMAN})(?![A-Za-z0-9])|第(?P<group>[一二三四])期')
_NONE = re.compile(r'[無沒未]|(?<![\d.])0\s*例|(?<![A-Za-z\d.])(?:no|none|not|zero|without|0)(?![A-Za-z.\d])', re.I)
_EACH = re.compile(r'[^，,。；;\d]{0,14}[各均皆]\D{0,8}(?=\d)|[^.;\d]{0,40}?(?=\d+(?:\s+cases?)?[^.;]{0,12}\beach\b)|[^.;\d]{0,24}\beach\b\D{0,16}(?=\d)', re.I)
_EXAMPLES = re.compile(r'(?:例如|包括|包含|如|其中|(?<![A-Za-z])(?:including|such\s+as|e\.g\.|of\s+which))[^，,。；;]{0,6}$', re.I)
_LESSER = re.compile(r'最少|最低|最小|僅|只有|較少|其餘|其他|(?<![A-Za-z])(?:fewest|least|lowest|smallest|only|other|remaining)(?![A-Za-z])', re.I)
_OVER_HALF = re.compile(r'半數以上|過半|超過(?:一)?半|逾半|[占佔][^，,。；;\d]{0,6}多數|(?<![A-Za-z])(?:more\s+than|over)\s+half(?![A-Za-z])|'
                        r'(?<![A-Za-z])majority(?![A-Za-z])', re.I)


def absent_stage_conflicts(text, summary):
    """List stages named in ``text`` that the table does not have, such as II期 beside IVA and IVB only."""
    columns = {re.sub(r'^stage\s+', '', str(label), flags=re.I).upper() for label, count in (summary.get('column_totals') or {}).items()}
    if not any((summary.get('column_totals') or {}).values()) or not all(re.fullmatch(rf'0[A-Z]*|{_ROMAN}', label) for label in columns):
        return []  # BCLC, DRE and similar systems have other names.
    known = columns | {stage_group(label) for label in columns}
    zh_groups = {name[1]: group for group, name in GROUP_NAMES.items()}
    absent = []
    for sentence in _SENTENCE_BREAK.split(text):
        for _, clause in _clauses(sentence):
            if _NONE.search(clause):
                continue
            for match in _STAGE_NAME.finditer(clause):
                name = match['zh'] or match['en'] or zh_groups[match['group']]
                if name not in known and name not in absent:
                    absent.append(name)
    return [f'the table has no stage {name}; its stages are {", ".join(sorted(columns))}' for name in absent]


class _Text:
    """The sentences of a narrative with the table labels found in them."""

    def __init__(self, text, table):
        self.table, self.sentences, self.named = table, [], set()
        for sentence in _SENTENCE_BREAK.split(_mask(text, table)):
            quantities = _quantities(sentence, bool(table.ages))
            labels = table.labels(sentence, quantities)
            chains = [chain for chain in _link_chains(labels, sentence) if len({item.key[0] for item in chain.items}) == 1]
            self.sentences.append((sentence, quantities, labels, chains))
            for chain in chains:
                self.named.update(item.key for item in chain.items)
                if chain.is_range:
                    order = [(chain.items[0].key[0], key) for key in self.values(chain.items[0].key[0])]
                    ends = [order.index(item.key) for item in chain.items if item.key in order]
                    if len(ends) > 1:
                        self.named.update(order[min(ends):max(ends) + 1])

    def values(self, axis):
        return {ROW: self.table.rows, COLUMN: self.table.columns}.get(axis, {})

    def is_whole_stage(self, chain):
        """Tell whether "stage II had the fewest" ranks the whole stages, II being one of them."""
        members, counts = self.table.members, [count for count in self.table.whole_stages.values() if count]
        if len(chain.items) > 1 or all(len(stages) == 1 for stages in members.values()):
            return False
        group = next((group for group, stages in members.items() if stages == [chain.items[0].key[1]]), None)
        return group is not None and self.table.whole_stages[group] in (min(counts, default=0), max(counts, default=0))

    def overall_chains(self):
        """Yield the lists of rows or columns that are quoted for all cases, with their clause."""
        for sentence, quantities, labels, chains in self.sentences:
            if _PAIRED.search(sentence):
                continue
            for offset, clause in _clauses(sentence):
                end = offset + len(clause)
                for chain in chains:
                    axis = chain.items[0].key[0]
                    if chain.is_range or not self.values(axis) or not (offset <= chain.start and chain.end <= end):
                        continue
                    if any(label.key[0] in (ROW, COLUMN, NAME) and label.key[0] != axis and label.start < end for label in labels):
                        continue  # "IA期以40-44歲最多" quotes one column only.
                    if sentence[chain.start:chain.end].startswith(('第', 'overallstage')):
                        continue  # A whole stage competes with the other whole stages.
                    if axis == COLUMN and self.is_whole_stage(chain):
                        continue
                    yield sentence, quantities, offset, clause, chain, axis


def _omitted_ties(text, maximum_tokens, minimum_tokens):
    """"IB、IIA及IIIB期最少，各1例" must also name IIIC when it has one case too."""
    issues = []
    for sentence, quantities, offset, clause, chain, axis in text.overall_chains():
        if axis == ROW and text.table.free_text:
            continue  # Treatments and procedures may be named in translation.
        if re.match(r'\s*(?:組|歲)?等', sentence[chain.end:]):
            continue  # "A、B等組" says that the list is open.
        values = text.values(axis)
        items = chain.items[:1] if _RUNNER_UP.match(sentence, chain.end) else chain.items
        counts = {values.get(item.key[1]) for item in items}
        if len(counts) != 1 or not (count := counts.pop()) or _EXAMPLES.search(sentence[offset:chain.start]):
            continue
        extreme = False
        for tokens, pick in ((maximum_tokens, max), (minimum_tokens, min)):
            for match in re.finditer(tokens, clause, re.I):
                near = min(abs(offset + match.start() - chain.end), abs(chain.start - offset - match.end())) <= 24
                if near and not _ORDINAL_BEFORE.search(clause[:match.start()]) and count == pick(v for v in values.values() if v):
                    extreme = True
        each = _EACH.match(sentence, chain.end) if len(items) > 1 else None
        listed = each and any(q.start == each.end() and q.kind == 'count' and q.value == count for q in quantities)
        if not extreme and not listed:
            continue
        missing = [(axis, key) for key, value in values.items() if value == count and (axis, key) not in text.named]
        if missing:
            issues.append(f'other groups also have {count} cases and must be named with the tied ones: {", ".join(map(_name, missing))}')
    return issues


def _skipped_ages(text):
    """"65-69歲最多（13例），40-44歲8例" leaves out 60-64 when that band has 9 cases."""
    table = text.table
    if not table.age_axis:
        return []
    quoted, top = [], max(table.rows.values(), default=0)
    for sentence, quantities, offset, clause, chain, axis in text.overall_chains():
        if quoted and _NONE.search(sentence[:offset + len(clause)]):
            break  # After the empty bands, small ones are named for another reason than their rank.
        if axis != ROW or _LESSER.search(clause):
            continue
        stated = next((q for q in quantities if q.kind == 'count' and q.start >= chain.end), None)
        if stated and stated.start - chain.end <= 40 and all(
                _accepts(stated, {table.rows.get(item.key[1])}) for item in chain.items):
            if quoted or int(stated.value) == top:  # The ranking starts with the largest band.
                quoted.append(int(stated.value))
    if len(quoted) < 2:
        return []
    missing = [(ROW, key) for key, count in table.rows.items() if count > min(quoted) and (ROW, key) not in text.named]
    return ['larger age groups were skipped before a smaller one: '
            + ', '.join(f'{_name(key)} ({table.rows[key[1]]} cases)' for key in missing)] if missing else []


def _not_over_half(text):
    """"占該組半數以上（2例）" needs more than half; 2 of 4 cases is exactly half."""
    table, issues = text.table, []
    for sentence, _, labels, chains in text.sentences:
        for offset, clause in _clauses(sentence):
            for match in _OVER_HALF.finditer(clause):
                position, end = offset + match.start(), offset + len(clause)
                before = [chain for chain in chains if chain.end <= position and chain.items[0].key[0] in (ROW, COLUMN)]
                last = max((label for label in labels if label.end <= position), default=None, key=lambda label: label.end)
                if not before or last not in before[-1].items or before[-1].is_range:
                    continue
                subject = before[-1].items
                axis = subject[0].key[0]
                if any(item.key[1] not in text.values(axis) for item in subject):
                    continue
                total = sum(table.total(item.key) or 0 for item in subject)
                shares = [(total, whole) for whole in table.wholes]
                context = [chain.items[-1].key for chain in before[:-1] if chain.items[0].key[0] not in (axis,)][-1:]
                following = [label.key for label in labels if offset + match.end() <= label.start < end and label.key[0] not in (axis, NAME)]
                for key in context + following:
                    inside = sum(table.cell(item.key, key) or 0 for item in subject)
                    shares.append((inside, table.total(key)))
                    if key in following:
                        shares.append((inside, total))
                if not any(whole and 2 * part > whole for part, whole in shares):
                    issues.append(f'"{match.group()}" needs more than 50%; {", ".join(_name(item.key) for item in subject)} does not reach it '
                                  '(exactly half is 半數 / "half")')
    return issues


def ranking_issues(text, field, summary, stage_patterns, maximum_tokens, minimum_tokens):
    table = _build_table(field, summary, {}, stage_patterns)
    if table is None:
        return []
    parsed = _Text(mark_stage_groups(text, summary.get('stage_group_totals'))[0], table)
    return list(dict.fromkeys(_omitted_ties(parsed, maximum_tokens, minimum_tokens) + _skipped_ages(parsed) + _not_over_half(parsed)))
