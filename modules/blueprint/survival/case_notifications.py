"""Email notification for newly submitted survival case requests (step 2).

The recipient mailbox is configurable in this precedence order:
the ``SURVIVAL_CASE_REQUEST_NOTIFY_EMAIL`` value stored in
``dbo.EmailSettings`` (maintained by admins on the notification-settings
page, effective immediately), then the
``SURVIVAL_CASE_REQUEST_NOTIFY_EMAIL`` environment variable, then the
built-in test default.  Production should set the registry handler's
mailbox (spec default: ``Y03760@ylh.gov.tw``).

Sending reuses the Gmail SMTP settings already used for account email
verification (``GMAIL_SENDER_EMAIL`` / ``GMAIL_SMTP_APP_PASSWORD``).
No credentials or message content are logged on failure paths beyond
the exception type handled by the caller.
"""
from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from .case_recalculation import case_request_site_options
from .case_requests import display_request_number

_SITE_OPTIONS_BY_VALUE = {option["value"]: option for option in case_request_site_options()}


def _site_label(primary_site: Any) -> str:
    """Chinese display label for a primary-site value (matches the form/history)."""
    value = str(primary_site or "").strip()
    option = _SITE_OPTIONS_BY_VALUE.get(value)
    return str(option.get("label") or value) if option else value


def _subtype_label(primary_site: Any, subtype: Any) -> str:
    value = str(subtype or "").strip()
    option = _SITE_OPTIONS_BY_VALUE.get(str(primary_site or "").strip()) or {}
    for sub in option.get("subtypes") or []:
        if sub.get("value") == value:
            return str(sub.get("label") or value)
    return value


def _join_subtypes(record: dict[str, Any]) -> str:
    labels = [
        _subtype_label(record.get("primary_site"), item)
        for item in (record.get("primary_subtypes") or [])
        if str(item).strip()
    ]
    return "、".join(labels) if labels else "未填"

NOTIFY_SETTING_KEY = "SURVIVAL_CASE_REQUEST_NOTIFY_EMAIL"


def _enabled(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def notify_recipient() -> str:
    # DB setting (admin page) wins over the environment variable; any
    # database problem falls back to the environment/default so mail
    # behaviour never breaks application submission.
    try:
        from modules.services.email_settings import get_app_setting

        stored = get_app_setting(NOTIFY_SETTING_KEY)
        if stored and "@" in stored:
            return stored.strip()
    except Exception:
        pass
    recipient = os.getenv(NOTIFY_SETTING_KEY, "").strip()
    return recipient if "@" in recipient else ""


def _mail_settings() -> tuple[str, str] | None:
    sender = os.getenv("GMAIL_SENDER_EMAIL", "").strip()
    app_password = os.getenv("GMAIL_SMTP_APP_PASSWORD", "")
    if not sender or not app_password or not _enabled("GMAIL_SMTP_ENABLED", True):
        return None
    return sender, app_password


def send_case_request_notification(record: dict[str, Any]) -> tuple[bool, str]:
    """Notify the registry handler about a newly submitted case request.

    Returns ``(sent, message)``.  Failure never raises for ordinary mail
    problems so the already-saved application remains valid.
    """
    recipient = notify_recipient()
    if "@" not in recipient:
        return False, "通知信未寄出（尚未設定新申請通知收件信箱）。"
    settings = _mail_settings()
    if settings is None:
        return False, "通知信未寄出（尚未設定寄信帳號，請至 .env 設定 GMAIL_SENDER_EMAIL 與 GMAIL_SMTP_APP_PASSWORD）。"
    sender, app_password = settings

    def _join(values) -> str:
        items = [str(item).strip() for item in (values or []) if str(item).strip()]
        return "、".join(items) if items else "未填"

    request_no = record.get("request_no_display") or display_request_number(record.get("request_no")) or "（未產生）"
    stages = record.get("ajcc_stages") or record.get("other_stages") or []
    stage_label = "AJCC分期" if record.get("ajcc_stages") else "其他分期(BCLC、FIGO)"
    body = "\n".join(
        [
            "您好，存活率模組收到一筆新的個案申請，請登入系統至「歷史申請資料」處理。",
            "",
            f"申請序號：{request_no}",
            f"填單人員：{record.get('applicant_name') or ''}",
            f"申請人電子信箱：{record.get('applicant_email') or ''}",
            f"填單日期：{record.get('application_date') or ''}",
            f"團隊會議日期：{record.get('meeting_date') or '未填'}",
            f"原發部位：{_site_label(record.get('primary_site'))}",
            f"癌症原發部位(次分類)：{_join_subtypes(record)}",
            f"診斷年度：民國 {record.get('diagnosis_start_year') or ''}–{record.get('diagnosis_end_year') or ''} 年",
            f"{stage_label}：{_join(stages)}",
            "全死因：" + ("是" if record.get("include_all_cause") else "否"),
            "特定死因：" + ("是" if record.get("include_specific_cause") else "否"),
            "須包含生存個案：" + ("是" if record.get("include_censored") else "否"),
            "",
            "此信為系統自動通知，請勿直接回覆。",
        ]
    )

    message = EmailMessage()
    message["Subject"] = f"【存活率個案申請】新申請單 {request_no}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(body)

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as smtp:
            smtp.login(sender, app_password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        return False, f"通知信寄送失敗（收件者：{recipient}），申請已建立，請至歷史申請資料確認。"
    return True, f"通知信已寄送至 {recipient}。"


def send_case_feedback_email(
    record: dict[str, Any],
    *,
    attachment_path: Path,
    display_name: str,
) -> tuple[bool, str]:
    """Mail the generated (encrypted) case list back to the applicant.

    Returns ``(sent, message)`` and never raises for ordinary mail or
    file problems, so a failed send leaves the request in READY state
    for the registrar to retry.
    """
    recipient = str(record.get("applicant_email") or "").strip()
    if "@" not in recipient:
        return False, "申請者聯絡信箱不正確，無法寄送回饋信件。"
    settings = _mail_settings()
    if settings is None:
        return False, "通知信未寄出（尚未設定寄信帳號，請至 .env 設定 GMAIL_SENDER_EMAIL 與 GMAIL_SMTP_APP_PASSWORD）。"
    sender, app_password = settings

    try:
        attachment_data = Path(attachment_path).read_bytes()
    except OSError:
        return False, "產製檔案讀取失敗，無法寄送回饋信件。"

    request_no = record.get("request_no_display") or display_request_number(record.get("request_no")) or "（未產生）"
    body = "\n".join(
        [
            "您好，您申請的存活率個案清單已產製完成，附件如下。",
            "",
            f"申請序號：{request_no}",
            f"癌症原發部位：{_site_label(record.get('primary_site'))}",
            f"個案診斷年度：民國 {record.get('diagnosis_start_year') or ''}–{record.get('diagnosis_end_year') or ''} 年",
            f"附件檔案：{display_name}",
            "",
            "附件已加密，解密密碼為您填寫之聯絡信箱前六碼。",
            "此信為系統自動寄送，請勿直接回覆；如有疑問請聯絡癌登師。",
        ]
    )

    message = EmailMessage()
    message["Subject"] = f"【存活率個案申請】資料回饋 {request_no}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(body)
    message.add_attachment(
        attachment_data,
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=display_name,
    )

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
            smtp.login(sender, app_password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        return False, f"回饋信件寄送失敗（收件者：{recipient}），申請狀態維持待回饋，請稍後再試。"
    return True, f"資料已回寄至 {recipient}。"
