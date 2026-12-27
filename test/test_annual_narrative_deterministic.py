import unittest
import re
from pathlib import Path
from unittest.mock import patch

from modules.blueprint.dashboard.annual_narrative import (
    _CLASS_DETAILS, age_labels, build_annual_narrative, describe_ranking, stage_labels,
)
from modules.blueprint.dashboard.reply import get_chart_insight_logic


class AnnualNarrativeDeterministicTests(unittest.TestCase):
    def test_all_styles_preserve_tied_age_groups(self):
        summary = {'summary_type': 'gender_age_distribution', 'total_count': 16,
                   'male_count': 8, 'female_count': 8,
                   'age_groups': [{'label': '65-69', 'total_count': 8},
                                  {'label': '75-79', 'total_count': 8}]}
        outputs = []
        for style in ('balanced', 'formal', 'concise'):
            result = build_annual_narrative('', summary, {}, style)
            self.assertIn('65-69歲 8例', result['zh-TW'])
            self.assertIn('75-79歲 8例', result['zh-TW'])
            outputs.append(result['zh-TW'])
        self.assertEqual(len(set(outputs)), 3)

    def test_stage_exclusions_and_age_groups_are_not_invented(self):
        summary = {'summary_type': 'stage_distribution', 'analyzable_count': 56,
                   'included_count': 54, 'excluded_unknown': 2,
                   'excluded_not_applicable': 0, 'column_totals': {'II': 4, 'IVC': 3},
                   'rows': [{'label': '35-39', 'row_total': 1}]}
        result = build_annual_narrative('', summary, {}, 'formal')['zh-TW']
        self.assertIn('分期不明2例', result)
        self.assertIn('納入本表54例', result)
        self.assertIn('有個案的組別僅35-39（1例，占1.9%）', result)
        self.assertNotIn('未滿40', result)

    def test_histology_and_treatment_describe_highlights(self):
        histology = {'summary_type': 'histology_distribution', 'total_count': 40, 'rows': [
            {'label': 'Squamous cell carcinoma, NOS', 'count': 30}, {'label': 'Verrucous carcinoma', 'count': 5},
            {'label': 'Adenocarcinoma, NOS', 'count': 5}]}
        result = build_annual_narrative('', histology, {})
        self.assertIn('以Squamous cell carcinoma, NOS個案數最多（30例，占75.0%），'
                      '其次為Verrucous carcinoma及Adenocarcinoma, NOS（各5例，各占12.5%）', result['zh-TW'])
        self.assertIn('Verrucous carcinoma; and Adenocarcinoma, NOS (5 cases each, 12.5% each)', result['en'])
        treatment = {'summary_type': 'stage_treatment_distribution', 'included_count': 12,
                     'column_totals': {'II': 4, 'III': 8}, 'rows': [{'label': '手術', 'row_total': 9}, {'label': '放療', 'row_total': 3}]}
        self.assertIn('期別方面，以III期個案數最多（8例，占66.7%），其次為II期（4例，占33.3%）', build_annual_narrative('', treatment, {})['zh-TW'])
        self.assertIn('表列組別方面，以手術個案數最多（9例，占75.0%）', build_annual_narrative('', treatment, {}, 'formal')['zh-TW'])

    def test_ranking_keeps_ties_and_does_not_become_a_list(self):
        rows = [('甲', 'A', 8), ('乙', 'B', 8)] + [(str(i), str(i), 1) for i in range(6)]
        zh, en = describe_ranking(rows)
        self.assertEqual(zh, '以甲及乙個案數並列最多（各8例），其次有6組並列（各1例）')
        self.assertEqual(en, 'the largest groups were A and B (8 cases each), followed by 6 tied groups (1 case each)')
        self.assertEqual(describe_ranking([('甲', 'A', 0)]), ('', ''))

    def test_open_ended_ages_and_named_stages_read_naturally(self):
        self.assertEqual(age_labels('>=85'), ('85歲以上', '85 years and older'))
        self.assertEqual(age_labels('≦19'), ('19歲以下', '19 years and younger'))
        self.assertEqual(stage_labels('IIA2'), ('IIA2期', 'stage IIA2'))
        self.assertEqual(stage_labels('Limited stage'), ('Limited stage', 'Limited stage'))

    def test_case_class_uses_correct_subclass_labels(self):
        source = {'total_count': 17, 'class0_total': 2, 'class1_total': 7,
                  'class2_total': 5, 'class3_total': 3, '0_1_2': 1, '0_1_9': 1, '3_2_2': 3}
        for style in ('balanced', 'formal', 'concise'):
            result = build_annual_narrative('個案分類', {}, source, style)['zh-TW']
            self.assertIn('Class 0 2例', result)
            self.assertIn('他院首次療程/本院僅提供諮詢（0.1.2）1例', result)
            self.assertIn('個案失聯（0.1.9）1例', result)
            self.assertIn('本院後續追蹤治療/部分放療或維持治療（3.2.2）3例', result)
            self.assertNotIn('分類不明', result)
            self.assertNotIn('復發', result)

    def test_subclass_labels_match_displayed_table_in_both_languages(self):
        js = (Path(__file__).resolve().parents[1] / 'static/js/dashboard/dashboard.js').read_text(encoding='utf-8')
        entries = dict((code, (zh, en)) for code, zh, en in re.findall(
            r"'([0-3]_\d_\d)'\s*:\s*\['([^']*)',\s*'([^']*)'\]", js))
        self.assertEqual(_CLASS_DETAILS, entries)

    def test_median_never_invents_overall_or_zero_median(self):
        summary = {'summary_type': 'median_age', 'male_count': 0, 'female_count': 1,
                   'male_median_age': None, 'female_median_age': 86}
        result = build_annual_narrative('', summary, {})['zh-TW']
        self.assertIn('男性0例，年齡中位數無法計算', result)
        self.assertIn('女性1例，年齡中位數86歲', result)

    def test_entrypoint_uses_llm_narrative_and_passes_detail_labels(self):
        data = {'field_key': '個案分類', 'mode_ai': 'formal',
                'data': {'verified_summary': {'summary_type': 'display_data_summary'},
                         'display_data': {'total_count': 2, 'class0_total': 2}}}
        response = '{"zh-TW":"本表的個案均為第0類，共2例。", "en":"The table includes two class 0 cases."}'
        with patch('modules.blueprint.dashboard.reply.request_llm_chat', return_value=response) as llm:
            result = get_chart_insight_logic(data)
        self.assertTrue(result['success'])
        llm.assert_called_once()
        self.assertEqual(result['insight'], '本表的個案均為第0類，共2例。')
        self.assertIn('個案失聯', llm.call_args.args[0][1]['content'])
        self.assertIn('formal cancer registry annual-report style', llm.call_args.args[0][1]['content'])

    def test_each_style_sends_its_own_detail_instruction(self):
        expected = {'balanced': 'two to three sentences',
                    'formal': 'three to five sentences',
                    'concise': 'one or two short sentences'}
        data = {'field_key': '個案分類', 'data': {
            'verified_summary': {'summary_type': 'display_data_summary'},
            'display_data': {'total_count': 2, 'class0_total': 2}}}
        response = '{"zh-TW":"本表共2例。", "en":"The table includes two cases."}'
        for style, instruction in expected.items():
            with self.subTest(style=style), patch('modules.blueprint.dashboard.reply.request_llm_chat', return_value=response) as llm:
                result = get_chart_insight_logic({**data, 'mode_ai': style})
                self.assertTrue(result['success'])
                self.assertIn(instruction, llm.call_args.args[0][1]['content'])

    def test_detected_conflict_uses_calculated_stage_fallback(self):
        data = {'field_key': 'stage', 'data': {
            'verified_summary': {'summary_type': 'stage_distribution',
                                 'included_count': 3, 'excluded_unknown': 2,
                                 'column_totals': {'I': 3}},
            'display_data': {}}}
        response = '{"zh-TW":"沒有分期不明個案。", "en":"Three cases."}'
        with patch('modules.blueprint.dashboard.reply.request_llm_chat', return_value=response):
            result = get_chart_insight_logic(data)
        self.assertIn('分期不明 2 例', result['insight'])


if __name__ == '__main__':
    unittest.main()
