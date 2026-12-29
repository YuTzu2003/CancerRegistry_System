"""
指標分析核心邏輯 (Indicators Analysis Engine)

負責依據使用者指定之診斷年度區間與癌別清單：
1. 篩選指定年度與癌別個案。
2. 套用全域共用排除規則（class 1/2、跨院治療、AJCC 期別不明/不適用、院內重複個案）。
3. 執行各指標之分子與分母運算。
4. 進行分子不大於分母之防呆校驗並回傳彙整報表。
"""

from __future__ import annotations
import logging
import re
import pandas as pd
from modules.blueprint.indicators.catalog import cancer_case_mask
from modules.blueprint.indicators.indicator_definitions import (get_indicator_definitions, get_indicator_metadata)
from modules.blueprint.indicators.exclusion_rules import _clean_code, _find_column, apply_global_indicators_exclusions

logger = logging.getLogger(__name__)
PANCREAS_INDICATOR_7_NOTE = "此指標僅提供2022年(含)以後診斷個案數據分析。"

def _prostate_indicators_1_2_cases(cancer_cases):
    """Class 0/1 are eligible for both numerator and denominator of indicators 1/2."""
    class_col = _find_column(cancer_cases.columns, "2.3", ("個案分類", "case_class"))
    if class_col is None:
        logger.warning("攝護腺癌指標 1、2 找不到個案分類欄位，無法判定 Class 0、1。")
        return cancer_cases.iloc[0:0].copy()
    eligible = cancer_cases.loc[cancer_cases[class_col].map(_clean_code).isin({"0", "1"})]
    included, _, _ = apply_global_indicators_exclusions(
        eligible, is_hospital_self_reported=True, exclude_case_class=False,
    )
    return included

def _year_mask(frame, year_start, year_end):
    diagnosis_col = _find_column(frame.columns, "2.5", ("最初診斷日期", "didiag", "診斷日期"))
    if not diagnosis_col:
        return pd.Series(False, index=frame.index), "找不到最初診斷日期(2.5)，無法依診斷年度篩選。"

    def diagnosis_year(value):
        """Extract CCYY without requiring MM/DD to be fully known."""
        text = _clean_code(value)
        digits = re.sub(r"\D", "", text)
        if len(digits) < 4 or digits[:4] in {"0000", "8888", "9999"}:
            return None
        return int(digits[:4])

    years = frame[diagnosis_col].map(diagnosis_year)
    return years.between(int(year_start), int(year_end), inclusive="both").fillna(False), ""


def _indicator_cases(cases, cancer_key, indicator_id):
    """Apply indicator-specific eligibility independently of a selected rule version."""
    if cancer_key == "Pancreas" and int(indicator_id) == 7:
        year_mask, _ = _year_mask(cases, 2022, 9999)
        return cases.loc[year_mask]
    return cases


# ---------------------------------------------------------------------------
# 唯一個案計數計算
# ---------------------------------------------------------------------------
def _unique_case_count(frame, mask):
    selected = frame.loc[pd.Series(mask, index=frame.index).fillna(False).astype(bool)]
    if selected.empty:
        return 0

    explicit_id = _find_column(
        selected.columns,
        aliases=("案件識別值", "個案識別值", "case_id", "record_id", "資料編號"),
    )
    if explicit_id:
        values = selected[explicit_id].map(_clean_code)
        return int(values[values.ne("")].nunique() + values.eq("").sum())

    key_specs = (
        ("1.1", ("申報醫院代碼", "醫院代碼")),
        ("1.4", ("身分證統一編號", "身分證")),
        ("2.6", ("原發部位", "site")),
        ("2.5", ("最初診斷日期", "didiag")),
        ("2.2", ("癌症發生順序號碼",)),
    )
    key_columns = [_find_column(selected.columns, code, aliases) for code, aliases in key_specs]
    if not all(key_columns):
        return int(len(selected))

    keys = selected[key_columns].map(_clean_code)
    complete = keys.ne("").all(axis=1)
    return int(keys.loc[complete].drop_duplicates().shape[0] + (~complete).sum())


def build_indicators_export_frame(frame, cancers, year_start, year_end, cancer_label_getter=None, oral_rules=None, rules_by_cancer=None):
    """Keep source rows intact and append row-level numerator/denominator flags."""
    source_frame = frame.reset_index(drop=True).copy()
    export_frame = source_frame.copy()
    year_mask, error = _year_mask(source_frame, year_start, year_end)
    if error:
        raise ValueError(error)

    selected = [str(key) for key in (cancers or []) if str(key).strip()]

    def available_column_name(base_name):
        if base_name not in export_frame.columns:
            return base_name
        candidate = f"{base_name}（監測指標）"
        suffix = 2
        while candidate in export_frame.columns:
            candidate = f"{base_name}（監測指標{suffix}）"
            suffix += 1
        return candidate

    for cancer_key in selected:
        override_rules = (rules_by_cancer or {}).get(cancer_key)
        metadata = get_indicator_metadata(cancer_key, rules=override_rules)
        definitions = get_indicator_definitions(cancer_key, metadata, oral_rules=oral_rules,
                                                rule_override=override_rules)
        definition_by_id = {int(item["id"]): item for item in definitions}
        indicator_ids = sorted(definition_by_id if rules_by_cancer is not None and cancer_key in rules_by_cancer else {
            *definition_by_id.keys(), *(int(item["id"]) for item in metadata),
        })
        cancer_label = cancer_label_getter(cancer_key) if cancer_label_getter else cancer_key

        cancer_cases = source_frame.loc[year_mask & cancer_case_mask(source_frame, cancer_key)]
        included_cases, _, _ = apply_global_indicators_exclusions(
            cancer_cases,
            is_hospital_self_reported=True,
        )
        prostate_indicator_1_2_cases = included_cases
        if cancer_key == "Prostate":
            prostate_indicator_1_2_cases = _prostate_indicators_1_2_cases(cancer_cases)

        for indicator_id in indicator_ids:
            numerator_column = available_column_name(f"{cancer_label}{indicator_id}-分子")
            denominator_column = available_column_name(f"{cancer_label}{indicator_id}-分母")
            export_frame[numerator_column] = ""
            export_frame[denominator_column] = ""

            definition = definition_by_id.get(indicator_id)
            if definition is None:
                continue
            denominator_cases = (
                prostate_indicator_1_2_cases
                if cancer_key == "Prostate" and indicator_id in {1, 2}
                else included_cases
            )
            denominator_cases = _indicator_cases(denominator_cases, cancer_key, indicator_id)
            numerator_cases = denominator_cases
            numerator_masks = definition["calculator"](numerator_cases)
            denominator_masks = numerator_masks
            numerator_mask = pd.Series(
                numerator_masks["numerator_mask"], index=numerator_cases.index
            ).fillna(False).astype(bool)
            denominator_mask = pd.Series(
                denominator_masks["denominator_mask"], index=denominator_cases.index
            ).fillna(False).astype(bool)
            export_frame.loc[numerator_cases.index[numerator_mask], numerator_column] = "V"
            export_frame.loc[denominator_cases.index[denominator_mask], denominator_column] = "V"

    return export_frame


# ---------------------------------------------------------------------------
# 指標分析主流程
# ---------------------------------------------------------------------------
def has_corpus_periods(rules_by_cancer):
    """子宮體癌指標 3 的規則是否仍分成 112 年以前、113 年起兩段；有分段才能分開列出。"""
    rule = (rules_by_cancer or {}).get("Corpus_Uteri", {}).get(3) or {}
    periods = set()

    def collect(node):
        if node.get("op") == "date_year_between" and node.get("field") == "2.5":
            periods.add((node["min"], node["max"]))
        for child in node.get("rules", []):
            collect(child)

    collect(rule.get("denominator") or {})
    return periods == {(1, 2023), (2024, 9999)}


def run_indicators_analysis(frame, cancers, year_start, year_end, oral_rules=None, rules_by_cancer=None, *, system_corpus_periods=False):
    year_mask, error = _year_mask(frame, year_start, year_end)
    if error:
        return {"ok": False, "error": error}

    selected = [str(key) for key in (cancers or []) if str(key).strip()]
    reports = []
    for cancer_key in selected:
        override_rules = (rules_by_cancer or {}).get(cancer_key)
        metadata = get_indicator_metadata(cancer_key, rules=override_rules)
        definitions = get_indicator_definitions(cancer_key, metadata, oral_rules=oral_rules,
                                                rule_override=override_rules)
        if rules_by_cancer is not None and cancer_key in rules_by_cancer:
            active_ids = {item['id'] for item in definitions}
            metadata = [item for item in metadata if item['id'] in active_ids]
        cancer_cases = frame.loc[year_mask & cancer_case_mask(frame, cancer_key)]
        included_cases, audit_cases, global_summary = apply_global_indicators_exclusions(
            cancer_cases,
            is_hospital_self_reported=True,
        )
        if not definitions:
            reports.append({
                "cancer_key": cancer_key,
                "input_count": int(len(cancer_cases)),
                "included_count": int(len(included_cases)),
                "global_exclusions": global_summary,
                "indicator_definition_metadata": metadata,
                "indicators": [
                    {
                        "id": definition["id"],
                        "direction": "unknown",
                        "name": f"指標 {definition['id']}",
                        "selection_reason": definition.get("selection_reason", ""),
                        "numerator_definition": definition["numerator_definition"],
                        "denominator_definition": definition["denominator_definition"],
                        "numerator": None,
                        "denominator": None,
                        "percentage": None,
                        "calculation_available": False,
                        "target_value": definition.get("target_value"),
                        "target_operator": definition.get("target_operator") or "",
                    }
                    for definition in metadata
                ],
                "message": "此癌別尚未建立可執行的指標計算規則。",
            })
            continue

        prostate_indicator_1_2_cases = included_cases
        if cancer_key == "Prostate":
            prostate_indicator_1_2_cases = _prostate_indicators_1_2_cases(cancer_cases)
        indicators = []
        for definition in definitions:
            denominator_cases = (
                prostate_indicator_1_2_cases
                if cancer_key == "Prostate" and definition["id"] in {1, 2}
                else included_cases
            )
            denominator_cases = _indicator_cases(denominator_cases, cancer_key, definition["id"])
            numerator_cases = denominator_cases
            numerator_masks = definition["calculator"](numerator_cases)
            denominator_masks = numerator_masks
            denominator = _unique_case_count(denominator_cases, denominator_masks["denominator_mask"])
            numerator = _unique_case_count(numerator_cases, numerator_masks["numerator_mask"])
            calculation_error = ""
            if numerator > denominator:
                calculation_error = "分子件數大於分母件數，已停止顯示監測結果。"
                logger.error(
                    "Indicator numerator exceeds denominator: cancer=%s indicator=%s numerator=%s denominator=%s",
                    cancer_key,
                    definition["id"],
                    numerator,
                    denominator,
                )
            indicators.append({
                "id": definition["id"],
                "direction": definition["direction"],
                "name": definition["name"],
                "selection_reason": definition.get("selection_reason", ""),
                "numerator_definition": definition["numerator_definition"],
                "denominator_definition": definition["denominator_definition"],
                "numerator": numerator,
                "denominator": denominator,
                "percentage": (
                    round(numerator / denominator * 100, 1)
                    if denominator and not calculation_error
                    else None
                ),
                "target_value": definition.get("target_value"),
                "target_operator": definition.get("target_operator"),
                "calculation_error": calculation_error,
                "not_applicable": cancer_key == "Pancreas" and definition["id"] == 7 and int(year_end) < 2022,
                "applicability_note": PANCREAS_INDICATOR_7_NOTE if cancer_key == "Pancreas" and definition["id"] == 7 else "",
            })
            if system_corpus_periods and cancer_key == "Corpus_Uteri" and definition["id"] == 3:
                periods = [
                    (1, 2023, "第一型（type I）子宮內膜癌 FIGO 期別第 IB 期且 grade 3 或第 II 期（扣除接受radical hysterectomy 手術）病人，手術後接受輔助治療（放射線治療或化學治療）的比率。(適用於 112 年 12 月 31 日前新診斷)", "分母中，手術後接受輔助治療（放射線治療或化學治療）的人數。(#排除接受 radical hysterectomy 手術病人。)"),
                    (2024, 9999, "第一型（type I）子宮內膜癌，2023 FIGO 期別第 II 期（扣除接受 radical hysterectomy 手術）病人，手術後接受輔助治療（放射線治療或化學治療）的比率。(適用於 113 年 1 月 1 日起新診斷)", "第一型（type I）子宮內膜癌 2023 FIGO 期別第 II 期接受手術的人數。 (排除手術代碼 60–64 的病人。)"),
                ]
                breakdown = []
                for first, last, label, denominator_text in periods:
                    if int(year_end) < first or int(year_start) > last:
                        continue
                    period_mask, period_error = _year_mask(numerator_cases, max(int(year_start), first), min(int(year_end), last))
                    if period_error:
                        raise ValueError(period_error)
                    cases = numerator_cases.loc[period_mask]
                    if cases.empty:
                        continue
                    masks = definition["calculator"](cases)
                    n = _unique_case_count(cases, masks["numerator_mask"])
                    d = _unique_case_count(cases, masks["denominator_mask"])
                    breakdown.append({
                        "name": label,
                        "numerator_definition": "分母中，手術後接受輔助治療（放射線治療或化學治療）的人數。",
                        "denominator_definition": denominator_text,
                        "numerator": n, "denominator": d,
                        "percentage": round(n / d * 100, 1) if d and n <= d else None,
                        "calculation_error": "分子件數大於分母件數" if n > d else "",
                    })
                indicators[-1]["year_breakdown"] = breakdown
        reports.append({
            "cancer_key": cancer_key,
            "input_count": int(len(cancer_cases)),
            "included_count": int(len(included_cases)),
            "global_exclusions": global_summary,
            "indicator_definition_metadata": metadata,
            "indicators": indicators,
            "message": "",
        })

    return {"ok": True, "reports": reports}
