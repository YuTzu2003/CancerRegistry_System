"""Generate the (encrypted) survival case-list workbook for a case request.

The workbook is built from the request-bound case dataset by applying the
conditions stored on the application (diagnosis-year range, primary site /
subtypes, stage system, death definitions).  Only rows counted as included
in NHIA survival statistics are exported: when the dataset has a
``select_memo`` column, rows whose memo starts with ``15`` are included.
When the source is the complete 19-column filtered-list format and has no
``select_memo``, all valid rows are eligible (same rule as
``case_dataset.inspect_case_dataset``).
"""
from __future__ import annotations

import re
import tempfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

import msoffcrypto
from openpyxl import Workbook, load_workbook

from .case_dataset import FEEDBACK_HEADERS, REQUIRED_HEADERS, _find_case_sheet
from .case_recalculation import case_request_site_options

_INVALID_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")
_INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|]')

# Columns defined by the workbook specification's example feedback sheet.
# Source-only fields such as hospid, select_memo and Status_CSS are used for
# validation/filtering but must not be disclosed in the delivered workbook.
FEEDBACK_COLUMNS = FEEDBACK_HEADERS


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _clean_stage(value: Any) -> str:
    text = _text(value).upper().replace(" ", "")
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def _has_substage_suffix(raw_clean: str, prefix: str) -> bool:
    """True when ``raw_clean`` is ``prefix`` plus a sub-stage suffix.

    Suffixes may be alphanumeric (``1A1``, ``1B1``, ``3C1R``), so the
    check is: non-empty, starts with a letter, and is alphanumeric.
    """
    if not raw_clean.startswith(prefix):
        return False
    suffix = raw_clean[len(prefix):]
    return bool(suffix) and suffix[0].isalpha() and suffix.isalnum()


def _stage_matches(selected: list[str], raw: Any) -> bool:
    """Match a stored stage value against the request's selected stages.

    AJCC selections are coarse (``1`` means stages 1, 1A, 1B, ...);
    ``999`` (unclassified) only matches ``999`` exactly.  Other-stage
    selections are stored as ``BCLC-A`` / ``FIGO-1`` etc. and are mapped
    to the dataset's ``fnostage`` values (``A``, ``1``, ``1A``, ...).
    """
    raw_clean = _clean_stage(raw)
    if not raw_clean:
        return False
    for selection in selected:
        sel = _clean_stage(selection)
        if sel == "999":
            if raw_clean == "999":
                return True
            continue
        if "-" in sel:
            prefix, target = sel.split("-", 1)
            if not target:
                continue
            if prefix == "BCLC":
                if raw_clean == target:
                    return True
                continue
            # FIGO behaves like AJCC: coarse number matches sub-stages.
            if raw_clean == target or _has_substage_suffix(raw_clean, target):
                return True
            continue
        # Plain selections are exact dataset values from the data-driven
        # form options (e.g. "1" and "1E" are distinct choices), so only
        # an exact match counts here.  Legacy dash-encoded FIGO values
        # above keep their coarse sub-stage matching.
        if raw_clean == sel:
            return True
    return False


def _diagnosis_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        year = value
    elif isinstance(value, float) and value.is_integer():
        year = int(value)
    else:
        text = _text(value)
        if not text.isdecimal():
            return None
        year = int(text)
    return year if 1 <= year <= 999 else None


def _header_index(headers: tuple[str, ...]) -> dict[str, int]:
    index: dict[str, int] = {}
    for position, name in enumerate(headers):
        key = name.casefold()
        if key and key not in index:
            index[key] = position
    return index


def _col(index: dict[str, int], name: str) -> int | None:
    return index.get(name.casefold())


def _cell(row, idx: int | None):
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _safe_sheet_title(name: str, fallback: str) -> str:
    cleaned = _INVALID_SHEET_CHARS.sub("_", str(name or "")).strip()
    cleaned = cleaned[:31].strip()
    return cleaned or fallback


def _site_label(primary_site: str) -> str:
    for option in case_request_site_options():
        if option["value"] == primary_site:
            return option["label"]
    return primary_site


def _ensure_cancer_suffix(label: str) -> str:
    label = _INVALID_FILENAME_CHARS.sub("_", label).strip()
    return label if label.endswith("癌") else f"{label}癌"


def _subtype_cancer_name(primary_site: str, subtype: str) -> str:
    """Cancer name for one subtype, preferring the parenthetical label.

    Subtype display labels look like ``Rectum（直腸癌）`` or
    ``NSCLC_adeno（非小細胞癌－腺癌）``; the part in parentheses is the
    cancer name used in the generated file name.
    """
    for option in case_request_site_options():
        if option["value"] != primary_site:
            continue
        for sub in option.get("subtypes") or []:
            if sub.get("value") == subtype:
                label = str(sub.get("label") or subtype)
                match = re.search(r"[（(]([^()（）]+)[）)]\s*$", label)
                name = match.group(1).strip() if match else label
                return _ensure_cancer_suffix(name)
    return _ensure_cancer_suffix(subtype)


def _display_file_name(primary_site: str, subtypes: list[str] | None = None) -> str:
    # Spec: the (xxx癌) part prioritizes the subtype. With exactly one
    # subtype use its cancer name; with none or several, use the
    # primary site (each subtype still gets its own worksheet).
    if subtypes and len(subtypes) == 1:
        label = _subtype_cancer_name(primary_site, subtypes[0])
    else:
        label = _ensure_cancer_suffix(_site_label(primary_site) or primary_site)
    return f"存活率個案清單({label}).xlsx"


def _password_for(applicant_email: str) -> str:
    prefix = _text(applicant_email).split("@", 1)[0].strip()
    password = prefix[:6]
    if not password:
        raise ValueError("申請者信箱缺少帳號前綴，無法產生加密密碼。")
    return password


def generate_case_list(
    request_record: dict[str, Any],
    *,
    dataset_path: Path,
    encrypted_output_path: Path,
) -> dict[str, Any]:
    """Build the encrypted case-list workbook for one application.

    Returns a summary with the display file name and per-sheet row counts.
    The encrypted workbook is written to ``encrypted_output_path``.
    """
    primary_site = _text(request_record.get("primary_site"))
    subtypes = [str(item) for item in (request_record.get("primary_subtypes") or []) if str(item).strip()]
    start_year = request_record.get("diagnosis_start_year")
    end_year = request_record.get("diagnosis_end_year")
    ajcc_stages = [str(item) for item in (request_record.get("ajcc_stages") or []) if str(item).strip()]
    other_stages = [str(item) for item in (request_record.get("other_stages") or []) if str(item).strip()]
    include_all_cause = bool(request_record.get("include_all_cause"))
    include_specific_cause = bool(request_record.get("include_specific_cause"))
    include_censored = bool(request_record.get("include_censored"))

    workbook = load_workbook(dataset_path, read_only=True, data_only=True)
    try:
        sheet_name, headers = _find_case_sheet(workbook)
        index = _header_index(headers)
        missing = [field for field in REQUIRED_HEADERS if field.casefold() not in index]
        if missing:
            raise ValueError(f"資料來源缺少必要欄位：{', '.join(missing)}")
        missing_feedback = [field for field in FEEDBACK_COLUMNS if field.casefold() not in index]
        if missing_feedback:
            raise ValueError(f"資料來源缺少回饋清單欄位：{', '.join(missing_feedback)}")
        feedback_indexes = [index[field.casefold()] for field in FEEDBACK_COLUMNS]

        year_col = _col(index, "year")
        pri_site_col = _col(index, "pri_site")
        pri_site2_col = _col(index, "pri_site2")
        fnstage_col = _col(index, "fnstage")
        fnostage_col = _col(index, "fnostage")
        select_col = _col(index, "select_memo")
        status_os_col = _col(index, "Status_OS")
        status_css_col = _col(index, "Status_CSS")

        if subtypes and pri_site2_col is None:
            raise ValueError("此資料來源缺少 pri_site2 欄位，無法依次分類篩選。")
        if include_specific_cause and status_css_col is None:
            raise ValueError("此資料來源未提供 Status_CSS，無法產製特定死因清單。")
        if other_stages and fnostage_col is None:
            raise ValueError("此資料來源缺少 fnostage 欄位，無法以其他分期篩選。")

        subtype_keys = {item.casefold(): item for item in subtypes}
        buckets: "OrderedDict[str, list[tuple]]" = OrderedDict()
        if subtypes:
            for subtype in subtypes:
                buckets.setdefault(_safe_sheet_title(subtype, subtype), [])
        else:
            buckets.setdefault(_safe_sheet_title(primary_site, "個案清單"), [])

        worksheet = workbook[sheet_name]
        rows = worksheet.iter_rows(values_only=True)
        next(rows, None)  # header row

        for row in rows:
            if not row:
                continue
            year = _diagnosis_year(_cell(row, year_col))
            if year is None:
                continue
            if start_year is not None and year < int(start_year):
                continue
            if end_year is not None and year > int(end_year):
                continue
            if _text(_cell(row, pri_site_col)).casefold() != primary_site.casefold():
                continue
            if select_col is not None and not _text(_cell(row, select_col)).startswith("15"):
                continue

            subtype_value = _text(_cell(row, pri_site2_col))
            if subtypes:
                canonical = subtype_keys.get(subtype_value.casefold())
                if canonical is None:
                    continue
                sheet_title = _safe_sheet_title(canonical, canonical)
            else:
                sheet_title = _safe_sheet_title(primary_site, "個案清單")

            if ajcc_stages and not _stage_matches(ajcc_stages, _cell(row, fnstage_col)):
                continue
            if other_stages and not _stage_matches(other_stages, _cell(row, fnostage_col)):
                continue

            status_os = _text(_cell(row, status_os_col)).casefold()
            status_css = _text(_cell(row, status_css_col)).casefold() if status_css_col is not None else ""
            is_death = (include_all_cause and status_os == "death") or (
                include_specific_cause and status_css == "death"
            )
            is_censored = False
            if include_censored:
                if status_os == "censor":
                    is_censored = True
                if include_specific_cause and not include_all_cause and status_css == "censor":
                    is_censored = True
            if not (is_death or is_censored):
                continue

            buckets.setdefault(sheet_title, []).append(
                tuple(_cell(row, position) for position in feedback_indexes)
            )
    finally:
        workbook.close()

    total_rows = sum(len(items) for items in buckets.values())
    if total_rows == 0:
        raise ValueError("依此申請條件未撈到任何個案，請確認資料來源版本或篩選條件。")

    display_name = _display_file_name(primary_site, subtypes)
    password = _password_for(str(request_record.get("applicant_email") or ""))

    encrypted_output_path = Path(encrypted_output_path)
    encrypted_output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="case-list-") as temporary:
        plain_path = Path(temporary) / "plain.xlsx"
        plain = Workbook()
        plain.remove(plain.active)
        for sheet_title, items in buckets.items():
            sheet = plain.create_sheet(title=sheet_title)
            sheet.append(list(FEEDBACK_COLUMNS))
            for row in items:
                sheet.append(list(row))
            sheet.freeze_panes = "A2"
            for column in sheet.columns:
                sheet.column_dimensions[column[0].column_letter].width = 14
        plain.save(plain_path)

        with plain_path.open("rb") as source, encrypted_output_path.open("wb") as target:
            office = msoffcrypto.OfficeFile(source)
            office.encrypt(password, target)

    return {
        "display_name": display_name,
        "total_row_count": total_rows,
        "sheet_row_counts": {title: len(items) for title, items in buckets.items()},
    }
