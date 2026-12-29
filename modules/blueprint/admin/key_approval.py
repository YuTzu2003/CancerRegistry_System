import secrets
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from modules.blueprint.auth.key_access import duration_text, scope_text
from modules.blueprint.auth.key_application import application_progress
from modules.services.auth import admin_required, login_required
from modules.services.db import get_conn
from modules.services.audit import write_audit_log

key_approval_bp = Blueprint("key_approval", __name__, template_folder="templates")

HISTORY_LIMIT = 100

def _return_to_approval():
    return redirect(url_for("key_approval.key_approval"))

@key_approval_bp.route("/admin/key-approval")
@login_required
@admin_required
def key_approval():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT application.Application_id, application.UserID, application.Content, application.Usage_days, application.Scopes, application.Start_time, application.End_time, CASE WHEN application.End_time <= GETDATE() THEN 1 ELSE 0 END AS Overdue, application.CreatedAt, COALESCE(NULLIF([user].[Name], ''), N'未設定姓名') AS UserName FROM dbo.User_applications AS application LEFT JOIN dbo.Users AS [user] ON application.UserID = [user].UserID WHERE application.Status = 'Pending' ORDER BY application.CreatedAt ASC")
    columns = [column[0] for column in cursor.description]
    pending_applications = [dict(zip(columns, row)) for row in cursor.fetchall()]
    cursor.execute(
        f"SELECT TOP {HISTORY_LIMIT} application.UserID, application.Content, application.Usage_days, application.Scopes, application.Status, "
        "application.Start_time, application.End_time, application.CreatedAt, application.RejectionReason, application.ReviewedAt, "
        "COALESCE(NULLIF(applicant.[Name], ''), N'未設定姓名') AS UserName, COALESCE(NULLIF(reviewer.[Name], ''), application.ReviewedBy) AS ReviewerName "
        "FROM dbo.User_applications AS application LEFT JOIN dbo.Users AS applicant ON application.UserID = applicant.UserID "
        "LEFT JOIN dbo.Users AS reviewer ON application.ReviewedBy = reviewer.UserID "
        "WHERE application.Status <> 'Pending' ORDER BY COALESCE(application.ReviewedAt, application.CreatedAt) DESC"
    )
    columns = [column[0] for column in cursor.description]
    reviewed_applications = [dict(zip(columns, row)) for row in cursor.fetchall()]
    now = cursor.execute("SELECT GETDATE()").fetchone()[0]
    conn.close()
    for item in reviewed_applications:
        # 到期狀態要等申請者開啟頁面才會寫回資料庫，這裡直接依時間判斷。
        if item["Status"] == "Active" and item["End_time"] and item["End_time"] < now:
            item["Status"] = "Expired"
        item["progress_text"], item["progress_style"] = application_progress(item, now)
    for item in pending_applications + reviewed_applications:
        item["scope_text"] = scope_text(item["Scopes"])
        if item["Start_time"] and item["End_time"]:
            item["duration"] = duration_text(item["Start_time"], item["End_time"])
    return render_template("key_approval.html", active="key_approval", pending_applications=pending_applications, reviewed_applications=reviewed_applications, history_limit=HISTORY_LIMIT)

@key_approval_bp.route("/admin/key-approval/<application_id>/approve", methods=["POST"])
@login_required
@admin_required
def approve(application_id):
    conn = get_conn()
    cursor = conn.cursor()
    # 選好起訖時間的申請，核准後直接生效；以天數申請的舊紀錄仍由使用者啟用。
    cursor.execute(
        "UPDATE dbo.User_applications SET Status = CASE WHEN End_time IS NULL THEN 'Approved' ELSE 'Active' END, API_key = ?, RejectionReason = NULL, ReviewedBy = ?, ReviewedAt = GETDATE() "
        "WHERE Application_id = ? AND Status = 'Pending' AND (End_time IS NULL OR End_time > GETDATE())",
        secrets.token_urlsafe(32), session["userid"], application_id,
    )
    updated = cursor.rowcount
    conn.commit()
    conn.close()
    if updated:
        write_audit_log("key_approval_key_approval_approve", {"application_id": application_id})
        flash("申請已核准，使用者可以在「權限申請」取得金鑰。", "success")
    else:
        flash("無法核准：這筆申請已處理過，或已超過申請的結束時間。", "danger")
    return _return_to_approval()


@key_approval_bp.route("/admin/key-approval/<application_id>/reject", methods=["POST"])
@login_required
@admin_required
def reject(application_id):
    reason = request.form.get("reason", "").strip()
    if not reason or len(reason) > 500:
        flash("請填寫 500 字以內的拒絕原因。", "danger")
        return _return_to_approval()
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE dbo.User_applications SET Status = 'Rejected', RejectionReason = ?, API_key = NULL, ReviewedBy = ?, ReviewedAt = GETDATE() WHERE Application_id = ? AND Status = 'Pending'", reason, session["userid"], application_id)
        updated = cursor.rowcount
        conn.commit()
    finally:
        conn.close()
    if updated:
        write_audit_log("key_approval_key_approval_reject", {"application_id": application_id, "reason": reason})
    flash("申請已拒絕，原因已通知使用者。", "success")
    return _return_to_approval()


@key_approval_bp.route("/admin/key-approval/<application_id>/reactivate", methods=["POST"])
@login_required
@admin_required
def reactivate(application_id):
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE dbo.User_applications SET Status = 'Approved', API_key = ?, "
            "RejectionReason = NULL, Start_time = NULL, End_time = NULL, ReviewedBy = ?, ReviewedAt = GETDATE() "
            "WHERE Application_id = ? AND Status IN ('Rejected', 'Expired')",
            secrets.token_urlsafe(32), session["userid"], application_id,
        )
        updated = cursor.rowcount
        conn.commit()
    finally:
        conn.close()
    if updated:
        write_audit_log("key_approval_key_approval_reactivate", {"application_id": application_id})
    flash("Key 已重新啟用，等待使用者啟用。", "success")
    return _return_to_approval()