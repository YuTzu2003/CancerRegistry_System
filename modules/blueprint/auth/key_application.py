from datetime import datetime, timedelta
from math import ceil

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for
from modules.blueprint.auth.key_access import SCOPE_LABELS, duration_text, scope_text
from modules.services.auth import login_required
from modules.services.db import get_conn
from modules.services.audit import write_audit_log

key_application_bp = Blueprint("key_application", __name__, template_folder="templates")
MAX_USAGE_DAYS = 30


def parse_period(start_text, end_text, now):
    """申請的開始、結束時間，照使用者選的記錄。"""
    try:
        start, end = (datetime.strptime(text.strip()[:16], "%Y-%m-%dT%H:%M") for text in (start_text, end_text))
    except ValueError:
        raise ValueError("請選擇開始時間和結束時間。") from None
    if end <= now:
        raise ValueError("結束時間必須晚於現在。")
    if end <= start:
        raise ValueError("結束時間必須晚於開始時間。")
    if end - start > timedelta(days=MAX_USAGE_DAYS):
        raise ValueError(f"借用時間最長 {MAX_USAGE_DAYS} 天。")
    return start, end


def application_progress(item, now):
    """申請紀錄顯示的狀態：(文字, 顏色)。"""
    status, start, end = item["Status"], item["Start_time"], item["End_time"]
    if status == "Pending":
        return ("待審核，但已超過結束時間", "expired") if end and end <= now else ("待審核", "pending")
    if status == "Approved":
        return "已核准，等待啟用", "approved"
    if status == "Active":
        return ("已核准，尚未到開始時間", "approved") if start and start > now else ("可以使用", "active")
    if status == "Rejected":
        return "審核未通過", "rejected"
    return "已到期", "expired"


def _return_to_applications():
    return redirect(url_for("key_application.application"))

def _application_columns(cursor):
    return [column[0] for column in cursor.description]

@key_application_bp.route("/auth/key-applications")
@login_required
def application():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("UPDATE dbo.User_applications SET Status = 'Expired' WHERE Status = 'Active' AND End_time < GETDATE()")
    cursor.execute("SELECT application.Application_id, application.Content, application.Scopes, application.Usage_days, application.Status, application.Start_time, application.End_time, application.API_key, application.CreatedAt, application.RejectionReason, application.ReviewedAt, COALESCE(NULLIF(reviewer.[Name], ''), application.ReviewedBy) AS ReviewerName FROM dbo.User_applications AS application LEFT JOIN dbo.Users AS reviewer ON application.ReviewedBy = reviewer.UserID WHERE application.UserID = ? ORDER BY application.CreatedAt DESC", session["userid"])
    applications = [dict(zip(_application_columns(cursor), row)) for row in cursor.fetchall()]
    now = cursor.execute("SELECT GETDATE()").fetchone()[0]
    conn.commit()
    conn.close()
    for item in applications:
        item["scope_text"] = scope_text(item["Scopes"])
        item["progress_text"], item["progress_style"] = application_progress(item, now)
        # 還沒有起訖時間的是以天數申請的舊紀錄。
        has_period = item["Start_time"] and item["End_time"]
        item["duration"] = duration_text(item["Start_time"], item["End_time"]) if has_period else f"{item['Usage_days']} 天"
        key = item.pop("API_key", None)
        item["masked_key"] = f"{'*' * 8}{key[-4:]}" if key else "—"
    return render_template("key_application.html", active="application", applications=applications, scope_labels=SCOPE_LABELS, max_days=MAX_USAGE_DAYS)

@key_application_bp.route("/auth/key-applications", methods=["POST"])
@login_required
def create_application():
    content = request.form.get("content", "").strip()
    chosen = request.form.getlist("scopes")
    scopes = ",".join(scope for scope in SCOPE_LABELS if scope in chosen)
    if not content or len(content) > 50:
        flash("請填寫 50 字以內的申請需求。", "danger")
        return _return_to_applications()
    if not scopes:
        flash("請至少勾選一種要修改的資料。", "danger")
        return _return_to_applications()

    conn = get_conn()
    try:
        cursor = conn.cursor()
        now = cursor.execute("SELECT GETDATE()").fetchone()[0]
        try:
            start, end = parse_period(request.form.get("start_time", ""), request.form.get("end_time", ""), now)
        except ValueError as error:
            flash(str(error), "danger")
            return _return_to_applications()
        cursor.execute(
            "INSERT INTO dbo.User_applications (UserID, Content, Usage_days, Scopes, Status, Start_time, End_time) VALUES (?, ?, ?, ?, 'Pending', ?, ?)",
            session["userid"], content, ceil((end - start) / timedelta(days=1)), scopes, start, end,
        )
        conn.commit()
    finally:
        conn.close()
    write_audit_log("key_application_application_create", {"start_time": f"{start:%Y-%m-%d %H:%M}", "end_time": f"{end:%Y-%m-%d %H:%M}", "scopes": scopes})
    flash("權限申請已送出，請等待管理員審核。", "success")
    return _return_to_applications()


@key_application_bp.route("/auth/key-applications/<application_id>/activate", methods=["POST"])
@login_required
def activate_application(application_id):
    """只用於以天數申請的舊紀錄；選好起訖時間的申請，核准後不用再啟用。"""
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("UPDATE dbo.User_applications SET Status = 'Active', Start_time = GETDATE(), End_time = DATEADD(day, Usage_days, GETDATE()) WHERE Application_id = ? AND UserID = ? AND Status = 'Approved'", application_id, session["userid"])
    updated = cursor.rowcount
    conn.commit()
    conn.close()
    if updated:
        write_audit_log("key_application_application_activate", {"application_id": application_id})
    flash("Key 已啟用，借用時間已開始計算。", "success")
    return _return_to_applications()

@key_application_bp.route("/auth/key-applications/<application_id>/delete", methods=["POST"])
@login_required
def delete_application(application_id):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM dbo.User_applications WHERE Application_id = ? AND UserID = ? AND Status = 'Pending'", application_id, session["userid"])
    deleted = cursor.rowcount
    conn.commit()
    conn.close()

    if deleted:
        write_audit_log("key_application_application_delete", {"application_id": application_id})
        flash("申請紀錄已刪除。", "success")
    else:
        flash("管理員已審核的申請不可刪除。", "warning")
    return _return_to_applications()

@key_application_bp.route("/auth/key-applications/<application_id>/key")
@login_required
def copy_key(application_id):
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT API_key FROM dbo.User_applications WHERE Application_id = ? AND UserID = ? AND (Status = 'Approved' OR (Status = 'Active' AND End_time >= GETDATE()))", application_id, session["userid"])
    row = cursor.fetchone()
    conn.close()
    if not row or not row[0]:
        return jsonify({"error": "找不到可複製的 Key。"}), 404
    return jsonify({"key": row[0]})
