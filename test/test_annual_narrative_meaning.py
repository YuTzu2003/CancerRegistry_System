"""Statements found in exported annual reports: the wrong ones must be stopped, the right ones not."""
import json
import unittest
from unittest.mock import patch

import modules.services.dashboard  # noqa: F401  Avoid the circular import of the blueprint.
import modules.blueprint.dashboard.llm_tasks as llm_tasks
import modules.blueprint.dashboard.narrative_facts as narrative_facts
import modules.blueprint.dashboard.narrative_meaning as narrative_meaning
import modules.blueprint.dashboard.narrative_numbers as narrative_numbers
import modules.blueprint.dashboard.reply as reply
from modules.blueprint.dashboard.narrative_facts import (
    NO_SURGERY, prepare_summary, share, stage_group, table_cancer, topic_name, wider_cancer,
)
from modules.blueprint.dashboard.narrative_meaning import unify_terms


def stage_summary(columns, rows=(), kind='stage_distribution', unknown=0):
    total = sum(columns.values())
    return {'summary_type': kind, 'stage_columns': list(columns), 'column_totals': columns, 'total_count': total,
            'included_count': total, 'analyzable_count': total + unknown, 'excluded_unknown': unknown,
            'excluded_not_applicable': 0,
            'rows': [{'label': name, 'by_column': cells, 'row_total': sum(cells.values())} for name, cells in rows]}


def table(field, summary, source=None):
    return field, prepare_summary(field, summary, source), source


FIGO = table('FIGO期別', stage_summary({'IA': 2, 'IA1': 2, 'IB': 2, 'IIC': 1}))
OVERALL = table('AJCC期別', stage_summary({'I': 2, 'IA': 3, 'IB': 2, 'IVB': 1}))
PROSTATE = table('AJCC期別', stage_summary({'I': 9, 'IIA': 30, 'IVB': 8}, unknown=1))
BREAST = table('AJCC期別', stage_summary({'0': 10, '1A': 22, '1B': 9, '2A': 14}))
TREATMENT = table('AJCC期別與首次療程', stage_summary(
    {'0': 5, 'IA': 20, 'IIIA': 6, 'IVA': 9},
    [('手術', {'0': 5, 'IA': 17, 'IIIA': 2, 'IVA': 0}), ('手術、化療', {'0': 0, 'IA': 3, 'IIIA': 3, 'IVA': 1}),
     ('化療', {'0': 0, 'IA': 0, 'IIIA': 0, 'IVA': 5}), ('放療、化療', {'0': 0, 'IA': 0, 'IIIA': 1, 'IVA': 3})],
    'stage_treatment_distribution'))
_NAMES = ['None; no surgery of primary site; autopsy ONLY', 'Partial mastectomy, NOS', 'Total mastectomy, NOS', 'WITH removal of nipple']
_PARENTS = ['', '', '', '3']
_CELLS = [{'I': 3, 'IV': 2}, {'I': 12, 'IV': 0}, {'I': 4, 'IV': 3}, {'I': 1, 'IV': 1}]
SURGERY = table('期別與手術術式|Breast::AJCC::1', stage_summary(
    {'I': 20, 'IV': 6}, list(zip(_NAMES, _CELLS)), 'stage_treatment_distribution'),
    {'group_label': '乳癌', 'surgery_rows': [
        {'row_key': str(index + 1), 'parent_row_key': parent, 'procedure': name, 'values': cells}
        for index, (name, parent, cells) in enumerate(zip(_NAMES, _PARENTS, _CELLS))]})
HISTOLOGY = table('組織型態', {'summary_type': 'histology_distribution', 'total_count': 50, 'rows': [
    {'label': '腺癌', 'label_en': 'Adenocarcinoma', 'count': 42},
    {'label': '腺癌（原位癌）', 'label_en': 'Adenocarcinoma in situ', 'count': 8}]})
RATIO = table('年齡中位數', {'summary_type': 'median_age', 'total_count': 44, 'male_count': 18, 'female_count': 26,
                           'male_median_age': 66.0, 'female_median_age': 61.5})
NO_WOMEN = table('年齡中位數', {'summary_type': 'median_age', 'total_count': 18, 'male_count': 18, 'female_count': 0,
                              'male_median_age': 66.0, 'female_median_age': None})

# Same shape as the tables of the website, with invented figures.
SEX_STAGE = table('AJCC Stage Distribution by Sex', stage_summary({'I': 17, 'II': 4, 'III': 6, 'IVA': 15, 'IVB': 7}, [
    ('男性', {'I': 13, 'II': 3, 'III': 2, 'IVA': 7, 'IVB': 4}), ('女性', {'I': 4, 'II': 1, 'III': 4, 'IVA': 8, 'IVB': 3})]))
AGE_STAGE = table('AJCC Stage Distribution by Age Group', stage_summary({'I': 5, 'IIA': 4}, [
    ('35-39', {'I': 0, 'IIA': 0}), ('40-44', {'I': 1, 'IIA': 1}), ('45-49', {'I': 0, 'IIA': 0}), ('50-54', {'I': 4, 'IIA': 3})]))
AGES = table('性別與年齡分佈', {'summary_type': 'gender_age_distribution', 'total_count': 16, 'male_count': 9, 'female_count': 7,
                         'age_groups': [{'label': label, 'male_count': male, 'female_count': female, 'total_count': male + female}
                                        for label, male, female in (('<=19', 0, 0), ('20-24', 0, 0), ('35-39', 0, 0),
                                                                    ('40-44', 2, 1), ('45-49', 1, 0), ('50-54', 6, 6))]})
BRACKETS = table('組織型態分佈', {'summary_type': 'histology_distribution', 'total_count': 54, 'rows': [
    {'label': '腺癌', 'label_en': 'ADENOCARCINOMA', 'count': 41},
    {'label': '腺癌(原位癌)', 'label_en': 'ADENOCARCINOMA(in situ)', 'count': 7},
    {'label': '非特定上皮癌(原位癌)', 'label_en': 'CARCINOMA, NOS(in situ)', 'count': 4},
    {'label': '邊緣區淋巴瘤(脾臟、結節及MALT)', 'label_en': 'MARGINAL ZONE LYMPHOMA', 'count': 2}]})
SITE_TREATMENT = table('期別與首次療程（AJCC期別）', stage_summary(
    {'Stage IA': 9, 'Stage IIA': 7, 'Stage IIB': 6},
    [('手術', {'Stage IA': 8, 'Stage IIA': 4, 'Stage IIB': 0}), ('化療', {'Stage IA': 1, 'Stage IIA': 3, 'Stage IIB': 6})],
    'stage_treatment_distribution'))
SIXTY_FOUR = table('AJCC期別', stage_summary({'0': 11, 'IA': 20, 'IIA': 14, 'IIB': 19}))
ONE_CASE = table('AJCC期別', stage_summary({'III': 1}))
CLASSES = ('個案分類', {'summary_type': 'display_data_summary'}, {
    'total_count': 30, 'class0_total': 0, 'class1_total': 19, 'class2_total': 6, 'class3_total': 5,
    '1_1_1': 19, '2_2_1': 6, '3_2_2': 1, '3_3_2': 4})

WRONG_ZH = [
    (SEX_STAGE, '第一期個案數最多，共17例；第四期（含IVA、IVB期）共22例。'),
    (SEX_STAGE, '第一期（含I期）個案數最多，共17例（34.7%）。'), (SEX_STAGE, '兩性別均以I期個案數最多。'),
    (SEX_STAGE, '兩性別均以IVA期為主。'), (SEX_STAGE, '第四期（含IVA、IVB期）最多，第三期（含III期）次之。'),
    (SEX_STAGE, '男性以IVA期最多。'), (SEX_STAGE, '以IVA期個案數最多。'), (SEX_STAGE, '第二期（含II期）次之。'), (SEX_STAGE, '第三期（含III期）個案數最少，共6例。'),
    (AGES, '40-44歲以下各年齡組別均無個案記錄。'), (AGES, '45-49歲以上均無個案。'), (AGES, '20-24歲至45-49歲組均無個案。'),
    (AGES, '兩性均以40-44歲組個案數最多。'), (AGE_STAGE, '40-44歲以下各年齡層均無個案。'),
    (BRACKETS, '腺癌（原位癌）共41例。'), (BRACKETS, '以腺癌（原位癌）個案數最多。'), (BRACKETS, '腺癌共7例。'),
    (SITE_TREATMENT, 'IIB期共7例。'), (SITE_TREATMENT, '第二期（含IIA期）共13例。'),
    (SIXTY_FOUR, 'IA期20例，占31.2%。'),
    (FIGO, '全部個案均屬第一期範圍。'), (FIGO, '全部個案分期均屬I期（IA、IA1、IB、IIC）。'),
    (OVERALL, '第一期（含I、IA期）共7例。'), (OVERALL, '第一期（含I、IA、IB期）共5例。'),
    (OVERALL, '第一期（含I、IA、IB期）共7例（62.5%）。'), (OVERALL, 'IA期為最高分期類別，共3例。'),
    (PROSTATE, '納入47例，其中1例因分期不明未納入分析。'), (BREAST, '1B期共10例。'),
    (TREATMENT, '手術合併化療共7例，主要分佈於IVA期。'),
    (TREATMENT, '化療共6例。'),
    (SURGERY, '未接受手術（僅解剖）共5例。'), (SURGERY, '部分腮腺切除術（Partial mastectomy, NOS）共12例。'),
    (HISTOLOGY, '以腺癌8例最多。'),
    (RATIO, '性別比（男：女）為0.69：1，女男比為1.00。'), (RATIO, '性別比（男：女）為1.44：1。'),
    (NO_WOMEN, '性別比（男：女）為18.00：1。'),
]
RIGHT_ZH = [
    (SEX_STAGE, '以第四期（含IVA、IVB期）個案數最多，共22例（44.9%）；就單一期別而言，I期最多，共17例（34.7%）。'),
    (SEX_STAGE, '男性以I期最多（13例），女性以IVA期最多（8例）。'), (SEX_STAGE, '兩性別均以第四期（含IVA、IVB期）居多。'),
    (SEX_STAGE, '第四期（含IVA、IVB期）個案數最多，共22例；第一期（含I期）次之，共17例（34.7%）。'),
    (SEX_STAGE, '第四期（含IVA、IVB期）最多，共22例；男性以I期最多（13例）；女性20例，其個案數最多的分期為IVA期（8例）。'),
    (SEX_STAGE, '男性以第一期最多（13例）。'), (SEX_STAGE, '第二期（含II期）個案數最少，共4例。'),
    (AGES, '35-39歲以下各年齡層均無個案。'), (AGES, '40歲以下各年齡組別均無個案。'), (AGES, '19歲及以下至35-39歲組均無個案。'),
    (AGES, '40-44歲至50-54歲各組均有個案，而19歲以下至35-39歲組無個案。'), (AGES, '兩性均以50-54歲組個案數最多。'), (AGES, '45-49歲組女性無個案。'), (AGE_STAGE, '35-39歲及45-49歲組均無個案。'),
    (BRACKETS, '腺癌最多，共41例；腺癌（原位癌）次之，共7例；非特定上皮癌（原位癌）4例，邊緣區淋巴瘤2例。'),
    (BRACKETS, '邊緣區淋巴瘤（脾臟、結節及MALT）共2例。'),
    (SITE_TREATMENT, '以第二期（含IIA、IIB期）個案數最多，共13例（59.1%）；手術共12例，主要分佈於IA期（8例）。'),
    (SIXTY_FOUR, 'IA期20例，占31.3%。'), (SITE_TREATMENT, '第二期（IIA期、IIB期）共13例（59.1%），個案數最多。'),
    (FIGO, 'IIC期個案數最少，為1例（14.3%）。'), (FIGO, '全部個案屬第一期及第二期。'),
    (OVERALL, '第一期（含I、IA、IB期）共7例（87.5%），IA期個案數最多（3例，占37.5%）。'),
    (OVERALL, '以第一期（含I、IA、IB期）為主。'), (PROSTATE, '可分析48例，其中1例因分期不明未納入。'),
    (PROSTATE, '本表納入47例，另有1例因分期不明未納入。'),
    (BREAST, '1A期個案數最多（22例，占40.0%），其次為2A期（14例，占25.5%）及0期（10例，占18.2%）。'),
    (BREAST, '1B期為非零期別中個案數最少者（9例）。'),
    (TREATMENT, '首次療程以手術最多（24例，占60.0%），僅見於0至IIIA期；手術合併化療共7例，主要分佈於IA及IIIA期。'),
    (TREATMENT, 'IVA期共9例，其中5例接受化療。'),
    (SURGERY, '部分乳房切除術（Partial mastectomy, NOS）最多，共12例，其次為全乳房切除術（Total mastectomy, NOS）7例，'
              '未接受原發部位手術者5例。'),
    (HISTOLOGY, '腺癌42例（84.0%），原位腺癌8例（16.0%）。'),
    (HISTOLOGY, '腺癌個案數較多，占42例（84.0%），其次為腺癌（原位癌）8例（16.0%）。'),
    (RATIO, '性別比（男：女）為0.69：1。'), (NO_WOMEN, '男性18例，女性0例，性別比無法計算。'),
]
WRONG_EN = [
    (CLASSES, 'Class 1 comprised 18 cases.'), (CLASSES, 'Class 2 comprised 7 cases.'),
    (SEX_STAGE, 'Both sexes had the highest case count in stage I.'),
    (SEX_STAGE, 'Overall stage I (including I) had the most cases (17, 34.7%).'),
    (AGES, 'No cases were recorded in the 40–44 age group and below.'),
    (BRACKETS, 'Adenocarcinoma in situ was the most common type with 41 cases.'),
    (FIGO, 'All cases fell within Stage I.'), (OVERALL, 'Overall stage I (including I and IA) comprised 7 cases.'),
    (OVERALL, 'Overall stage I (including I, IA, and IB) comprised 5 cases.'),
    (PROSTATE, 'A total of 47 cases were included, of which 1 was excluded due to unknown stage.'),
    (BREAST, '乳癌 comprised 55 cases.'), (SURGERY, 'No surgery of the primary site (autopsy only) accounted for 5 cases.'),
    (TREATMENT, 'Surgery with chemotherapy accounted for 7 cases, mainly in Stage IVA.'),
    (RATIO, 'The female-to-male ratio was 1.00.'), (OVERALL, 'Stage IA was the highest stage, with 3 cases.'),
]
RIGHT_EN = [
    (CLASSES, 'For Class 1 and Class 2 cases, the first course was completed at our hospital (19 and 6 cases, respectively).'),
    (CLASSES, 'Class 1 comprised 19 cases (63.3%); all Class 2 cases (6, 20.0%) completed treatment at our hospital.'),
    (SEX_STAGE, 'Overall stage IV (including IVA and IVB) had the most cases (22, 44.9%); among individual stages, stage I had the most (17, 34.7%).'),
    (SEX_STAGE, 'By overall stage, stage IV (including IVA and IVB) had the most cases (22, 44.9%), followed by stage I (17, 34.7%).'),
    (SEX_STAGE, 'Among individual stages, stage I (17 cases, 34.7%) had the most and stage II (4 cases, 8.2%) the fewest.'),
    (SEX_STAGE, 'Males (29 cases, 59.2%) had the most cases in stage I (13), while females (20 cases, 40.8%) had the most in stage IVA (8).'),
    (AGES, 'No cases were recorded in age groups below 40–44 years.'),
    (SIXTY_FOUR, 'Stage IA had the most cases (20); stage IIB had the next highest count (19).'),
    (BRACKETS, 'Adenocarcinoma was the most common (41 cases, 75.9%), followed by adenocarcinoma in situ (7 cases, 13.0%).'),
    (SITE_TREATMENT, 'Overall stage II (including IIA and IIB) comprised 13 cases (59.1%).'),
    (SITE_TREATMENT, 'Overall stage II (IIA, IIB) had the most cases, at 13 (59.1%).'),
    (BRACKETS, 'Adenocarcinoma was the most prevalent at 41 cases (75.9%) and adenocarcinoma in situ at 7 cases (13.0%).'),
    (OVERALL, 'Overall stage I (including I, IA and IB) comprised 7 cases (87.5%).'),
    (OVERALL, 'Overall stage I (including I, IA, and IB) accounted for 7 cases (87.5%), with IA being the most frequent substage (3 cases, 37.5%).'),
    (OVERALL, 'The overall stage I group (stages I, IA, and IB combined) totaled 7 cases (87.5%).'),
    (BREAST, 'Stage 1A was the most frequent (22 cases, 40.0%), followed by Stage 2A (14 cases, 25.5%).'),
    (TREATMENT, 'Surgery was the most common treatment (24 cases, 60.0%), followed by surgery with chemotherapy (7 cases, 17.5%).'),
    (TREATMENT, 'Surgery was given to 24 cases (60.0%), concentrated in Stage 0, IA, and IIIA.'),
    (SURGERY, 'Partial mastectomy, NOS was the most common procedure (12 cases); 5 cases had no surgery of the primary site.'),
    (RATIO, 'The male-to-female sex ratio was 0.69:1.'),
]


def conflicts(case, language):
    (field, summary, source), text = case
    other = {'zh-TW': 'en', 'en': 'zh-TW'}[language]
    return reply._annual_narrative_conflicts({language: text, other: ''}, summary, field, source, '乳癌')


def issues(case, language='zh-TW'):
    (field, summary, _), text = case
    return reply._annual_wording_issues({'zh-TW': '', 'en': '', language: text}, summary, field)


class NarrativeMeaningTests(unittest.TestCase):
    def test_wrong_statements_are_stopped(self):
        for language, cases in (('zh-TW', WRONG_ZH), ('en', WRONG_EN)):
            for case in cases:
                with self.subTest(text=case[1]):
                    self.assertTrue(conflicts(case, language))

    def test_right_statements_pass(self):
        for language, cases in (('zh-TW', RIGHT_ZH), ('en', RIGHT_EN)):
            for case in cases:
                with self.subTest(text=case[1]):
                    self.assertEqual(conflicts(case, language), [])
                    self.assertEqual(issues(case, language), [])

    def test_wording_asks_for_a_rewrite_only(self):
        for case in [
            (BREAST, '1A期占絕對多數。'), (BREAST, '此分佈與流行病學特徵一致。'), (BREAST, '晚期個案較少。'),
            (TREATMENT, '首次療程以手術最多（24例），化療5例。'),
            (TREATMENT, 'IVA期個案分別接受化療及放療合併化療。'),
            (SURGERY, '部分乳房切除術最多，共12例。'),
        ]:
            with self.subTest(text=case[1]):
                self.assertTrue(issues(case))
                self.assertEqual(conflicts(case, 'zh-TW'), [])
        for case in [
            (SEX_STAGE, 'I期個案數最多，共17例；第四期（含IVA、IVB期）共22例。'),
            (ONE_CASE, '第III期為個案數最多亦為最少之分期。'), (AGES, '其餘年齡組個案數最少（0例）。'),
        ]:
            with self.subTest(text=case[1]):
                self.assertTrue(issues(case))
                self.assertEqual(conflicts(case, 'zh-TW'), [])
        self.assertEqual(issues((TREATMENT, '首次療程以手術最多（24例），放療合併化療最少（4例）。')), [])

    def test_prepared_facts(self):
        self.assertEqual([stage_group(label) for label in ('0A', 'IA1', '2B', 'IIIC', 'IVB', 'A', 'X')],
                         ['0', 'I', 'II', 'III', 'IV', None, None])
        totals = {item['group']: (item['count'], item['includes']) for item in OVERALL[1]['stage_group_totals']}
        self.assertEqual(totals['I'], (7, ['I', 'IA', 'IB']))
        self.assertNotIn('stage_group_totals', prepare_summary('BCLC期別', stage_summary({'A': 3, 'B': 2}), None))
        self.assertEqual(RATIO[1]['sex_ratio_male_to_female_1'], '0.69')
        self.assertIsNone(NO_WOMEN[1]['sex_ratio_male_to_female_1'])
        rows = SURGERY[1]['rows']
        self.assertEqual([row['row_total'] for row in rows], sorted((row['row_total'] for row in rows), reverse=True))
        self.assertIn(NO_SURGERY[0], [row['label'] for row in rows])
        self.assertIn('Total mastectomy, NOS > WITH removal of nipple', [row['label'] for row in rows])
        self.assertNotIn('::', topic_name(SURGERY[0], SURGERY[2]))

    def test_stage_names_and_percentages_match_the_displayed_table(self):
        summary = SITE_TREATMENT[1]
        self.assertEqual(list(summary['column_totals']), ['IA', 'IIA', 'IIB'])
        self.assertEqual(list(summary['rows'][0]['by_column']), ['IA', 'IIA', 'IIB'])
        self.assertEqual([share(20, 64), share(4, 64), share(1, 3), share(0, 0)], ['31.3%', '6.3%', '33.3%', '0.0%'])

    def test_calculated_summaries_are_consistent(self):
        for field, summary, source in (
                FIGO, OVERALL, PROSTATE, BREAST, TREATMENT, SURGERY, RATIO, NO_WOMEN, SEX_STAGE, AGE_STAGE, AGES, BRACKETS,
                SITE_TREATMENT, SIXTY_FOUR, ONE_CASE):
            for style in reply.STYLE_PROMPTS:
                text = (reply._annual_safe_fallback(summary, style)
                        or reply.build_annual_narrative(field, summary, source or {}, style))
                with self.subTest(field=field, style=style):
                    self.assertEqual(reply._annual_narrative_conflicts(text, summary, field, source, ''), [])

    def test_procedure_names_without_the_table_hierarchy(self):
        rows = [{'label': label, 'label_en': label, 'row_total': 1, 'by_column': {'IVA': 1}} for label in (
            'Local tumor excision, NOS > Laser excision', 'Local tumor destruction, NOS > Laser',
            'Total (simple) mastectomy > WITHOUT removal of uninvolved contralateral breast',
            'Esophagectomy, NOS WITH laryngectomy and/or gastrectomy, NOS > Partial gastrectomy')]
        names = narrative_facts.report_names(rows)
        self.assertEqual(list(names.values()), [
            'Laser excision', 'Local tumor destruction, NOS – Laser',
            'Total (simple) mastectomy, WITHOUT removal of uninvolved contralateral breast',
            'Esophagectomy, NOS WITH laryngectomy and/or gastrectomy, NOS – Partial gastrectomy'])
        clean = narrative_facts.without_arrows
        self.assertEqual(clean('雷射切除（Local tumor excision, NOS > Laser excision）1例', names), '雷射切除（Laser excision）1例')
        self.assertEqual(clean('咽切除術（Pharyngectomy, NOS）> 部分咽切除術2例', {}), '咽切除術（Pharyngectomy, NOS）之部分咽切除術2例')
        self.assertEqual(clean('年齡>85歲', {}), '年齡>85歲')
        wrong = narrative_facts.heading_only_issues
        self.assertTrue(wrong('局部腫瘤切除術（Local tumor excision, NOS）1例，屬IVA期。', rows))
        self.assertFalse(wrong('雷射切除（Laser excision）1例，屬IVA期。', rows))
        self.assertFalse(wrong('局部腫瘤切除術（Local tumor excision, NOS）之雷射切除（Laser excision）1例。', rows))
        self.assertFalse(wrong('Total (simple) mastectomy: 1 case.', rows))

    def test_a_semicolon_in_a_procedure_name_means_or(self):
        name = 'Limited/partial pharyngectomy; tonsillectomy, bilateral tonsillectomy'
        label, prostate = f'Pharyngectomy, NOS > {name}', 'Radical prostatectomy, NOS; total prostatectomy, NOS'
        debulking = 'Debulking; cytoreductive surgery, NOS, WITH colon resection'
        rows = [{'label': item, 'label_en': item} for item in (label, 'Pharyngectomy, NOS', prostate, debulking)]
        names = narrative_facts.report_names(rows)
        zh = lambda text: narrative_facts.write_alternatives(text, 'zh-TW', rows, names)
        for joined in ('合併', '及', '；', '、', '或'):
            self.assertEqual(zh(f'術式以部分咽切除術{joined}扁桃腺切除術（{name}）最多'), f'術式以部分咽切除術或扁桃腺切除術（{name}）最多')
        self.assertEqual(zh(f'以部分咽切除術；扁桃腺切除術、雙側扁桃腺切除術（{name}）最多'),
                         f'以部分咽切除術、扁桃腺切除術或雙側扁桃腺切除術（{name}）最多')
        for text in (f'未接受原發部位手術與部分咽切除術（{name}）最多', f'葉切除術與部分咽切除術（{name}）各3例',
                     '全切除術與咽切除術（Pharyngectomy, NOS）各3例', f'腫瘤減積手術合併大腸切除術（{debulking}）2例'):
            self.assertEqual(zh(text), text)
        english = lambda text: narrative_facts.restore_alternatives(text, rows, names)
        write = lambda text: narrative_facts.write_alternatives(english(text), 'en', rows, names)
        self.assertEqual(english('First, limited/partial pharyngectomy with tonsillectomy and bilateral tonsillectomy (3 cases)'),
                         'First, limited/partial pharyngectomy; tonsillectomy, bilateral tonsillectomy (3 cases)')
        self.assertEqual(write('limited/partial pharyngectomy with tonsillectomy, bilateral tonsillectomy was first'),
                         'limited/partial pharyngectomy, tonsillectomy or bilateral tonsillectomy was first')
        self.assertEqual(write(f'{prostate} was first'), 'Radical prostatectomy, NOS or total prostatectomy, NOS was first')
        self.assertEqual(write('pharyngectomy, NOS and laser excision had 1 case each'), 'pharyngectomy, NOS and laser excision had 1 case each')

    def test_a_remark_after_a_semicolon_is_not_another_operation(self):
        ovary = 'Unilateral (salpingo-) oophorectomy; unknown if hysterectomy done'
        organ = 'Hemicolectomy > Plus resection of contiguous organ; example: small bowel, bladder'
        rows = [{'label': label, 'label_en': label, 'row_total': 1, 'by_column': {'IA': 1}} for label in (f'{ovary} > WITHOUT hysterectomy', ovary, organ)]
        names = narrative_facts.report_names(rows)
        self.assertEqual(names[rows[0]['label']], 'Unilateral (salpingo-) oophorectomy, WITHOUT hysterectomy')
        self.assertEqual(narrative_facts._alternatives(rows, names), {})
        omentum = 'Oophorectomy WITH OMENTECTOMY, NOS; partial or total; unknown if hysterectomy done'
        self.assertEqual(narrative_facts.report_names([{'label': f'{omentum} > WITH hysterectomy'}]).popitem()[1],
                         'Oophorectomy WITH OMENTECTOMY, NOS, WITH hysterectomy')
        patterns = narrative_numbers.row_patterns(rows)
        self.assertTrue(patterns[rows[0]['label']].search(names[rows[0]['label']]))

    def test_all_other_groups_are_compared_with_every_remaining_row(self):
        cells = {'60-64': {'0A': 1}, '65-69': {'0A': 3}, '70-74': {'0A': 4, 'I': 1}, '75-79': {'I': 1}, '80-84': {'0A': 4}, '≧85': {'0A': 4}}
        summary = {'summary_type': 'stage_distribution', 'included_count': 18, 'analyzable_count': 19,
                   'column_totals': {'0A': 16, 'I': 2}, 'rows': [{'label': label, 'row_total': sum(row.values()), 'by_column': row} for label, row in cells.items()]}
        patterns, rows, _ = reply._name_patterns(summary)
        wrong = lambda text, language='zh-TW': narrative_meaning.meaning_conflicts(text, language, 'AJCC Stage Distribution by Age Group', summary, patterns, rows, [])
        only = '70-74歲為唯一同時包含0A期（4例）與I期（1例）的年齡組，其餘有個案的年齡組均僅見0A期。'
        self.assertIn('75-79', wrong(only)[0])
        self.assertTrue(wrong('The 70–74 group was the only band with both stages; all other age groups with cases comprised stage 0A only.', 'en'))
        self.assertEqual(wrong(f'75-79歲1例，屬I期；{only}'), [])
        self.assertTrue(wrong('70-74歲5例，其餘年齡組均無個案。'))
        self.assertEqual(wrong('個案分佈於60-64歲至85歲以上，其餘年齡組均無個案。'), [])
        self.assertTrue(wrong('70-74歲5例，80-84歲4例，其餘有個案的年齡組各1例。'))
        self.assertEqual(wrong('65-69歲3例，70-74歲5例，80-84歲及85歲以上各4例，其餘有個案的年齡組各1例。'), [])

    def test_the_remaining_treatments_do_not_hide_a_larger_one(self):
        counts = {'TURP、荷爾蒙': 7, 'TURP': 4, '手術、荷爾蒙': 2, '手術': 1, '化療': 1}
        summary = stage_summary({'T2b': 15}, [(name, {'T2b': count}) for name, count in counts.items()], 'stage_treatment_distribution')
        patterns, rows, _ = reply._name_patterns(summary)
        found = lambda text, language='zh-TW': [issue for issue in narrative_meaning.wording_issues(
            text, language, TREATMENT, summary, patterns, rows) if 'remaining' in issue]
        self.assertTrue(found('TURP、荷爾蒙最多（7例），其次為TURP（4例），其餘兩種療程各1例。'))
        self.assertEqual(found('TURP、荷爾蒙7例，TURP 4例，手術、荷爾蒙2例，其餘兩種療程各1例。'), [])
        self.assertEqual(found('TURP plus hormone therapy had 7 cases, TURP 4 cases and surgery plus hormone therapy 2 cases; the remaining two treatments each had 1 case.', 'en'), [])

    def test_the_calculated_summary_gets_chinese_procedure_names(self):
        rows = [{'label': name} for name in ('Wide excision, NOS', 'Laser excision')]
        text = '以Wide excision, NOS個案數最多（3例），其次為Laser excision（1例）。'
        answer = json.dumps({'Wide excision, NOS': '廣泛切除術', 'Laser excision': 'laser 切除'}, ensure_ascii=False)
        with patch.object(reply, 'request_llm_chat', return_value=answer):
            self.assertEqual(reply._add_chinese_names(text, rows, {}, lambda new: True),
                             '以廣泛切除術（Wide excision, NOS）個案數最多（3例），其次為Laser excision（1例）。')
            self.assertEqual(reply._add_chinese_names(text, rows, {}, lambda new: False), text)
        colon = 'Subtotal colectomy (total right or left colon and more)'
        with patch.object(reply, 'request_llm_chat', return_value='{"Subtotal colectomy": "次全結腸切除術"}'):
            self.assertEqual(reply._add_chinese_names(f'以{colon}最多。', [{'label': colon}], {}, lambda new: True), f'以次全結腸切除術（{colon}）最多。')
        with patch.object(reply, 'request_llm_chat', side_effect=RuntimeError):
            self.assertEqual(reply._add_chinese_names(text, rows, {}, lambda new: True), text)

    def test_procedures_have_a_chinese_name_in_front(self):
        rows = [{'label': name} for name in ('Wide excision, NOS', 'Local tumor excision, NOS > Laser excision', NO_SURGERY[0])]
        found = lambda text: narrative_facts.untranslated_names(text, rows, narrative_facts.report_names(rows))
        self.assertEqual(found('術式以Wide excision, NOS最多，Laser excision次之。'), ['Wide excision, NOS', 'Laser excision'])
        self.assertEqual(found('AJCC期別：廣泛切除術（Wide excision, NOS）最多，未接受原發部位手術次之。'), [])

    def test_task_records_show_the_narrative_style(self):
        style = lambda payload: llm_tasks._analysis_info(payload)['narrative_style']
        self.assertEqual(style({'items': [{'mode_ai': 'concise'}, {'mode_ai': 'concise'}]}), '精簡摘要')
        self.assertEqual(style({'mode_ai': 'formal'}), '正式報告')
        self.assertEqual(style({'items': []}), '')

    def test_terms(self):
        self.assertEqual(unify_terms('分布以IA期最多，佔3件。'), '分佈以IA期最多，占3例。')

    def test_concise_style_receives_neither_exclusions_nor_stage_sums(self):
        field, summary, _ = OVERALL
        reply_text = json.dumps({'zh-TW': '本表納入8例，IA期最多（3例）。', 'en': 'Stage IA had the most cases (3 cases).'})
        prompts = {}
        for style in reply.STYLE_PROMPTS:
            with patch.object(reply, 'request_llm_chat', return_value=reply_text) as call:
                reply.get_chart_insight_logic({'field_key': field, 'mode_ai': style, 'data': {'verified_summary': summary}})
            prompts[style] = call.call_args.args[0][1]['content']
        for key in ('"stage_group_totals"', '"excluded_unknown"', '"analyzable_count"'):
            self.assertNotIn(key, prompts['concise'])
            self.assertIn(key, prompts['formal'])

    def test_case_classes_are_sent_with_their_definitions(self):
        source = {'total_count': 30, 'class0_total': 2, 'class1_total': 28, '1_1_1': 28, '0_1_6': 2}
        answer = json.dumps({'zh-TW': '本表共30例。', 'en': 'The table has 30 cases.'})
        with patch.object(reply, 'request_llm_chat', return_value=answer) as call:
            reply.get_chart_insight_logic({'field_key': '個案分類', 'data': {'display_data': source}})
        prompt = call.call_args.args[0][1]['content']
        self.assertIn('本院診斷，未於本院接受首次治療', prompt)
        self.assertIn('93.3%', prompt)

    def _soft(self, table_, zh, en='x'):
        return reply._annual_wording_issues({'zh-TW': zh, 'en': en}, table_[1], table_[0])

    def _hard(self, table_, zh, en='x'):
        return reply._annual_narrative_conflicts({'zh-TW': zh, 'en': en}, table_[1], table_[0], table_[2])

    def test_surgery_table_uses_its_own_cancer(self):
        field, summary, source = SURGERY
        source = {**source, 'cancer': '結腸癌', 'cancer_en': 'Colon', 'stage_system': 'AJCC'}
        title = '結腸、直腸及肛門癌'
        drafts = [json.dumps({'zh-TW': zh, 'en': 'The table has 26 cases.'}) for zh in ('2023年結腸、直腸及肛門癌共納入26例。', '2023年結腸癌共納入26例。')]
        with patch.object(reply, 'request_llm_chat', side_effect=drafts) as call:
            result = reply.get_chart_insight_logic({'field_key': field, 'report_title': title, 'data': {
                'verified_summary': summary, 'display_data': source}})
        prompt = call.call_args_list[0].args[0][1]['content']
        self.assertNotIn(title, prompt)
        self.assertIn('[Cancer / Report]結腸癌 (English site name: Colon)', prompt)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(result['insight'], '2023年結腸癌共納入26例。')

    def test_table_cancer_names(self):
        self.assertEqual(table_cancer('期別與手術術式|x', {'cancer': '肝', 'cancer_en': 'Liver'}), ('肝癌', 'Liver'))
        self.assertIsNone(table_cancer('AJCC期別', {'cancer': '肝'}))
        self.assertIsNone(table_cancer('期別與手術術式|x', {'cancer': 'Colon'}))
        self.assertTrue(wider_cancer('2023年肝及肝內膽管癌共納入44例。', '肝及肝內膽管癌', '肝癌'))
        self.assertTrue(wider_cancer('口腔癌（含口腔、口咽、下咽）共41例。', '口腔癌症(含口腔、口咽、下咽)', '口腔癌'))
        for text, title, cancer in (('肝內膽管癌共2例。', '肝及肝內膽管癌', '肝內膽管癌'), ('結腸癌以結腸直腸切除術最多。', '結腸、直腸及肛門癌', '結腸癌'),
                                    ('直腸癌(含 RS Colon)共18例。', '結腸、直腸及肛門癌', '直腸癌(含 RS Colon)'), ('乳癌共64例。', '乳癌', '乳癌')):
            self.assertFalse(wider_cancer(text, title, cancer), text)

    def test_stage_missing_from_the_table(self):
        only_iv = table('AJCC期別', stage_summary({'IVA': 4, 'IVB': 1, 'IVC': 1}))
        self.assertTrue(self._hard(only_iv, '下咽癌（AJCC II期）共納入6例。'))
        self.assertTrue(self._hard(only_iv, 'x', 'Cancer (AJCC stage II) had 6 cases.'))
        for zh, en in (('第四期（含IVA、IVB、IVC期）共6例。', 'Overall stage IV had 6 cases.'), ('無II期個案。', 'There were no stage II cases.')):
            self.assertFalse(self._hard(only_iv, zh, en), zh)

    def test_tied_groups_are_all_named(self):
        tied = table('AJCC期別', stage_summary({'IA': 5, 'IB': 1, 'IIA': 1, 'IIB': 3, 'IIIB': 1, 'IIIC': 1}))
        self.assertTrue(self._soft(tied, 'IB、IIA及IIIB期個案數最少，各1例。'))
        self.assertTrue(self._soft(tied, 'x', 'Stages IB, IIA, and IIIB had the fewest (1 each, 5.6% each).'))
        for text in ('IB、IIA、IIIB及IIIC期個案數最少，各1例。', 'IA期個案數最多，5例。', 'IIB期3例。'):
            self.assertFalse(self._soft(tied, text), text)
        whole = table('AJCC期別', stage_summary({'I': 1, 'IE': 1, 'II': 1, 'III': 2, 'IV': 6}))
        self.assertFalse(self._soft(whole, 'x', 'Overall stage I (including I and IE) had 2 cases, and stage II had the fewest (1).'))

    def test_larger_age_groups_are_not_skipped(self):
        ages = table('性別與年齡分佈', {'summary_type': 'gender_age_distribution', 'total_count': 29, 'male_count': 29, 'female_count': 0, 'age_groups': [
            {'label': label, 'male_count': n, 'female_count': 0, 'total_count': n} for label, n in (
                ('40-44', 0), ('50-54', 1), ('55-59', 6), ('60-64', 6), ('65-69', 8), ('70-74', 8 + 1))]})
        ages[1]['total_count'] = ages[1]['male_count'] = 30
        self.assertTrue(self._soft(ages, '70-74歲最多（9例），55-59歲與60-64歲並列（各6例）。'))
        self.assertTrue(self._hard(ages, '70-74歲最多（9例），55-59歲與60-64歲並列次多，各6例。'))
        for text in ('70-74歲最多（9例），65-69歲次之（8例），55-59歲與60-64歲各6例。', '70-74歲最多（9例）；40-44歲無個案，50-54歲1例。',
                     '70-74歲最多（9例），50-54歲最少（1例）。'):
            self.assertFalse(self._soft(ages, text) + self._hard(ages, text), text)

    def test_larger_treatments_are_not_skipped(self):
        treatment = table('AJCC期別與首次療程', stage_summary({'I': 9, 'II': 15, 'IVB': 11}, [
            ('TURP', {'I': 8, 'II': 9, 'IVB': 0}), ('手術', {'I': 0, 'II': 6, 'IVB': 2}), ('TURP、放療、荷爾蒙', {'I': 0, 'II': 0, 'IVB': 5}),
            ('TURP、荷爾蒙', {'I': 1, 'II': 0, 'IVB': 4})], 'stage_treatment_distribution'))
        # The "8例" of stage I is not the surgery row, which has 8 cases as well.
        skipped = self._soft(treatment, 'TURP個案數最多，共17例，其中8例屬I期；TURP合併荷爾蒙治療共5例，其中4例屬IVB期。')
        self.assertTrue(any('larger groups were skipped' in issue and '手術 (8 cases)' in issue for issue in skipped), skipped)
        for text in ('TURP個案數最多，共17例，其中8例屬I期；手術次之，共8例。', 'TURP個案數最多，共17例；手術8例，TURP合併荷爾蒙治療5例。',
                     'TURP個案數最多，共17例；TURP合併荷爾蒙治療個案數最少，共5例。', 'TURP個案數最多，共17例。'):
            self.assertFalse([issue for issue in self._soft(treatment, text) if 'skipped' in issue], text)

    def test_shortened_procedure_name_is_not_skipped(self):
        rows = [('Lobectomy, NOS', {'I': 9, 'II': 0}), ('TURP—cancer is incidental finding during surgery', {'I': 0, 'II': 6}), ('Wide excision, NOS', {'I': 4, 'II': 0})]
        surgery = table('期別與手術術式|x', stage_summary({'I': 13, 'II': 6}, rows, 'stage_treatment_distribution'), {'surgery_rows': [
            {'row_key': str(index), 'parent_row_key': '', 'procedure': name} for index, (name, _) in enumerate(rows)]})
        text = '葉切除術（Lobectomy, NOS）最多，共9例，{}廣泛切除術（Wide excision, NOS）4例。'
        found = lambda middle: [issue for issue in self._soft(surgery, text.format(middle)) if 'skipped' in issue]
        self.assertFalse(found('經尿道切除術（TURP—incidental）6例，'))
        self.assertTrue(found(''))

    def test_chinese_procedure_name_needs_the_english_name(self):
        name = 'Wedge or segmental resection; partial proctosigmoidectomy, NOS'
        for text in ('手術術式方面，楔狀切除術或節段切除術或直腸乙狀結腸切除術（部分），NOS個案數最多，共11例（61.1%），其中IIIB期4例。',
                     '內視鏡黏膜切除術（EMR）（2例，11.1%）及刮除術及電燒（1例，5.6%）。', '以楔狀切除術，未另說明最多（IIIB期4例）。'):
            self.assertTrue(narrative_facts.names_without_english(text), text)
        for text in (f'楔狀切除術或節段切除術或部分直腸乙狀結腸切除術，未另說明（{name}）個案數最多，共11例。',
                     f'楔狀切除術（{name}）11例；其中楔狀切除術以IIIB期最多（4例）。', '未接受原發部位手術次之，共4例。',
                     '部分結腸切除術（節段切除術）（Partial colectomy, segmental resection）次之，共12例。',
                     '內視鏡黏膜切除術（EMR）2例。', '全部13例均接受切除性切片（Excisional biopsy）。', '手術術式以I期最多，共3例。'):
            self.assertFalse(narrative_facts.names_without_english(text), text)

    def test_spaces_in_a_translated_name_are_accepted(self):
        name = 'Radical prostatectomy, NOS; total prostatectomy, NOS'
        answer = json.dumps({name: '根治性攝護腺切除術，未特指 或 全攝護腺切除術，未特指'}, ensure_ascii=False)
        with patch.object(reply, 'request_llm_chat', return_value=answer):
            self.assertEqual(reply._add_chinese_names(f'以{name}最多。', [{'label': name}], {}, lambda new: True),
                             f'以根治性攝護腺切除術，未特指或全攝護腺切除術，未特指（{name}）最多。')

    def _colon(self):
        subtotal = 'Subtotal colectomy/hemicolectomy (total right or left colon and a portion of transverse colon)'
        rows = [(subtotal, {'0': 0, 'I': 4, 'IIA': 8, 'IIC': 1, 'IIIB': 10, 'IVB': 2}),
                ('Partial colectomy [but less than hemicolectomy] segmental resection', {'0': 1, 'I': 3, 'IIA': 7, 'IIC': 1, 'IIIB': 8, 'IVB': 1}),
                ('未接受原發部位手術', {'0': 0, 'I': 0, 'IIA': 1, 'IIC': 0, 'IIIB': 0, 'IVB': 5}),
                ('Endoscopic mucosal resection / mucosectomy (EMR)', {'0': 3, 'I': 1, 'IIA': 0, 'IIC': 0, 'IIIB': 0, 'IVB': 0})]
        totals = {stage: sum(cells[stage] for _, cells in rows) for stage in ('0', 'I', 'IIA', 'IIC', 'IIIB', 'IVB')}
        return table('期別與手術術式|x', stage_summary(totals, rows, 'stage_treatment_distribution'), {'surgery_rows': [
            {'row_key': str(index), 'parent_row_key': '', 'procedure': name} for index, (name, _) in enumerate(rows)]})

    def test_shortened_procedure_names_are_recognised(self):
        colon = self._colon()
        lead = '次全結腸切除術/半結腸切除術（Subtotal colectomy/hemicolectomy）25例個案數最多（IIIB期10例），'
        self.assertEqual(self._hard(colon, lead + '部分結腸節段切除術（Partial colectomy, segmental resection）21例次之（IIIB期8例），'
                                    '未接受原發部位手術6例（IVB期5例），內視鏡黏膜切除術（EMR）4例，以第零期為主。'), [])
        self.assertTrue(self._hard(colon, lead.replace('IIIB期10例', 'IIIB期11例') + '未接受原發部位手術6例。'))
        self.assertTrue(self._hard(colon, lead.replace('IIIB期10例', 'IIIB期8例') + '未接受原發部位手術6例。'))
        self.assertTrue(self._hard(colon, '內視鏡黏膜切除術（EMR）5例。'))
        self.assertTrue(self._hard(colon, '內視鏡黏膜切除術（EMR）4例，以第一期為主。'))

    def test_single_stage_is_not_stage_one(self):
        case = table('AJCC期別', stage_summary({'I': 7, 'IIA': 5, 'IIIB': 10}))
        for zh in ('IIIB期10例（45.5%）為單一期別最多，I期7例（31.8%）次之。', '以單一期別最多者為IIIB期（10例）。', '一期共7例。'):
            self.assertEqual(self._hard(case, zh), [], zh)
        for zh in ('第一期個案數最多。', '一期個案數最多。', '單一期別以I期最多。'):
            self.assertTrue(self._hard(case, zh), zh)

    def test_listed_substages_mark_a_whole_stage(self):
        colon = self._colon()
        self.assertEqual(self._hard(colon, 'x', 'Stage II (IIA, IIC) totaled 18 cases, as did stage III (IIIB); stage 0, 4 cases.'), [])
        self.assertTrue(self._hard(colon, 'x', 'Stage II (IIA, IIC) totaled 17 cases.'))
        self.assertTrue(self._hard(colon, 'x', 'Stage II (IIA, IIC) had the fewest cases.'))

    def test_english_combination_is_not_its_first_treatment(self):
        rows = [('TURP', {'I': 21, 'IVB': 12}), ('TURP、荷爾蒙', {'I': 7, 'IVB': 9}), ('手術', {'I': 10, 'IVB': 6})]
        treatment = table('AJCC期別與首次療程', stage_summary({'I': 38, 'IVB': 27}, rows, 'stage_treatment_distribution'))
        text = 'TURP was the most common first treatment (33), followed by TURP plus hormone therapy and surgery (16 each).'
        self.assertEqual(self._hard(treatment, 'x', text), [])
        self.assertTrue(self._hard(treatment, 'x', 'TURP with 32 cases was the most common.'))
        self.assertTrue(self._hard(treatment, 'x', 'Surgery was the most common first treatment (16), followed by TURP.'))

    def test_excluded_cases_are_not_among_the_included_ones(self):
        summary = {**stage_summary({'T2b': 16, 'T4': 9}), 'analyzable_count': 52, 'excluded_unknown': 21, 'excluded_not_applicable': 6}
        dre = table('DRE Stage Distribution', summary)
        found = lambda zh, en='x': [issue for issue in self._soft(dre, zh, en) if 'not among' in issue]
        self.assertTrue(found('x', 'Among 25 included cases of prostate cancer in 2023–2024, 21 cases with unknown stage and 6 cases for which staging did not apply were excluded.'))
        self.assertTrue(found('納入的25例個案中，21例分期不明未納入。'))
        for en in ('Among 25 cases (21 cases with unknown stage were excluded), T2b had the most cases.', 'Among 25 included cases, T2b had 16 cases (64.0%).',
                   'Of 52 analyzable cases, 25 were included; 21 with unknown stage were excluded.', 'Among 25 included cases, with 21 additional cases excluded, T2b had the most.',
                   'A total of 25 cases were included, with 21 cases of unknown stage excluded.'):
            self.assertFalse(found('x', en), en)
        for zh in ('可分析個案52例中，納入25例，另有21例分期不明未納入。', '共納入25例，另有21例分期不明未納入。', '納入25例中，T2b期16例；另有21例分期不明。'):
            self.assertFalse(found(zh), zh)

    def test_calculated_summary_names_treatments_in_every_style(self):
        for case, zh, en in ((TREATMENT, '首次療程方面，以手術個案數最多（24例', 'surgery (24 cases'), (SURGERY, '手術術式方面，以Partial mastectomy, NOS個案數最多（12例', 'Partial mastectomy, NOS (12 cases')):
            field = case[0] if zh.startswith('手術') else '期別與首次療程（AJCC期別）'
            for style in reply.STYLE_PROMPTS:
                with self.subTest(field=field, style=style):
                    text = reply.build_annual_narrative(field, case[1], case[2] or {}, style)
                    self.assertIn(zh, text['zh-TW'])
                    self.assertIn(en, text['en'])
        text = reply.build_annual_narrative('期別與首次療程（AJCC期別）', TREATMENT[1], {}, 'balanced')
        self.assertIn('其次為手術+化療（7例', text['zh-TW'])
        self.assertEqual(reply._annual_narrative_conflicts(text, TREATMENT[1], '期別與首次療程（AJCC期別）'), [])

    def test_half_is_not_more_than_half(self):
        half = table('AJCC期別與首次療程', stage_summary({'I': 1, 'III': 2, 'IVA': 3}, [
            ('放療、化療', {'I': 1, 'III': 1, 'IVA': 2}), ('化療', {'I': 0, 'III': 1, 'IVA': 0}), ('手術', {'I': 0, 'III': 0, 'IVA': 1})],
            'stage_treatment_distribution'))
        self.assertTrue(self._soft(half, '放療、化療個案數最多（4例），IVA期占該組半數以上（2例）。'))
        self.assertFalse(self._soft(half, '放療、化療個案數最多（4例），IVA期占該組半數（2例）。'))
        self.assertFalse(self._soft(half, '放療、化療占半數以上（4例，66.7%）。'))

    def test_names_with_commas_and_former_latter(self):
        rows = [('Local tumor destruction, NOS', {'I': 4, 'IIA': 2, 'IVB': 1}), ('None; no surgery of primary site; autopsy ONLY', {'I': 1, 'IIA': 0, 'IVB': 5}),
                ('Lobectomy, NOS', {'I': 3, 'IIA': 2, 'IVB': 1})]
        surgery = table('期別與手術術式|x', stage_summary({'I': 8, 'IIA': 4, 'IVB': 7}, rows, 'stage_treatment_distribution'), {'surgery_rows': [
            {'row_key': str(index), 'parent_row_key': '', 'procedure': name} for index, (name, _) in enumerate(rows)]})
        lead = '術式方面，Local tumor destruction, NOS個案數最多，共7例，以I期為主（4例）；未接受原發部位手術與葉切除術（Lobectomy, NOS）各6例，'
        self.assertFalse(self._hard(surgery, lead + '前者IVB期個案數最多（5例），後者I期個案數最多（3例）。'))
        self.assertFalse(self._hard(surgery, lead + '後者主要分佈於I期及IIA期（共5例）。'))
        self.assertFalse(self._hard(surgery, lead + '葉切除術以I期個案數最多（3例）。'))
        self.assertTrue(self._hard(surgery, lead + '葉切除術以IIA期個案數最多（2例）。'))
        self.assertFalse(self._hard(surgery, 'x', 'Lobectomy, NOS had the most cases in stage I (3).'))
        self.assertTrue(self._hard(surgery, 'x', 'Lobectomy, NOS had the most cases in stage IIA (2).'))
        self.assertTrue(self._hard(surgery, 'x', 'Lobectomy, NOS had the most cases (6).'))
        both = 'Local tumor destruction, NOS had the most in stage {} (4 cases) and Lobectomy, NOS in stage I (3 cases).'
        self.assertFalse(self._hard(surgery, 'x', both.format('I')))
        self.assertTrue(self._hard(surgery, 'x', both.format('IIA')))
        self.assertTrue(self._hard(surgery, lead + '前者I期個案數最多（1例），後者I期個案數最多（3例）。'))
        self.assertTrue(self._hard(surgery, lead + '後者主要分佈於I期及IIA期（共6例）。'))
        self.assertTrue(self._hard(surgery, 'Local tumor destruction, NOS個案數最多，共7例，以I期為主（3例）。'))

    def test_invasive_carcinoma_is_not_the_unspecified_one(self):
        breast = table('組織型態', {'summary_type': 'histology_distribution', 'total_count': 50, 'rows': [
            {'label': '侵襲性癌，非特定型', 'label_en': 'INVASIVE CARCINOMA OF NO SPECIAL TYPE', 'count': 49},
            {'label': '非特定上皮癌', 'label_en': 'CARCINOMA, NOS', 'count': 1}]})
        self.assertFalse(self._hard(breast, 'x', 'Invasive carcinoma, NOS was the most common histology with 49 cases.'))
        self.assertTrue(self._hard(breast, 'x', 'Carcinoma, NOS was the most common histology.'))

    def test_list_of_whole_stages_after_the_second(self):
        stages = table('AJCC期別', stage_summary({'IA': 12, 'IB': 3, 'IIA': 4, 'IIB': 6, 'IIIA': 7, 'IV': 5}))
        self.assertFalse(self._hard(stages, '第一期（含IA、IB期）最多，共15例，其次為第二期（含IIA、IIB期）10例及第四期5例。'))

    def test_count_ends_a_minimum_claim(self):
        stages = table('AJCC期別', {**stage_summary({'II': 1, 'III': 4, 'IVA': 2, 'IVB': 4}),
                                    'minimum_nonzero_stages': [{'label': 'II', 'count': 1}]})
        self.assertFalse(self._hard(stages, '第二期個案數最少，僅1例（9.1%），IVA期2例（18.2%）。'))
        self.assertTrue(self._hard(stages, 'IVA期個案數最少，僅2例。'))

    def _generate(self, *drafts):
        """Run the real flow with prepared model answers; return the text and the prompts."""
        field, summary, _ = BREAST
        answers, prompts = list(drafts), []

        def answer(*args, **kwargs):
            prompts.append(json.dumps([args, kwargs], ensure_ascii=False, default=str))
            return json.dumps({'zh-TW': answers[len(prompts) - 1], 'en': 'Stage 1A had the most cases (22 cases).'})

        with patch.object(reply, 'request_llm_chat', side_effect=answer):
            result = reply.get_chart_insight_logic({'field_key': field, 'report_title': '乳癌', 'mode_ai': 'balanced',
                                                    'data': {'verified_summary': summary}})
        return result['insight'], prompts

    def test_wording_never_causes_the_calculated_summary(self):
        text, prompts = self._generate('1A期占絕對多數，共22例。', '1A期占絕對多數，計22例。')
        self.assertEqual(len(prompts), 2)
        self.assertIn('1A期占絕對多數，計22例。', text)

    def test_correct_draft_is_kept_when_the_rewrite_is_wrong(self):
        text, _ = self._generate('1A期占絕對多數，共22例。', '1A期共23例。')
        self.assertIn('共22例', text)

    def test_repeated_error_uses_the_calculated_summary(self):
        text, _ = self._generate('1A期共23例。', '1A期共24例。')
        self.assertNotIn('24例。', text)
        self.assertRegex(text, r'22\s*例')


if __name__ == '__main__':
    unittest.main()
