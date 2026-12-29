from datetime import timedelta
import logging
import os
import sys
import jinja2
from flask import Flask, flash, jsonify, redirect, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix
from modules.blueprint.admin.audit_logs import audit_logs_bp
from modules.blueprint.admin.key_approval import key_approval_bp
from modules.blueprint.admin.member import member_bp
from modules.blueprint.auth.key_application import key_application_bp
from modules.blueprint.survival import survival_report_bp
from modules.config import BaseConfig, CONFIG_BY_NAME
from modules.services import auth_bp, clean_bp, dashboard_bp, data_gen_bp, indicators_bp, login_required
from modules.services.audit import register_audit_logging
from modules.services.security import register_security
from modules.services.home import register_main_routes
from modules.services.data_gen import cleanup_abandoned_data_gen_uploads
import modules.blueprint.auth.histology_code
import modules.blueprint.auth.key_access
import modules.blueprint.auth.national_import

def create_app():
    runtime_config = CONFIG_BY_NAME.get(BaseConfig.APP_ENV)
    if runtime_config is None:
        raise RuntimeError("APP_ENV must be development, production, or testing")
    app_env = runtime_config.APP_ENV
    app_debug = False if app_env == "production" else runtime_config.APP_DEBUG

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S", handlers=[logging.StreamHandler(sys.stdout)])
    logging.getLogger("werkzeug").handlers = []
    logging.getLogger("werkzeug").propagate = True

    try:
        cleanup_abandoned_data_gen_uploads()
    except OSError:
        logging.exception("Unable to clean up virtual-data temporary files at startup")

    project_root = os.path.dirname(os.path.dirname(__file__))
    flask_app = Flask(__name__, static_folder=os.path.join(project_root, "static"))
    flask_app.jinja_loader = jinja2.ChoiceLoader([jinja2.FileSystemLoader(os.path.join(project_root, "modules", "blueprint", "templates")), jinja2.FileSystemLoader(os.path.join(project_root, "templates"))])
    if app_env == "production" and (len(BaseConfig.SECRET_KEY) < 32 or BaseConfig.SECRET_KEY == "development-only-change-before-production"):
        raise RuntimeError("Production SECRET_KEY must contain at least 32 characters")
    flask_app.secret_key = BaseConfig.SECRET_KEY
    configured_samesite = str(runtime_config.SESSION_COOKIE_SAMESITE or "").strip().capitalize()
    session_samesite = configured_samesite if configured_samesite in ("Lax", "Strict") else "Lax"
    flask_app.config.update(PERMANENT_SESSION_LIFETIME=timedelta(seconds=runtime_config.SESSION_LIFETIME_SECONDS), SESSION_REFRESH_EACH_REQUEST=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE=session_samesite, SESSION_COOKIE_SECURE=runtime_config.SESSION_COOKIE_SECURE, MAX_CONTENT_LENGTH=runtime_config.MAX_CONTENT_LENGTH, TESTING=runtime_config.TESTING)

    @flask_app.errorhandler(413)
    def request_too_large(_error):
        message = f"上傳檔案不可超過 {runtime_config.MAX_UPLOAD_MB} MB。"
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": message}), 413
        return message, 413
    
    if app_env == "production":
        if BaseConfig.PROXY_COUNT != 1:
            raise RuntimeError("PROXY_COUNT must be 1 in production")
        flask_app.wsgi_app = ProxyFix(flask_app.wsgi_app, x_for=BaseConfig.PROXY_COUNT, x_proto=BaseConfig.PROXY_COUNT, x_host=BaseConfig.PROXY_COUNT, x_port=BaseConfig.PROXY_COUNT)

    for blueprint in (auth_bp, member_bp, audit_logs_bp, clean_bp, data_gen_bp, dashboard_bp, indicators_bp, survival_report_bp, key_application_bp, key_approval_bp):
        flask_app.register_blueprint(blueprint)
    register_main_routes(flask_app, app_env, login_required)
    register_audit_logging(flask_app)
    register_security(flask_app)

    # Case-manager (CM) virtual accounts may only use the survival and
    # indicators modules (spec: 「只能看到[存活率模組]及[指標模組]」).
    # Within indicators they keep the analysis/export functions but not
    # definition/source maintenance, which stays with registrars/admins.
    _cm_allowed_auth_endpoints = {
        "auth.login",
        "auth.logout",
        "auth.account_email",
        "auth.email_binding_prompt",
        "auth.forgot_password",
        "auth.reset_password",
        "auth.profile",
    }
    _cm_blocked_indicator_endpoints = {
        "indicators.indicator_definitions_page",
        "indicators.indicator_definition_review_page",
        "indicators.create_definition_version",
        "indicators.update_definition_version_status",
        "indicators.rename_definition_version",
        "indicators.delete_definition_version",
        "indicators.activate_indicators_source",
        "indicators.delete_indicators_source",
        "indicators.batch_delete_indicators_sources",
        "indicators.indicator_announcements_page",
        "indicators.list_indicator_announcements",
        "indicators.compare_indicator_announcements",
        "indicators.get_indicator_announcement_result",
        "indicators.download_indicator_announcement_result",
        "indicators.get_indicator_announcement_draft",
        "indicators.try_indicator_announcement_draft",
        "indicators.submit_indicator_announcement_draft",
        "indicators.get_indicator_announcement_image",
        "indicators.get_indicator_announcement_pdf",
    }

    @flask_app.before_request
    def restrict_case_manager_access():
        if session.get("position") != "CM":
            return None
        endpoint = request.endpoint or ""
        if endpoint in {"static", "index"} or endpoint in _cm_allowed_auth_endpoints:
            return None
        if endpoint.startswith("survival_report."):
            return None
        if endpoint.startswith("indicators.") and endpoint not in _cm_blocked_indicator_endpoints:
            return None
        message = "個管師帳號僅能使用存活率模組與指標模組。"
        if (
            "/api/" in request.path
            or request.headers.get("X-Requested-With") == "XMLHttpRequest"
            or "application/json" in (request.headers.get("Accept") or "")
        ):
            return jsonify({"ok": False, "error": message}), 403
        flash(message, "danger")
        return redirect(url_for("index"))
    os.makedirs("tasks/Jobs", exist_ok=True)
    os.makedirs(os.path.join(project_root, "tasks", "data"), exist_ok=True)

    @flask_app.context_processor
    def inject_template_settings():
        return {"llm_model": BaseConfig.MODEL}

    return flask_app, app_env, app_debug

def should_start_background_worker(app_debug):
    return app_debug and BaseConfig.WERKZEUG_RUN_MAIN
