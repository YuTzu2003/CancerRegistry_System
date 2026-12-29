import re
from functools import wraps

from flask import flash, jsonify, redirect, render_template, request, session, url_for

from modules.services.auth import auth_bp, login_required
from modules.services.db import get_conn


# 申請時可以勾選的範圍。要新增一種時，在這裡和 MAINTENANCE_PAGES 各加一項。
SCOPE_LABELS = {'indicator': '指標定義', 'histology': '組織型態', 'national': '全國資料'}
# 維護頁面 → (需要的範圍, 頁面的 endpoint)
MAINTENANCE_PAGES = {
    'indicator_definitions': ('indicator', 'indicators.indicator_definitions_page'),
    'histology_code': ('histology', 'auth.histology_code_mapping'),
    'national_import': ('national', 'auth.national_import'),
}
# 「報表資料維護」選單下的兩種資料，有其中一種就能進入選擇頁。
REPORT_SCOPES = {'histology', 'national'}
# session 只記申請編號；範圍和期限每次都向資料庫確認，到期就立刻失效。
VERIFIED_APPLICATIONS = 'data_update_applications'


def parse_scopes(value):
    """資料庫的範圍文字轉成清單；NULL 是加上範圍之前的申請，維持原本的全部可用。"""
    if value is None:
        return list(SCOPE_LABELS)
    chosen = str(value).split(',')
    return [scope for scope in SCOPE_LABELS if scope in chosen]


def scope_text(value):
    return '、'.join(SCOPE_LABELS[scope] for scope in parse_scopes(value))


def duration_text(start, end):
    """借用時間的長度，例如「1 天 3 小時」。"""
    minutes = round((end - start).total_seconds() / 60)
    parts = ((minutes // 1440, '天'), (minutes % 1440 // 60, '小時'), (minutes % 60, '分鐘'))
    return ' '.join(f'{number} {unit}' for number, unit in parts if number) or '不到 1 分鐘'


def _active_applications():
    """這次登入驗證過、而且現在仍在期限內的申請：{申請編號: 範圍}。"""
    ids = session.get(VERIFIED_APPLICATIONS) or []
    if not ids or not session.get('userid'):
        return {}
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT Application_id, Scopes FROM dbo.User_applications "
            f"WHERE UserID = ? AND Status = 'Active' AND Start_time <= GETDATE() AND End_time >= GETDATE() AND Application_id IN ({', '.join('?' for _ in ids)})",
            session['userid'], *ids,
        )
        return {str(row[0]): parse_scopes(row[1]) for row in cursor.fetchall()}
    finally:
        conn.close()


def granted_scopes():
    if session.get('position') == 'Admin':
        return set(SCOPE_LABELS)
    return {scope for scopes in _active_applications().values() for scope in scopes}


def has_data_update_access(scope=None):
    granted = granted_scopes()
    return scope in granted if scope else bool(granted)


def _can_open(granted, scope):
    """scope 為 None 代表報表資料維護的選擇頁。"""
    return scope in granted if scope else bool(granted & REPORT_SCOPES)


def _destination_context(values):
    """Only allow the known maintenance pages and safe page parameters."""
    destination = values.get('next')
    if destination not in MAINTENANCE_PAGES:
        return {}
    result = {'next': destination}
    if destination != 'indicator_definitions':
        # 編輯到一半才到期時，重新驗證後要保留未儲存的變更。
        if values.get('draft') == '1':
            result['draft'] = '1'
        return result
    cancer = str(values.get('cancer') or '')
    version = str(values.get('version') or '')
    if re.fullmatch(r'[A-Za-z0-9_]{1,50}', cancer):
        result['cancer'] = cancer
    if version == 'default' or re.fullmatch(r'[0-9]{1,10}', version):
        result['version'] = version
    return result


def _maintenance_url(context):
    if context:
        return url_for(MAINTENANCE_PAGES[context['next']][1], **{key: value for key, value in context.items() if key != 'next'})
    return url_for('auth.data_management')


def _missing_message(granted, scope):
    if granted:
        target = f'「{SCOPE_LABELS[scope]}」' if scope else '「組織型態」或「全國資料」'
        return f'目前的金鑰不能修改{target}，請輸入有這個範圍的金鑰，或到「權限申請」提出申請。'
    return '金鑰尚未驗證或已到期，請輸入啟用中的金鑰，才能維護資料。'


def data_update_key_required(view=None, *, destination=None):
    scope = MAINTENANCE_PAGES[destination][0] if destination else None

    def decorator(func):
        @wraps(func)
        def decorated_function(*args, **kwargs):
            granted = granted_scopes()
            if _can_open(granted, scope):
                return func(*args, **kwargs)
            message = _missing_message(granted, scope)
            if request.path.startswith('/api/'):
                return jsonify({'ok': False, 'error': message}), 403
            # 還沒輸入過金鑰、只是點進來時，直接顯示輸入頁，不跳錯誤。
            if session.get(VERIFIED_APPLICATIONS) or request.method != 'GET':
                flash(message, 'danger')
            values = {**request.args, 'next': destination}
            if request.method == 'POST':
                values['draft'] = '1'
            return redirect(url_for('auth.data_update_access', **_destination_context(values)))
        return decorated_function
    return decorator(view) if view is not None else decorator


@auth_bp.route("/dashboard/data-update")
@login_required
def data_update_access():
    context = _destination_context(request.args)
    scope = MAINTENANCE_PAGES[context['next']][0] if context else None
    granted = granted_scopes()
    if _can_open(granted, scope):
        return redirect(_maintenance_url(context))
    active = 'indicators.indicator_definitions_page' if scope == 'indicator' else 'data_update_access'
    return render_template("key_access.html", active=active, access_destination=context, scope_label=SCOPE_LABELS.get(scope))


@auth_bp.route("/dashboard/data-update/select")
@login_required
@data_update_key_required
def data_management():
    return render_template("data_management.html", active="data_update_access", granted_scopes=granted_scopes())


@auth_bp.route("/dashboard/data-update/access", methods=["POST"])
@login_required
def verify_data_update_access():
    context = _destination_context(request.form)
    api_key = request.form.get("api_key", "").strip()
    if not api_key:
        flash("請輸入金鑰。", "danger")
        return redirect(url_for("auth.data_update_access", **context))

    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT TOP 1 Application_id, Start_time, CASE WHEN Start_time > GETDATE() THEN 1 ELSE 0 END FROM dbo.User_applications "
            "WHERE UserID = ? AND API_key = ? AND Status = 'Active' AND End_time >= GETDATE()",
            session["userid"], api_key,
        )
        row = cursor.fetchone()
    finally:
        conn.close()

    if row is None:
        flash("金鑰失效、未啟用或帳號不符，請確認金鑰與登入帳號。", "danger")
        return redirect(url_for("auth.data_update_access", **context))

    if row[2]:
        flash(f"這把金鑰從 {row[1]:%Y-%m-%d %H:%M} 開始才能使用。", "danger")
        return redirect(url_for("auth.data_update_access", **context))

    # 可以陸續輸入多把金鑰，範圍會合併；順便移除已到期的。
    session[VERIFIED_APPLICATIONS] = list(dict.fromkeys([*_active_applications(), str(row[0])]))
    granted = granted_scopes()
    scope = MAINTENANCE_PAGES[context['next']][0] if context else None
    if not _can_open(granted, scope):
        flash(_missing_message(granted, scope), "danger")
        return redirect(url_for("auth.data_update_access", **context))
    return redirect(_maintenance_url(context))
