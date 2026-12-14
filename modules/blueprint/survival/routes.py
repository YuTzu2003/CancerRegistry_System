from __future__ import annotations
import logging
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from flask import Blueprint, current_app, jsonify, render_template, request, send_file, session
from openpyxl.utils.exceptions import InvalidFileException
from zipfile import BadZipFile
from werkzeug.datastructures import FileStorage
from modules.services.auth import login_required, position_required
from .export_bundle import build_pptx_download
from .case_recalculation import case_file_options, case_request_site_options, recalculate_cases
from .case_dataset import activate_case_dataset as activate_case_dataset_record, case_dataset_site_data, delete_case_dataset as delete_case_dataset_record, inspect_case_dataset, list_case_datasets, load_active_case_dataset, load_case_dataset, save_case_dataset
from .case_export import generate_case_list
from .case_notifications import NOTIFY_SETTING_KEY, notify_recipient, send_case_feedback_email, send_case_request_notification
from modules.services.email_settings import get_app_setting
from .case_requests import (
    claim_case_request_processing,
    create_case_request as create_case_request_record,
    get_case_file as get_case_file_record,
    get_case_request as get_case_request_record,
    get_latest_case_file as get_latest_case_file_record,
    list_case_requests as list_case_request_records,
    recover_stale_case_request_processing as recover_stale_case_request_processing_record,
    record_case_feedback,
    record_generated_case_file,
    restore_case_request_status,
)

CASE_REQUEST_POSITIONS = ("CM", "Ctr", "Admin")
CASE_REQUEST_APPLICANT_POSITIONS = ("CM", "Admin")
from .case_dataset_candidate import CaseDatasetCandidateStore
from .survival_curves import compute_curves
from .job_store import JobNotFound, JobStore
from .parser import UnsupportedSourceFormat, parse_survival_workbook
from .report_builder import ( DeckOverride, DisplayOverride, apply_display_overrides, build_report_batch,)
from .models import YearComparisonSettings
survival_report_bp = Blueprint( "survival_report", __name__, template_folder="templates",)
_ALLOWED_EXTENSIONS = {".xls", ".xlsx"}

def _template_path() -> Path:
    return Path(current_app.static_folder).parent / "document" / "survival_report_template.pptx"

def _owner_id() -> str:
    return str(session.get("id", ""))


def _taipei_today_iso() -> str:
    return datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()


def _validate_case_request_against_dataset(payload: dict, active_dataset) -> str | None:
    """Validate submitted filters against the exact dataset being bound."""
    dataset_path = _case_dataset_root() / active_dataset.storage_path
    if not dataset_path.exists():
        return "目前使用中的資料來源檔案不存在，請聯絡癌登師重新上傳。"
    try:
        sites = case_dataset_site_data(dataset_path)
    except Exception:
        logging.exception("Unable to validate survival case request filters")
        return "無法讀取目前的申請資料來源，請稍後再試。"

    primary_site = str(payload.get("primary_site") or "").strip()
    site_info = sites.get(primary_site)
    if site_info is None and primary_site:
        folded = primary_site.casefold()
        site_info = next((value for key, value in sites.items() if key.casefold() == folded), None)
    if site_info is None:
        return "所選原發部位不在目前資料來源中，請重新選擇。"

    try:
        start_year = int(str(payload.get("diagnosis_start_year") or "").strip())
        end_year = int(str(payload.get("diagnosis_end_year") or "").strip())
    except ValueError:
        return "診斷年度格式不正確，請重新選擇。"
    if (
        start_year > end_year
        or start_year < int(site_info["start_year"])
        or end_year > int(site_info["end_year"])
    ):
        return "診斷年度已超出目前資料來源中此原發部位的可用範圍，請重新選擇。"

    stage_type = str(payload.get("stage_type") or "ajcc").strip()
    selected_stages = payload.get("ajcc_stages") if stage_type == "ajcc" else payload.get("other_stages")
    selected_stages = [str(value).strip() for value in (selected_stages or []) if str(value).strip()]
    available_key = "fnstage_values" if stage_type == "ajcc" else "fnostage_values"
    available_stages = {str(value).strip().casefold() for value in site_info.get(available_key) or []}
    if any(value.casefold() not in available_stages for value in selected_stages):
        return "所選分期已不在目前資料來源的可用選項中，請重新選擇。"

    site_option = next(
        (option for option in case_request_site_options() if option["value"].casefold() == primary_site.casefold()),
        None,
    )
    allowed_subtypes = {
        str(item["value"]).casefold()
        for item in ((site_option or {}).get("subtypes") or [])
    }
    selected_subtypes = [
        str(value).strip()
        for value in (payload.get("primary_subtypes") or [])
        if str(value).strip()
    ]
    if any(value.casefold() not in allowed_subtypes for value in selected_subtypes):
        return "所選次分類不屬於目前的原發部位，請重新選擇。"
    return None

def _job_store() -> JobStore:
    configured = current_app.config.get("SURVIVAL_REPORT_JOB_ROOT")
    ttl = current_app.config.get("SURVIVAL_REPORT_JOB_TTL_SECONDS", 3600)
    return JobStore(Path(configured) if configured else None, ttl_seconds=ttl)

def _case_dataset_candidate_store() -> CaseDatasetCandidateStore:
    configured = current_app.config.get("SURVIVAL_CASE_DATASET_CANDIDATE_ROOT")
    root = (
        Path(configured)
        if configured
        else Path(tempfile.gettempdir()) / "cancer_registry_survival_dataset_candidates"
    )
    ttl = current_app.config.get("SURVIVAL_CASE_DATASET_CANDIDATE_TTL_SECONDS", 3600)
    return CaseDatasetCandidateStore(root, ttl_seconds=ttl)

def _safe_original_filename(filename: str) -> str:
    return str(filename or "").replace("\\", "/").split("/")[-1].strip()

def _not_found():
    return jsonify({"ok": False, "error": "找不到作業。"}), 404

@survival_report_bp.get("/survival-report")
@login_required
def index():
    return render_template("survival/index.html", active="survival_report.index")

@survival_report_bp.get("/survival-report/powerpoint")
@login_required
def powerpoint():
    return render_template("survival/powerpoint.html", active="survival_report.index")

@survival_report_bp.route("/survival-report/recalculate", methods=["GET", "POST"])
@login_required
def recalculate():
    result = error = None
    hospital = start_year = end_year = None
    if request.method == "POST":
        upload = request.files.get("case_file")
        hospital = request.form.get("hospital", "").strip()
        start_year = request.form.get("start_year", type=int)
        end_year = request.form.get("end_year", type=int)
        if not upload or Path(upload.filename).suffix.lower() != ".xlsx":
            error = "請選擇 .xlsx 個案清單。"
        elif not hospital or start_year is None or end_year is None or not 1 <= start_year <= end_year <= 999:
            error = "請選擇院所及有效的民國起訖年度。"
        else:
            try:
                result = recalculate_cases(upload.stream, hospital, start_year, end_year)
            except ValueError as exc:
                error = str(exc)
            except (BadZipFile, InvalidFileException, KeyError, OSError):
                error = "無法讀取此 Excel 檔案。"
    return render_template(
        "survival/recalculate.html",
        result=result,
        error=error,
        hospital=hospital,
        start_year=start_year,
        end_year=end_year,
    ), 400 if error else 200

@survival_report_bp.get("/survival-report/curves")
@login_required
def curves():
    return render_template("survival/curves.html", active="survival_report.curves")

@survival_report_bp.post("/api/survival-report/case-requests")
@login_required
@position_required(*CASE_REQUEST_APPLICANT_POSITIONS, error_message="權限不足，只有個管師或管理員可以送出申請。")
def create_case_request():
    # The application form is for case managers (applicants). Cancer
    # registrars (Ctr) process applications instead of submitting them;
    # Admin keeps access for oversight/testing.
    if session.get("position") == "Ctr":
        return jsonify(ok=False, error="癌登師帳號無法送出申請，請改用個管師帳號送出。"), 403
    try:
        active_dataset = load_active_case_dataset()
    except Exception:
        logging.exception("Unable to load active dataset while creating a survival case request")
        active_dataset = None
    if active_dataset is None:
        return jsonify(ok=False, error="尚未設定申請資料來源，請先請癌登師上傳並設為使用中。"), 400
    payload = request.get_json(silent=True) or {}
    if bool(payload.get("include_specific_cause")) and not active_dataset.has_status_css:
        return jsonify(ok=False, error="此資料來源未提供 Status_CSS，無法申請特定死因個案。"), 400
    filter_error = _validate_case_request_against_dataset(payload, active_dataset)
    if filter_error:
        return jsonify(ok=False, error=filter_error), 400
    try:
        created = create_case_request_record(
            payload,
            applicant_user_id=str(session.get("id") or ""),
            applicant_name=str(session.get("name") or ""),
            dataset_id=active_dataset.dataset_id,
            default_email=str(session.get("email") or ""),
        )
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    except Exception:
        logging.exception("Unable to create survival case request")
        return jsonify(ok=False, error="送出申請失敗，請確認資料庫已建立申請資料表後再試。"), 500

    # Step 2: notify the registry handler. The application is already
    # saved, so a mail failure must not fail the submission.
    try:
        notification_sent, notification_message = send_case_request_notification(created)
    except Exception:
        logging.exception("Unable to send survival case request notification for %s", created.get("request_id"))
        notification_sent, notification_message = False, "通知信寄送發生錯誤，申請已建立，請至歷史申請資料確認。"
    return jsonify(
        ok=True,
        request=created,
        notification={"sent": notification_sent, "message": notification_message, "recipient": notify_recipient()},
    )


@survival_report_bp.get("/api/survival-report/case-requests")
@login_required
@position_required(*CASE_REQUEST_POSITIONS, error_message="權限不足，只有個管師、癌登師或管理員可以查看申請紀錄。")
def list_case_requests():
    applicant_user_id = str(session.get("id") or "")
    can_manage = session.get("position") in {"Ctr", "Admin"}
    try:
        items = list_case_request_records(applicant_user_id=None if can_manage else applicant_user_id, limit=100)
    except Exception:
        logging.exception("Unable to list survival case requests")
        return jsonify(ok=False, error="無法讀取歷史申請資料，請確認資料庫已建立申請資料表。"), 500
    return jsonify(ok=True, requests=items)


def _case_dataset_root() -> Path:
    configured_root = current_app.config.get("SURVIVAL_CASE_DATASET_ROOT")
    if configured_root:
        return Path(configured_root)
    return Path(current_app.instance_path) / "survival_case_datasets"


def _case_file_root() -> Path:
    configured_root = current_app.config.get("SURVIVAL_CASE_FILE_ROOT")
    if configured_root:
        return Path(configured_root)
    return Path(current_app.instance_path) / "survival_case_files"


@survival_report_bp.get("/api/survival-report/case-request-site-data")
@login_required
@position_required(*CASE_REQUEST_APPLICANT_POSITIONS, error_message="權限不足，只有個管師或管理員可以讀取申請條件。")
def case_request_site_data():
    """Diagnosis years and stage values for one primary site.

    Used by the application form to populate the diagnosis-year range
    and the AJCC / other-stage dropdowns from the active dataset's
    actual ``pri_site`` / ``fnstage`` / ``fnostage`` values.
    """
    primary_site = request.args.get("pri_site", "").strip()
    if not primary_site:
        return jsonify(ok=False, error="請先選擇原發部位。"), 400
    try:
        active_dataset = load_active_case_dataset()
    except Exception:
        logging.exception("Unable to load the active survival case dataset")
        active_dataset = None
    if active_dataset is None:
        return jsonify(ok=False, error="尚未設定申請資料來源，請先上傳並設為使用中。"), 400
    dataset_path = _case_dataset_root() / active_dataset.storage_path
    if not dataset_path.exists():
        return jsonify(ok=False, error="資料來源檔案不存在，請重新上傳個案清單。"), 400
    try:
        all_sites = case_dataset_site_data(dataset_path)
    except Exception:
        logging.exception("Unable to read survival case dataset site data")
        return jsonify(ok=False, error="無法讀取資料來源，請稍後再試。"), 500
    info = all_sites.get(primary_site)
    if info is None:
        folded = primary_site.casefold()
        info = next((value for key, value in all_sites.items() if key.casefold() == folded), None)
    if info is None or info.get("start_year") is None:
        return jsonify(ok=False, error="此原發部位在資料來源中沒有個案。"), 400
    start_year = int(info["start_year"])
    end_year = int(info["end_year"])
    return jsonify(
        ok=True,
        pri_site=primary_site,
        years=list(range(start_year, end_year + 1)),
        start_year=start_year,
        end_year=end_year,
        fnstage_values=info.get("fnstage_values") or [],
        fnostage_values=info.get("fnostage_values") or [],
        pri_site2_values=info.get("pri_site2_values") or [],
    )


@survival_report_bp.post("/api/survival-report/case-requests/<request_id>/generate")
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以產製個案清單。")
def generate_case_request_file(request_id: str):
    try:
        record = get_case_request_record(request_id)
    except Exception:
        logging.exception("Unable to load survival case request %s", request_id)
        return jsonify(ok=False, error="無法讀取此申請資料，請確認資料庫已建立申請資料表。"), 500
    if record is None:
        return jsonify(ok=False, error="找不到此申請資料。"), 404
    if record.get("status") == "COMPLETED":
        return jsonify(ok=False, error="此申請已完成資料回饋，不可重新產製個案清單。"), 400
    if record.get("status") == "PROCESSING":
        # A claim left behind by an interrupted run becomes recoverable
        # after the staleness window instead of blocking forever.
        try:
            recovered = recover_stale_case_request_processing_record(str(record["request_id"]))
        except Exception:
            logging.exception("Unable to recover stale processing for %s", request_id)
            recovered = None
        if not recovered:
            return jsonify(ok=False, error="此申請正在處理中，請勿重複操作。"), 409
        record = get_case_request_record(request_id)
        if record is None:
            return jsonify(ok=False, error="找不到此申請資料。"), 404
    if record.get("status") not in {"SUBMITTED", "READY"}:
        return jsonify(ok=False, error="此申請目前狀態無法產製個案清單。"), 400

    dataset_id = str(record.get("dataset_id") or "").strip()
    if not dataset_id:
        return jsonify(ok=False, error="此申請未綁定資料來源版本，請重新送出申請。"), 400
    try:
        active_dataset = load_case_dataset(dataset_id)
    except Exception:
        logging.exception("Unable to load survival case dataset %s", dataset_id)
        active_dataset = None
    if active_dataset is None:
        return jsonify(ok=False, error="找不到此申請綁定的資料來源版本，請確認版本紀錄與檔案仍存在。"), 400

    dataset_path = _case_dataset_root() / active_dataset.storage_path
    if not dataset_path.exists():
        return jsonify(ok=False, error="資料來源檔案不存在，請重新上傳個案清單。"), 400

    handler_user_id = _owner_id()
    try:
        previous_status = claim_case_request_processing(
            str(record["request_id"]),
            allowed_statuses=(str(record.get("status") or ""),),
            handler_user_id=handler_user_id,
        )
    except Exception:
        logging.exception("Unable to claim survival case request %s", request_id)
        return jsonify(ok=False, error="無法鎖定此申請，請稍後再試。"), 500
    if previous_status is None:
        return jsonify(ok=False, error="此申請已由其他人開始處理，請重新整理申請紀錄。"), 409

    def restore_generation_status() -> None:
        try:
            restore_case_request_status(
                str(record["request_id"]),
                previous_status,
                handler_user_id=handler_user_id,
            )
        except Exception:
            logging.exception("Unable to restore survival case request %s", request_id)

    file_root = _case_file_root()
    file_root.mkdir(parents=True, exist_ok=True)
    storage_name = f"{uuid.uuid4()}.xlsx"
    output_path = file_root / storage_name
    try:
        summary = generate_case_list(record, dataset_path=dataset_path, encrypted_output_path=output_path)
    except ValueError as error:
        output_path.unlink(missing_ok=True)
        restore_generation_status()
        return jsonify(ok=False, error=str(error)), 400
    except Exception:
        logging.exception("Unable to generate survival case list for %s", request_id)
        output_path.unlink(missing_ok=True)
        restore_generation_status()
        return jsonify(ok=False, error="產製個案清單失敗，請稍後再試。"), 500

    try:
        file_record = record_generated_case_file(
            request_id=str(record["request_id"]),
            display_name=summary["display_name"],
            storage_path=storage_name,
            created_by_user_id=handler_user_id,
        )
    except Exception:
        logging.exception("Unable to record generated case file for %s", request_id)
        output_path.unlink(missing_ok=True)
        restore_generation_status()
        return jsonify(ok=False, error="個案清單已產製，但寫入紀錄失敗，請確認資料庫已建立產出檔案資料表後再試。"), 500

    return jsonify(
        ok=True,
        file={**file_record, "total_row_count": summary["total_row_count"], "sheet_row_counts": summary["sheet_row_counts"]},
        request={"request_id": record["request_id"], "status": "READY", "status_label": "待回饋"},
    ), 201


@survival_report_bp.post("/api/survival-report/case-requests/<request_id>/feedback")
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以回饋資料。")
def feedback_case_request(request_id: str):
    try:
        record = get_case_request_record(request_id)
    except Exception:
        logging.exception("Unable to load survival case request %s", request_id)
        return jsonify(ok=False, error="無法讀取此申請資料，請稍後再試。"), 500
    if record is None:
        return jsonify(ok=False, error="找不到此申請資料。"), 404
    if record.get("status") == "COMPLETED":
        return jsonify(ok=False, error="此申請已完成資料回饋，不可重複寄送。"), 400
    if record.get("status") == "PROCESSING":
        try:
            recovered = recover_stale_case_request_processing_record(str(record["request_id"]))
        except Exception:
            logging.exception("Unable to recover stale processing for feedback %s", request_id)
            recovered = None
        if not recovered:
            return jsonify(ok=False, error="此申請正在處理中，請勿重複操作。"), 409
        record = get_case_request_record(request_id)
        if record is None:
            return jsonify(ok=False, error="找不到此申請資料。"), 404
    if record.get("status") != "READY":
        return jsonify(ok=False, error="尚未產製個案清單，請先產製並確認無誤後再回饋。"), 400

    try:
        source_file = get_latest_case_file_record(str(record["request_id"]), "SOURCE")
    except Exception:
        logging.exception("Unable to load generated case file for %s", request_id)
        return jsonify(ok=False, error="無法讀取產製檔案紀錄，請稍後再試。"), 500
    if source_file is None:
        return jsonify(ok=False, error="尚無產製檔案，請先產製個案清單。"), 400

    file_path = _case_file_root() / source_file["storage_path"]
    if not file_path.exists():
        return jsonify(ok=False, error="產製檔案不存在，請重新產製後再回饋。"), 400

    handler_user_id = _owner_id()
    try:
        previous_status = claim_case_request_processing(
            str(record["request_id"]),
            allowed_statuses=("READY",),
            handler_user_id=handler_user_id,
        )
    except Exception:
        logging.exception("Unable to claim feedback request %s", request_id)
        return jsonify(ok=False, error="無法鎖定此申請，請稍後再試。"), 500
    if previous_status is None:
        return jsonify(ok=False, error="此申請已由其他人開始回饋，請重新整理申請紀錄。"), 409

    # Send first: only a successful send may mark the request completed,
    # so a mail failure leaves it READY for the registrar to retry.
    sent, message = send_case_feedback_email(
        record,
        attachment_path=file_path,
        display_name=source_file["display_name"] or file_path.name,
    )
    if not sent:
        try:
            restore_case_request_status(
                str(record["request_id"]),
                previous_status,
                handler_user_id=handler_user_id,
            )
        except Exception:
            logging.exception("Unable to restore feedback request %s", request_id)
        return jsonify(ok=False, error=message), 502

    try:
        feedback_file = record_case_feedback(
            request_id=str(record["request_id"]),
            display_name=source_file["display_name"] or file_path.name,
            storage_path=source_file["storage_path"],
            created_by_user_id=handler_user_id,
        )
    except Exception:
        logging.exception("Feedback mail sent but recording failed for %s", request_id)
        return jsonify(ok=False, error="回饋信件已寄出，但紀錄寫入失敗，請聯絡資訊室處理（請勿重複寄送）。"), 500

    return jsonify(
        ok=True,
        notification={"sent": True, "message": message},
        file=feedback_file,
        request={"request_id": record["request_id"], "status": "COMPLETED", "status_label": "已回饋"},
    )


@survival_report_bp.get("/api/survival-report/case-requests/<request_id>/files/<file_id>/download")
@login_required
@position_required(*CASE_REQUEST_POSITIONS, error_message="權限不足，只有個管師、癌登師或管理員可以下載申請檔案。")
def download_case_request_file(request_id: str, file_id: str):
    try:
        info = get_case_file_record(file_id)
    except Exception:
        logging.exception("Unable to load survival case file %s", file_id)
        return jsonify(ok=False, error="無法讀取檔案資料，請稍後再試。"), 500
    if info is None or info["request_id"] != str(request_id):
        return jsonify(ok=False, error="找不到此檔案。"), 404

    is_manager = session.get("position") in {"Ctr", "Admin"}
    is_owner = _owner_id() and _owner_id() == info.get("applicant_user_id", "")
    if not is_manager and not (is_owner and info.get("file_kind") == "FEEDBACK"):
        return jsonify(ok=False, error="您沒有權限下載此檔案。"), 403

    file_path = _case_file_root() / info["storage_path"]
    if not file_path.exists():
        return jsonify(ok=False, error="檔案不存在，請重新產製。"), 404
    return send_file(
        file_path,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=info["display_name"] or file_path.name,
    )


@survival_report_bp.get("/survival-report/case-request")
@login_required
@position_required(*CASE_REQUEST_POSITIONS, error_message="權限不足，只有個管師、癌登師或管理員可以使用存活率個案申請。")
def case_request():
    year_options = []
    status_css_state = "unknown"
    try:
        active_dataset = load_active_case_dataset()
    except Exception:
        logging.exception("Unable to load the active survival case dataset")
        active_dataset = None
    if active_dataset is not None:
        year_options = list(
            range(
                active_dataset.diagnosis_start_year,
                active_dataset.diagnosis_end_year + 1,
            )
        )
        status_css_state = "available" if active_dataset.has_status_css else "missing"
    can_manage_case_datasets = session.get("position") in {"Ctr", "Admin"}
    # Applicants (case managers and other non-registrar accounts) see the
    # submission form; cancer registrars (Ctr) only see the history queue.
    can_submit_case_request = session.get("position") != "Ctr"
    notify_recipient_address = ""
    notify_recipient_db_value = ""
    if can_manage_case_datasets:
        notify_recipient_address = notify_recipient()
        try:
            notify_recipient_db_value = get_app_setting(NOTIFY_SETTING_KEY) or ""
        except Exception:
            logging.exception("Unable to load notification recipient setting")
            notify_recipient_db_value = ""
    dataset_versions = []
    if can_manage_case_datasets:
        try:
            dataset_versions = list_case_datasets(limit=20)
        except Exception:
            logging.exception("Unable to load survival case dataset versions")
            dataset_versions = []
    return render_template(
        "survival/case_request.html",
        active="survival_report.case_request",
        site_options=case_request_site_options(),
        applicant_name=str(session.get("name") or "").strip(),
        applicant_email=str(session.get("email") or "").strip(),
        application_date=_taipei_today_iso(),
        year_options=year_options,
        status_css_state=status_css_state,
        active_dataset=active_dataset,
        dataset_versions=dataset_versions,
        can_manage_case_datasets=can_manage_case_datasets,
        can_submit_case_request=can_submit_case_request,
        notify_recipient_address=notify_recipient_address,
        notify_recipient_db_value=notify_recipient_db_value,
    )

@survival_report_bp.post("/api/survival-report/curves")
@login_required
def curves_data():
    upload = request.files.get("case_file")
    start_year = request.form.get("start_year", type=int)
    end_year = request.form.get("end_year", type=int)
    if not upload or Path(upload.filename).suffix.lower() != ".xlsx":
        return jsonify(error="請選擇 .xlsx 個案清單。"), 400
    if start_year is None or end_year is None or not 1 <= start_year <= end_year <= 999:
        return jsonify(error="請選擇有效的起訖年度。"), 400
    try:
        results = compute_curves(upload.stream, start_year, end_year)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except (BadZipFile, InvalidFileException, KeyError, OSError):
        return jsonify(error="無法讀取此 Excel 檔案。"), 400
    return jsonify(results=results, start_year=start_year, end_year=end_year)

@survival_report_bp.post("/api/survival-report/case-options")
@login_required
def recalculate_options():
    upload = request.files.get("case_file")
    if not upload or Path(upload.filename).suffix.lower() != ".xlsx":
        return jsonify(error="請選擇 .xlsx 個案清單。"), 400
    try:
        return jsonify(hospitals=case_file_options(upload.stream))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except (BadZipFile, InvalidFileException, KeyError, OSError):
        return jsonify(error="無法讀取此 Excel 檔案。"), 400


def _serialize_case_dataset(item):
    return {
        "dataset_id": item.dataset_id,
        "version_no": item.version_no,
        "hospital_name": item.hospital_name,
        "diagnosis_start_year": item.diagnosis_start_year,
        "diagnosis_end_year": item.diagnosis_end_year,
        "total_row_count": getattr(item, "total_row_count", None),
        "included_row_count": getattr(item, "included_row_count", None),
        "has_status_css": item.has_status_css,
        "original_file_name": getattr(item, "original_file_name", None),
        "is_active": getattr(item, "is_active", True),
        "created_at": item.created_at.isoformat()
        if getattr(item, "created_at", None) is not None and hasattr(item.created_at, "isoformat")
        else None,
    }


@survival_report_bp.get("/api/survival-report/case-datasets")
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以查看資料來源版本。")
def list_case_datasets_api():
    try:
        items = list_case_datasets(limit=20)
    except Exception:
        logging.exception("Unable to list survival case dataset versions")
        return jsonify(ok=False, error="無法讀取資料來源版本清單。"), 500
    return jsonify(ok=True, datasets=[_serialize_case_dataset(item) for item in items])


@survival_report_bp.post("/api/survival-report/case-datasets/<dataset_id>/activate")
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以切換資料來源。")
def activate_case_dataset(dataset_id: str):
    try:
        activated = activate_case_dataset_record(dataset_id)
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    except Exception:
        logging.exception("Unable to activate survival case dataset %s", dataset_id)
        return jsonify(ok=False, error="切換資料來源失敗，請稍後再試。"), 500
    return jsonify(ok=True, dataset=_serialize_case_dataset(activated))


@survival_report_bp.delete("/api/survival-report/case-datasets/<dataset_id>")
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以刪除資料來源。")
def delete_case_dataset(dataset_id: str):
    try:
        deleted = delete_case_dataset_record(dataset_id)
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    except Exception:
        logging.exception("Unable to delete survival case dataset %s", dataset_id)
        return jsonify(ok=False, error="刪除資料來源失敗，請稍後再試。"), 500

    # The DB row is gone; remove the stored workbook if it is safely
    # inside the dataset storage root (failure here is not fatal).
    storage_path = str(deleted.get("storage_path") or "")
    if storage_path:
        try:
            root = _case_dataset_root().resolve()
            target = (root / storage_path).resolve()
            if target.is_relative_to(root) and target.exists():
                target.unlink()
        except OSError:
            logging.warning("Deleted dataset row %s but stored file removal failed", dataset_id)
    return jsonify(ok=True, dataset=deleted)


@survival_report_bp.post("/api/survival-report/case-datasets")
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以儲存資料來源。")
def create_case_dataset():
    candidate_id = request.form.get("dataset_candidate_id", "").strip()
    if not candidate_id:
        return jsonify(ok=False, error="請先選擇並驗證資料來源。"), 400
    candidate_store = _case_dataset_candidate_store()
    owner_id = _owner_id()
    try:
        candidate = candidate_store.get(candidate_id, owner_id=owner_id)
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    configured_root = current_app.config.get("SURVIVAL_CASE_DATASET_ROOT")
    storage_root = (
        Path(configured_root)
        if configured_root
        else Path(current_app.instance_path) / "survival_case_datasets"
    )
    try:
        with candidate.path.open("rb") as candidate_stream:
            upload = FileStorage(
                stream=candidate_stream,
                filename=candidate.original_file_name,
            )
            saved = save_case_dataset(
                upload,
                uploaded_by=owner_id,
                storage_root=storage_root,
            )
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    except (BadZipFile, InvalidFileException, KeyError, OSError):
        return jsonify(ok=False, error="無法讀取或儲存此 Excel 檔案。"), 400
    except Exception:
        logging.exception("Unable to save the survival case dataset")
        return jsonify(
            ok=False,
            error="資料來源無法儲存，請確認資料庫已完成更新。",
        ), 500
    try:
        candidate_store.delete(candidate_id, owner_id=owner_id)
    except Exception:
        logging.exception("Unable to remove saved survival dataset candidate")
    summary = saved.summary
    return jsonify(
        ok=True,
        dataset={
            "dataset_id": saved.dataset_id,
            "version_no": saved.version_no,
            "hospital_name": summary.hospital_name,
            "diagnosis_start_year": summary.diagnosis_start_year,
            "diagnosis_end_year": summary.diagnosis_end_year,
            "total_row_count": summary.total_row_count,
            "included_row_count": summary.included_row_count,
            "has_status_css": summary.has_status_css,
            "original_file_name": saved.original_file_name,
        },
    ), 201


@survival_report_bp.post("/api/survival-report/case-dataset-candidates")
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以更新資料來源。")
def create_case_dataset_candidate():
    upload = request.files.get("case_file")
    if not upload or not upload.filename:
        return jsonify(ok=False, error="請選擇 .xlsx 個案清單。"), 400

    candidate_store = _case_dataset_candidate_store()
    owner_id = _owner_id()
    candidate_id = None
    try:
        candidate_id = candidate_store.create(upload, owner_id=owner_id)
        candidate = candidate_store.get(candidate_id, owner_id=owner_id)
        summary = inspect_case_dataset(candidate.path)
    except ValueError as error:
        if candidate_id:
            candidate_store.delete(candidate_id, owner_id=owner_id)
        return jsonify(ok=False, error=str(error)), 400
    except (BadZipFile, InvalidFileException, KeyError, OSError):
        if candidate_id:
            candidate_store.delete(candidate_id, owner_id=owner_id)
        return jsonify(ok=False, error="無法讀取此 Excel 檔案。"), 400
    except Exception:
        if candidate_id:
            try:
                candidate_store.delete(candidate_id, owner_id=owner_id)
            except Exception:
                logging.exception("Unable to remove invalid survival dataset candidate")
        logging.exception("Unable to validate the survival dataset candidate")
        return jsonify(ok=False, error="資料來源驗證失敗，請稍後再試。"), 500

    return jsonify(
        ok=True,
        candidate_id=candidate_id,
        summary={
            "hospital_name": summary.hospital_name,
            "diagnosis_start_year": summary.diagnosis_start_year,
            "diagnosis_end_year": summary.diagnosis_end_year,
            "total_row_count": summary.total_row_count,
            "included_row_count": summary.included_row_count,
            "has_status_css": summary.has_status_css,
        },
    ), 201

@survival_report_bp.post("/api/survival-report/preview")
@login_required
def preview():
    uploads = request.files.getlist("files")
    if not uploads or not any(item.filename for item in uploads):
        return jsonify({"ok": False, "error": "請至少選擇一個 Excel 檔案。"}), 400
    upload_root_config = current_app.config.get("SURVIVAL_REPORT_UPLOAD_ROOT")
    upload_root = Path(upload_root_config) if upload_root_config else Path(tempfile.gettempdir()) / "cancer_registry_survival_uploads"
    upload_root.mkdir(parents=True, exist_ok=True)
    parsed = []
    results = []
    with tempfile.TemporaryDirectory(prefix="survival-", dir=upload_root) as temporary:
        temporary_root = Path(temporary)
        for upload in uploads:
            original_name = _safe_original_filename(upload.filename)
            extension = Path(original_name).suffix.lower()
            if extension not in _ALLOWED_EXTENSIONS:
                results.append({"filename": original_name, "ok": False, "error": "僅支援 .xls 與 .xlsx。"})
                continue
            temporary_path = temporary_root / f"{uuid.uuid4().hex}{extension}"
            try:
                upload.save(temporary_path)
                workbook = parse_survival_workbook(temporary_path, original_name)
                parsed.append(workbook)
                result = {
                    "filename": original_name,
                    "ok": bool(workbook.stage_series),
                    "format": workbook.source_format.value,
                    "hospital_name": workbook.hospital_name,
                    "period": f"{workbook.period_start}-{workbook.period_end}",
                    "issue_count": len(workbook.issues),
                }
                if not workbook.stage_series:
                    result["error"] = "未找到可用的存活率資料。"
                results.append(result)
            except (UnsupportedSourceFormat, ValueError) as error:
                results.append({"filename": original_name, "ok": False, "error": str(error)})
            except Exception as error:
                logging.error(
                    "Unexpected survival report parser failure for %s (%s)",
                    original_name,
                    type(error).__name__,
                )
                results.append(
                    {
                        "filename": original_name,
                        "ok": False,
                        "error": "檔案無法解析，請確認內容後重新上傳。",
                    }
                )
            finally:
                temporary_path.unlink(missing_ok=True)
    if not parsed:
        return jsonify({"ok": False, "error": "沒有可建立預覽的檔案。", "files": results}), 400
    batch = build_report_batch(parsed)
    if not batch.decks:
        return jsonify({"ok": False, "error": "沒有可建立預覽的報表。", "files": results}), 400
    store = _job_store()
    store.cleanup_expired()
    job_id = store.create(_owner_id(), batch)
    return jsonify({"ok": True, "job_id": job_id, "files": results, "batch": batch.to_dict()})

@survival_report_bp.get("/api/survival-report/jobs/<job_id>")
@login_required
def get_job(job_id: str):
    try:
        stored = _job_store().load(_owner_id(), job_id)
    except JobNotFound:
        return _not_found()
    return jsonify({"ok": True, "job_id": stored.job_id, "batch": stored.batch.to_dict()})

@survival_report_bp.patch("/api/survival-report/jobs/<job_id>")
@login_required
def update_job(job_id: str):
    payload = request.get_json(silent=True) or {}
    tables = payload.get("tables")
    decks = payload.get("decks", [])
    year_comparison = payload.get("year_comparison")
    if not isinstance(tables, list):
        return jsonify({"ok": False, "error": "tables 必須是陣列。"}), 400
    if not isinstance(decks, list):
        return jsonify({"ok": False, "error": "decks 必須是陣列。"}), 400
    if year_comparison is not None and not isinstance(year_comparison, dict):
        return jsonify({"ok": False, "error": "year_comparison 必須是物件。"}), 400
    try:
        store = _job_store()
        stored = store.load(_owner_id(), job_id)
        overrides = [DisplayOverride.from_dict(item) for item in tables if isinstance(item, dict)]
        deck_overrides = [DeckOverride.from_dict(item) for item in decks if isinstance(item, dict)]
        batch = apply_display_overrides(stored.batch, overrides, deck_overrides)
        batch = batch.with_year_comparison(
            YearComparisonSettings.from_dict(year_comparison)
        )
        store.save_batch(_owner_id(), job_id, batch)
    except JobNotFound:
        return _not_found()
    except (KeyError, TypeError, ValueError) as error:
        return jsonify({"ok": False, "error": f"預覽設定無效：{error}"}), 400
    return jsonify({"ok": True, "job_id": job_id, "batch": batch.to_dict()})

@survival_report_bp.delete("/api/survival-report/jobs/<job_id>")
@login_required
def delete_job(job_id: str):
    try:
        _job_store().delete(_owner_id(), job_id)
    except JobNotFound:
        return _not_found()
    return jsonify({"ok": True})


def _load_selected_job(job_id: str):
    stored = _job_store().load(_owner_id(), job_id)
    if (
        not stored.batch.year_comparison.enabled
        and not stored.batch.selected_decks
    ):
        raise ValueError("沒有已選取的 PPT。")
    return stored

@survival_report_bp.post("/api/survival-report/jobs/<job_id>/export/pptx")
@login_required
def export_pptx(job_id: str):
    try:
        stored = _load_selected_job(job_id)
        artifact = build_pptx_download(stored.batch, _template_path())
    except JobNotFound:
        return _not_found()
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    return send_file(artifact.content,mimetype=artifact.mimetype,as_attachment=True,download_name=artifact.filename,)
