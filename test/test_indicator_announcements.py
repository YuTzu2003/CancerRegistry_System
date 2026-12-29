"""指標公告比對的檢查。

執行：.venv\\Scripts\\python test\\test_indicator_announcements.py
要連同真實公告一起檢查時，把 ANNOUNCEMENT_OLD、ANNOUNCEMENT_NEW 設成 115 年 3 月、4 月公告的 PDF 路徑。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from openpyxl import load_workbook

import modules.services  # noqa: F401  先載入，避免指標模組循環匯入
from modules.blueprint.indicators.announcement_check import check_announcements
from modules.blueprint.indicators.announcement_compare import compare_announcements
from modules.blueprint.indicators.announcement_excel import build_comparison_workbook
from modules.blueprint.indicators.announcement_parser import FIELD_LABELS, _Builder, _finish, parse_announcement
from modules.blueprint.indicators.announcement_rules import read_conditions
from modules.blueprint.indicators.announcement_suggest import build_draft
from modules.blueprint.indicators.definition_versions import default_definition
from modules.blueprint.indicators.rule import evaluate_rule


def item(cancer, number, name, **fields):
    return {'group': cancer, 'cancer_key': cancer, 'number': number, 'variant': 1, 'applies_to': '', 'page': 1,
            'fields': {**dict.fromkeys(FIELD_LABELS, ''), 'name': name, **fields}}


def compare(old, new, definition):
    def content(items):
        return {'items': items, 'warnings': [], 'indicator_count': len(items), 'period': None}
    return compare_announcements(content(old), content(new), definition)


RULE = {'name': '測試指標的比率', 'type': 'positive',
        'numerator': {'op': 'between', 'field': '2.14', 'min': 12, 'max': 90},
        'denominator': {'op': 'all', 'rules': [
            {'op': 'between', 'field': '4.1.4', 'min': 30, 'max': 90},
            {'op': 'stage_in', 'field': '3.13', 'values': ['1', '2']}]}}


class ReadConditionsTest(unittest.TestCase):
    def values(self, text, code):
        found, _ = read_conditions(text)
        return found[(None, code)]

    def test_values_written_in_different_ways(self):
        self.assertEqual(self.values('病理期別組合(3.13)＝I~III期', '3.13').include, {'1', '2', '3'})
        self.assertEqual(self.values('申報醫院原發部位手術方式(4.1.4) =20-29，且不包括25。', '4.1.4').exclude, {'25'})
        self.assertEqual(self.values('002 ≤ 分數(SSF3)\n≤ 006', '8.3').include, {'2', '3', '4', '5', '6'})
        self.assertEqual(self.values('最高放射劑量臨床標靶體積劑量(4.2.2.2.2)大於\n或等於4000cGY', '4.2.2.2.2').include, {'≥4000'})
        self.assertEqual(self.values('部位＝Colon (C18) 但排除 Appendix (C18.1)。', '2.6').exclude, {'C181'})

    def test_lymph_node_count_stops_at_90(self):
        # 95～99 是顆數不詳等代碼，公告的「≥12」和系統的 12~90 是同一個條件。
        counts = {str(number) for number in range(12, 91)}
        self.assertEqual(self.values('區域淋巴結檢查數目(2.14) 大於等於(≧)12顆', '2.14').include, counts)
        rules = default_definition()['Pancreas']
        numerator = rules.get(6, rules.get('6'))['numerator']
        self.assertEqual([evaluate_rule({'2.14': value}, numerator) for value in ('11', '12', '90', '95', '99')],
                         [False, True, True, False, False])

    def test_two_fields_share_values(self):
        found, _ = read_conditions('其他分期系統期別(病理分期)(3.21)優先或病理期別組合(3.13)="2"')
        self.assertEqual(found[(None, '3.21')].include, {'2'})
        self.assertEqual(found[(None, '3.13')].include, {'2'})

    def test_diagnosis_periods_stay_separate(self):
        found, _ = read_conditions('適用於 112年12月31日以前新診斷個案：\n1. 病理期別組合(3.13)=1\n'
                                   '適用於 113年1月1日起新診斷個案：\n1. 病理期別組合(3.13)=2')
        self.assertEqual(found[((1, 2023), '3.13')].include, {'1'})
        self.assertEqual(found[((2024, 9999), '3.13')].include, {'2'})


class ClassificationTest(unittest.TestCase):
    base = '1. 申報醫院原發部位手術方式(4.1.4) =30~90\n且2. 病理期別組合(3.13) =1, 2'

    def status(self, field, old, new):
        definition = {'Liver': {1: RULE}}
        result = compare([item('Liver', 1, '測試指標的比率', **{field: old})],
                         [item('Liver', 1, '測試指標的比率', **{field: new})], definition)
        return result['changes'][0]['status'] if result['changes'] else None

    def test_layout_and_revision_note_are_not_changes(self):
        self.assertIsNone(self.status('denominator_fields', self.base, self.base.replace('\n', ' ').replace('90', '90（114年修訂）')))

    def test_added_value_missing_in_system(self):
        self.assertEqual(self.status('denominator_fields', self.base, self.base + ', 3'), 'rule')

    def test_system_already_has_new_value(self):
        self.assertEqual(self.status('denominator_fields', self.base.replace('=1, 2', '=1'), self.base), 'match')

    def test_separator_change_that_joins_codes_is_not_hidden(self):
        self.assertEqual(self.status('denominator_fields', self.base, self.base.replace('1, 2', '12')), 'rule')

    def test_calculation_changes_are_never_text_only(self):
        for old, new in (('=30~90', '=20~90'), ('=30~90', '≠30~90'), ('且2.', '或2.'),
                         ('=1, 2', '=1, 2 (限手術前)'), ('=30~90', '=30~90, 不包括 60'),
                         ('病理期別組合(3.13)', '臨床期別組合(3.7)')):
            with self.subTest(new=new):
                self.assertIn(self.status('denominator_fields', self.base, self.base.replace(old, new)), ('rule', 'judge'))

    def test_meaning_changes_need_a_person(self):
        for old, new in (('死亡於30天內', '死亡於60天內'), ('HER2 positive', 'HER2 negative'),
                         ('Hyperthermia', 'Hypothermia'), ('包括免疫治療', '不包括免疫治療'),
                         ('preoperative', 'postoperative')):
            with self.subTest(new=new):
                self.assertEqual(self.status('notes', old, new), 'judge')

    def test_typo_and_reference_are_text_only(self):
        self.assertEqual(self.status('notes', 'the occurance of disease', 'the occurrence of disease'), 'text')
        self.assertEqual(self.status('references', 'NCCN 2023', 'NCCN 2024'), 'text')

    def test_direction_change(self):
        self.assertEqual(self.status('direction', '正向指標', '負向指標'), 'rule')


class PairingTest(unittest.TestCase):
    def test_renumbered_added_and_removed(self):
        first, second, third = '手術後三十天內死亡的比率', '淋巴結病理檢查十二顆以上的比率', '首次治療前接受影像檢查的比率'
        result = compare([item('Liver', 1, first), item('Liver', 2, second)],
                         [item('Liver', 1, second), item('Liver', 3, third)], {'Liver': {1: {**RULE, 'name': first}}})
        kinds = {(change['kind'], change['number']) for change in result['changes']}
        self.assertEqual(kinds, {('changed', 1), ('added', 3), ('removed', 1)})
        self.assertTrue(all(change['status'] == 'judge' for change in result['changes']))


class TableTest(unittest.TestCase):
    def test_table_continued_on_next_page(self):
        builder = _Builder()
        for page, row in ((1, ['', '指標群組', '', '肝癌(肝細胞癌)', None, '評估面', '過程面', '指標屬性', '正向指標']),
                          (1, ['', '指標編號', '', '5 (113年修訂)', None, '品質面', '有效性', '證據等級', '1+']),
                          (1, ['指標名稱', None, '測試的比率']),
                          (1, ['癌登資料\n選用欄位', None, '分子', '分母中，']),
                          (2, ['生存狀態(5.4)=0']),
                          (2, [None, None, '分母', '個案分類(2.3)=1']),
                          (2, ['備註', None, '說明'])):
            builder.row(row, page)
        result = _finish(builder.items[0])
        self.assertEqual((result['cancer_key'], result['number']), ('Liver', 5))
        self.assertEqual(result['fields']['numerator_fields'], '分母中，\n生存狀態(5.4)=0')
        self.assertEqual(result['fields']['denominator_fields'], '個案分類(2.3)=1')


class CheckTest(unittest.TestCase):
    """欄位比對沒有發現的更動，逐字檢查要找得到。"""

    @staticmethod
    def check(old_text='1. 部位＝C18', new_text='1. 部位＝C18', old_note=None, new_note=None, images=()):
        def content(text, note, pictures):
            notes = [{'group': '大腸癌', 'cancer_key': 'Colon_Rectum', 'areas': [[1, 0, 0, 9, 9, note]]}] if note else []
            entry = {**item('Colon_Rectum', 2, '測試指標的比率'), 'areas': [[2, 0, 0, 9, 9, text]]}
            return {'items': [entry], 'warnings': [], 'indicator_count': 1, 'period': None, 'notes': notes, 'images': pictures}
        return check_announcements(content(old_text, old_note, []), content(new_text, new_note, list(images)))

    def test_change_the_fields_did_not_catch(self):
        self.assertEqual(self.check()['tables'][0]['state'], 'same')
        self.assertEqual(self.check(new_text='１．部位 = C18。')['tables'][0]['state'], 'same')
        for text in ('1. 部位＝C19', '1. 部位＝C18 但排除 C18.1', '1. 部位＝C18(減)', '1. 部位≠C18'):
            self.assertEqual(self.check(new_text=text)['tables'][0]['state'], 'slight', text)

    def test_notes_outside_the_tables(self):
        self.assertEqual(self.check(old_note='說明：C18', new_note='說明: C18')['notes'], [])
        for old, new in ((None, '不包含 C18.1'), ('不包含 C18.1', None), ('排除 8240', '排除 8241')):
            notes = self.check(old_note=old, new_note=new)['notes']
            self.assertEqual([(note['cancer_key'], note['old_page'], note['page']) for note in notes],
                             [('Colon_Rectum', 1 if old else None, 1 if new else None)])

    def test_changed_picture_is_reported(self):
        self.assertEqual(self.check(images=[[5, 'a']])['image_pages'], [5])


class SplitHeadingTest(unittest.TestCase):
    def test_heading_split_by_a_page_break_reads_the_same(self):
        start = [(1, ['', '指標群組', '', '大腸癌']), (1, ['', '指標編號', '', '2']), (1, ['指標名稱', '測試的比率'])]

        def read(rows):
            builder = _Builder()
            for page, row in start + rows:
                builder.row(row, page)
            return _finish(builder.items[0])['fields']
        whole = read([(1, ['癌登資料選用欄位', '分子', '甲']), (1, ['分母', '部位=C18']), (1, ['分母\n排除', '手術方式\n(4.1.4)<30'])])
        split = read([(1, ['癌登資料選用欄位', '分子', '甲']), (1, ['分母', '部位=C18']), (1, ['分母', '手術方式']),
                      (2, ['', '排除', '(4.1.4)<30'])])
        self.assertEqual(whole, split)
        self.assertEqual(whole['denominator_fields'], '部位=C18\n排除條件：\n手術方式\n(4.1.4)<30')


@unittest.skipUnless(os.getenv('ANNOUNCEMENT_OLD') and os.getenv('ANNOUNCEMENT_NEW'), '沒有指定公告 PDF')
class RealAnnouncementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = parse_announcement(os.environ['ANNOUNCEMENT_OLD'])
        cls.new = parse_announcement(os.environ['ANNOUNCEMENT_NEW'])
        cls.result = compare_announcements(cls.old, cls.new, default_definition())

    def test_all_indicators_are_read_and_paired(self):
        self.assertEqual((self.old['period'], self.new['period']), ((115, 3), (115, 4)))
        self.assertEqual((self.result['old_total'], self.result['total']), (60, 60))
        self.assertEqual({change['kind'] for change in self.result['changes']}, {'changed'})
        self.assertEqual(self.result['warnings'], [])

    def test_known_changes(self):
        found = {}
        for change in self.result['changes']:
            found.setdefault(change['status'], set()).add((change['cancer_key'], change['number']))
        self.assertEqual(found['rule'], {('Colon_Rectum', 2), ('Corpus_Uteri', 3), ('Corpus_Uteri', 4)})
        self.assertEqual(found['judge'], {('Breast', 4)})
        self.assertEqual(found['match'], {('Corpus_Uteri', 2)})
        self.assertEqual(found['text'], {('Oral_Cavity', 1), ('Esophagus', 4), ('Colon_Rectum', 1), ('Liver', 1),
                                         ('Cervix_Uteri', 2), ('Cervix_Uteri', 4), ('Cervix_Uteri', 5),
                                         ('Corpus_Uteri', 5), ('Corpus_Uteri', 6), ('Corpus_Uteri', 7)})

    def test_nothing_is_left_unmarked(self):
        check = check_announcements(self.old, self.new, default_definition())
        self.assertEqual({(entry['cancer_key'], entry['number']) for entry in check['tables'] if entry['state'] == 'slight'},
                         {('Cervix_Uteri', 3), ('Breast', 3), ('Liver', 5)})
        self.assertEqual([(note['cancer_key'], note['page']) for note in check['notes']], [('Colon_Rectum', 12)])
        self.assertEqual(check['image_pages'], [])
        self.assertEqual(len(check['tables']), len(self.new['items']))

    def test_excel_has_every_change_once(self):
        definition = default_definition()
        info = {'period_text': '測試', 'filename': 'a.pdf'}
        record = {'old': info, 'new': info, 'version': {'name': '系統基準'}, 'created_at': '', 'result': self.result}
        book = load_workbook(build_comparison_workbook(record, build_draft(self.old, self.new, definition),
                                                       check_announcements(self.old, self.new, definition)))
        self.assertEqual(book.sheetnames, ['要確認的指標', '其他更動（參考）', '比對說明'])
        # Excel 不接受這些字當工作表名稱，全形也不行，否則開檔會說內容有問題。
        self.assertFalse(set(''.join(book.sheetnames)) & set(':/\\?*[]：／＼？＊［］'))
        rows = list(book['要確認的指標'].iter_rows(min_row=2, values_only=True))
        self.assertEqual([row[:2] for row in rows], [('結腸、直腸癌', 2), ('乳癌', 4), ('子宮體癌', 3), ('子宮體癌', 4)])
        self.assertIn('排除 C18.1', rows[0][3])
        kinds = [row[0] for row in book['其他更動（參考）'].iter_rows(min_row=2, values_only=True)]
        fields = [field for change in self.result['changes'] for field in change['fields']]
        self.assertEqual(kinds.count('只改文字'), sum(field['status'] == 'text' for field in fields))
        self.assertEqual((kinds.count('表格以外的說明'), kinds.count('有小差異'), kinds.count('系統已符合')), (1, 3, 1))

    def test_indicators_missing_in_system(self):
        self.assertEqual({(entry['cancer_key'], entry['number']) for entry in self.result['missing_in_system']},
                         {('Ovary', 1), ('Corpus_Uteri', 1), ('Corpus_Uteri', 8), ('Stomach', 5), ('Liver', 2),
                          ('Liver', 4), ('Colon_Rectum', 1), ('Pancreas', 2), ('Pancreas', 3)})
        self.assertEqual({(entry['cancer_key'], entry['number']) for entry in self.result['system_gaps']},
                         set())


if __name__ == '__main__':
    unittest.main()
