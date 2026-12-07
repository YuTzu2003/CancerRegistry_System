"""Regression checks for the downloadable and published Power BI datasets."""
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from modules.blueprint.dashboard.pbi_export import export_pbi_dataset


class DatasetSheetsTest(unittest.TestCase):
    def test_download_separates_helpers_and_keeps_filtered_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, download, published = (root / x for x in ('source.xlsx', 'download.xlsx', 'publish.xlsx'))
            pd.DataFrame([
                {'病歷號碼': 'TEST1', '原發部位': 'C220', '組織型態': 8170, '性態碼': 3, '最初診斷日期': '2023/01/01', '性別': 1, '診斷年齡': 60, '申報醫院原發部位手術方式': '2M', '原發部位手術邊緣': 'D'},
                {'病歷號碼': 'TEST2', '原發部位': 'C619', '組織型態': 8140, '性態碼': 3, '最初診斷日期': '2024/01/01', '性別': 1, '診斷年齡': 70, '申報醫院原發部位手術方式': '30', '原發部位手術邊緣': '0'},
                {'病歷號碼': 'TEST3', '原發部位': 'C220', '組織型態': 8170, '性態碼': 3, '最初診斷日期': '2022/01/01', '性別': 1, '診斷年齡': 50, '申報醫院原發部位手術方式': '30', '原發部位手術邊緣': '0'},
            ]).to_excel(source, index=False)
            export_pbi_dataset(source, download, cancers=['All_Cancers'], year_start='2023', year_end='2024', behavior='3', separate_cancer_sheets=True, preserve_registry_text=True)
            sheets = pd.read_excel(download, sheet_name=None, dtype=str)
            self.assertIn('PowerBI資料', sheets)
            pbi = sheets['PowerBI資料']
            self.assertEqual(set(pbi['病歷號碼']), {'TEST1', 'TEST2'})
            self.assertIn('CancerGroupKey', pbi)
            self.assertIn('AgeGroupSort', pbi)
            case_sheets = [df for name, df in sheets.items() if name not in {'PowerBI資料', 'ReportMeta'}]
            self.assertGreaterEqual(len(case_sheets), 1)
            self.assertEqual(sum(len(df) for df in case_sheets), 2)
            self.assertEqual(set(pd.concat(case_sheets)['病歷號碼']), {'TEST1', 'TEST2'})
            for sheet in case_sheets:
                self.assertNotIn('CancerGroupKey', sheet.columns)
                self.assertNotIn('AgeGroupSort', sheet.columns)
            cases = pd.concat(case_sheets).set_index('病歷號碼')
            self.assertEqual(cases.loc['TEST1', '申報醫院原發部位手術方式'], '2M')
            self.assertEqual(cases.loc['TEST1', '原發部位手術邊緣'], 'D')
            filtered = root / 'filtered.xlsx'
            export_pbi_dataset(source, filtered, cancers=['Liver'], year_start='2023', year_end='2024', behavior='3', separate_cancer_sheets=True, preserve_registry_text=True)
            filtered_sheets = pd.read_excel(filtered, sheet_name=None, dtype=str)
            self.assertEqual(list(filtered_sheets['PowerBI資料']['病歷號碼']), ['TEST1'])
            filtered_cases = [df for name, df in filtered_sheets.items() if name not in {'PowerBI資料', 'ReportMeta'}]
            self.assertEqual(list(pd.concat(filtered_cases)['病歷號碼']), ['TEST1'])
            export_pbi_dataset(source, published, cancers=['All_Cancers'], year_start='2023', year_end='2024', behavior='3')
            published_sheets = pd.read_excel(published, sheet_name=None)
            self.assertEqual(set(published_sheets), {'Sheet1', 'ReportMeta'})
            self.assertIn('CancerGroupKey', published_sheets['Sheet1'])


if __name__ == '__main__':
    unittest.main()
