"""Persisted source workbooks used by survival case requests."""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from openpyxl import load_workbook

from modules.services.db import get_conn


FEEDBACK_HEADERS = (
    "chartno",
    "sex",
    "age",
    "class",
    "didiag",
    "site",
    "hist",
    "behavior",
    "lateral",
    "cstage",
    "pstage",
    "year",
    "pri_site",
    "pri_site2",
    "fnstage",
    "fnostage",
    "death_d",
    "Status_OS",
    "Surv_Months",
)

# ``select_memo`` exists in the raw NHIA workbook, but the already-filtered
# 19-column case-list format intentionally omits it.  Both formats are valid:
# raw workbooks are filtered by select_memo, while filtered lists include all
# rows with a valid diagnosis year.
REQUIRED_HEADERS = FEEDBACK_HEADERS


@dataclass(frozen=True)
class CaseDatasetSummary:
    hospital_id: str
    diagnosis_start_year: int
    diagnosis_end_year: int
    total_row_count: int
    included_row_count: int
    has_status_css: bool
    hospital_name: str = ""


@dataclass(frozen=True)
class SavedCaseDataset:
    dataset_id: str
    version_no: int
    original_file_name: str
    storage_path: str
    file_sha256: str
    summary: CaseDatasetSummary


@dataclass(frozen=True)
class ActiveCaseDataset:
    dataset_id: str
    version_no: int
    hospital_id: str
    diagnosis_start_year: int
    diagnosis_end_year: int
    has_status_css: bool
    storage_path: str
    activated_at: datetime | None = None
    original_file_name: str = ""
    hospital_name: str = ""


@dataclass(frozen=True)
class CaseDatasetVersion:
    dataset_id: str
    version_no: int
    hospital_id: str
    diagnosis_start_year: int
    diagnosis_end_year: int
    total_row_count: int
    included_row_count: int
    has_status_css: bool
    original_file_name: str
    is_active: bool
    created_at: datetime | None = None
    activated_at: datetime | None = None
    hospital_name: str = ""


def _text(value) -> str:
    return str(value or "").strip()


def _diagnosis_year(value) -> int | None:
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


def _header_map(headers: tuple[str, ...]) -> dict[str, str]:
    return {name.casefold(): name for name in headers if name}


def _find_case_sheet(workbook) -> tuple[str, tuple[str, ...]]:
    """Pick the worksheet that looks like a case list (contains required columns)."""
    best: tuple[int, str, tuple[str, ...]] | None = None
    for name in workbook.sheetnames:
        ws = workbook[name]
        rows = ws.iter_rows(values_only=True)
        headers = tuple(_text(value) for value in next(rows, ()))
        lookup = _header_map(headers)
        score = sum(1 for field in REQUIRED_HEADERS if field.casefold() in lookup)
        if score == 0:
            continue
        if best is None or score > best[0]:
            best = (score, name, headers)
        if score == len(REQUIRED_HEADERS):
            return name, headers
    if best is not None:
        return best[1], best[2]
    ws = workbook.active
    rows = ws.iter_rows(values_only=True)
    headers = tuple(_text(value) for value in next(rows, ()))
    return ws.title, headers


def inspect_case_dataset(path: Path) -> CaseDatasetSummary:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_name, headers = _find_case_sheet(workbook)
        ws = workbook[sheet_name]
        rows = ws.iter_rows(values_only=True)
        next(rows, None)  # skip header row
        header_lookup = _header_map(headers)
        missing = [field for field in REQUIRED_HEADERS if field.casefold() not in header_lookup]
        if missing:
            raise ValueError(
                f"找不到個案清單格式（工作表「{sheet_name}」缺少必要欄位：{', '.join(missing)}）"
            )

        def idx(name: str) -> int | None:
            actual = header_lookup.get(name.casefold())
            return headers.index(actual) if actual is not None else None

        year_col = idx("year")
        hospid_col = idx("hospid")
        hospital_name_col = idx("hp_name")
        select_col = idx("select_memo")
        hospitals: set[str] = set()
        hospital_names: set[str] = set()
        years: list[int] = []
        total_rows = 0
        included_rows = 0

        for row in rows:
            if not row:
                continue
            hospital_id = (
                _text(row[hospid_col]) if hospid_col is not None and hospid_col < len(row) else ""
            )
            if hospital_id:
                hospitals.add(hospital_id)
            hospital_name = (
                _text(row[hospital_name_col])
                if hospital_name_col is not None and hospital_name_col < len(row)
                else ""
            )
            if hospital_name:
                hospital_names.add(hospital_name)
            year = _diagnosis_year(row[year_col] if year_col is not None and year_col < len(row) else None)
            if year is None:
                continue
            years.append(year)
            total_rows += 1
            memo = _text(row[select_col]) if select_col is not None and select_col < len(row) else ""
            # Raw NHIA workbooks use select_memo to mark included cases.  A
            # complete 19-column workbook without that source-only field is
            # already a filtered case list, so every valid row is included.
            if select_col is None or memo.startswith("15"):
                included_rows += 1

        if len(hospitals) > 1:
            raise ValueError("一份個案清單只能包含同一院區，請分開上傳。")
        if len(hospital_names) > 1:
            raise ValueError("一份個案清單只能包含同一院區名稱，請分開上傳。")
        if not years:
            raise ValueError("工作表找不到有效的診斷年度資料。")

        return CaseDatasetSummary(
            hospital_id=next(iter(hospitals), ""),
            diagnosis_start_year=min(years),
            diagnosis_end_year=max(years),
            total_row_count=total_rows,
            included_row_count=included_rows,
            has_status_css=idx("Status_CSS") is not None,
            hospital_name=next(iter(hospital_names), ""),
        )
    finally:
        workbook.close()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def save_case_dataset(
    upload,
    *,
    uploaded_by: str,
    storage_root: Path,
    connection_factory=get_conn,
) -> SavedCaseDataset:
    original_name = os.path.basename(str(upload.filename or "").strip())
    if not original_name or Path(original_name).suffix.lower() != ".xlsx":
        raise ValueError("請選擇 .xlsx 個案清單。")

    storage_root = Path(storage_root)
    pending_root = storage_root / ".pending"
    pending_root.mkdir(parents=True, exist_ok=True)
    dataset_id = str(uuid4())
    pending_path = pending_root / f"{dataset_id}.xlsx"
    final_path = storage_root / f"{dataset_id}.xlsx"
    connection = None
    moved = False

    try:
        upload.save(pending_path)
        summary = inspect_case_dataset(pending_path)
        file_sha256 = _sha256(pending_path)
        connection = connection_factory()
        cursor = connection.cursor()
        cursor.execute(
            "SELECT TOP (1) [DatasetID] FROM [dbo].[SurvivalCaseDatasets] "
            "WHERE [FileSha256] = ?",
            (file_sha256,),
        )
        if cursor.fetchone():
            raise ValueError("此個案清單已建立為資料來源版本。")

        cursor.execute(
            "SELECT ISNULL(MAX([VersionNo]), 0) FROM [dbo].[SurvivalCaseDatasets] "
            "WITH (UPDLOCK, HOLDLOCK)"
        )
        version_no = int(cursor.fetchone()[0]) + 1
        storage_root.mkdir(parents=True, exist_ok=True)
        pending_path.replace(final_path)
        moved = True

        cursor.execute(
            "UPDATE [dbo].[SurvivalCaseDatasets] SET [IsActive] = 0 "
            "WHERE [IsActive] = 1"
        )
        cursor.execute(
            "INSERT INTO [dbo].[SurvivalCaseDatasets] "
            "([DatasetID], [VersionNo], [HospitalID], [HospitalName], [OriginalFileName], [StoragePath], "
            "[FileSha256], [DiagnosisStartYear], [DiagnosisEndYear], [TotalRowCount], "
            "[IncludedRowCount], [HasStatusCSS], [IsActive], [UploadedBy], [CreatedAt], [ActivatedAt]) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, SYSDATETIME(), SYSDATETIME())",
            (
                dataset_id,
                version_no,
                summary.hospital_id,
                summary.hospital_name,
                original_name,
                final_path.name,
                file_sha256,
                summary.diagnosis_start_year,
                summary.diagnosis_end_year,
                summary.total_row_count,
                summary.included_row_count,
                summary.has_status_css,
                uploaded_by,
            ),
        )
        connection.commit()
        return SavedCaseDataset(
            dataset_id=dataset_id,
            version_no=version_no,
            original_file_name=original_name,
            storage_path=final_path.name,
            file_sha256=file_sha256,
            summary=summary,
        )
    except Exception:
        if connection is not None:
            connection.rollback()
        if moved:
            final_path.unlink(missing_ok=True)
        pending_path.unlink(missing_ok=True)
        raise
    finally:
        if connection is not None:
            connection.close()


def load_active_case_dataset(*, connection_factory=get_conn) -> ActiveCaseDataset | None:
    connection = connection_factory()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT TOP (1) [DatasetID], [VersionNo], [HospitalID], [HospitalName], "
            "[DiagnosisStartYear], [DiagnosisEndYear], [HasStatusCSS], [StoragePath], [ActivatedAt], [OriginalFileName] "
            "FROM [dbo].[SurvivalCaseDatasets] WHERE [IsActive] = 1 "
            "ORDER BY [VersionNo] DESC"
        )
        row = cursor.fetchone()
        if not row:
            return None
        return ActiveCaseDataset(
            dataset_id=str(row[0]),
            version_no=int(row[1]),
            hospital_id=str(row[2]),
            diagnosis_start_year=int(row[4]),
            diagnosis_end_year=int(row[5]),
            has_status_css=bool(row[6]),
            storage_path=str(row[7]),
            activated_at=row[8],
            original_file_name=str(row[9] or "") if len(row) > 9 else "",
            hospital_name=str(row[3] or ""),
        )
    finally:
        connection.close()


def load_case_dataset(
    dataset_id: str,
    *,
    connection_factory=get_conn,
) -> ActiveCaseDataset | None:
    """Load one persisted dataset version regardless of its active state."""
    dataset_id = str(dataset_id or "").strip()
    if not dataset_id:
        return None
    connection = connection_factory()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT [DatasetID], [VersionNo], [HospitalID], [HospitalName], "
            "[DiagnosisStartYear], [DiagnosisEndYear], [HasStatusCSS], [StoragePath], [ActivatedAt], [OriginalFileName] "
            "FROM [dbo].[SurvivalCaseDatasets] WHERE [DatasetID] = ?",
            (dataset_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return ActiveCaseDataset(
            dataset_id=str(row[0]),
            version_no=int(row[1]),
            hospital_id=str(row[2] or ""),
            diagnosis_start_year=int(row[4]),
            diagnosis_end_year=int(row[5]),
            has_status_css=bool(row[6]),
            storage_path=str(row[7]),
            activated_at=row[8],
            original_file_name=str(row[9] or "") if len(row) > 9 else "",
            hospital_name=str(row[3] or ""),
        )
    finally:
        connection.close()


def list_case_datasets(*, connection_factory=get_conn, limit: int = 20) -> list[CaseDatasetVersion]:
    connection = connection_factory()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT TOP (?) [DatasetID], [VersionNo], [HospitalID], [HospitalName], "
            "[DiagnosisStartYear], [DiagnosisEndYear], [TotalRowCount], [IncludedRowCount], "
            "[HasStatusCSS], [OriginalFileName], [IsActive], [CreatedAt], [ActivatedAt] "
            "FROM [dbo].[SurvivalCaseDatasets] ORDER BY [VersionNo] DESC",
            (max(1, int(limit)),),
        )
        items: list[CaseDatasetVersion] = []
        for row in cursor.fetchall():
            items.append(CaseDatasetVersion(
                dataset_id=str(row[0]),
                version_no=int(row[1]),
                hospital_id=str(row[2] or ""),
                diagnosis_start_year=int(row[4]),
                diagnosis_end_year=int(row[5]),
                total_row_count=int(row[6] or 0),
                included_row_count=int(row[7] or 0),
                has_status_css=bool(row[8]),
                original_file_name=str(row[9] or ""),
                is_active=bool(row[10]),
                created_at=row[11],
                activated_at=row[12],
                hospital_name=str(row[3] or ""),
            ))
        return items
    finally:
        connection.close()


def activate_case_dataset(dataset_id: str, *, connection_factory=get_conn) -> CaseDatasetVersion:
    dataset_id = str(dataset_id or "").strip()
    if not dataset_id:
        raise ValueError("請選擇要使用的資料來源版本。")
    connection = connection_factory()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT [DatasetID], [VersionNo], [HospitalID], [HospitalName], [DiagnosisStartYear], [DiagnosisEndYear], "
            "[TotalRowCount], [IncludedRowCount], [HasStatusCSS], [OriginalFileName], [IsActive], [CreatedAt], [ActivatedAt] "
            "FROM [dbo].[SurvivalCaseDatasets] WHERE [DatasetID] = ?",
            (dataset_id,),
        )
        row = cursor.fetchone()
        if not row:
            raise ValueError("找不到指定的資料來源版本。")
        cursor.execute("UPDATE [dbo].[SurvivalCaseDatasets] SET [IsActive] = 0 WHERE [IsActive] = 1 AND [DatasetID] <> ?", (dataset_id,))
        cursor.execute(
            "UPDATE [dbo].[SurvivalCaseDatasets] SET [IsActive] = 1, [ActivatedAt] = SYSDATETIME() WHERE [DatasetID] = ?",
            (dataset_id,),
        )
        connection.commit()
        return CaseDatasetVersion(
            dataset_id=str(row[0]),
            version_no=int(row[1]),
            hospital_id=str(row[2] or ""),
            diagnosis_start_year=int(row[4]),
            diagnosis_end_year=int(row[5]),
            total_row_count=int(row[6] or 0),
            included_row_count=int(row[7] or 0),
            has_status_css=bool(row[8]),
            original_file_name=str(row[9] or ""),
            is_active=True,
            created_at=row[11],
            activated_at=row[12],
            hospital_name=str(row[3] or ""),
        )
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def delete_case_dataset(dataset_id: str, *, connection_factory=get_conn) -> dict:
    """Delete an unused dataset version and return its storage info.

    Only non-active versions that no case request references may be
    deleted, so generated/feedback history stays traceable.
    """
    dataset_id = str(dataset_id or "").strip()
    if not dataset_id:
        raise ValueError("請選擇要刪除的資料來源版本。")
    connection = connection_factory()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT [OriginalFileName], [StoragePath], [IsActive] "
            "FROM [dbo].[SurvivalCaseDatasets] WHERE [DatasetID] = ?",
            (dataset_id,),
        )
        row = cursor.fetchone()
        if not row:
            raise ValueError("找不到指定的資料來源版本。")
        if row[2]:
            raise ValueError("使用中的資料來源版本不可刪除，請先切換至其他版本。")
        cursor.execute(
            "SELECT COUNT(*) FROM [dbo].[SurvivalCaseRequests] WHERE [DatasetID] = ?",
            (dataset_id,),
        )
        referenced = int(cursor.fetchone()[0])
        if referenced:
            raise ValueError("此資料來源版本已被申請紀錄引用，無法刪除。")
        cursor.execute(
            "DELETE FROM [dbo].[SurvivalCaseDatasets] WHERE [DatasetID] = ? AND [IsActive] = 0",
            (dataset_id,),
        )
        if cursor.rowcount != 1:
            raise ValueError("此資料來源版本已不存在或無法刪除。")
        connection.commit()
        return {
            "dataset_id": dataset_id,
            "original_file_name": str(row[0] or ""),
            "storage_path": str(row[1] or ""),
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


_SITE_DATA_CACHE: dict[tuple[str, int, int], dict[str, dict]] = {}


def _natural_stage_key(value: str):
    key = []
    for part in re.split(r"(\d+)", value):
        if part.isdigit():
            key.append((0, int(part), ""))
        elif part:
            key.append((1, 0, part.upper()))
    return key


def _stage_text(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def case_dataset_site_data(path) -> dict[str, dict]:
    """Per-primary-site diagnosis years and distinct stage values.

    Returns ``{pri_site: {"start_year", "end_year", "fnstage_values",
    "fnostage_values", "pri_site2_values"}}`` computed from the workbook at ``path`` and
    cached by file identity (resolved path, mtime, size).
    ``fnostage_values`` keeps only meaningful values plus ``999`` when
    present, so callers can tell whether other staging applies.
    """
    path = Path(path)
    stat = path.stat()
    cache_key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    cached = _SITE_DATA_CACHE.get(cache_key)
    if cached is not None:
        return cached

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_name, headers = _find_case_sheet(workbook)
        lookup: dict[str, int] = {}
        for position, name in enumerate(headers):
            key = name.casefold()
            if key and key not in lookup:
                lookup[key] = position

        def idx(name: str) -> int | None:
            return lookup.get(name.casefold())

        year_col = idx("year")
        site_col = idx("pri_site")
        pri_site2_col = idx("pri_site2")
        fnstage_col = idx("fnstage")
        fnostage_col = idx("fnostage")
        select_col = idx("select_memo")

        raw: dict[str, dict] = {}
        worksheet = workbook[sheet_name]
        rows = worksheet.iter_rows(values_only=True)
        next(rows, None)
        for row in rows:
            if not row:
                continue
            if (
                select_col is not None
                and select_col < len(row)
                and not _text(row[select_col]).startswith("15")
            ):
                continue
            site = _text(row[site_col]) if site_col is not None and site_col < len(row) else ""
            if not site:
                continue
            entry = raw.setdefault(
                site,
                {"start_year": None, "end_year": None, "fnstage": {}, "fnostage": {}, "pri_site2": {}},
            )
            year = _diagnosis_year(row[year_col]) if year_col is not None and year_col < len(row) else None
            if year is not None:
                entry["start_year"] = year if entry["start_year"] is None else min(entry["start_year"], year)
                entry["end_year"] = year if entry["end_year"] is None else max(entry["end_year"], year)
            if fnstage_col is not None and fnstage_col < len(row):
                value = _stage_text(row[fnstage_col])
                if value:
                    entry["fnstage"].setdefault(value.upper(), value)
            if fnostage_col is not None and fnostage_col < len(row):
                value = _stage_text(row[fnostage_col])
                if value:
                    entry["fnostage"].setdefault(value.upper(), value)
            if pri_site2_col is not None and pri_site2_col < len(row):
                value = _text(row[pri_site2_col])
                if value:
                    entry["pri_site2"].setdefault(value.casefold(), value)
    finally:
        workbook.close()

    result: dict[str, dict] = {}
    for site, entry in raw.items():
        fnstage_values = sorted(entry["fnstage"].values(), key=_natural_stage_key)
        fnostage_all = sorted(entry["fnostage"].values(), key=_natural_stage_key)
        fnostage_values = [v for v in fnostage_all if v.upper() != "999"]
        if any(v.upper() == "999" for v in fnostage_all):
            fnostage_values.append("999")
        result[site] = {
            "start_year": entry["start_year"],
            "end_year": entry["end_year"],
            "fnstage_values": fnstage_values,
            "fnostage_values": fnostage_values,
            "pri_site2_values": sorted(entry["pri_site2"].values(), key=_natural_stage_key),
        }
    _SITE_DATA_CACHE[cache_key] = result
    return result
