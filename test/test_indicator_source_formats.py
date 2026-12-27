"""資料檔經 Excel 存檔後（日期格式、前面的 0 不見），指標仍要算出相同結果。

執行：.venv\\Scripts\\python test\\test_indicator_source_formats.py
"""
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import modules.services  # noqa: F401  先載入，避免指標模組循環匯入
from modules.blueprint.indicators.definition_versions import default_definition
from modules.blueprint.indicators.rule import evaluate_rule, parse_date


def result(cancer, number, record):
    rules = default_definition()[cancer]
    rule = rules.get(number, rules.get(str(number)))
    denominator = evaluate_rule(record, rule['denominator'])
    return denominator, denominator and evaluate_rule(record, rule['numerator'])


class SourceFormatTest(unittest.TestCase):
    def test_dates(self):
        for value in ('20230818', '2023/08/18', '2023-08-18', '2023-08-18 00:00:00', '2023-08-18T00:00:00',
                      '2023-08-18 00:00:00.000', '2023/08/18 00:00'):
            self.assertEqual(parse_date(value), date(2023, 8, 18), value)
        self.assertEqual(parse_date('2023/02/99'), date(2023, 2, 1))
        for value in ('', None, '00000000', '88888888', '99999999', '20239999', '20230230', '20230818123456', '00:00:00'):
            self.assertIsNone(parse_date(value), value)

    def test_esophagus_4(self):
        record = {'4.1.4': '53', '2.2': '01', '3.4': '3', '3.5': '2', '3.6': '0',
                  '4.1.2': '2023/08/18', '4.2.1.3': '2023/03/24', '4.3.4': '2023/03/23'}
        self.assertEqual(result('Esophagus', 4, record), (True, True))
        saved = {**record, '2.2': '1', '4.1.2': '2023-08-18 00:00:00', '4.2.1.3': '2023-03-24 00:00:00',
                 '4.3.4': '2023-03-23 00:00:00'}
        self.assertEqual(result('Esophagus', 4, saved), (True, True))
        self.assertEqual(result('Esophagus', 4, {**record, '2.2': '02'}), (False, False))

    def test_ovary_2_codes(self):
        rules = default_definition()['Ovary']
        numerator = rules.get(2, rules.get('2'))['numerator']
        values = ('000', '0', '010', '10', '040', '40', '001', '1', '050', '100', '999', '988', None)
        self.assertEqual([evaluate_rule({'8.3': value}, numerator) for value in values],
                         [True] * 6 + [False] * 7)


if __name__ == '__main__':
    unittest.main()
