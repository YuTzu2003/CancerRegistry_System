"""Persistence for survival case requests."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from modules.services.db import get_conn


STATUS_LABELS = {
    "DRAFT": "草稿",
    "SUBMITTED": "已送出",
    "PROCESSING": "處理中",
    "READY": "待回饋",
    "COMPLETED": "已回饋",
    "RETURNED": "退件",
}


def display_request_number(value: Any) -> str:
    """Return the user-facing daily sequence without changing the stored key."""
    text = _clean_text(value)
    match = re.fullmatch(r"\d{3}(?:\d{4})?-(\d+)", text)
    return str(int(match.group(1))) if match else text


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _parse_date(value: Any, field_name: str, *, required: bool = False) -> date | None:
    text = _clean_text(value)
    if not text:
        if required:
            raise ValueError(f"請填寫{field_name}。")
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field_name}格式不正確。") from exc


def _parse_year(value: Any, field_name: str) -> int:
    text = _clean_text(value)
    if not text.isdigit():
        raise ValueError(f"請選擇{field_name}。")
    year = int(text)
    if year < 1 or year > 999:
        raise ValueError(f"{field_name}不正確。")
    return year


def _parse_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        text = _clean_text(item)
        if text and text not in items:
            items.append(text)
    return items


def _roc_year(value: date) -> int:
    # application_date is Gregorian date; request number uses ROC year.
    return value.year - 1911


def _json_dump(items: list[str]) -> str | None:
    return json.dumps(items, ensure_ascii=False) if items else None


def _json_load(value: Any) -> list[str]:
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except Exception:
        return []
    return _parse_str_list(parsed) if isinstance(parsed, list) else []



def _row_to_history(row) -> dict[str, Any]:
    # columns in order defined by query below; list queries append
    # (latest SOURCE file id, display name, created at) after the first 20.
    (
        request_id, request_no, applicant_name, applicant_email,
        application_date, meeting_date, primary_site, primary_subtypes_json,
        diagnosis_start_year, diagnosis_end_year, ajcc_stages_json, other_stages_json,
        include_all_cause, include_specific_cause, include_censored,
        status, submitted_at, feedback_at, created_at, dataset_id,
    ) = row[:20]
    latest_file_id = row[20] if len(row) > 20 else None
    latest_file_name = row[21] if len(row) > 21 else None
    latest_file_at = row[22] if len(row) > 22 else None
    feedback_file_id = row[23] if len(row) > 23 else None
    feedback_file_name = row[24] if len(row) > 24 else None
    feedback_file_at = row[25] if len(row) > 25 else None
    status = _clean_text(status) or "SUBMITTED"
    def fmt_date(v):
        if isinstance(v, datetime):
            return v.date().isoformat()
        if isinstance(v, date):
            return v.isoformat()
        return ""
    def fmt_dt(v):
        if isinstance(v, datetime):
            return v.strftime("%Y-%m-%d %H:%M")
        if isinstance(v, date):
            return v.isoformat()
        return ""
    return {
        "request_id": str(request_id),
        "request_no": request_no or "",
        "request_no_display": display_request_number(request_no),
        "applicant_name": applicant_name or "",
        "applicant_email": applicant_email or "",
        "application_date": fmt_date(application_date),
        "meeting_date": fmt_date(meeting_date),
        "primary_site": primary_site or "",
        "primary_subtypes": _json_load(primary_subtypes_json),
        "diagnosis_start_year": int(diagnosis_start_year) if diagnosis_start_year is not None else None,
        "diagnosis_end_year": int(diagnosis_end_year) if diagnosis_end_year is not None else None,
        "ajcc_stages": _json_load(ajcc_stages_json),
        "other_stages": _json_load(other_stages_json),
        "include_all_cause": bool(include_all_cause),
        "include_specific_cause": bool(include_specific_cause),
        "include_censored": bool(include_censored),
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "submitted_at": fmt_dt(submitted_at),
        "feedback_at": fmt_dt(feedback_at),
        "created_at": fmt_dt(created_at),
        "dataset_id": str(dataset_id) if dataset_id else "",
        "latest_file_id": str(latest_file_id) if latest_file_id else None,
        "latest_file_name": latest_file_name or "",
        "latest_file_at": fmt_dt(latest_file_at),
        "feedback_file_id": str(feedback_file_id) if feedback_file_id else None,
        "feedback_file_name": feedback_file_name or "",
        "feedback_file_at": fmt_dt(feedback_file_at),
    }


def create_case_request(
    payload: dict[str, Any],
    *,
    applicant_user_id: str,
    applicant_name: str,
    dataset_id: str,
    default_email: str = "",
    connection_factory=get_conn,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("申請資料格式不正確。")

    email = _clean_text(payload.get("applicant_email")) or _clean_text(default_email)
    if not email or "@" not in email:
        raise ValueError("請填寫正確的申請人電子信箱。")

    application_date = _parse_date(payload.get("application_date"), "填單日期", required=True)
    meeting_date = _parse_date(payload.get("meeting_date"), "團隊會議日期", required=False)
    primary_site = _clean_text(payload.get("primary_site"))
    if not primary_site:
        raise ValueError("請選擇原發部位。")

    primary_subtypes = _parse_str_list(payload.get("primary_subtypes"))
    diagnosis_start_year = _parse_year(payload.get("diagnosis_start_year"), "診斷起始年度")
    diagnosis_end_year = _parse_year(payload.get("diagnosis_end_year"), "診斷結束年度")
    if diagnosis_start_year > diagnosis_end_year:
        raise ValueError("診斷起始年度不可大於結束年度。")

    stage_type = _clean_text(payload.get("stage_type")) or "ajcc"
    if stage_type not in {"ajcc", "other"}:
        raise ValueError("分期類型不正確。")
    ajcc_stages = _parse_str_list(payload.get("ajcc_stages"))
    other_stages = _parse_str_list(payload.get("other_stages"))
    if stage_type == "ajcc":
        if not ajcc_stages:
            raise ValueError("請至少選擇一個 AJCC 分期。")
        other_stages = []
    else:
        if not other_stages:
            raise ValueError("請至少選擇一個其他分期。")
        ajcc_stages = []

    include_all_cause = bool(payload.get("include_all_cause"))
    include_specific_cause = bool(payload.get("include_specific_cause"))
    include_censored = bool(payload.get("include_censored"))
    if not (include_all_cause or include_specific_cause):
        raise ValueError("請至少選擇一種死亡原因定義。")

    applicant_name = _clean_text(applicant_name) or _clean_text(payload.get("applicant_name")) or "申請人"
    applicant_user_id = _clean_text(applicant_user_id)
    if not applicant_user_id:
        raise ValueError("找不到登入者資訊，請重新登入後再試。")
    dataset_id = _clean_text(dataset_id)
    if not dataset_id:
        raise ValueError("尚未設定申請資料來源，請先上傳並設為使用中。")

    roc_year = _roc_year(application_date)
    prefix = (
        f"{roc_year:03d}{application_date.month:02d}{application_date.day:02d}-"
        if roc_year >= 0
        else f"{application_date:%Y%m%d}-"
    )

    conn = connection_factory()
    try:
        cur = conn.cursor()
        # Lock rows for the same application date to generate the next daily
        # sequence safely. Historical request numbers are never recalculated.
        cur.execute(
            """
            SELECT TOP (1) [RequestNo]
            FROM [dbo].[SurvivalCaseRequests] WITH (UPDLOCK, HOLDLOCK)
            WHERE [RequestNo] LIKE ?
            ORDER BY [RequestNo] DESC
            """,
            (prefix + "%",),
        )
        row = cur.fetchone()
        next_no = 1
        if row and row[0]:
            try:
                next_no = int(str(row[0]).split("-")[-1]) + 1
            except Exception:
                next_no = 1
        request_no = f"{prefix}{next_no:02d}"

        cur.execute(
            """
            INSERT INTO [dbo].[SurvivalCaseRequests] (
                [RequestNo], [ApplicantUserID], [DatasetID], [ApplicantName], [ApplicantEmail],
                [ApplicationDate], [MeetingDate], [PrimarySite], [PrimarySubtypesJson],
                [DiagnosisStartYear], [DiagnosisEndYear], [AjccStagesJson], [OtherStagesJson],
                [IncludeAllCause], [IncludeSpecificCause], [IncludeCensored],
                [Status], [SubmittedAt], [CreatedAt], [UpdatedAt]
            )
            OUTPUT INSERTED.[RequestID], INSERTED.[RequestNo], INSERTED.[ApplicantName], INSERTED.[ApplicantEmail],
                   INSERTED.[ApplicationDate], INSERTED.[MeetingDate], INSERTED.[PrimarySite], INSERTED.[PrimarySubtypesJson],
                   INSERTED.[DiagnosisStartYear], INSERTED.[DiagnosisEndYear], INSERTED.[AjccStagesJson], INSERTED.[OtherStagesJson],
                   INSERTED.[IncludeAllCause], INSERTED.[IncludeSpecificCause], INSERTED.[IncludeCensored],
                   INSERTED.[Status], INSERTED.[SubmittedAt], INSERTED.[FeedbackAt], INSERTED.[CreatedAt],
                   INSERTED.[DatasetID]
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, N'SUBMITTED', SYSDATETIME(), SYSDATETIME(), SYSDATETIME())
            """,
            (
                request_no,
                applicant_user_id,
                dataset_id,
                applicant_name,
                email,
                application_date,
                meeting_date,
                primary_site,
                _json_dump(primary_subtypes),
                diagnosis_start_year,
                diagnosis_end_year,
                _json_dump(ajcc_stages),
                _json_dump(other_stages),
                1 if include_all_cause else 0,
                1 if include_specific_cause else 0,
                1 if include_censored else 0,
            ),
        )
        created = cur.fetchone()
        conn.commit()
        return _row_to_history(created)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_case_requests(*, applicant_user_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        cur = conn.cursor()
        # Placeholders appear in SQL text order: TOP (?) first, then the
        # optional applicant filter, so parameters must follow that order.
        params: list[Any] = [max(1, min(int(limit), 500))]
        where = ""
        if applicant_user_id:
            where = "WHERE r.[ApplicantUserID] = ?"
            params.append(applicant_user_id)
        cur.execute(
            f"""
            SELECT TOP (?)
                r.[RequestID], r.[RequestNo], r.[ApplicantName], r.[ApplicantEmail],
                r.[ApplicationDate], r.[MeetingDate], r.[PrimarySite], r.[PrimarySubtypesJson],
                r.[DiagnosisStartYear], r.[DiagnosisEndYear], r.[AjccStagesJson], r.[OtherStagesJson],
                r.[IncludeAllCause], r.[IncludeSpecificCause], r.[IncludeCensored],
                r.[Status], r.[SubmittedAt], r.[FeedbackAt], r.[CreatedAt], r.[DatasetID],
                f.[FileID], f.[DisplayName], f.[CreatedAt],
                fb.[FileID], fb.[DisplayName], fb.[CreatedAt]
            FROM [dbo].[SurvivalCaseRequests] AS r
            OUTER APPLY (
                SELECT TOP (1) [FileID], [DisplayName], [CreatedAt]
                FROM [dbo].[SurvivalCaseFiles]
                WHERE [RequestID] = r.[RequestID] AND [FileKind] = N'SOURCE'
                ORDER BY [CreatedAt] DESC
            ) AS f
            OUTER APPLY (
                SELECT TOP (1) [FileID], [DisplayName], [CreatedAt]
                FROM [dbo].[SurvivalCaseFiles]
                WHERE [RequestID] = r.[RequestID] AND [FileKind] = N'FEEDBACK'
                ORDER BY [CreatedAt] DESC
            ) AS fb
            {where}
            ORDER BY r.[ApplicationDate] DESC, r.[RequestNo] DESC, r.[CreatedAt] DESC
            """,
            params,
        )
        rows = cur.fetchall() or []
        return [_row_to_history(row) for row in rows]
    finally:
        conn.close()


_REQUEST_SELECT = """
    SELECT
        [RequestID], [RequestNo], [ApplicantName], [ApplicantEmail],
        [ApplicationDate], [MeetingDate], [PrimarySite], [PrimarySubtypesJson],
        [DiagnosisStartYear], [DiagnosisEndYear], [AjccStagesJson], [OtherStagesJson],
        [IncludeAllCause], [IncludeSpecificCause], [IncludeCensored],
        [Status], [SubmittedAt], [FeedbackAt], [CreatedAt], [DatasetID], [ApplicantUserID]
    FROM [dbo].[SurvivalCaseRequests]
"""


def get_case_request(request_id: str) -> dict[str, Any] | None:
    request_id = _clean_text(request_id)
    if not request_id:
        return None
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            _REQUEST_SELECT + "WHERE [RequestID] = ?",
            (request_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        data = _row_to_history(row[:20])
        data["applicant_user_id"] = str(row[20]) if len(row) > 20 and row[20] else ""
        return data
    finally:
        conn.close()


def claim_case_request_processing(
    request_id: str,
    *,
    allowed_statuses: tuple[str, ...],
    handler_user_id: str,
    connection_factory=get_conn,
) -> str | None:
    """Atomically claim a request and return its previous status.

    Returning ``None`` means another worker already changed the request, so the
    caller must not generate or deliver the file again.
    """
    request_id = _clean_text(request_id)
    handler_user_id = _clean_text(handler_user_id)
    statuses = tuple(
        status
        for status in dict.fromkeys(_clean_text(value).upper() for value in allowed_statuses)
        if status in STATUS_LABELS and status != "PROCESSING"
    )
    if not request_id or not handler_user_id or not statuses:
        return None

    placeholders = ", ".join("?" for _ in statuses)
    conn = connection_factory()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""
            UPDATE [dbo].[SurvivalCaseRequests] WITH (UPDLOCK, ROWLOCK)
            SET [Status] = N'PROCESSING', [HandlerUserID] = ?,
                [UpdatedAt] = SYSDATETIME()
            OUTPUT DELETED.[Status]
            WHERE [RequestID] = ? AND [Status] IN ({placeholders})
            """,
            (handler_user_id, request_id, *statuses),
        )
        row = cur.fetchone()
        conn.commit()
        return _clean_text(row[0]).upper() if row and row[0] else None
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def restore_case_request_status(
    request_id: str,
    previous_status: str,
    *,
    handler_user_id: str,
    connection_factory=get_conn,
) -> bool:
    """Restore a claimed request after processing fails before completion."""
    request_id = _clean_text(request_id)
    handler_user_id = _clean_text(handler_user_id)
    previous_status = _clean_text(previous_status).upper()
    if (
        not request_id
        or not handler_user_id
        or previous_status not in STATUS_LABELS
        or previous_status == "PROCESSING"
    ):
        return False

    conn = connection_factory()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE [dbo].[SurvivalCaseRequests]
            SET [Status] = ?, [UpdatedAt] = SYSDATETIME()
            WHERE [RequestID] = ? AND [Status] = N'PROCESSING'
              AND [HandlerUserID] = ?
            """,
            (previous_status, request_id, handler_user_id),
        )
        changed = cur.rowcount == 1
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def recover_stale_case_request_processing(
    request_id: str,
    *,
    stale_after_minutes: int = 30,
    connection_factory=get_conn,
) -> str | None:
    """Recover a request stuck in PROCESSING for too long.

    If processing was interrupted (process stopped, mail sent but the
    feedback record failed, ...), the request would otherwise stay in
    PROCESSING forever.  A stale claim is rolled back to READY when a
    generated SOURCE file already exists, otherwise to SUBMITTED, and
    the restored status is returned.  Returns ``None`` when the request
    is not (or not yet) stale PROCESSING.
    """
    request_id = _clean_text(request_id)
    if not request_id:
        return None
    minutes = max(1, int(stale_after_minutes))
    conn = connection_factory()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE [dbo].[SurvivalCaseRequests] WITH (UPDLOCK, ROWLOCK)
            SET [Status] = CASE
                    WHEN EXISTS (
                        SELECT 1 FROM [dbo].[SurvivalCaseFiles]
                        WHERE [RequestID] = ? AND [FileKind] = N'SOURCE'
                    ) THEN N'READY'
                    ELSE N'SUBMITTED'
                END,
                [UpdatedAt] = SYSDATETIME()
            OUTPUT INSERTED.[Status]
            WHERE [RequestID] = ? AND [Status] = N'PROCESSING'
              AND [UpdatedAt] < DATEADD(minute, -?, SYSDATETIME())
            """,
            (request_id, request_id, minutes),
        )
        row = cur.fetchone()
        conn.commit()
        return _clean_text(row[0]).upper() if row and row[0] else None
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def record_generated_case_file(
    *,
    request_id: str,
    display_name: str,
    storage_path: str,
    created_by_user_id: str,
) -> dict[str, Any]:
    created_by_user_id = _clean_text(created_by_user_id)
    if not created_by_user_id:
        raise ValueError("找不到登入者資訊，請重新登入後再試。")
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO [dbo].[SurvivalCaseFiles] (
                [RequestID], [FileKind], [DisplayName], [StoragePath], [CreatedByUserID]
            )
            OUTPUT INSERTED.[FileID], INSERTED.[DisplayName], INSERTED.[CreatedAt]
            VALUES (?, N'SOURCE', ?, ?, ?)
            """,
            (request_id, display_name, storage_path, created_by_user_id),
        )
        file_row = cur.fetchone()
        cur.execute(
            """
            UPDATE [dbo].[SurvivalCaseRequests]
            SET [Status] = N'READY', [HandlerUserID] = ?, [UpdatedAt] = SYSDATETIME()
            WHERE [RequestID] = ? AND [Status] = N'PROCESSING'
            """,
            (created_by_user_id, request_id),
        )
        if cur.rowcount != 1:
            raise RuntimeError("申請狀態已變更，無法完成個案清單紀錄。")
        conn.commit()
        created_at = file_row[2] if file_row else None
        return {
            "file_id": str(file_row[0]) if file_row and file_row[0] else "",
            "display_name": (file_row[1] if file_row else display_name) or display_name,
            "created_at": created_at.isoformat(sep=" ") if hasattr(created_at, "isoformat") else "",
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _file_row_to_dict(row) -> dict[str, Any]:
    created_at = row[5]
    return {
        "file_id": str(row[0]),
        "request_id": str(row[1]),
        "file_kind": row[2] or "",
        "display_name": row[3] or "",
        "storage_path": row[4] or "",
        "created_at": created_at.isoformat(sep=" ") if hasattr(created_at, "isoformat") else "",
        "applicant_user_id": str(row[6]) if row[6] else "",
    }


def get_case_file(file_id: str) -> dict[str, Any] | None:
    file_id = _clean_text(file_id)
    if not file_id:
        return None
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT f.[FileID], f.[RequestID], f.[FileKind], f.[DisplayName],
                   f.[StoragePath], f.[CreatedAt], r.[ApplicantUserID]
            FROM [dbo].[SurvivalCaseFiles] AS f
            INNER JOIN [dbo].[SurvivalCaseRequests] AS r ON r.[RequestID] = f.[RequestID]
            WHERE f.[FileID] = ?
            """,
            (file_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return _file_row_to_dict(row)
    finally:
        conn.close()


def get_latest_case_file(
    request_id: str,
    file_kind: str,
    *,
    connection_factory=get_conn,
) -> dict[str, Any] | None:
    request_id = _clean_text(request_id)
    file_kind = _clean_text(file_kind).upper()
    if not request_id or file_kind not in {"SOURCE", "FEEDBACK"}:
        return None
    conn = connection_factory()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT TOP (1) f.[FileID], f.[RequestID], f.[FileKind], f.[DisplayName],
                   f.[StoragePath], f.[CreatedAt], r.[ApplicantUserID]
            FROM [dbo].[SurvivalCaseFiles] AS f
            INNER JOIN [dbo].[SurvivalCaseRequests] AS r ON r.[RequestID] = f.[RequestID]
            WHERE f.[RequestID] = ? AND f.[FileKind] = ?
            ORDER BY f.[CreatedAt] DESC
            """,
            (request_id, file_kind),
        )
        row = cur.fetchone()
        return _file_row_to_dict(row) if row else None
    finally:
        conn.close()


def record_case_feedback(
    *,
    request_id: str,
    display_name: str,
    storage_path: str,
    created_by_user_id: str,
) -> dict[str, Any]:
    """Record the FEEDBACK file and mark the request COMPLETED."""
    created_by_user_id = _clean_text(created_by_user_id)
    if not created_by_user_id:
        raise ValueError("找不到登入者資訊，請重新登入後再試。")
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO [dbo].[SurvivalCaseFiles] (
                [RequestID], [FileKind], [DisplayName], [StoragePath], [CreatedByUserID], [DeliveredAt]
            )
            OUTPUT INSERTED.[FileID], INSERTED.[DisplayName], INSERTED.[CreatedAt], INSERTED.[DeliveredAt]
            VALUES (?, N'FEEDBACK', ?, ?, ?, SYSDATETIME())
            """,
            (request_id, display_name, storage_path, created_by_user_id),
        )
        file_row = cur.fetchone()
        cur.execute(
            """
            UPDATE [dbo].[SurvivalCaseRequests]
            SET [Status] = N'COMPLETED', [FeedbackAt] = SYSDATETIME(),
                [HandlerUserID] = ?, [UpdatedAt] = SYSDATETIME()
            WHERE [RequestID] = ? AND [Status] = N'PROCESSING'
            """,
            (created_by_user_id, request_id),
        )
        if cur.rowcount != 1:
            raise RuntimeError("申請狀態已變更，無法完成回饋紀錄。")
        conn.commit()
        delivered_at = file_row[3] if file_row and len(file_row) > 3 else None
        return {
            "file_id": str(file_row[0]) if file_row and file_row[0] else "",
            "display_name": (file_row[1] if file_row else display_name) or display_name,
            "created_at": file_row[2].isoformat(sep=" ") if file_row and hasattr(file_row[2], "isoformat") else "",
            "delivered_at": delivered_at.isoformat(sep=" ") if hasattr(delivered_at, "isoformat") else "",
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
