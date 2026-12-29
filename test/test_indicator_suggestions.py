"""依公告擬出建議規則、套用決定的檢查。

執行：.venv\\Scripts\\python test\\test_indicator_suggestions.py
要連同真實公告一起檢查時，把 ANNOUNCEMENT_OLD、ANNOUNCEMENT_NEW 設成 115 年 3 月、4 月公告的 PDF 路徑。
"""
import copy
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import modules.services  # noqa: F401  先載入，避免指標模組循環匯入
import pandas as pd
from modules.blueprint.indicators.analysis import has_corpus_periods
from modules.blueprint.indicators.announcement_compare import compare_announcements
from modules.blueprint.indicators.announcement_parser import FIELD_LABELS, parse_announcement
from modules.blueprint.indicators.announcement_suggest import NoSuggestion, apply_decisions, build_draft, suggest_side, summarize
from modules.blueprint.indicators.announcement_trial import compare_rules
from modules.blueprint.indicators.definition_versions import default_definition
from modules.blueprint.indicators.rule import evaluate_rule
from modules.services.indicators import _announcement_definition_name


def content(text, applies_to='', **fields):
    return {'group': 'Liver', 'cancer_key': 'Liver', 'number': 1, 'variant': 1, 'applies_to': applies_to, 'page': 1,
            'fields': {**dict.fromkeys(FIELD_LABELS, ''), 'name': '測試指標的比率', 'denominator_fields': text, **fields}}


def group(*rules):
    return {'op': 'all', 'rules': list(rules)}


SURGERY = {'op': 'between', 'field': '4.1.4', 'min': 30, 'max': 90}
STAGE = {'op': 'stage_in', 'field': '3.13', 'values': ['1', '2']}
BASE = '1. 申報醫院原發部位手術方式(4.1.4)=30~90\n且2. 病理期別組合(3.13)=1, 2'


class SuggestTest(unittest.TestCase):
    def suggest(self, tree, old, new, applies_to=''):
        return suggest_side(tree, content(old, applies_to), content(new, applies_to), 'denominator_fields')[0]

    def matched(self, tree, field, values, **record):
        return [value for value in values if evaluate_rule({**record, field: value}, tree)]

    def test_values_added_and_removed(self):
        tree = self.suggest(group(SURGERY, STAGE), BASE, BASE.replace('=1, 2', '=1, 3'))
        self.assertEqual(tree, group(SURGERY, {**STAGE, 'values': ['1', '3']}))

    def test_number_range(self):
        tree = self.suggest(group(SURGERY, STAGE), BASE, BASE.replace('30~90', '20~90'))
        self.assertEqual(tree, group({**SURGERY, 'min': 20}, STAGE))

    def test_exclusion_added(self):
        tree = self.suggest(group(SURGERY, STAGE), BASE, BASE.replace('30~90', '30~90 (不包括60~64)'))
        self.assertEqual(self.matched(tree, '4.1.4', ['29', '30', '59', '60', '64', '65', '90'], **{'3.13': '1'}),
                         ['30', '59', '65', '90'])

    def test_zero_filled_codes_keep_their_width(self):
        rule = {'op': 'text_in', 'field': '4.3.14', 'values': ['01', '20']}
        text = '申報醫院標靶治療(4.3.14)=01, 20'
        self.assertEqual(self.suggest(rule, text, text.replace('01, 20', '01, 02, 20'))['values'], ['01', '20', '02'])

    def test_days(self):
        rule = {'op': 'date_interval', 'start_field': '4.1.2', 'end_field': '5.3', 'min_days': 0, 'max_days': 30}
        text = '(5.3)減(4.1.2)≤30天'
        tree = self.suggest(rule, text, text.replace('30', '60'))
        self.assertEqual(tree, {**rule, 'max_days': 60})

    def test_new_value_goes_to_the_similar_group(self):
        rule = {'op': 'any', 'rules': [group({**STAGE, 'values': ['1B']}, {'op': 'equals', 'field': '2.10.2', 'value': 3}),
                                       {**STAGE, 'values': ['2']}]}
        old = 'A-1: 病理期別組合(3.13)=1B\n且A-2: 病理分級/分化(2.10.2)=3\n或B-1: 病理期別組合(3.13)=2'
        tree = self.suggest(rule, old, old.replace('=2', '=2, 2A'))
        self.assertEqual([child for child in tree['rules'] if child['op'] == 'stage_in'], [{**STAGE, 'values': ['2', '2A']}])
        self.assertEqual(tree['rules'][0], rule['rules'][0])

    def test_uncertain_changes_are_left_to_a_person(self):
        twice = {'op': 'any', 'rules': [group(SURGERY, STAGE), {**SURGERY, 'min': 10, 'max': 15}]}
        cases = (
            (group(SURGERY, STAGE), BASE, BASE.replace('\n且2. 病理期別組合(3.13)=1, 2', '')),  # 移除條件
            (group(SURGERY), BASE.replace('(3.13)=1, 2', '(3.13)=1'), BASE),  # 系統沒有這個條件
            (twice, BASE.replace('30~90', '10~15, 30~90'), BASE.replace('30~90', '10~15, 25~90')),  # 不知道改哪一組
            (group(SURGERY, {'op': 'stage_matches', 'field': '3.13', 'pattern': '[12]'}), BASE, BASE.replace('=1, 2', '=1, 3')),
        )
        for tree, old, new in cases:
            with self.subTest(new=new), self.assertRaises(NoSuggestion):
                self.suggest(tree, old, new)

    def test_one_period_must_not_change_the_other(self):
        with self.assertRaises(NoSuggestion):
            self.suggest(group(SURGERY, STAGE), BASE, BASE.replace('=1, 2', '=1, 3'), '113年1月1日起新診斷')

    def test_original_rule_is_not_modified(self):
        tree = group(SURGERY, STAGE)
        before = copy.deepcopy(tree)
        self.suggest(tree, BASE, BASE.replace('=1, 2', '=1, 3').replace('30~90', '30~90 (不包括60~64)'))
        self.assertEqual(tree, before)


class DecisionTest(unittest.TestCase):
    def setUp(self):
        self.definition = {'Liver': {1: {'name': '測試指標的比率', 'type': 'positive', 'numerator': STAGE,
                                         'denominator': group(SURGERY, STAGE), 'notes': '說明 HER2 positive'}}}
        old = content(BASE, notes='說明 HER2 positive')
        new = content(BASE.replace('30~90', '20~90'), notes='說明 HER2 negative')
        self.items = self.draft(old, new)
        self.unreadable = self.draft(old, content(BASE, notes='說明 HER2 negative'))

    def draft(self, old, new):
        old, new = ({'items': [item], 'warnings': [], 'indicator_count': 1, 'period': None} for item in (old, new))
        return build_draft(old, new, self.definition)

    def apply(self, decision, items=None):
        return apply_decisions(self.definition, items or self.items, {'Liver:1': decision} if decision else {}, complete=True)

    def test_adopt_changes_only_what_was_chosen(self):
        result, records = self.apply({'action': 'adopt', 'reason': '依公告', 'update_texts': True})
        rule = result['Liver'][1]
        self.assertEqual(rule['denominator']['rules'][0]['min'], 20)
        self.assertEqual((rule['numerator'], rule['notes']), (STAGE, '說明 HER2 negative'))
        self.assertEqual(self.definition['Liver'][1]['denominator']['rules'][0]['min'], 30)
        self.assertIn('採用建議，更新備註（依公告）', summarize(records))

    def test_skip_keeps_everything(self):
        result, records = self.apply({'action': 'skip'})
        self.assertEqual(result, self.definition)
        self.assertFalse(records[0]['changed'])

    def test_custom_rule(self):
        tree = group({**SURGERY, 'min': 25}, STAGE)
        result, _ = self.apply({'action': 'custom', 'trees': {'denominator': tree}})
        self.assertEqual(result['Liver'][1]['denominator'], tree)

    def test_rejected_decisions(self):
        bad = (None, 'adopt', {'action': 'delete'}, {'action': 'custom'}, {'action': 'custom', 'trees': {}},
               {'action': 'custom', 'trees': {'denominator': self.definition['Liver'][1]['denominator']}},
               {'action': 'custom', 'trees': {'denominator': {'op': 'run', 'field': '2.5'}}},
               {'action': 'custom', 'trees': {'name': STAGE}}, {'action': 'skip', 'reason': '長' * 201})
        for decision in bad:
            with self.subTest(decision=decision), self.assertRaises(ValueError):
                self.apply(decision)
        with self.assertRaises(ValueError):
            apply_decisions(self.definition, self.items, {'Liver:9': {'action': 'skip'}}, complete=True)

    def test_nothing_to_adopt_when_only_the_wording_changed(self):
        self.assertFalse(self.unreadable[0]['can_adopt'])
        with self.assertRaises(ValueError):
            self.apply({'action': 'adopt'}, self.unreadable)


class VersionNameTest(unittest.TestCase):
    def test_name_has_the_announcement_month(self):
        first = '115 年度指標定義（4 月修訂）'
        second = '115 年度指標定義（4 月修訂，第 2 版）'
        self.assertEqual(_announcement_definition_name(115, [115, 4], ['115 年度指標定義']), first)
        self.assertEqual(_announcement_definition_name(115, [115, 4], [first]), second)
        self.assertEqual(_announcement_definition_name(115, [115, 4], [first, second]), '115 年度指標定義（4 月修訂，第 3 版）')
        self.assertEqual(_announcement_definition_name(115, [115, 6], [first]), '115 年度指標定義（6 月修訂）')

    def test_other_or_missing_year_keeps_the_announcement_year(self):
        self.assertEqual(_announcement_definition_name(116, [115, 4], []), '116 年度指標定義（115 年 4 月修訂）')
        self.assertEqual(_announcement_definition_name(None, [115, 4], []), '指標定義（115 年 4 月修訂）')


@unittest.skipUnless(os.getenv('ANNOUNCEMENT_OLD') and os.getenv('ANNOUNCEMENT_NEW'), '沒有指定公告 PDF')
class RealAnnouncementTest(unittest.TestCase):
    """建議規則逐筆計算的結果，要和人工讀公告寫出的條件一樣。"""
    @classmethod
    def setUpClass(cls):
        cls.old, cls.new = (parse_announcement(os.environ[name]) for name in ('ANNOUNCEMENT_OLD', 'ANNOUNCEMENT_NEW'))
        cls.definition = default_definition()
        cls.items = {item['key']: item for item in build_draft(cls.old, cls.new, cls.definition)}
        cls.result, _ = apply_decisions(cls.definition, list(cls.items.values()), {
            key: {'action': 'adopt' if item['can_adopt'] else 'skip'} for key, item in cls.items.items()}, complete=True)

    def test_which_items_have_a_suggestion(self):
        self.assertEqual({key: item['can_adopt'] for key, item in self.items.items()},
                         {'Colon_Rectum:2': True, 'Breast:4': False, 'Corpus_Uteri:3': True, 'Corpus_Uteri:4': True})

    def test_only_these_rules_change(self):
        changed = {(cancer, number, side) for cancer, rules in self.definition.items() for number, rule in rules.items()
                   for side in rule if rule[side] != self.result[cancer][number][side]}
        self.assertEqual(changed, {('Colon_Rectum', 2, 'denominator'), ('Corpus_Uteri', 3, 'denominator'),
                                   ('Corpus_Uteri', 4, 'denominator')})

    def test_colon_2(self):
        rule = self.result['Colon_Rectum'][2]['denominator']
        for site, stage, surgery in itertools.product(('C18.0', 'C180', 'C18.1', 'C181', 'C189', 'C199'),
                                                      ('1', '3A', '4'), ('29', '30', '90')):
            expected = site[:3] == 'C18' and site not in ('C18.1', 'C181') and stage[0] in '123' and int(surgery) >= 30
            self.assertEqual(evaluate_rule({'2.6': site, '3.13': stage, '4.1.4': surgery}, rule), expected, (site, stage, surgery))

    def corpus(self, number, expected):
        rule = self.result['Corpus_Uteri'][number]['denominator']
        stages = ('1B', '1C', '2', '2A', '2B', '2C', '3', '3A1', '3C', '3C1', '3C1i', '4A', '4B', '0000', '8888', '9999')
        for year, figo, ajcc, grade, surgery in itertools.product((2023, 2024), stages, stages, ('2', '3'), ('29', '50', '62')):
            record = {'2.5': f'{year}0615', '3.21': figo, '3.13': ajcc, '2.10.2': grade, '4.1.4': surgery, '2.8': '8380', '4.1.2': f'{year}0701'}
            usable = figo not in ('0000', '8888', '9999')
            self.assertEqual(evaluate_rule(record, rule), expected(year, figo if usable else None, ajcc, grade, int(surgery)), record)

    def test_corpus_3(self):
        second = {'2', '2A', '2B', '2C'}

        def expected(year, figo, ajcc, grade, surgery):
            if surgery < 30 or 60 <= surgery <= 64:
                return False
            if year >= 2024:
                return (figo or ajcc) in second
            return ((figo or ajcc) == '1B' and grade == '3') or (figo in second if figo else ajcc[0] == '2')
        self.corpus(3, expected)
        self.assertTrue(has_corpus_periods(self.result))

    def test_corpus_4(self):
        ajcc_list = {'3', '3A', '3B', '3C', '3C1', '3C2', '4A'}
        from_2024 = ajcc_list | {'3A1', '3A2', '3B1', '3B2', '3C1i', '3C1ii', '3C2i', '3C2ii'}

        def expected(year, figo, ajcc, grade, surgery):
            return surgery >= 30 and (figo in (from_2024 if year >= 2024 else ajcc_list) if figo else ajcc in ajcc_list)
        self.corpus(4, expected)

    def test_nothing_left_after_the_new_version_is_used(self):
        again = compare_announcements(self.old, self.new, self.result)
        self.assertEqual([(change['cancer_key'], change['number']) for change in again['changes']
                          if any(finding['status'] == 'rule' for field in change['fields'] for finding in field['findings'])], [])
        self.assertEqual(again['system_gaps'], [])

    def test_trial_lists_moved_rows(self):
        base = {'2.3': '1', '2.5': '20230101', '2.8': '8140', '2.9': '3', '3.13': '2', '3.7': '2', '4.1.4': '40', '2.14': '15', '2.2': '1'}
        frame = pd.DataFrame([{**base, '2.6': site} for site in ('C180', 'C181', 'C182')])
        row, = compare_rules(frame, self.definition, self.result, [
            {'key': 'Colon_Rectum:2', 'title': '', 'cancer_key': 'Colon_Rectum', 'number': 2}], 2023, 2023)
        self.assertEqual((row['old']['denominator'], row['new']['denominator']), (3, 2))
        self.assertEqual(row['moves']['denominator']['removed'], {'count': 1, 'rows': [2]})
        self.assertEqual(row['moves']['numerator']['added'], {'count': 0, 'rows': []})


if __name__ == '__main__':
    unittest.main()
