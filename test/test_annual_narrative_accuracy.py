import json
import unittest
from unittest.mock import patch

import pandas as pd

import modules.services.dashboard  # Load services before importing dashboard helpers.
from modules.blueprint.dashboard.chart_analytics import calculate_age_median
from modules.blueprint.dashboard.reply import (
    _annual_narrative_conflicts, _annual_safe_fallback, get_chart_insight_logic,
)


class AnnualNarrativeAccuracyTests(unittest.TestCase):
    def test_median_uses_raw_ages_and_records_empty_groups(self):
        result = calculate_age_median(pd.DataFrame({'sex': ['2'], 'age': [86]}), {'gender_col': 'sex', 'age_col': 'age'})
        self.assertEqual(result['male_count'], 0)
        self.assertEqual(result['female'], 86)
        self.assertEqual(result['total_age_count'], 1)
        result = calculate_age_median(pd.DataFrame({'sex': ['1', '1', '2'], 'age': [20, 30, 80]}), {'gender_col': 'sex', 'age_col': 'age'})
        self.assertEqual(result['total'], 30)

    def _run(self, summary, zh, en='A valid narrative.'):
        data = {'field_key': 'test', 'data': {'verified_summary': summary}}
        with patch('modules.blueprint.dashboard.reply.request_llm_chat', return_value=json.dumps({'zh-TW': zh, 'en': en}, ensure_ascii=False)):
            return get_chart_insight_logic(data)

    def test_stage_minimum_and_exclusion_contradictions_use_real_counts(self):
        summary = {'summary_type': 'stage_distribution', 'included_count': 54,
                   'excluded_unknown': 2, 'excluded_not_applicable': 0,
                   'column_totals': {'II': 4, 'IVC': 3},
                   'minimum_nonzero_stages': [{'label': 'IVC', 'count': 3}]}
        result = self._run(summary, 'II 期病例最少，沒有個案因分期不明被排除。')
        self.assertTrue(result['success'])
        self.assertIn('分期不明 2 例', result['insight'])
        self.assertIn('其次為 IVC 期（3 例，占 5.6%）', result['insight'])

    def test_zero_group_median_is_not_zero_years(self):
        summary = {'summary_type': 'median_age', 'male_count': 0, 'female_count': 1,
                   'male_median_age': None, 'female_median_age': 86}
        result = self._run(summary, '男性年齡中位數為 0 歲。')
        self.assertIn('無法計算', result['insight'])
        self.assertIn('86歲', result['insight'])

    def test_median_narrative_never_includes_undisplayed_overall_median(self):
        summary = {'summary_type': 'median_age', 'male_count': 40, 'female_count': 24,
                   'male_median_age': 64.5, 'female_median_age': 60.5}
        result = self._run(summary, '整體年齡中位數為63歲。')
        self.assertNotIn('整體', result['insight'])
        self.assertNotIn('63', result['insight'])
        self.assertIn('64.5', result['insight'])

    def test_subgroup_denominator_claim_uses_safe_overall_counts(self):
        summary = {'summary_type': 'stage_distribution', 'included_count': 3,
                   'excluded_unknown': 0, 'excluded_not_applicable': 0,
                   'column_totals': {'IVB': 1, 'IIA2': 1, 'IIB': 1}}
        result = self._run(summary, '40～44 歲占該年齡組病例數的 33.3%。')
        self.assertTrue(result['success'])
        self.assertNotIn('占該年齡組', result['insight'])
        self.assertIn('IVB 期、IIA2 期及 IIB 期個案數相同（各 1 例，各占 33.3%）', result['insight'])

    def test_unsupported_significance_and_wrong_age_count(self):
        summary = {'summary_type': 'gender_age_distribution', 'total_count': 12,
                   'male_count': 6, 'female_count': 6,
                   'age_groups': [{'label': '55-59', 'total_count': 4}, {'label': '75-79', 'total_count': 8}]}
        result = self._run(summary, '55～59 歲有 8 例，發生率顯著較高。')
        self.assertIn('其次為 55-59 歲（4 例，占 33.3%）', result['insight'])
        self.assertNotIn('顯著', result['insight'])

    def test_supported_narrative_is_not_replaced(self):
        summary = {'summary_type': 'stage_distribution', 'included_count': 3,
                   'excluded_unknown': 0, 'excluded_not_applicable': 0,
                   'column_totals': {'II': 1, 'III': 2},
                   'minimum_nonzero_stages': [{'label': 'II', 'count': 1}]}
        result = self._run(summary, 'II 期最少，有 1 例。')
        self.assertEqual(result['insight'], 'II 期最少，有 1 例。')

    def test_incorrect_maximum_stage_uses_program_counts(self):
        summary = {'summary_type': 'stage_distribution', 'included_count': 12,
                   'excluded_unknown': 0, 'excluded_not_applicable': 0,
                   'column_totals': {'II': 4, 'III': 8}}
        for text in ('II期人數最多。', '最多的是II期。'):
            with self.subTest(text=text):
                result = self._run(summary, text)
                self.assertNotIn(text, result['insight'])
                self.assertIn('以 III 期個案數最多（8 例，占 66.7%）', result['insight'])

    def test_maximum_ties_and_separate_statements_are_accepted(self):
        summary = {'summary_type': 'stage_distribution', 'included_count': 10,
                   'column_totals': {'II': 2, 'III': 4, 'IV': 4}}
        for text in ('III期最多。', 'IV期最多。', 'II期有2例，III期最多。', '男性II期最多。'):
            with self.subTest(text=text):
                self.assertEqual(self._run(summary, text)['insight'], text)

    def test_incorrect_maximum_age_group_uses_program_counts(self):
        summary = {'summary_type': 'gender_age_distribution', 'total_count': 12,
                   'male_count': 6, 'female_count': 6,
                   'age_groups': [{'label': '55-59', 'total_count': 4}, {'label': '75-79', 'total_count': 8}]}
        result = self._run(summary, '55～59歲年齡組人數最多。')
        self.assertIn('以 75-79 歲個案數最多（8 例，占 66.7%）', result['insight'])
        self.assertNotIn('人數最多', result['insight'])
        self.assertEqual(self._run(summary, '75～79歲年齡組人數最多。')['insight'], '75～79歲年齡組人數最多。')


def oral_cancer_summary():
    """The 2023 oral-cancer table: the male peak (75-79) differs from the overall peak (50-54)."""
    labels = ['<=19', '20-24', '25-29', '30-34', '35-39', '40-44', '45-49', '50-54', '55-59',
              '60-64', '65-69', '70-74', '75-79', '80-84', '>=85']
    male = [0, 0, 0, 0, 1, 1, 2, 6, 6, 4, 5, 2, 8, 2, 3]
    female = [0, 0, 0, 0, 0, 1, 2, 5, 3, 4, 4, 3, 1, 1, 0]
    return {'summary_type': 'gender_age_distribution', 'total_count': 64, 'male_count': 40, 'female_count': 24,
            'age_groups': [{'label': label, 'male_count': m, 'female_count': f, 'total_count': m + f}
                           for label, m, f in zip(labels, male, female)]}


class SexSpecificClaimTests(unittest.TestCase):
    def _problems(self, zh='本表共64例。', en='A valid narrative.', summary=None):
        return _annual_narrative_conflicts({'zh-TW': zh, 'en': en}, summary or oral_cancer_summary())

    def test_true_chinese_statements_are_accepted(self):
        for text in (
            '以50-54歲最多（11例），其次為55-59歲、65-69歲及75-79歲，各9例。',
            '以50-54歲11例最多、其次為55-59歲及65-69歲各9例。',
            '最多為50-54歲、55-59歲次之。',
            '男性以75-79歲最多，共8例。',
            '男性個案中，以75-79歲最多，共8例。',
            '男性40例中，以75-79歲最多。',
            '就男性而言，75-79歲為8例。',
            '男性75-79歲有8例。',
            '75-79歲男性個案數最多（8例）。',
            '女性50-54歲有5例。',
            '男性以75-79歲最多（8例），女性以50-54歲最多（5例）。',
            '男性以75-79歲最多、女性以50-54歲最多。',
            '男性與女性分別以75-79歲及50-54歲最多。',
            '整體以50-54歲最多，男性則以75-79歲最多。',
            '共64例，男性40例、女性24例，以50-54歲最多（11例）。',
            '男性個案較多，年齡以50-54歲最多。',
            '男性40例，年齡方面以50-54歲最多。',
            '個案以50-54歲至75-79歲為主。',
            '個案以50-54歲、55-59歲為主。',
        ):
            with self.subTest(text=text):
                self.assertEqual(self._problems(zh=text), [])

    def test_true_english_statements_are_accepted(self):
        for text in (
            'Among males, the 75-79 group had the highest count (8).',
            'The 50-54 group had the highest count, while among women, the 50-54 group had the highest count.',
            'The 55-59 group had the second highest number of cases.',
        ):
            with self.subTest(text=text):
                self.assertEqual(self._problems(en=text), [])

    def test_false_statements_are_still_rejected(self):
        for text in (
            '75-79歲年齡組個案數最多。',
            '最多的年齡層為55-59歲。',
            '共64例，以55-59歲最多。',
            '男性以50-54歲最多。',
            '男性個案中，以50-54歲最多。',
            '男性40例中，以50-54歲最多。',
            '女性以75-79歲最多。',
            '整體而言，75-79歲最多。',
            '就男性而言，75-79歲為9例。',
            '女性50-54歲有11例。',
            '50-54歲有5例。',
            '85歲以上個案數最多。',
        ):
            with self.subTest(text=text):
                self.assertTrue(self._problems(zh=text))
        for text in ('Among males, the 50-54 group had the highest count.',
                     'Overall, the 75-79 group had the highest count.'):
            with self.subTest(text=text):
                self.assertTrue(self._problems(en=text))

    def test_sex_topic_also_applies_after_the_comma_in_stage_tables(self):
        summary = {'summary_type': 'stage_distribution', 'included_count': 12, 'column_totals': {'II': 4, 'III': 8}}
        for text in ('男性個案中，II期最多。', 'III期最多、其次為II期。'):
            with self.subTest(text=text):
                self.assertEqual(self._problems(zh=text, summary=summary), [])
        for text in ('男性7例，II期最多。', '整體而言，II期最多。'):
            with self.subTest(text=text):
                self.assertTrue(self._problems(zh=text, summary=summary))

    def test_exclusion_counts_are_not_mistaken_for_zero(self):
        def summary(unknown, not_applicable):
            return {'summary_type': 'stage_distribution', 'included_count': 12, 'column_totals': {'II': 4, 'III': 8},
                    'excluded_unknown': unknown, 'excluded_not_applicable': not_applicable}
        for text, counts in (('分期不明2例，不適用0例。', (2, 0)), ('分期不明10例、不適用20例。', (10, 20)),
                             ('沒有不適用個案，分期不明2例。', (2, 0)), ('不適用3例、分期不明0例。', (0, 3))):
            with self.subTest(text=text):
                self.assertEqual(self._problems(zh=text, summary=summary(*counts)), [])
        for text in ('分期不明為0例。', '沒有分期不明個案。', '不適用共 0 例。', '無不適用個案。'):
            with self.subTest(text=text):
                self.assertTrue(self._problems(zh=text, summary=summary(2, 3)))


def stage_by_age_summary():
    """Stage III leads overall, II leads at 50-54 and IVC leads at 85 and over."""
    stages = ['II', 'III', 'IVC']
    rows = {'≦19': [0, 0, 0], '40-44': [0, 3, 1], '50-54': [5, 2, 1], '60-64': [3, 6, 2], '≧85': [1, 1, 3]}
    return {'summary_type': 'stage_distribution', 'included_count': 28,
            'column_totals': dict(zip(stages, [9, 12, 7])), 'minimum_nonzero_stages': [{'label': 'IVC', 'count': 7}],
            'rows': [{'label': label, 'by_column': dict(zip(stages, values)), 'row_total': sum(values)}
                     for label, values in rows.items()]}


class StageByAgeClaimTests(unittest.TestCase):
    def _problems(self, zh='本表共28例。', en='A valid narrative.'):
        return _annual_narrative_conflicts({'zh-TW': zh, 'en': en}, stage_by_age_summary())

    def test_true_chinese_statements_are_accepted(self):
        for text in (
            '50-54歲年齡層以II期最多（5例）。',
            '50-54歲年齡層中，II期最多。',
            '50-54歲8例中，以第二期最多。',
            '50-54歲年齡層以II期最多，60-64歲則以III期最多。',
            '50-54歲最多的期別為II期。',
            '85歲以上以IVC期最多（3例）。',
            '≧85歲年齡層中，IVC期最多。',
            'II期以50-54歲最多（5例）。',
            'II期最多的年齡層為50-54歲。',
            '50-54歲以II期最多，IVC期最少。',
            '85歲以上個案中，II期及III期最少。',
            '50-54歲及60-64歲分別以II期及III期最多。',
            'II期及III期分別以50-54歲及60-64歲最多。',
            '40-44歲及60-64歲均以III期最多。',
            '40-44歲至60-64歲以III期為主。',
            '50-54歲以II期為主，整體則以III期最多。',
            '50-54歲有8例，期別方面以III期最多。',
            '各年齡層以III期、II期為主。',
        ):
            with self.subTest(text=text):
                self.assertEqual(self._problems(zh=text), [])

    def test_true_english_statements_are_accepted(self):
        for text in (
            'Among patients aged 50-54 years, stage II was the most common (5 cases).',
            'In the 50-54 age group, the most common stage was stage II.',
            'Stage II was the most common among patients aged 50-54 years.',
            'Among patients aged 85 years and older, stage IVC was the most common.',
            'Overall, stage III was the most common, whereas stage II was the most common in the 50-54 group.',
        ):
            with self.subTest(text=text):
                self.assertEqual(self._problems(en=text), [])

    def test_false_statements_are_rejected(self):
        for text in (
            '50-54歲年齡層以III期最多。',
            '50-54歲年齡層中，III期最多。',
            '50-54歲8例中，以III期最多。',
            '50-54歲最多的期別為III期。',
            '60-64歲以II期最多。',
            '85歲以上以III期最多。',
            '40-44歲及50-54歲均以III期最多。',
            'II期以60-64歲最多。',
            '50-54歲以II期最少。',
            '50-54歲以II期最多，整體亦以II期最多。',
            'II期最多。',
            '整體而言，IVC期最多。',
        ):
            with self.subTest(text=text):
                self.assertTrue(self._problems(zh=text))
        for text in ('Among patients aged 50-54 years, stage III was the most common.',
                     'In the 50-54 age group, the most common stage was stage III.',
                     'Overall, stage II was the most common.'):
            with self.subTest(text=text):
                self.assertTrue(self._problems(en=text))

    def test_the_reason_names_the_row_and_stage(self):
        self.assertEqual(self._problems(zh='50-54歲年齡層以III期最多。'), ['incorrect maximum stage for ages 50-54: III'])
        self.assertEqual(self._problems(zh='II期以60-64歲最多。'), ['incorrect maximum age group for stage II: 60-64'])


class RewriteAndFallbackTests(unittest.TestCase):
    REJECTED = '75-79歲年齡組個案數最多。'

    def _run(self, *responses, style='balanced', summary=None):
        data = {'field_key': '性別與年齡分佈', 'mode_ai': style,
                'data': {'verified_summary': summary or oral_cancer_summary()}}
        replies = [reply if isinstance(reply, Exception)
                   else json.dumps({'zh-TW': reply, 'en': 'A valid narrative.'}, ensure_ascii=False)
                   for reply in responses]
        # Running out of replies raises, so an unexpected extra call fails the test.
        with patch('modules.blueprint.dashboard.reply.request_llm_chat', side_effect=replies) as llm:
            return get_chart_insight_logic(data), llm

    def test_accepted_draft_is_not_rewritten(self):
        result, llm = self._run('男性個案中，以75-79歲最多，共8例。')
        self.assertEqual(result['insight'], '男性個案中，以75-79歲最多，共8例。')
        self.assertEqual(llm.call_count, 1)

    def test_rejected_draft_is_rewritten_once_with_the_reason(self):
        result, llm = self._run(self.REJECTED, '以50-54歲最多，共11例。')
        self.assertEqual(result['insight'], '以50-54歲最多，共11例。')
        self.assertEqual(llm.call_count, 2)
        messages = llm.call_args.args[0]
        self.assertEqual([message['role'] for message in messages], ['system', 'user'])
        self.assertIn('incorrect maximum age group: 75-79', messages[1]['content'])
        self.assertIn(self.REJECTED, messages[1]['content'])
        self.assertIn('[Analysis Requirements]', messages[1]['content'])

    def test_fallback_is_used_when_the_rewrite_is_rejected_or_fails(self):
        for second in (self.REJECTED, TimeoutError('LLM timed out')):
            with self.subTest(second=second):
                result, llm = self._run(self.REJECTED, second)
                self.assertTrue(result['success'])
                self.assertEqual(llm.call_count, 2)
                self.assertIn('以 50-54 歲個案數最多（11 例，占 17.2%）', result['insight'])

    def test_age_fallback_reads_as_highlights(self):
        balanced = _annual_safe_fallback(oral_cancer_summary(), 'balanced')
        self.assertEqual(balanced['zh-TW'],
                         '共有 64 例，其中男性 40 例（62.5%）、女性 24 例（37.5%），男性個案較多。'
                         '以 50-54 歲個案數最多（11 例，占 17.2%），'
                         '其次為 55-59 歲、65-69 歲及 75-79 歲（各 9 例，各占 14.1%）。')
        self.assertEqual(balanced['en'],
                         '64 cases were included: 40 male (62.5%) and 24 female (37.5%), with more males. '
                         'The largest group was 50-54 years (11 cases, 17.2%), '
                         'followed by 55-59 years, 65-69 years and 75-79 years (9 cases each, 14.1% each).')
        concise = _annual_safe_fallback(oral_cancer_summary(), 'concise')['zh-TW']
        self.assertEqual(concise, '重點摘要：共 64 例，以 50-54 歲個案數最多（11 例）。')
        formal = _annual_safe_fallback(oral_cancer_summary(), 'formal')['zh-TW']
        self.assertIn('男性以 75-79 歲個案數最多（8 例）。女性以 50-54 歲個案數最多（5 例）。', formal)

    def test_fallback_passes_the_same_checks(self):
        stage = {'summary_type': 'stage_distribution', 'included_count': 15, 'excluded_unknown': 2,
                 'excluded_not_applicable': 0, 'column_totals': {'0': 0, 'II': 4, 'III': 8, 'IVC': 3},
                 'minimum_nonzero_stages': [{'label': 'IVC', 'count': 3}]}
        for summary in (oral_cancer_summary(), stage):
            for style in ('balanced', 'formal', 'concise'):
                with self.subTest(kind=summary['summary_type'], style=style):
                    self.assertEqual(_annual_narrative_conflicts(_annual_safe_fallback(summary, style), summary), [])

    def test_empty_tables_do_not_claim_a_largest_group(self):
        age = {'summary_type': 'gender_age_distribution', 'total_count': 0, 'male_count': 0, 'female_count': 0,
               'age_groups': [{'label': '50-54', 'male_count': 0, 'female_count': 0, 'total_count': 0}]}
        stage = {'summary_type': 'stage_distribution', 'included_count': 0, 'column_totals': {'II': 0}}
        for style in ('balanced', 'formal', 'concise'):
            with self.subTest(style=style):
                self.assertNotIn('最多', _annual_safe_fallback(age, style)['zh-TW'])
                self.assertIn('本表無納入個案', _annual_safe_fallback(stage, style)['zh-TW'])


if __name__ == '__main__':
    unittest.main()
