import datetime
import json
import logging
import os
import re
import shutil
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from modules.services.db import get_conn
from modules.services.audit import write_audit_log
from modules.services.auth import login_required, admin_required, position_required, password_acceptable, PASSWORD_POLICY_MESSAGE
from werkzeug.security import generate_password_hash

member_bp = Blueprint('member', __name__, template_folder='templates')

@member_bp.route("/member")
@login_required
@admin_required
def member():
    conn = get_conn()
    cursor = conn.cursor()
    cursor.execute("SELECT [ID], [UserID], [Name], [Position], [Location], [Last_login] FROM [dbo].[Users] ORDER BY UserID")
    columns = [column[0] for column in cursor.description]
    users = [dict(zip(columns, row)) for row in cursor.fetchall()]
    for u in users:
        u['ID'] = str(u['ID'])
        if u['Last_login'] and isinstance(u['Last_login'], datetime.datetime):
            u['Last_login'] = u['Last_login'].strftime("%Y/%m/%d %H:%M:%S")
            
    # Login results are stored in dbo.Audit_logs so deployments do not depend on local files.
    cursor.execute("SELECT audit.[CreatedAt] AS login_time, audit.[Action], audit.[User_id], audit.[detail_json], audit.[Remote_addr] AS ip, [user].[UserID], [user].[Name], [user].[Position] FROM dbo.Audit_logs AS audit LEFT JOIN dbo.Users AS [user] ON CONVERT(varchar(36), [user].[ID]) = audit.[User_id] WHERE audit.[Action] IN ('auth_login_success', 'auth_login_failed') ORDER BY audit.[CreatedAt] DESC")
    login_columns = [column[0] for column in cursor.description]
    login_logs = []
    for row in cursor.fetchall():
        log = dict(zip(login_columns, row))
        try:
            detail = json.loads(log["detail_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            detail = {}
        login_time = log["login_time"]
        login_logs.append({
            "login_time": login_time.strftime("%Y/%m/%d %H:%M:%S") if isinstance(login_time, datetime.datetime) else login_time,
            "userid": log["UserID"] or detail.get("login_id", "-"),
            "Name": log["Name"] or "未知",
            "Position": log["Position"] or "未知角色",
            "ip": log["ip"] or "-",
            "success": log["Action"] == "auth_login_success",
            "reason": "登入成功" if log["Action"] == "auth_login_success" else detail.get("reason", "帳號或密碼錯誤"),
        })

    conn.close()
    return render_template("member.html",active="member",users=users,login_logs=login_logs,)

@member_bp.route("/member/tool", methods=["POST"])
@login_required
@admin_required
def admin_save_user():
    user_db_id = request.form.get("id")
    user_id = request.form.get("UserID")
    password = request.form.get("Password")
    name = request.form.get("Name")
    position = request.form.get("Position")
    location = request.form.get("Location")

    if password and not password_acceptable(password):
        flash(PASSWORD_POLICY_MESSAGE, "danger")
        return redirect(url_for("member.member"))

    conn = get_conn()
    cursor = conn.cursor()
    if user_db_id:
        if password:
            cursor.execute("UPDATE [dbo].[Users] SET [UserID]=?, [Password]=?, [Name]=?, [Position]=?, [Location]=? WHERE [ID]=?", (user_id, generate_password_hash(password), name, position, location, user_db_id))
        else:
            cursor.execute("UPDATE [dbo].[Users] SET [UserID]=?, [Name]=?, [Position]=?, [Location]=? WHERE [ID]=?", (user_id, name, position, location, user_db_id))
        flash(f"使用者 {name} 資料已更新", "success")
    elif not password:
        conn.close()
        flash("新增使用者時必須設定密碼", "danger")
        return redirect(url_for("member.member"))
    else:
        cursor.execute("INSERT INTO [dbo].[Users] ([UserID], [Password], [Name], [Position], [Location]) VALUES (?, ?, ?, ?, ?)", (user_id, generate_password_hash(password), name, position, location))
        flash(f"成功新增使用者 {name}", "success")
    conn.commit()
    conn.close()
    action = "member_member_update" if user_db_id else "member_member_create"
    write_audit_log(action, {"target_user": user_id, "name": name, "position": position, "location": location})
    return redirect(url_for("member.member"))

def purge_user_owned_data(cursor, user_db_id, user_login_id):
    cursor.execute("SELECT TaskID, TaskType FROM dbo.LLMTaskWorker WHERE OwnerID = ?", (user_db_id,))
    task_dirs = [(str(row[1]), str(row[0])) for row in cursor.fetchall()]

    cursor.execute("SELECT StoragePath FROM dbo.DashboardFile WHERE UserID = ?", (user_db_id,))
    dashboard_paths = [row[0] for row in cursor.fetchall() if row[0]]

    cursor.execute("SELECT [Path] FROM [Job] WHERE [UserID] = ?", (user_db_id,))
    job_paths = [row[0] for row in cursor.fetchall() if row[0]]

    cursor.execute("DELETE FROM dbo.LLMTaskWorker WHERE OwnerID = ?", (user_db_id,))
    cursor.execute("DELETE FROM dbo.DashboardFile WHERE UserID = ?", (user_db_id,))
    cursor.execute("DELETE FROM [Job] WHERE [UserID] = ?", (user_db_id,))
    if user_login_id:
        cursor.execute("DELETE FROM dbo.User_applications WHERE UserID = ?", (user_login_id,))
    cursor.execute("""
        IF OBJECT_ID(N'dbo.AccountVerificationCodes', N'U') IS NOT NULL
            DELETE FROM dbo.AccountVerificationCodes WHERE UserID = ?
    """, (user_db_id,))
    return task_dirs, dashboard_paths, job_paths


def remove_user_files(task_dirs, dashboard_paths, job_paths):
    from modules.blueprint.dashboard.llm_tasks import _remove_task_directory
    from modules.services.dashboard import _absolute_dashboard_path

    for task_type, task_id in task_dirs:
        try:
            _remove_task_directory(task_type, task_id)
        except Exception:
            logging.warning("Could not remove task directory %s/%s", task_type, task_id, exc_info=True)
    for storage_path in dashboard_paths:
        try:
            fpath = _absolute_dashboard_path(storage_path)
            if fpath and os.path.isfile(fpath):
                os.remove(fpath)
                try:
                    os.rmdir(os.path.dirname(fpath))
                except OSError:
                    pass
        except Exception:
            logging.warning("Could not remove dashboard file %s", storage_path, exc_info=True)
    for path in job_paths:
        fixed_path = path.replace('work/', 'tasks/').replace('work\\', 'tasks\\')
        if os.path.exists(fixed_path):
            shutil.rmtree(fixed_path, ignore_errors=True)


@member_bp.route("/member/delete/<user_id>", methods=["POST"])
@login_required
@admin_required
def admin_delete_user(user_id):
    conn = get_conn()
    task_dirs, dashboard_paths, job_paths = [], [], []
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT UserID FROM dbo.Users WHERE ID = ?", (user_id,))
        row = cursor.fetchone()
        if not row:
            flash("查無指定使用者，未進行刪除。", "warning")
            return redirect(url_for("member.member"))
        user_login_id = row[0]
        task_dirs, dashboard_paths, job_paths = purge_user_owned_data(cursor, user_id, user_login_id)
        cursor.execute("DELETE FROM [dbo].[Users] WHERE [ID] = ?", (user_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        logging.exception("Unable to delete user %s", user_id)
        flash("使用者刪除失敗，請確認此帳號是否仍被其他資料使用。", "danger")
        return redirect(url_for("member.member"))
    finally:
        conn.close()

    remove_user_files(task_dirs, dashboard_paths, job_paths)
    write_audit_log("member_member_delete", {"target_user_id": user_id})
    flash("使用者及其所有資料已成功刪除", "success")
    return redirect(url_for("member.member"))


_EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


@member_bp.route("/member/notification-settings")
@login_required
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以維護通知信箱。")
def notification_settings():
    # The settings form now lives on the survival case-request page
    # (below the history list); keep this route as a redirect for any
    # existing bookmarks.
    return redirect(url_for("survival_report.case_request"))


@member_bp.route("/member/notification-settings", methods=["POST"])
@login_required
@position_required("Ctr", "Admin", error_message="權限不足，只有癌登師或管理員可以維護通知信箱。")
def save_notification_settings():
    from modules.blueprint.survival.case_notifications import NOTIFY_SETTING_KEY
    from modules.services.email_settings import set_app_setting

    email = request.form.get("notify_email", "").strip()
    if len(email) > 254 or not _EMAIL_PATTERN.fullmatch(email):
        flash("通知信箱格式不正確，請重新輸入。", "danger")
        return redirect(url_for("survival_report.case_request"))
    try:
        set_app_setting(NOTIFY_SETTING_KEY, email, updated_by=session.get("id"))
    except Exception:
        logging.exception("Unable to save notification recipient setting")
        flash("通知信箱儲存失敗，請稍後再試。", "danger")
        return redirect(url_for("survival_report.case_request"))
    write_audit_log("member_notification_recipient_update", {"recipient": email})
    flash(f"通知信箱已更新：{email}", "success")
    return redirect(url_for("survival_report.case_request"))
