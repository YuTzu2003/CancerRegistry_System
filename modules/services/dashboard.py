from flask import Blueprint, request, session, jsonify, current_app, url_for
from modules.services.auth import login_required
from modules.services.db import get_conn
from modules.blueprint.dashboard import load_user_favorites, save_user_favorites
from modules.blueprint.dashboard.llm_tasks import create_llm_task, get_llm_task, list_llm_tasks
from modules.blueprint.dashboard.definition.cancer_group_rules import CANCER_GROUP_RULES
from flask import send_file, send_from_directory
from modules.blueprint.dashboard.export_report import generate_export_files
from modules.blueprint.dashboard.pbi_settings import (get_pbi_publish_path,get_pbi_publish_settings,save_pbi_publish_path,)
from modules.blueprint.dashboard.input_format import (preview_dashboard_upload,validate_and_normalize_dashboard_upload,)
from modules.blueprint.clean.pipeline import get_formats_logic
import os
import re
import json
import logging
import uuid
import hashlib
import threading
import shutil
import tempfile
import time
from io import BytesIO
from pathlib import Path
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
import pandas as pd
from flask import render_template

dashboard_bp = Blueprint('dashboard', __name__, template_folder='../blueprint/dashboard/templates')
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DASHBOARD_DATA = os.path.join(BASE_DIR, 'tasks', 'dashboard')
LEGACY_DASHBOARD_DATA = os.path.join(BASE_DIR, 'tasks', 'data', 'dashboard')
os.makedirs(DASHBOARD_DATA, exist_ok=True)
PBIP_EXPORT_ROOT = Path(DASHBOARD_DATA) / 'pbip_exports'
PBIP_EXPORT_LOCK = threading.Lock()
EXPORT_DRAFT_ROOT = Path(DASHBOARD_DATA) / 'export_drafts'
EXPORT_DRAFT_TTL_SECONDS = 3600


def _export_draft_directory(user_id):
    safe_owner = re.sub(r'[^A-Za-z0-9_-]', '_', str(user_id))
    directory = EXPORT_DRAFT_ROOT / safe_owner
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _export_draft_path(user_id, draft_id):
    if not re.fullmatch(r'[0-9a-f]{32}', str(draft_id or '')):
        return None
    return _export_draft_directory(user_id) / f'{draft_id}.json'


def _cleanup_export_drafts(user_id):
    cutoff = time.time() - EXPORT_DRAFT_TTL_SECONDS
    for draft_path in _export_draft_directory(user_id).glob('*.json'):
        if draft_path.stat().st_mtime < cutoff:
            draft_path.unlink(missing_ok=True)


def cleanup_all_export_drafts(now=None):
    """Sweep every owner's expired export drafts (scheduled, owner-agnostic).

    Per-request cleanup only touches the acting user's folder; this removes
    abandoned drafts across all owners so they don't accumulate on disk.
    """
    from modules.services.temp_cleanup import sweep_expired_files
    return sweep_expired_files(
        EXPORT_DRAFT_ROOT, EXPORT_DRAFT_TTL_SECONDS, glob='*/*.json', now=now
    )

def _dashboard_storage_path(file_id, stored_name):
    return os.path.join('file', str(stored_name))

def _absolute_dashboard_path(storage_path):
    relative_path = str(storage_path or '').replace('\\', '/')
    if relative_path.startswith('dashboard/'):
        relative_path = relative_path[len('dashboard/'):]
    data_dir = os.path.abspath(DASHBOARD_DATA)
    file_path = os.path.abspath(os.path.join(data_dir, relative_path))
    if os.path.commonpath([data_dir, file_path]) != data_dir:
        raise ValueError('Invalid dashboard file path')
    if not os.path.exists(file_path):
        legacy_path = os.path.abspath(os.path.join(LEGACY_DASHBOARD_DATA, relative_path))
        legacy_dir = os.path.abspath(LEGACY_DASHBOARD_DATA)
        if os.path.commonpath([legacy_dir, legacy_path]) == legacy_dir and os.path.exists(legacy_path):
            return legacy_path
    return file_path

def _get_uploaded_dashboard_files(user_id):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("""SELECT FileID, DisplayName, CreatedAt FROM dbo.DashboardFile WHERE UserID = ? ORDER BY CreatedAt DESC """, (str(user_id),))
    files = [
        {
            "id": str(row[0]),
            "name": str(row[1]),
            "time": row[2].strftime("%Y/%m/%d %H:%M") if row[2] else "—",
        }
        for row in cursor.fetchall()
    ]
    conn.close()
    return files

def _get_owned_dashboard_file(file_id, user_id):
    if not file_id:
        return None
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("""SELECT DisplayName, StoragePath FROM dbo.DashboardFile WHERE FileID = ? AND UserID = ?""", (str(file_id), str(user_id)))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return {"name": str(row[0]), "storage_path": str(row[1])}

def _get_dashboard_file_by_id(file_id, user_id):
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT DisplayName FROM dbo.DashboardFile WHERE FileID = ? AND UserID = ?",
            (str(file_id), str(user_id)),
        )
        row = cursor.fetchone()
        return str(row[0]) if row else None
    finally:
        conn.close()

def _dashboard_upload_id(file_storage, user_id, input_scheme, format_id, extra_fields, txt_has_header):
    digest = hashlib.sha256()
    stream = file_storage.stream
    stream.seek(0)
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    stream.seek(0)
    options = json.dumps(
        {"input_scheme": input_scheme, "format_id": format_id, "extra_fields": extra_fields, "txt_has_header": txt_has_header},
        ensure_ascii=False,
        sort_keys=True,
    )
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"dashboard-upload:{user_id}:{digest.hexdigest()}:{options}"))

def _get_cancer_name_translations():
    translations = {"All_Cancers": {"zh": "全癌別", "en": "All cancers"}}
    for rule in CANCER_GROUP_RULES:
        for entry in [rule, *rule.get("subgroups", [])]:
            key = entry.get("key")
            if key:
                translations[key] = {
                    "zh": entry.get("name_zh") or key,
                    "en": entry.get("name_en") or entry.get("name_zh") or key,
                }
    return translations


def _decorate_comparison_reports(result, translations=None):
    translations = translations or _get_cancer_name_translations()
    for report in result.get("reports", []) if isinstance(result, dict) else []:
        key = str(report.get("key") or "").strip()
        names = translations.get(key, {})
        report["title"] = names.get("zh") or key or "癌症"
        report["title_en"] = names.get("en") or names.get("zh") or key or "Cancer"
    return result

@dashboard_bp.route("/dashboard")
@login_required
def dashboard():
    uploaded_files = _get_uploaded_dashboard_files(session.get("id"))
    return render_template("dashboard.html",active="dashboard",uploaded_files=uploaded_files,cancer_name_translations=_get_cancer_name_translations(),pbi_publish_path=get_pbi_publish_path(),formats=get_formats_logic(),)

@dashboard_bp.route("/dashboard/compare")
@login_required
def compare():
    uploaded_files = _get_uploaded_dashboard_files(session.get("id"))
    return render_template("compare.html",active="compare",uploaded_files=uploaded_files,cancer_name_translations=_get_cancer_name_translations(),formats=get_formats_logic(),)

@dashboard_bp.route("/dashboard-preview/<task_id>")
@login_required
def dashboard_preview(task_id):
    from modules.blueprint.dashboard.llm_tasks import get_llm_task_payload
    task = get_llm_task(task_id, session.get("id"))
    payload = get_llm_task_payload(task_id, session.get("id"))
    if not task or not payload or task.get("TaskType") not in {"chart", "annual_report"} or task.get("InsightModule") == "indicators":
        return jsonify({"success": False, "error": "找不到任務"}), 404
    return render_template("dashboard.html", active="dashboard", uploaded_files=[], cancer_name_translations=_get_cancer_name_translations(), pbi_publish_path="", formats=[], preview_task=task, preview_payload=payload)
@dashboard_bp.route("/comparison-preview/<task_id>")
@login_required
def comparison_preview(task_id):
    from modules.blueprint.dashboard.llm_tasks import get_llm_task_payload
    task = get_llm_task(task_id, session.get("id"))
    payload = get_llm_task_payload(task_id, session.get("id"))
    if not task or not payload or task.get("TaskType") != "comparison_report":
        return jsonify({"success": False, "error": "找不到年度比較任務"}), 404
    return render_template("compare.html", active="compare", uploaded_files=[], cancer_name_translations=_get_cancer_name_translations(), formats=[], preview_task=task, preview_payload=payload)
@dashboard_bp.route("/dashboard/upload", methods=["POST"])
@login_required
def dashboard_upload():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "未選擇檔案"}), 400
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in ("txt", "csv", "xls", "xlsx"):
        return jsonify({"ok": False, "error": "僅接受 .txt、.csv、.xls 或 .xlsx 格式"}), 400
    input_scheme = str(request.form.get("input_scheme", "")).strip()
    format_id = str(request.form.get("format_id", "")).strip()
    txt_has_header = str(request.form.get("txt_has_header", "")).strip().lower() == "true"
    if not format_id:
        return jsonify({"ok": False, "error": "請先選擇申報欄位格式。"}), 400
    extra_fields_raw = request.form.get("extra_fields")
    extra_fields = None
    if extra_fields_raw is not None:
        try:
            extra_fields = json.loads(extra_fields_raw)
        except json.JSONDecodeError:
            return jsonify({"ok": False, "error": "未匹配欄位設定格式不正確"}), 400
        if not isinstance(extra_fields, list):
            return jsonify({"ok": False, "error": "未匹配欄位設定格式不正確"}), 400
    raw_filename = f.filename or ""
    basename = os.path.basename(raw_filename)
    filename = re.sub(r'[\\/:*?"<>|\s]', '_', basename)
    if not filename.strip() or filename == f".{ext}":
        filename = f"uploaded_file.{ext}"
    user_id = session.get("id")
    file_id = _dashboard_upload_id(f, user_id, input_scheme, format_id, extra_fields, txt_has_header)
    existing_name = _get_dashboard_file_by_id(file_id, user_id)
    if existing_name:
        logging.info("Dashboard upload retry returned existing file %s for user %s", file_id, user_id)
        return jsonify({"ok": True, "filename": existing_name, "file_id": file_id, "deduplicated": True})
    storage_name = f"{file_id}{os.path.splitext(filename)[1].lower()}"
    storage_path = _dashboard_storage_path(file_id, storage_name)
    save_path = _absolute_dashboard_path(storage_path)
    os.makedirs(os.path.dirname(save_path), exist_ok=True)
    started_at = time.monotonic()
    f.save(save_path)
    try:
        normalized_path = validate_and_normalize_dashboard_upload(
            save_path,
            ext,
            input_scheme,
            get_conn,
            extra_fields,
            format_id=format_id,
            txt_has_header=txt_has_header,
        )
        if normalized_path != save_path:
            save_path = normalized_path
            storage_path = os.path.relpath(save_path, DASHBOARD_DATA)
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute("""INSERT INTO dbo.DashboardFile (FileID, UserID, DisplayName, StoragePath) VALUES (?, ?, ?, ?)""", (file_id, str(user_id), filename, storage_path))
        conn.commit()
        conn.close()
    except ValueError as error:
        if os.path.isfile(save_path):
            os.remove(save_path)
        return jsonify({"ok": False, "error": str(error)}), 400
    except Exception:
        if os.path.isfile(save_path):
            os.remove(save_path)
        raise
    logging.info("Dashboard upload: %s saved for user %s in %.2fs", filename, user_id, time.monotonic() - started_at)
    return jsonify({"ok": True, "filename": filename, "file_id": file_id})

@dashboard_bp.route("/dashboard/input-preview", methods=["POST"])
@login_required
def dashboard_input_preview():
    uploaded_file = request.files.get("file")
    if not uploaded_file or not uploaded_file.filename:
        return jsonify({"ok": False, "error": "請先選擇檔案"}), 400
    extension = uploaded_file.filename.rsplit(".", 1)[-1].lower() if "." in uploaded_file.filename else ""
    if extension not in ("txt", "csv", "xls", "xlsx"):
        return jsonify({"ok": False, "error": "僅接受 .txt、.csv、.xls 或 .xlsx 格式"}), 400
    input_scheme = str(request.form.get("input_scheme", "")).strip()
    format_id = str(request.form.get("format_id", "")).strip()
    txt_has_header = str(request.form.get("txt_has_header", "")).strip().lower() == "true"
    if not format_id:
        return jsonify({"ok": False, "error": "請先選擇申報欄位格式。"}), 400
    try:
        result = preview_dashboard_upload(
            uploaded_file.stream,
            extension,
            input_scheme,
            get_conn,
            format_id=format_id,
            txt_has_header=txt_has_header,
        )
        return jsonify({"ok": True, **result})
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400


@dashboard_bp.route('/api/dashboard/year_range', methods=['POST'])
@login_required
def dashboard_year_range():
    data = request.json or {}
    file_id = data.get("file_id", "")
    owned_file = _get_owned_dashboard_file(file_id, session.get("id"))
    if not owned_file:
        return jsonify({"ok": False, "error": "未選擇檔案"}), 400
    fpath = _absolute_dashboard_path(owned_file["storage_path"])
    if not os.path.isfile(fpath):
        return jsonify({"ok": False, "error": "檔案不存在"}), 404

    try:
        from modules.blueprint.dashboard.chart_analytics import _read_dashboard_excel, get_column_names
        df = _read_dashboard_excel(owned_file["storage_path"])
        cols = get_column_names(df)
        year_col = cols.get("year_col")
        if not year_col or year_col not in df.columns:
            return jsonify({"ok": False, "error": "找不到診斷年度欄位"}), 400

        years = pd.to_numeric(df[year_col].astype(str).str[:4], errors="coerce").dropna()
        if years.empty:
            return jsonify({"ok": False, "error": "查無符合條件資料！"}), 400

        return jsonify({
            "ok": True,
            "year_start": int(years.min()),
            "year_end": int(years.max())
        }), 200
    except Exception as e:
        logging.error(f"Error reading dashboard year range: {e}")
        return jsonify({"ok": False, "error": str(e)}), 500

def _delete_owned_dashboard_file(file_id, user_id):
    owned_file = _get_owned_dashboard_file(file_id, user_id)
    if not owned_file:
        return False, "找不到指定檔案。"
    fpath = _absolute_dashboard_path(owned_file["storage_path"])
    if not os.path.isfile(fpath):
        return False, "檔案不存在。"
    last_error = None
    for attempt in range(3):
        try:
            os.remove(fpath)
            last_error = None
            break
        except PermissionError as error:
            last_error = error
            if attempt < 2:
                time.sleep(0.5)
    if last_error:
        logging.warning("Dashboard delete deferred because file remains locked: %s", fpath)
        return False, "檔案目前正由其他程式使用，請關閉 Excel 或稍候再試。"
    try:
        os.rmdir(os.path.dirname(fpath))
    except OSError:
        pass
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM dbo.DashboardFile WHERE FileID = ? AND UserID = ?", (str(file_id), str(user_id)))
    conn.commit()
    conn.close()
    logging.info(f"Dashboard delete: {file_id}")
    return True, None


@dashboard_bp.route("/dashboard/delete", methods=["POST"])
@login_required
def dashboard_delete():
    data = request.json or {}
    file_id = data.get("file_id", "")
    ok, error = _delete_owned_dashboard_file(file_id, session.get("id"))
    if not ok:
        return jsonify({"ok": False, "error": error}), 400
    return jsonify({"ok": True})


@dashboard_bp.route("/dashboard/delete-batch", methods=["POST"])
@login_required
def dashboard_batch_delete():
    data = request.json or {}
    file_ids = data.get("file_ids") or []
    if not isinstance(file_ids, list):
        return jsonify({"ok": False, "error": "刪除項目格式不正確。"}), 400

    unique_file_ids = list(dict.fromkeys(str(file_id).strip() for file_id in file_ids if str(file_id).strip()))
    if not unique_file_ids:
        return jsonify({"ok": False, "error": "請先勾選欲刪除的檔案。"}), 400

    deleted = 0
    failures = []
    for file_id in unique_file_ids:
        ok, error = _delete_owned_dashboard_file(file_id, session.get("id"))
        if ok:
            deleted += 1
        else:
            failures.append(error)

    return jsonify({"ok": not failures, "deleted": deleted, "error": "；".join(dict.fromkeys(failures)) if failures else None})

@dashboard_bp.route("/api/chart_insight", methods=["POST"])
@login_required
def chart_insight_route():
    try:
        data = request.json or {}
        owned_file = _get_owned_dashboard_file(data.get("file_id", ""), session.get("id"))
        data["_document_label"] = owned_file["name"] if owned_file else "年報分析"
        return jsonify({"success": True, **create_llm_task(session.get("id"), "chart", data)}), 202
    except Exception as exc:
        logging.exception("Unable to queue chart insight")
        return jsonify({"success": False, "error": str(exc)}), 500

@dashboard_bp.route("/api/dashboard/annual-report-job", methods=["POST"])
@login_required
def annual_report_job_route():
    try:
        data = request.json or {}
        items = data.get("items", [])
        if not isinstance(items, list) or not items:
            return jsonify({"success": False, "error": "沒有可分析的圖表項目"}), 400
        owned_file = _get_owned_dashboard_file(data.get('file_id', ''), session.get('id'))
        data['_document_label'] = owned_file['name'] if owned_file else (data.get('_document_label') or '年報分析')
        data['job_title'] = '年報分析'
        return jsonify({"success": True, **create_llm_task(session.get("id"), "annual_report", data)}), 202
    except Exception as exc:
        logging.exception("Unable to queue annual report")
        return jsonify({"success": False, "error": str(exc)}), 500
@dashboard_bp.route("/api/dashboard/comparison-report-job", methods=["POST"])
@login_required
def comparison_report_job_route():
    try:
        data = request.json or {}
        items = data.get("items", [])
        if not isinstance(items, list) or not items:
            return jsonify({"success": False, "error": "請至少選擇一個比較分析項目"}), 400
        main_file = _get_owned_dashboard_file(data.get("main_file_id", ""), session.get("id"))
        target_file = _get_owned_dashboard_file(data.get("target_file_id", ""), session.get("id"))
        main_name = main_file["name"] if main_file else "基準資料"
        target_name = target_file["name"] if target_file else "比較資料"
        data["_document_label"] = f"{main_name} vs {target_name}"
        data["job_title"] = "年度比較"
        return jsonify({"success": True, **create_llm_task(session.get("id"), "comparison_report", data)}), 202
    except Exception as exc:
        logging.exception("Unable to queue comparison report")
        return jsonify({"success": False, "error": str(exc)}), 500
@dashboard_bp.route("/api/dashboard/compare_insight", methods=["POST"])
@login_required
def compare_insight_route():
    try:
        data = request.json or {}
        return jsonify({"success": True, **create_llm_task(session.get("id"), "compare", data)}), 202
    except Exception as exc:
        logging.exception("Unable to queue comparison insight")
        return jsonify({"success": False, "error": str(exc)}), 500

@dashboard_bp.route("/api/llm-tasks/<task_id>", methods=["GET", "DELETE"])
@login_required
def llm_task_status(task_id):
    if request.method == "DELETE":
        from modules.blueprint.dashboard.llm_tasks import delete_llm_task
        deleted = delete_llm_task(task_id, session.get("id"))
        return jsonify({"success": deleted})

    task = get_llm_task(task_id, session.get("id"))
    if not task: return jsonify({"success": False, "error": "找不到任務"}), 404
    return jsonify({"success": True, "task": task})

@dashboard_bp.route("/api/llm-tasks/<task_id>/regenerate/<item_id>", methods=["POST"])
@login_required
def regenerate_annual_report_item(task_id, item_id):
    from modules.blueprint.dashboard.llm_tasks import requeue_annual_report_item
    if not requeue_annual_report_item(task_id, session.get("id"), item_id):
        return jsonify({"success": False, "error": "圖表敘述尚未完成或不存在"}), 409
    return jsonify({"success": True, "task": get_llm_task(task_id, session.get("id"))})
@dashboard_bp.route("/api/llm-tasks/<task_id>/preview")
@login_required
def llm_task_preview(task_id):
    task = get_llm_task(task_id, session.get("id"))
    if not task or not task.get("preview_available"):
        return jsonify({"success": False, "error": "找不到圖表預覽"}), 404
    from modules.blueprint.dashboard.llm_tasks import get_llm_task_directory
    return send_from_directory(get_llm_task_directory(task['TaskType'], task_id), "chart_preview.png", mimetype="image/png")

@dashboard_bp.route("/api/llm-tasks")
@login_required
def llm_task_history():
    try:
        limit = int(request.args.get("limit", 20))
        offset = int(request.args.get("offset", 0))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "分頁參數格式錯誤"}), 400
    tasks, has_more = list_llm_tasks(session.get("id"), limit, offset)
    return jsonify({"success": True, "tasks": tasks, "has_more": has_more})
@dashboard_bp.route('/api/favorites', methods=['GET'])
@login_required
def get_favorites():
    db_id = session.get("id")
    user_favs = load_user_favorites(db_id)
    return jsonify({"ok": True, "favorites": user_favs}), 200

@dashboard_bp.route('/api/favorites', methods=['POST'])
@login_required
def add_favorite():
    db_id = session.get("id")
    data = request.json or {}
    name = data.get("name", "").strip()
    behavior = data.get("behavior", "")
    cancers = data.get("cancers", [])
    main_category = data.get("main_category", "")
    sub_category = data.get("sub_category", "")
    stage_options = data.get("stage_options", [])
    stage_mode = data.get("stage_mode", [])
    treatment_options = data.get("treatment_options", [])
    user_favs = load_user_favorites(db_id)
    
    if any(f.get("name") == name for f in user_favs):
        return jsonify({"ok": False, "error": "已有相同的最愛範本名稱"}), 400
        
    max_id = max([f.get("id", 0) for f in user_favs], default=0)
    new_id = max_id + 1
    new_fav = {"id": new_id,"name": name,"behavior": behavior,"cancers": cancers, "main_category": main_category, "sub_category": sub_category, "stage_options": stage_options, "stage_mode": stage_mode, "treatment_options": treatment_options}
    user_favs.append(new_fav)
    save_user_favorites(db_id, user_favs)
    return jsonify({"ok": True, "favorite": new_fav}), 200


@dashboard_bp.route('/api/favorites/<int:fav_id>', methods=['PUT'])
@login_required
def rename_favorite(fav_id):
    db_id = session.get("id")
    data = request.json or {}
    name = data.get("name", "").strip()
    if not name:
        return jsonify({"ok": False, "error": "請輸入新範本名稱"}), 400
     
    user_favs = load_user_favorites(db_id)
    if any(f.get("name") == name and f.get("id") != fav_id for f in user_favs):
        return jsonify({"ok": False, "error": "已有相同的最愛範本名稱"}), 400
       
    for f in user_favs:
        if f.get("id") == fav_id:
            f["name"] = name
            break     
    save_user_favorites(db_id, user_favs)
    return jsonify({"ok": True}), 200

@dashboard_bp.route('/api/favorites/<int:fav_id>', methods=['DELETE'])
@login_required
def delete_favorite(fav_id):
    db_id = session.get("id")
    user_favs = load_user_favorites(db_id)
    new_user_favs = [f for f in user_favs if f.get("id") != fav_id]
    if len(new_user_favs) == len(user_favs):
        return jsonify({"ok": False, "error": "找不到該最愛範本"}), 404      
    save_user_favorites(db_id, new_user_favs)
    return jsonify({"ok": True}), 200

@dashboard_bp.route('/api/dashboard/analyze_file', methods=['POST'])
@login_required
def analyze_dashboard_file_route():
    data = request.json or {}
    file_id = data.get("file_id", "")
    cancers = data.get("cancers", [])
    year_start = data.get("year_start", "")
    year_end = data.get("year_end", "")
    behavior = data.get("behavior", "")
    analysis_items = data.get("analysis_items", [])
    stage_options = data.get("stage_options", [])
    report_cancers = data.get("report_cancers", [])

    if not isinstance(cancers, list) or not cancers:
        return jsonify({"ok": False, "error": "請先選擇癌別"}), 400
    if not isinstance(analysis_items, list) or not analysis_items:
        return jsonify({"ok": False, "error": "請至少選擇一個分析項目"}), 400
    if not str(year_start).strip() or not str(year_end).strip() or not str(behavior).strip():
        return jsonify({"ok": False, "error": "請先完成年度與性態碼設定"}), 400
    
    owned_file = _get_owned_dashboard_file(file_id, session.get("id"))
    if not owned_file:
        return jsonify({"ok": False, "error": "未提供檔案名稱"}), 400
        
    try:
        from modules.blueprint.dashboard.chart_analytics import (
            _read_dashboard_excel,
            analyze_dashboard_file,
            get_column_names,
        )
        if isinstance(report_cancers, list) and report_cancers:
            translations = _get_cancer_name_translations()
            report_keys = []
            seen = set()
            for raw_key in report_cancers:
                key = str(raw_key or "").strip()
                if key and key not in seen and key in translations:
                    seen.add(key)
                    report_keys.append(key)

            if report_keys:
                source_df = _read_dashboard_excel(owned_file["storage_path"])
                cols = get_column_names(source_df)
                reports = []
                for key in report_keys:
                    reports.append({
                        "key": key,
                        "title": translations[key]["zh"],
                        "title_en": translations[key]["en"],
                        "data": analyze_dashboard_file(
                            owned_file["storage_path"], [key], year_start, year_end, behavior,
                            analysis_items, source_df=source_df.copy(), cols=cols,
                            stage_options=stage_options,
                        ),
                    })
                return jsonify({"ok": True, "data": {"reports": reports}}), 200

        chart_data = analyze_dashboard_file(
            owned_file["storage_path"], cancers, year_start, year_end, behavior, analysis_items,
            stage_options=stage_options,
        )
        return jsonify({"ok": True, "data": chart_data}), 200
    except Exception as e:
        import logging
        logging.error(f"Error analyzing dashboard file: {e}")
        return jsonify({"ok": False, "error": str(e)}), 500


@dashboard_bp.route('/api/dashboard/publish_pbi', methods=['POST'])
@login_required
def publish_dashboard_selection_to_pbi():
    data = request.json or {}
    file_id = data.get("file_id", "")
    cancers = data.get("cancers", [])
    year_start = str(data.get("year_start", "")).strip()
    year_end = str(data.get("year_end", "")).strip()
    behavior = str(data.get("behavior", "")).strip()
    owned_file = _get_owned_dashboard_file(file_id, session.get("id"))
    if not owned_file:
        return jsonify({"ok": False, "error": "找不到已選擇的年報檔案"}), 400
    if not year_start or not year_end or not cancers:
        return jsonify({"ok": False, "error": "請先完成年度、性態碼與癌別選擇"}), 400

    publish_path = get_pbi_publish_path()
    if not publish_path:
        return jsonify({"ok": False, "error": "尚未設定 Power BI 發布路徑，請先完成設定"}), 400

    try:
        from modules.blueprint.dashboard.pbi_export import export_pbi_dataset
        result = export_pbi_dataset(
            _absolute_dashboard_path(owned_file["storage_path"]),
            publish_path,
            cancers=cancers,
            year_start=year_start,
            year_end=year_end,
            behavior=behavior,
        )
        logging.info("Dashboard selection published to PBI by user %s: %s rows", session.get("userid"), result["rows"])
        return jsonify({"ok": True, "rows": result["rows"], "message": "已更新 Power BI 發布資料，報表將於下一次刷新後顯示。"})
    except Exception as exc:
        logging.exception("Failed to publish dashboard selection to PBI")
        return jsonify({"ok": False, "error": str(exc)}), 500


@dashboard_bp.route('/api/dashboard/download_pbi_dataset', methods=['POST'])
@login_required
def download_dashboard_pbi_dataset():
    """Generate the filtered Excel dataset and download it to the browser."""
    data = request.get_json(silent=True) or {}
    file_id = data.get("file_id", "")
    cancers = data.get("cancers", [])
    cancer_title = str(data.get("cancer_title", "")).strip()
    year_start = str(data.get("year_start", "")).strip()
    year_end = str(data.get("year_end", "")).strip()
    behavior = str(data.get("behavior", "")).strip()
    owned_file = _get_owned_dashboard_file(file_id, session.get("id"))
    if not owned_file:
        return jsonify({"ok": False, "error": "找不到已選擇的年報檔案。"}), 400
    if not year_start or not year_end or not behavior or not isinstance(cancers, list) or not cancers:
        return jsonify({"ok": False, "error": "請先完成檔案、年度、性態碼與癌別選擇。"}), 400

    output_dir = Path(tempfile.mkdtemp(prefix="pbi-dataset-", dir=DASHBOARD_DATA))
    output_path = output_dir / "powerbi_dataset.xlsx"
    try:
        from modules.blueprint.dashboard.pbi_export import export_pbi_dataset
        result = export_pbi_dataset(
            _absolute_dashboard_path(owned_file["storage_path"]),
            output_path,
            cancers=cancers,
            year_start=year_start,
            year_end=year_end,
            behavior=behavior,
            separate_cancer_sheets=True,
            preserve_registry_text=True,
        )
        # Keep the completed workbook in memory while it is sent.  This avoids
        # a Windows file-lock race with cleanup of the temporary directory.
        workbook = BytesIO(output_path.read_bytes())
        shutil.rmtree(output_dir, ignore_errors=True)
        workbook.seek(0)
        response = send_file(
            workbook,
            as_attachment=True,
            download_name=f"{cancer_title if cancer_title and cancer_title != 'XX' else 'dataset'}_dataset.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        logging.info("Excel dataset downloaded by user %s: %s rows", session.get("userid"), result["rows"])
        return response
    except (ValueError, FileNotFoundError, OSError) as exc:
        shutil.rmtree(output_dir, ignore_errors=True)
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        shutil.rmtree(output_dir, ignore_errors=True)
        logging.exception("Failed to create downloadable Excel dataset")
        return jsonify({"ok": False, "error": f"Excel 資料檔產生失敗：{exc}"}), 500


@dashboard_bp.route('/api/dashboard/export_pbip', methods=['POST'])
@login_required
def export_dashboard_pbip():
    from modules.blueprint.dashboard.pbip_export import (
        TOPIC_PAGES, PbipExportError, create_filtered_pbip,
    )

    data = request.get_json(silent=True) or {}
    file_id = str(data.get('file_id') or '')
    cancers = data.get('cancers')
    topics = data.get('analysis_items')
    year_start = str(data.get('year_start') or '').strip()
    year_end = str(data.get('year_end') or '').strip()
    behavior = str(data.get('behavior') or '').strip()
    if not isinstance(cancers, list) or not cancers or not all(isinstance(x, str) for x in cancers):
        return jsonify({'ok': False, 'error': '請先選擇癌別。'}), 400
    if not isinstance(topics, list) or not topics or not all(isinstance(x, str) for x in topics):
        return jsonify({'ok': False, 'error': '請先選擇分析主題。'}), 400
    if set(topics).difference(TOPIC_PAGES):
        return jsonify({'ok': False, 'error': '目前 PBIP 公版只支援：' + '、'.join(TOPIC_PAGES)}), 400
    if (len(year_start) != 4 or not year_start.isdigit() or len(year_end) != 4
            or not year_end.isdigit() or int(year_start) > int(year_end)):
        return jsonify({'ok': False, 'error': '請選擇有效的起始與結束年度。'}), 400
    if not behavior:
        return jsonify({'ok': False, 'error': '請先選擇性態碼。'}), 400
    owned_file = _get_owned_dashboard_file(file_id, session.get('id'))
    if not owned_file:
        return jsonify({'ok': False, 'error': '找不到您選擇的年報檔案。'}), 404
    if not PBIP_EXPORT_LOCK.acquire(blocking=False):
        return jsonify({'ok': False, 'error': '另一份 Power BI 專案正在產生，請稍後再試。'}), 409

    output_dir = None

    def discard_failed_output():
        if (output_dir is not None and output_dir.is_dir()
                and output_dir.parent.resolve() == PBIP_EXPORT_ROOT.resolve()
                and re.fullmatch(r'[0-9a-f]{32}', output_dir.name)):
            try:
                shutil.rmtree(output_dir)
            except OSError:
                logging.warning('Could not remove failed PBIP temporary output: %s', output_dir)

    try:
        job_id = uuid.uuid4().hex
        output_dir = PBIP_EXPORT_ROOT / job_id
        result = create_filtered_pbip(
            _absolute_dashboard_path(owned_file['storage_path']), output_dir,
            cancers=cancers, year_start=year_start, year_end=year_end,
            behavior=behavior, topics=topics,
        )
        signer = URLSafeTimedSerializer(current_app.secret_key, salt='dashboard-pbip-download')
        token = signer.dumps({'job': job_id, 'user': str(session.get('id'))})
        logging.info('PBIP generated for user %s: %s rows', session.get('id'), result['rows'])
        return jsonify({
            'ok': True, 'rows': result['rows'], 'pages': result['pages'],
            'download_url': url_for('dashboard.download_dashboard_pbip', token=token),
        })
    except (ValueError, FileNotFoundError, PbipExportError) as exc:
        discard_failed_output()
        return jsonify({'ok': False, 'error': str(exc)}), 400
    except Exception as exc:
        logging.exception('Failed to create dashboard PBIP')
        discard_failed_output()
        return jsonify({
            'ok': False,
            'error': f'PBIP 產生失敗：{exc}',
        }), 500
    finally:
        PBIP_EXPORT_LOCK.release()


@dashboard_bp.route('/api/dashboard/pbip_download/<token>')
@login_required
def download_dashboard_pbip(token):
    signer = URLSafeTimedSerializer(current_app.secret_key, salt='dashboard-pbip-download')
    try:
        payload = signer.loads(token, max_age=3600)
    except (BadSignature, SignatureExpired):
        return jsonify({'ok': False, 'error': '下載連結已失效，請重新產生 Power BI 專案。'}), 403
    job_id = payload.get('job')
    if payload.get('user') != str(session.get('id')) or not isinstance(job_id, str) or not re.fullmatch(r'[0-9a-f]{32}', job_id):
        return jsonify({'ok': False, 'error': '無權下載此 Power BI 專案。'}), 403
    file_path = PBIP_EXPORT_ROOT / job_id / 'cancer_annual_report_pbip.zip'
    if not file_path.is_file():
        return jsonify({'ok': False, 'error': '找不到已產生的 Power BI 專案。'}), 404
    return send_file(file_path, as_attachment=True, download_name='cancer_annual_report_pbip.zip', mimetype='application/zip')


@dashboard_bp.route('/api/dashboard/pbi_settings', methods=['GET'])
@login_required
def get_pbi_settings_route():
    settings = get_pbi_publish_settings()
    return jsonify({"ok": True, "settings": settings})


@dashboard_bp.route('/api/dashboard/pbi_settings', methods=['PUT'])
@login_required
def save_pbi_settings_route():
    path = (request.json or {}).get("publish_path", "")
    try:
        settings = save_pbi_publish_path(path, session.get("userid") or session.get("id"))
        return jsonify({"ok": True, "settings": settings})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        logging.exception("Failed to save Power BI publish settings")
        return jsonify({"ok": False, "error": str(exc)}), 500

@dashboard_bp.route('/api/dashboard/file_years', methods=['POST'])
@login_required
def dashboard_file_years_route():
    data = request.json or {}
    file_id = data.get("file_id", "")
    year_start = str(data.get("year_start", "")).strip()
    year_end = str(data.get("year_end", "")).strip()
    owned_file = _get_owned_dashboard_file(file_id, session.get("id"))
    if not owned_file:
        return jsonify({"ok": False, "error": "未提供檔案名稱"}), 400

    try:
        from modules.blueprint.dashboard.chart_analytics import (
            _read_dashboard_excel,
            get_column_names,
            get_dashboard_file_preview,
            get_dashboard_file_years,
        )
        source_df = _read_dashboard_excel(owned_file["storage_path"])
        cols = get_column_names(source_df)
        years = get_dashboard_file_years(owned_file["storage_path"], source_df, cols)
        preview = get_dashboard_file_preview(
            owned_file["storage_path"], 10, year_start, year_end, source_df, cols
        )
        return jsonify({"ok": True, "years": years, "preview": preview}), 200
    except Exception as e:
        logging.error(f"Error detecting dashboard file years: {e}")
        return jsonify({"ok": False, "error": str(e)}), 500

@dashboard_bp.route('/api/dashboard/compare', methods=['POST'])
@login_required
def compare_dashboard_files_route():
    data = request.json or {}
    main_file_id = data.get("main_file_id", "")
    target_file_id = data.get("target_file_id", "")
    main_year = str(data.get("main_year", "")).strip()
    target_year = str(data.get("target_year", "")).strip()
    main_year_end = str(data.get("main_year_end", "")).strip()
    target_year_end = str(data.get("target_year_end", "")).strip()
    compare_mode = str(data.get("compare_mode", "single")).strip()
    behavior = data.get("behavior", "")
    cancers = data.get("cancers", [])
    report_cancers = data.get("report_cancers", [])
    compare_items = data.get("compare_items", [])
    stage_options = data.get("stage_options", [])
    if not isinstance(compare_items, list):
        return jsonify({"ok": False, "error": "分析項目格式錯誤"}), 400
    if not isinstance(report_cancers, list):
        return jsonify({"ok": False, "error": "癌別結果格式錯誤"}), 400
    if not isinstance(stage_options, list):
        return jsonify({"ok": False, "error": "期別選項格式錯誤"}), 400
    stage_options = [
        option for option in stage_options
        if isinstance(option, dict)
        and str(option.get("system", "")).strip()
        and str(option.get("option", "")).strip()
    ]
    if compare_items and any(str(item).endswith("期別") for item in compare_items) and not stage_options:
        return jsonify({"ok": False, "error": "請至少選擇一個分期系統及表圖類型"}), 400

    main_file = _get_owned_dashboard_file(main_file_id, session.get("id"))
    target_file = _get_owned_dashboard_file(target_file_id, session.get("id"))
    if not main_file or not target_file:
        return jsonify({"ok": False, "error": "請選擇基準期資料與比較期資料"}), 400
    if compare_mode not in {"single", "range"}:
        return jsonify({"ok": False, "error": "比較模式不正確"}), 400
    if compare_mode == "single":
        main_year_end = main_year
        target_year_end = target_year
    if not main_year or not target_year or not main_year_end or not target_year_end:
        return jsonify({"ok": False, "error": "請選擇基準期資料與比較期資料的年度"}), 400
    if not all(year.isdigit() for year in (main_year, target_year, main_year_end, target_year_end)):
        return jsonify({"ok": False, "error": "年度格式不正確"}), 400
    if int(main_year) > int(main_year_end) or int(target_year) > int(target_year_end):
        return jsonify({"ok": False, "error": "起始年度不可晚於結束年度"}), 400
    if main_file_id == target_file_id and main_year == target_year and main_year_end == target_year_end:
        return jsonify({"ok": False, "error": "同一份 Excel 比較時，基準期間與比較期間不可相同"}), 400
    if not behavior:
        return jsonify({"ok": False, "error": "請選擇性態碼"}), 400
    if not cancers:
        return jsonify({"ok": False, "error": "請選擇癌別"}), 400
    if not compare_items:
        return jsonify({"ok": False, "error": "請選擇分析項目"}), 400

    try:
        from modules.blueprint.dashboard.chart_analytics import compare_dashboard_files, get_dashboard_file_years
        translations = _get_cancer_name_translations()
        report_cancers = list(dict.fromkeys(
            key for key in (str(value or "").strip() for value in report_cancers)
            if key in translations
        ))
        main_years = get_dashboard_file_years(main_file["storage_path"])
        target_years = get_dashboard_file_years(target_file["storage_path"])
        if (int(main_year) not in main_years or int(main_year_end) not in main_years
                or int(target_year) not in target_years or int(target_year_end) not in target_years):
            return jsonify({"ok": False, "error": "選擇的年度不在 Excel 資料範圍內"}), 400

        result = compare_dashboard_files(
            main_file["storage_path"], target_file["storage_path"], behavior, cancers, compare_items,
            main_year, target_year, main_year_end, target_year_end, compare_mode, stage_options,
            report_cancers,
        )
        _decorate_comparison_reports(result, translations)
        return jsonify({"ok": True, "data": result}), 200
    except Exception as e:
        logging.error(f"Error comparing dashboard files: {e}")
        return jsonify({"ok": False, "error": str(e)}), 500



@dashboard_bp.route('/dashboard/export_report', methods=['GET'])
@login_required
def export_report_page():
    return render_template('export_report.html', active='dashboard', export_draft_id=request.args.get('draft_id', ''))


@dashboard_bp.route('/api/dashboard/export-drafts', methods=['POST'])
@login_required
def create_export_draft():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get('languages'), dict):
        return jsonify({'success': False, 'error': '匯出資料格式錯誤'}), 400

    owner_id = session.get('id')
    _cleanup_export_drafts(owner_id)
    draft_id = uuid.uuid4().hex
    draft_path = _export_draft_path(owner_id, draft_id)
    temporary_path = draft_path.with_suffix('.tmp')
    try:
        temporary_path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        temporary_path.replace(draft_path)
    except (OSError, TypeError, ValueError) as exc:
        temporary_path.unlink(missing_ok=True)
        logging.exception('Unable to save dashboard export draft')
        return jsonify({'success': False, 'error': f'無法暫存匯出資料：{exc}'}), 500

    return jsonify({'success': True, 'draft_id': draft_id})


@dashboard_bp.route('/api/dashboard/export-drafts/<draft_id>', methods=['GET', 'DELETE'])
@login_required
def export_draft(draft_id):
    draft_path = _export_draft_path(session.get('id'), draft_id)
    if draft_path is None or not draft_path.is_file():
        return jsonify({'success': False, 'error': '找不到匯出資料，請回到年報重新準備。'}), 404

    if request.method == 'DELETE':
        draft_path.unlink(missing_ok=True)
        return jsonify({'success': True})

    try:
        return jsonify({'success': True, 'data': json.loads(draft_path.read_text(encoding='utf-8'))})
    except (OSError, ValueError):
        return jsonify({'success': False, 'error': '匯出資料已損毀，請回到年報重新準備。'}), 500

@dashboard_bp.route('/api/dashboard/export', methods=['POST'])
@login_required
def export_report_api():
    data = request.json or {}
    format_pdf = data.get('format_pdf', True)
    format_word = data.get('format_word', False)
    charts = data.get('charts', [])
    export_language = data.get('export_language', 'zh-TW')
    
    if not charts:
        return jsonify({'ok': False, 'error': '沒有圖表資料可匯出'}), 400
        
    output_dir = os.path.join(DASHBOARD_DATA, 'exports')
    
    try:
        file_obj, mimetype, dl_name = generate_export_files(
            format_pdf, format_word, charts, output_dir, export_language
        )
        if file_obj:
            return send_file(file_obj, mimetype=mimetype, as_attachment=True, download_name=dl_name)
        else:
            return jsonify({'ok': False, 'error': '無法產生匯出檔案'}), 500
    except Exception as e:
        import logging
        logging.error(f'Export error: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


_EXPORT_JOB_ID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


@dashboard_bp.route('/api/dashboard/export-jobs', methods=['POST'])
@login_required
def export_job_create():
    data = request.json or {}
    charts = data.get('charts', [])
    if not charts:
        return jsonify({'ok': False, 'error': '沒有圖表資料可匯出'}), 400
    from modules.blueprint.dashboard.export_tasks import create_export_task
    payload = {
        'format_pdf': data.get('format_pdf', True),
        'format_word': data.get('format_word', False),
        'export_language': data.get('export_language', 'zh-TW'),
        'charts': charts,
    }
    try:
        result = create_export_task(session.get('id'), payload)
    except Exception as exc:
        logging.exception('Unable to queue export')
        return jsonify({'ok': False, 'error': str(exc)}), 500
    return jsonify({'ok': True, **result}), 202


@dashboard_bp.route('/api/dashboard/export-jobs/<task_id>/status', methods=['GET'])
@login_required
def export_job_status(task_id):
    if not _EXPORT_JOB_ID.fullmatch(str(task_id)):
        return jsonify({'ok': False, 'error': '找不到匯出工作'}), 404
    from modules.blueprint.dashboard.export_tasks import get_export_task
    task = get_export_task(task_id, session.get('id'))
    if not task:
        return jsonify({'ok': False, 'error': '找不到匯出工作'}), 404
    return jsonify({'ok': True, **task})


@dashboard_bp.route('/api/dashboard/export-jobs/<task_id>/download', methods=['GET'])
@login_required
def export_job_download(task_id):
    if not _EXPORT_JOB_ID.fullmatch(str(task_id)):
        return jsonify({'ok': False, 'error': '匯出檔案尚未完成或不存在'}), 404
    from modules.blueprint.dashboard.export_tasks import read_export_output
    output = read_export_output(task_id, session.get('id'))
    if not output:
        return jsonify({'ok': False, 'error': '匯出檔案尚未完成或不存在'}), 404
    path, mimetype, download_name = output
    # Preview serves the PDF inline so it renders in the browser tab; everything
    # else (and any non-PDF) downloads as an attachment.
    inline = request.args.get('disposition') == 'inline' and mimetype == 'application/pdf'
    return send_file(str(path), mimetype=mimetype, as_attachment=not inline, download_name=download_name)
