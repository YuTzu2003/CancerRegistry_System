"""Work out whose numbers a narrative sentence quotes: one sex, one age band or everyone.

The annual-report checks compare a narrative with the supplied counts.  A figure
such as "男性75-79歲有8例" must be compared with the male count, and the sex named
in "男性個案中，以75-79歲最多" still applies after the comma.  In the same way
"50-54歲年齡層以II期最多" is about the 50-54 row of a stage table, not its totals.
"""
import re
from typing import NamedTuple

TOTAL, MALE, FEMALE = 'total', 'male', 'female'

_MALE_WORDS = r'男性|男生|男病患|男病人|(?<![A-Za-z])(?:males?|men)(?![A-Za-z])'
_FEMALE_WORDS = r'女性|女生|女病患|女病人|(?<![A-Za-z])(?:females?|women)(?![A-Za-z])'
# "男性與女性", "男性多於女性": both sexes are the subject.  Digits are excluded so
# that "男性以75-79歲最多、女性以50-54歲最多" stays two separate statements.
_PAIR_GAP = (r'[^，,\d]{0,12}?(?:與|和|及|、|多於|高於|少於|低於|較|比|and|than|versus|vs)'
             r'[^，,\d]{0,6}?')
_MENTION = re.compile(
    rf'(?P<both>男女|兩性|[該各]性別|both\s+sexes|(?:{_MALE_WORDS}){_PAIR_GAP}(?:{_FEMALE_WORDS})|'
    rf'(?:{_FEMALE_WORDS}){_PAIR_GAP}(?:{_MALE_WORDS}))|'
    rf'(?P<total>整體|全體|總體|合計|(?<![A-Za-z])overall(?![A-Za-z]))|'
    rf'(?P<male>{_MALE_WORDS})|(?P<female>{_FEMALE_WORDS})', re.I)
_MENTION_SCOPES = {'both': {TOTAL, MALE, FEMALE}, 'total': {TOTAL}, 'male': {MALE}, 'female': {FEMALE}}

# "男性個案中，" / "Among males," make the group the topic of what follows.  The
# marker must be in the same phrase: "男性40例，年齡方面以..." is not about males.
_TOPIC_AFTER = re.compile(r'[^，,]*?(?:(?<![其集])中(?=[，,以]|$)|方面|而言|來說)')
_TOPIC_BEFORE = re.compile(r'(?<![A-Za-z])(?:among|in|for|within)\s+(?:the\s+)?(?:patients\s+)?(?:aged\s+)?$', re.I)
# "男性40例，" / "男性較多，" only report on that group; the sentence may then return
# to the whole table, so both readings have to be accepted.
_REPORTED = re.compile(r'\d\s*(?:例|人|名|%|％|cases?|patients?)|較|多於|高於|居多|占|佔|[最次][^，,]{0,20}[，,]|'
                       r'(?<![A-Za-z])(?:more|higher|outnumber\w*|accounted|(?:most|largest|highest)[^,]*,)', re.I)

_SENTENCE_BREAK = re.compile(r'[。！？；;\n]|(?<!\d)\.|\.(?!\d)')
_CLAUSE_BREAK = re.compile(r'[，,](?!\d{3}(?!\d))|(?=其次|followed\s+by)', re.I)

# "50-54歲", ">=85", "85歲以上", "85 years and older", "≦19", "19歲以下".
_AGE_BAND = re.compile(
    r'(?:(?<!\d)(?P<low>\d{1,3})\s*[-～~–至]\s*(?P<high>\d{1,3})(?!\d)|'
    r'(?:>=|[≧≥])\s*(?P<over>\d{1,3})(?!\d)|(?:<=|[≦≤])\s*(?P<under>\d{1,3})(?!\d)|'
    r'(?<!\d)(?P<over_after>\d{1,3})[\s-]*(?:歲|years?)?[\s-]*(?:[及含]?以上|(?:and|or)[\s-]+(?:older|over|above))|'
    r'(?<!\d)(?P<under_after>\d{1,3})[\s-]*(?:歲|years?)?[\s-]*(?:[及含]?以下|(?:and|or)[\s-]+(?:younger|under|below)))'
    r'(?:\s*(?:歲|years?(?:\s+old)?))?(?:以上|以下)?(?:年齡)?(?:組|層)?', re.I)
_UNNAMED_AGES = re.compile(r'[該此各每]年齡(?:層|組)|(?:this|each|every)\s+age\s+(?:group|band)', re.I)
_LINK = re.compile(r'\s*(?:[（(][^（()）]*[)）])?\s*(?:、|以及|及|與|和|and|&)\s*(?:the\s+)?', re.I)
_RANGE = re.compile(r'\s*(?:至|到|[-～~–]|to|through)\s*', re.I)
_RUNNER_UP = re.compile(r'\s*(?:[（(][^（()）]*[)）])?\s*則?(?:次之|居次|第二)')
_ORDINAL_BEFORE = re.compile(r'(?:second|third|next)[\s-]*$', re.I)
# "50-54歲最多的期別為II期": the superlative describes what comes after it.
_POINTS_FORWARD = re.compile(r'\s*(?:的|者|[為是]|期別|分期|[：:]|(?:common\s+)?(?:stage|was|is)(?![A-Za-z]))', re.I)
_PAIRED = re.compile(r'分別|依序|respectively', re.I)
_LOOSE_MAXIMUM = re.compile(r'為主|多數|大宗|predominant|majority', re.I)
_BAND_COUNT = re.compile(r'\s*(?:有|為|共|：|:)\s*(\d+)\s*(?:例|人)')
_MAX_DISTANCE = 24


class _Span(NamedTuple):
    start: int
    end: int
    key: object


class _Chain(NamedTuple):
    """Labels named together: "A、B及C", or "A至B" when ``is_range`` is set."""
    items: list
    is_range: bool

    @property
    def start(self):
        return self.items[0].start

    @property
    def end(self):
        return self.items[-1].end


def _clauses(sentence):
    """Yield (offset, clause) pairs; the offset locates the clause in the sentence."""
    start = 0
    for match in _CLAUSE_BREAK.finditer(sentence):
        if match.start() > start:
            yield start, sentence[start:match.start()]
        start = match.end()
    if start < len(sentence):
        yield start, sentence[start:]


def _may_return_to_total(sentence, mention_start, mention_end, position):
    """Tell whether text after a group was named may describe the whole table again."""
    between = sentence[mention_end:position]
    if _TOPIC_AFTER.match(between) or _TOPIC_BEFORE.search(sentence[:mention_start]):
        return False
    return bool(_REPORTED.search(between))


def _scopes_at(sentence, position):
    """Return the populations that a statement starting at ``position`` may quote."""
    mention = None
    for candidate in _MENTION.finditer(sentence, 0, position):
        mention = candidate
    if mention is None:
        return {TOTAL}
    scopes = set(_MENTION_SCOPES[mention.lastgroup])
    if _may_return_to_total(sentence, mention.start(), mention.end(), position):
        scopes.add(TOTAL)
    return scopes


def _scopes_right_after(sentence, position):
    """Return the sex attached directly behind a value, as in "75-79歲男性"."""
    mention = _MENTION.match(sentence, re.compile(r'\s*[的之為是]?\s*').match(sentence, position).end())
    return set(_MENTION_SCOPES[mention.lastgroup]) if mention else set()


def _age_key(match):
    low = match['low'] or match['over'] or match['over_after']
    high = match['high'] or match['under'] or match['under_after']
    return int(low) if low else None, int(high) if high else None


def _label_key(label):
    match = _AGE_BAND.fullmatch(str(label).strip())
    return _age_key(match) if match else None


def _age_spans(text, known):
    """Locate the age bands that exist in the table; other ages are not verifiable."""
    return [_Span(match.start(), match.end(), _age_key(match))
            for match in _AGE_BAND.finditer(text) if _age_key(match) in known]


def _link_chains(spans, text):
    chains = []
    for span in sorted(spans):
        gap = text[chains[-1].end:span.start] if chains else None
        if gap is not None and _RANGE.fullmatch(gap):
            chains[-1] = _Chain(chains[-1].items + [span], True)
        elif gap is not None and _LINK.fullmatch(gap):
            chains[-1] = _Chain(chains[-1].items + [span], chains[-1].is_range)
        else:
            chains.append(_Chain([span], False))
    return chains


def _nearest_before(chains, token):
    """Return the chain a superlative directly follows, if it is close enough."""
    before = [chain for chain in chains if chain.end <= token.start()]
    nearest = max(before, key=lambda chain: chain.end, default=None)
    return nearest if nearest and token.start() - nearest.end <= _MAX_DISTANCE else None


def _first_after(chains, position):
    return next((chain for chain in chains if chain.start >= position), None)


def _age_scope(sentence, position, known):
    """Return the age bands in force at ``position``, and if the total may be meant."""
    chains = _link_chains([span for span in _age_spans(sentence, known) if span.end <= position], sentence)
    if not chains:
        return None, True
    chain = chains[-1]
    if any(mention.lastgroup == 'total' for mention in _MENTION.finditer(sentence, chain.end, position)):
        return None, True
    return chain, _may_return_to_total(sentence, chain.start, chain.end, position)


def _is_sex_specific(sentence, offset, clause):
    named = {match.lastgroup for match in _MENTION.finditer(clause)}
    return bool(named - {'total'}) or (not named and TOTAL not in _scopes_at(sentence, offset))


def overall_clauses(text, known_ages=()):
    """Yield clauses about the whole table, leaving out those about one sex.

    ``known_ages`` lists the age bands with their own row; clauses about those rows
    are left out as well because ``stage_age_conflicts`` checks them.
    """
    for sentence in _SENTENCE_BREAK.split(text):
        for offset, clause in _clauses(sentence):
            if _is_sex_specific(sentence, offset, clause):
                continue
            if known_ages:
                if _age_spans(clause, known_ages) or _UNNAMED_AGES.search(clause):
                    continue
                resets = any(match.lastgroup == 'total' for match in _MENTION.finditer(clause))
                if not resets and _age_scope(sentence, offset, known_ages)[0]:
                    continue
            yield clause


def _age_counts(groups):
    """Map each age band to its counts, and list every count per population."""
    bands, labels, columns = {}, {}, {TOTAL: [], MALE: [], FEMALE: []}
    for group in groups:
        counts = {}
        for scope, values in columns.items():
            try:
                counts[scope] = int(group.get(f'{scope}_count'))
            except (TypeError, ValueError):
                counts[scope] = None
            values.append(counts[scope])
        key = _label_key(group.get('label', ''))
        if key:
            bands[key], labels[key] = counts, str(group['label']).strip()
    return bands, labels, columns


def age_group_conflicts(text, groups, maximum_tokens):
    """List age-band claims that contradict the counts of the population they quote."""
    bands, labels, columns = _age_counts(groups)
    errors = []

    def is_maximum(band, scopes):
        for scope in scopes:
            values = columns[scope]
            if None in values or bands[band][scope] == max(values):
                return True  # Correct, or this population's counts were not supplied.
        return False

    for sentence in _SENTENCE_BREAK.split(text):
        for offset, clause in _clauses(sentence):
            chains = _link_chains(_age_spans(clause, bands), clause)
            for token in re.finditer(maximum_tokens, clause, re.I):
                chain = _nearest_before(chains, token)
                if chain is None:
                    chain = _first_after(chains, token.end())
                    if chain is None or chain.start - token.end() > _MAX_DISTANCE:
                        continue
                if chain.is_range or _ORDINAL_BEFORE.search(clause[:token.start()]):
                    continue
                claimed = chain.items[:1] if _RUNNER_UP.match(clause, chain.end) else chain.items
                end = claimed[-1].end
                scopes = _scopes_at(sentence, offset + claimed[0].start) | _scopes_right_after(sentence, offset + end)
                for mention in _MENTION.finditer(clause, end, max(token.start(), end)):
                    scopes |= _MENTION_SCOPES[mention.lastgroup]
                wrong = [band.key for band in claimed if not is_maximum(band.key, scopes)]
                # "以A、B為主" only needs the largest band to be among those named.
                if wrong and not (_LOOSE_MAXIMUM.search(token.group()) and len(wrong) < len(claimed)):
                    errors.extend(f'incorrect maximum age group: {labels[key]}' for key in wrong)

        for band in _age_spans(sentence, bands):
            stated = _BAND_COUNT.match(sentence, band.end)
            if not stated:
                continue
            scopes = _scopes_at(sentence, band.start) | _scopes_right_after(sentence, stated.end())
            allowed = {bands[band.key][scope] for scope in scopes}
            if None not in allowed and int(stated.group(1)) not in allowed:
                errors.append(f'age-group count mismatch: {labels[band.key]} stated as {stated.group(1)}')
    return errors


def stage_rows_by_age(rows):
    """Map each age band of a stage-by-age table to its label and counts per stage."""
    result = {}
    for row in rows or []:
        key = _label_key(row.get('label', ''))
        if key and isinstance(row.get('by_column'), dict):
            result[key] = (str(row['label']).strip(), row['by_column'])
    return result


def stage_age_conflicts(text, age_rows, totals, stage_patterns, tokens, pick):
    """List claims that contradict the row or column of a stage-by-age table.

    ``pick`` is ``max`` or ``min`` and must match ``tokens``.  "50-54歲以II期最多" is
    compared with the stages of that row, "II期以50-54歲最多" with the ages of that
    column.  Clauses that name no age band are left to the check on the totals.
    """
    name = 'maximum' if pick is max else 'minimum'
    errors = []

    def is_extreme(value, values):
        values = list(values)
        positive = [item for item in values if item > 0]
        return value == pick(values) or (bool(positive) and value == pick(positive))

    def in_row(stage, age):
        counts = age_rows[age][1]
        return is_extreme(counts.get(stage, 0), counts.values())

    def in_column(stage, age):
        return is_extreme(age_rows[age][1].get(stage, 0), [counts.get(stage, 0) for _, counts in age_rows.values()])

    def report(claimed, holds, token, describe):
        wrong = [item.key for item in claimed if not holds(item.key)]
        if wrong and not (_LOOSE_MAXIMUM.search(token.group()) and len(wrong) < len(claimed)):
            errors.extend(describe(key) for key in wrong)

    def check(sentence, offset, clause, token, stages, ages):
        before = _nearest_before(stages + ages, token)
        # "分別" pairs the names up, so each one only has to fit one of the others.
        every = any if _PAIRED.search(clause) else all

        if before in ages and not (_POINTS_FORWARD.match(clause, token.end()) and _first_after(stages, token.end())):
            stage = max((chain for chain in stages if chain.end <= before.start), key=lambda chain: chain.end, default=None)
            if stage is None or stage.is_range or before.is_range or _REPORTED.search(clause[stage.end:before.start]):
                return
            stage_names = '/'.join(item.key for item in stage.items)
            report(before.items, lambda age: every(in_column(item.key, age) for item in stage.items), token,
                   lambda age: f'incorrect {name} age group for stage {stage_names}: {age_rows[age][0]}')
            return

        stage = before if before in stages else _first_after(stages, token.end())
        if stage is None or stage.is_range:
            return
        age, or_total = _age_scope(sentence, offset + min(stage.start, token.start()), age_rows)
        or_column = age is None
        if age is None:
            # "Stage II was most common among patients aged 50-54" can be read both ways.
            age = _first_after(ages, token.end())
        if age is None or age.is_range:
            return
        claimed = stage.items[:1] if _RUNNER_UP.match(clause, stage.end) else stage.items
        age_names = '/'.join(age_rows[item.key][0] for item in age.items)
        report(claimed, lambda key: (or_total and is_extreme(totals.get(key, 0), totals.values())) or every(
            in_row(key, item.key) or (or_column and in_column(key, item.key)) for item in age.items
        ), token, lambda key: f'incorrect {name} stage for ages {age_names}: {key}')

    for sentence in _SENTENCE_BREAK.split(text):
        for offset, clause in _clauses(sentence):
            ages = _link_chains(_age_spans(clause, age_rows), clause)
            if _is_sex_specific(sentence, offset, clause) or not (ages or _age_scope(sentence, offset, age_rows)[0]):
                continue
            stages = _link_chains([_Span(match.start(), match.end(), label) for label, pattern in stage_patterns.items()
                                   for match in re.finditer(pattern, clause, re.I)], clause)
            for token in re.finditer(tokens, clause, re.I):
                if not _ORDINAL_BEFORE.search(clause[:token.start()]):
                    check(sentence, offset, clause, token, stages, ages)
    return errors
