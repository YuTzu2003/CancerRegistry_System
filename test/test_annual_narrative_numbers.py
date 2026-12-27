"""Figures and rankings in a narrative must match the report table."""
import json
import unittest
from unittest.mock import patch

import modules.services.dashboard  # Load services before importing dashboard helpers.
from modules.blueprint.dashboard.annual_narrative import build_annual_narrative
from modules.blueprint.dashboard.narrative_facts import prepare_summary
from modules.blueprint.dashboard.reply import (
    _annual_narrative_conflicts, _annual_safe_fallback, get_chart_insight_logic,
)
from test_annual_narrative_accuracy import oral_cancer_summary, stage_by_age_summary

A = oral_cancer_summary()
S = stage_by_age_summary()
S.update(excluded_unknown=2,excluded_not_applicable=0,analyzable_count=30,total_count=28)
X = {'summary_type':'stage_distribution','included_count':12,'total_count':12,'column_totals':{'II':5,'III':7},'excluded_unknown':10,
 'rows':[{'label':'男性','by_column':{'II':4,'III':3},'row_total':7},{'label':'女性','by_column':{'II':1,'III':4},'row_total':5}]}
H = {'summary_type':'histology_distribution','total_count':40,'rows':[{'label':'Squamous cell carcinoma, NOS','count':30},{'label':'Adenocarcinoma, NOS','count':7},{'label':'鱗狀細胞癌','count':3}]}
M = {'summary_type':'median_age','male_count':40,'female_count':24,'male_median_age':64.5,'female_median_age':60.5}
T = {'summary_type':'stage_treatment_distribution','included_count':12,'total_count':12,'analyzable_count':15,'excluded_unknown':3,'excluded_unclassified_treatment':0,'column_totals':{'II':4,'III':8},
 'rows':[{'label':'手術','by_column':{'II':3,'III':5},'row_total':8},{'label':'放療','by_column':{'II':1,'III':2},'row_total':3},{'label':'手術+放療','by_column':{'II':0,'III':1},'row_total':1}]}
D = {'summary_type':'display_data_summary'}
C = ('個案分類',{'total_count':17,'class0_total':2,'class1_total':7,'class2_total':5,'class3_total':3,'0_1_2':1,'0_1_9':1,'3_2_2':3,'1_1_1':7,'2_2_1':5})
N = ('癌症登記可分析個案與確診個案',{'total_count':64,'analyzable_count':60,'confirmed_count':57,'analyzable_percent':'93.8%','confirmed_percent':'95.0%'})
TRUE_ZH = [
    (T,'共納入12例可分析個案。'),
    (N,'登記64例，其中60例（93.8%）為可分析個案；可分析個案中57例（95.0%）經顯微鏡檢確診。'),
    (T,'可分析個案共15例，納入12例。'),
    (N,'總個案64件，可分析個案60件。'),
    (S,'納入28例，另有2例分期不明、0例分期不適用。'),
    # Sentences the configured model wrote correctly and earlier rules rejected.
    (M,'男性年齡中位數為64.5歲，女性年齡中位數為60.5歲，男性中位數較女性高4歲。'),
    (H,'其餘組織型態各少於10例。'),
    (T,'手術最多（8例，66.7%），其次為放療（3例），手術加放療最少（1例）。'),
    (T,'III期個案中，手術合併放療（1例）與手術（5例）為主要治療方式。'),
    (A,'以50-54歲最多（11例，占17.2%），其次為55-59歲、65-69歲及75-79歲，各9例。'),
    (A,'共有64例，男性40例（62.5%）、女性24例（37.5%）。'),
    (A,'男性與女性分別為40例及24例。'),
    (A,'男性以75-79歲最多（8例），其次為50-54歲及55-59歲（各6例）。'),
    (A,'2023年新診斷個案共64例，男性多於女性。'),
    (A,'50-54歲最多，共11例，占全體64例的17.2%。'),
    (A,'85歲以上有3例，其中男性3例。'),
    (A,'50-54歲中，男性6例、女性5例。'),
    (A,'最多的11例為50-54歲。'),
    (A,'數據顯示，55-59歲、65-69歲與75-79歲並列第二，各有9例（各占14.1%）。'),
    (S,'50-54歲年齡層以II期最多（5例）。'),
    (S,'III期最多（12例，42.9%），其次為II期（9例）。'),
    (S,'可分析個案30例，其中分期不明2例、不適用0例，納入28例。'),
    (S,'II期、III期及IVC期分別有9例、12例及7例。'),
    (S,'60-64歲11例中，III期6例。'),
    (S,'85歲以上以IVC期為主，有3例。'),
    (X,'男性以II期最多（4例），女性以III期最多（4例）。'),
    (X,'男性7例、女性5例，分期不明10例。'),
    (H,'以Squamous cell carcinoma, NOS最多（30例，75.0%），其次為腺癌（7例）。'),
    (M,'男性年齡中位數為64.5歲，女性為60.5歲，相差4歲。'),
    (M,'男性與女性的年齡中位數分別為64.5歲及60.5歲。'),
    (T,'手術最多（8例），其次為放療（3例）。'),
    (T,'III期個案以手術最多（5例）。'),
    (T,'II期及III期分別為4例及8例。'),
    (C,'本表共17例，以Class 1最多（7例），其次為Class 2（5例）。'),
    (N,'癌症總數64例，可分析個案60例（93.8%），確診個案57例，占可分析個案95.0%。')]
FALSE_ZH = [
    (T,'共納入13例可分析個案。'),
    (T,'共12例可分析個案。'),
    (N,'總個案70件。'),
    (N,'共收錄70個個案。'),
    (S,'納入28例，另有5例分期不明。'),
    (T,'其中3筆因療程不詳而排除，另有3筆療程不詳。'),
    (S,'另排除2例年齡不詳。'),
    (S,'III期共20筆。'),
    (T,'納入12例，另有3例療程不詳未列入。'),
    (A,'以50-54歲最多（12例）。'),
    (A,'以50-54歲最多（9例）。'),
    (A,'共有70例，男性45例、女性25例。'),
    (A,'男性24例、女性40例。'),
    (A,'男性與女性分別為24例及40例。'),
    (A,'50-54歲占25.0%。'),
    (A,'50-54歲最多（占14.1%）。'),
    (A,'其次為70-74歲。'),
    (A,'50-54歲最多，共9例。'),
    (A,'50-54歲有十二例。'),
    (S,'III期有20例。'),
    (S,'III期最多（9例）。'),
    (S,'其次為IVC期。'),
    (S,'50-54歲以II期最多（9例）。'),
    (X,'男性以III期最多。'),
    (X,'男性以II期最多（1例）。'),
    (H,'Squamous cell carcinoma, NOS有35例。'),
    (H,'其次為鱗狀細胞癌。'),
    (M,'男性年齡中位數為70歲。'),
    (M,'男性與女性的年齡中位數分別為60.5歲及64.5歲。'),
    (M,'男性年齡中位數為60.5歲。'),
    (T,'放療最多。'),
    (T,'II期最多。'),
    (T,'放療有8例。'),
    (T,'手術以II期最多。'),
    (C,'Class 1最多（9例）。'),
    (C,'Class 1有5例。'),
    (N,'癌症總數70例。'),
    (N,'確診個案60例。')]
TRUE_EN = [
    (X,'Stage II was the most common among males (4 cases), whereas Stage III was the most common among females (4 cases).'),
    (T,'Surgery was the most common treatment (8 cases), predominantly in Stage II (3 cases).'),
    (T,'Surgery was the most common treatment, mainly given to patients in stage II (3 cases).'),
    (M,'The median age was 64.5 years for males, with the male median 4 years higher than the female median.'),
    (A,'In 2023, 64 cases were recorded, with males (40, 62.5%) outnumbering females (24, 37.5%).'),
    (A,'The 50-54 age group represented the largest share (17.2%, 11 cases).'),
    (H,'Squamous cell carcinoma, NOS was the predominant histology (30, 75.0%).'),
    (T,'Stage III cases predominantly received surgery (5) or radiotherapy alone (2).'),
    (A,'A total of 64 cases were included, comprising 40 male and 24 female cases. The 50-54 group had the highest count (11 cases, 17.2%), followed by the 55-59, 65-69 and 75-79 groups (9 cases each).'),
    (A,'Among the 64 patients, 40 (62.5%) were male and 24 (37.5%) were female.'),
    (A,'Among males, 8 cases were aged 75-79 years.'),
    (A,'Males and females accounted for 40 and 24 cases, respectively.'),
    (M,'The median age was 64.5 years in males and 60.5 years in females.'),
    (S,'Among patients aged 50-54 years, stage II was the most common (5 cases).'),
    (S,'Of the 30 analyzable cases, 2 cases had unknown stage and 28 cases were included.'),
    (S,'Stage III was the most common (12 cases), followed by stage II (9 cases).')]
FALSE_EN = [
    (A,'A total of 70 cases were included.'),
    (A,'The 50-54 group had the highest count (12 cases).'),
    (A,'There were 24 male and 40 female cases.'),
    (M,'The median age was 60.5 years in males.'),
    (S,'Stage III was the most common (9 cases).'),
    (A,'The 50-54 group had the most cases, followed by the 70-74 group.')]


def unpack(table):
    """Return field, display data and summary; two tables are checked by display data."""
    return ('', None, table) if isinstance(table, dict) else (*table, D)


class NarrativeNumberTests(unittest.TestCase):
    def _problems(self, table, text, language):
        field, source, summary = unpack(table)
        insights = {'zh-TW': '本表。', 'en': 'A valid narrative.', language: text}
        return _annual_narrative_conflicts(insights, summary, field, source)

    def test_true_figures_are_accepted(self):
        for language, cases in (('zh-TW', TRUE_ZH), ('en', TRUE_EN)):
            for table, text in cases:
                with self.subTest(text=text):
                    self.assertEqual(self._problems(table, text, language), [])

    def test_wrong_figures_and_rankings_are_rejected(self):
        for language, cases in (('zh-TW', FALSE_ZH), ('en', FALSE_EN)):
            for table, text in cases:
                with self.subTest(text=text):
                    self.assertTrue(self._problems(table, text, language))

    def test_every_fallback_passes_its_own_checks(self):
        for table in (A, S, X, H, M, T, C, N):
            field, source, summary = unpack(table)
            summary = prepare_summary(field, summary, source)
            texts = set()
            for style in ('balanced', 'formal', 'concise'):
                with self.subTest(field=field, kind=summary['summary_type'], style=style):
                    result = _annual_safe_fallback(summary, style) or build_annual_narrative(field, summary, source, style)
                    self.assertEqual(_annual_narrative_conflicts(result, summary, field, source), [])
                    texts.add(result['zh-TW'])
            self.assertEqual(len(texts), 3)

    def test_rewrite_request_states_the_correct_figure(self):
        replies = [json.dumps({'zh-TW': text, 'en': 'A valid narrative.'}, ensure_ascii=False)
                   for text in ('以50-54歲最多（9例）。', '以50-54歲最多（11例）。')]
        with patch('modules.blueprint.dashboard.reply.request_llm_chat', side_effect=replies) as llm:
            result = get_chart_insight_logic({'field_key': '性別與年齡分佈', 'data': {'verified_summary': A}})
        self.assertEqual(result['insight'], '以50-54歲最多（11例）。')
        self.assertIn('9 cases stated for ages 50-54; the table shows 11', llm.call_args.args[0][1]['content'])

    def test_analyzable_percentages_reach_the_model(self):
        reply = json.dumps({'zh-TW': '可分析個案60例。', 'en': 'A valid narrative.'}, ensure_ascii=False)
        with patch('modules.blueprint.dashboard.reply.request_llm_chat', return_value=reply) as llm:
            get_chart_insight_logic({'field_key': N[0], 'data': {'verified_summary': D, 'display_data': N[1]}})
        prompt = llm.call_args.args[0][1]['content']
        self.assertIn('"analyzable_percent_of_total": "93.8%"', prompt)
        self.assertIn('"confirmed_percent_of_analyzable": "95.0%"', prompt)

    def test_display_data_is_checked_for_case_class(self):
        reply = json.dumps({'zh-TW': 'Class 1有5例。', 'en': 'A valid narrative.'}, ensure_ascii=False)
        with patch('modules.blueprint.dashboard.reply.request_llm_chat', return_value=reply) as llm:
            result = get_chart_insight_logic({'field_key': C[0], 'data': {'verified_summary': D, 'display_data': C[1]}})
        self.assertEqual(llm.call_count, 2)
        self.assertIn('Class 1 7例', result['insight'])


if __name__ == '__main__':
    unittest.main()
