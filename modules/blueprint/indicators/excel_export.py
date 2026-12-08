from __future__ import annotations

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter



HEADER_FILL = PatternFill("solid", fgColor="E7EDF2")
INDICATOR_HEADER_FILL = PatternFill("solid", fgColor="FFF2CC")
INDICATOR_VALUE_FILL = PatternFill("solid", fgColor="E8F5E9")
HEADER_FONT = Font(name="Microsoft JhengHei", size=10, bold=True, color="172B4D")
BODY_FONT = Font(name="Microsoft JhengHei", size=10, color="172B4D")
VALUE_FONT = Font(name="Microsoft JhengHei", size=10, bold=True, color="147D3F")
THIN_BORDER = Side(style="thin", color="D9E0E7")
SECTION_BORDER = Side(style="medium", color="7F8C8D")


def create_indicators_excel(dataframe: pd.DataFrame, original_column_count: int) -> BytesIO:
    """Create the downloadable indicator-detail workbook."""
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        dataframe.to_excel(writer, sheet_name="監測指標明細", index=False)
        worksheet = writer.book["監測指標明細"]
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions
        worksheet.sheet_view.showGridLines = True
        worksheet.row_dimensions[1].height = 28

        for cell in worksheet[1]:
            cell.fill = INDICATOR_HEADER_FILL if cell.column > original_column_count else HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
            cell.border = Border(
                left=SECTION_BORDER if cell.column == original_column_count + 1 else THIN_BORDER,
                right=THIN_BORDER,
                top=THIN_BORDER,
                bottom=THIN_BORDER,
            )

        for row in worksheet.iter_rows(min_row=2):
            for cell in row:
                cell.font = BODY_FONT
                cell.alignment = Alignment(vertical="center")
                if cell.column > original_column_count:
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                    if cell.value == "V":
                        cell.fill = INDICATOR_VALUE_FILL
                        cell.font = VALUE_FONT
                if cell.column == original_column_count + 1:
                    cell.border = Border(left=SECTION_BORDER)

        for column_index, column_name in enumerate(dataframe.columns, start=1):
            if column_index > original_column_count:
                width = max(14, min(24, len(str(column_name)) + 3))
            else:
                sample_values = dataframe.iloc[:200, column_index - 1].dropna().astype(str)
                longest = max([len(str(column_name)), *(len(value) for value in sample_values)], default=10)
                width = max(10, min(28, longest + 2))
            worksheet.column_dimensions[get_column_letter(column_index)].width = width

        worksheet.print_title_rows = "1:1"
        worksheet.sheet_properties.pageSetUpPr.fitToPage = True
        worksheet.page_setup.fitToWidth = 1
        worksheet.page_setup.fitToHeight = 0
        worksheet.page_layout_view = False

    output.seek(0)
    return output


def create_indicators_download(dataframe, cancers, year_start, year_end, rules_by_cancer=None):
    """Return one cancer-specific workbook, or a ZIP of separate workbooks."""
    from modules.blueprint.indicators.analysis import _year_mask, build_indicators_export_frame
    from modules.blueprint.indicators.catalog import cancer_case_mask, get_cancer_label
    selected = list(dict.fromkeys(str(key) for key in cancers if str(key).strip()))
    if not selected:
        raise ValueError("請至少選擇一個癌別。")
    year_mask, error = _year_mask(dataframe, year_start, year_end)
    if error:
        raise ValueError(error)

    def workbook_for(key):
        cases = dataframe.loc[year_mask & cancer_case_mask(dataframe, key)].copy()
        export_frame = build_indicators_export_frame(
            cases, [key], year_start, year_end,
            cancer_label_getter=get_cancer_label,
            rules_by_cancer=rules_by_cancer,
        )
        return create_indicators_excel(export_frame, len(dataframe.columns))

    if len(selected) == 1:
        key = selected[0]
        return (workbook_for(key),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                f"{get_cancer_label(key)}指標.xlsx")

    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for key in selected:
            archive.writestr(f"{get_cancer_label(key)}指標.xlsx", workbook_for(key).getvalue())
    output.seek(0)
    return output, "application/zip", "癌別指標.zip"
