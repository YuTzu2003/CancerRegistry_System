import json
import unittest
from unittest.mock import patch

import pandas as pd

import modules.services.dashboard  # Load services before importing dashboard helpers.
from modules.blueprint.dashboard.chart_analytics import calculate_age_median
from modules.blueprint.dashboard.reply import get_chart_insight_logic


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
        self.assertIn('IVC：3例', result['insight'])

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
        self.assertIn('IVB：1例', result['insight'])

    def test_unsupported_significance_and_wrong_age_count(self):
        summary = {'summary_type': 'gender_age_distribution', 'total_count': 12,
                   'male_count': 6, 'female_count': 6,
                   'age_groups': [{'label': '55-59', 'total_count': 4}, {'label': '75-79', 'total_count': 8}]}
        result = self._run(summary, '55～59 歲有 8 例，發生率顯著較高。')
        self.assertIn('55-59：4例', result['insight'])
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
                self.assertIn('III：8例', result['insight'])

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
        self.assertIn('75-79：8例', result['insight'])
        self.assertNotIn('人數最多', result['insight'])
        self.assertEqual(self._run(summary, '75～79歲年齡組人數最多。')['insight'], '75～79歲年齡組人數最多。')


if __name__ == '__main__':
    unittest.main()
