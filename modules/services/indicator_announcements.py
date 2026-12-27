"""指標公告比對：上傳兩份公告、查看結果、下載 Excel。不會修改指標定義。"""
import logging

from flask import jsonify, render_template, request, send_file, session

from modules.blueprint.auth.key_access import data_update_key_required
from modules.blueprint.indicators.announcement_compare import STATUS_LABELS, compare_announcements
from modules.blueprint.indicators.announcement_excel import build_comparison_workbook
from modules.blueprint.indicators.announcement_parser import AnnouncementError
from modules.blueprint.indicators.announcement_store import (
    list_announcements, list_results, load_announcement, load_result, save_announcement, save_result,
)
from modules.blueprint.indicators.catalog import CANCER_SPECS
from modules.blueprint.indicators.definition_versions import load_definition
from modules.services.audit import write_audit_log
from modules.services.auth import login_required
from modules.services.db import get_conn
from modules.services.indicators import indicators_bp


def _latest_published_definition():
    """目前最新已發布、而且包含所有癌別的版本；沒有就用系統基準。"""
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT version_id FROM dbo.IndicatorDefinitionVersion WHERE status = 'PUBLISHED' "
                       'ORDER BY published_at DESC, version_id DESC')
        version_ids = [row[0] for row in cursor.fetchall()]
    finally:
        conn.close()
    for version_id in version_ids:
        definition, version = load_definition(version_id, get_conn)
        if set(definition) == set(CANCER_SPECS):
            return definition, version
    return load_definition('default', get_conn)


def _uploaded_or_stored(name, label):
    uploaded = request.files.get(f'{name}_file')
    if uploaded and uploaded.filename:
        try:
            return save_announcement(uploaded)
        except AnnouncementError as error:
            raise AnnouncementError(f'{label}：{error}') from error
    if request.form.get(f'{name}_id'):
        return load_announcement(request.form[f'{name}_id'])
    raise AnnouncementError(f'請選擇{label}。')


@indicators_bp.route('/indicators/announcements')
@login_required
@data_update_key_required(destination='indicator_definitions')
def indicator_announcements_page():
    return render_template('indicator_announcements.html', active='indicators.indicator_definitions_page',
                           status_labels=STATUS_LABELS)


@indicators_bp.route('/api/indicators/announcements', methods=['GET'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def list_indicator_announcements():
    return jsonify({'ok': True, 'announcements': list_announcements(), 'results': list_results()})


@indicators_bp.route('/api/indicators/announcements/compare', methods=['POST'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def compare_indicator_announcements():
    try:
        old = _uploaded_or_stored('old', '舊公告')
        new = _uploaded_or_stored('new', '新公告')
        if old['id'] == new['id']:
            raise AnnouncementError('兩份是同一個檔案，請確認選擇的公告。')
        notes = []
        periods = old['content']['period'], new['content']['period']
        if all(periods):
            if tuple(periods[0]) > tuple(periods[1]):
                old, new = new, old
                notes.append('依封面的修訂年月，已自動對調新舊公告的順序。')
            elif tuple(periods[0]) == tuple(periods[1]):
                notes.append('兩份公告的修訂年月相同，新舊順序依你選擇的為準。')
        else:
            notes.append('有公告的封面讀不到修訂年月，新舊順序依你選擇的為準。')
        definition, version = _latest_published_definition()
        result = compare_announcements(old['content'], new['content'], definition)
        result['warnings'] = notes + result['warnings']
        record = save_result(old, new, version, result, str(session.get('name') or session.get('userid') or ''))
    except (AnnouncementError, ValueError) as error:
        return jsonify({'ok': False, 'error': str(error)}), 400
    except Exception:
        logging.exception('Unable to compare indicator announcements')
        return jsonify({'ok': False, 'error': '比對時發生問題，請確認檔案內容後再試一次。'}), 500
    write_audit_log('indicator_announcements_compared', {
        'old': record['old']['filename'], 'new': record['new']['filename'],
        'version_id': version['id'], 'counts': result['counts'],
    })
    return jsonify({'ok': True, 'result': record})


@indicators_bp.route('/api/indicators/announcements/results/<result_id>', methods=['GET'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def get_indicator_announcement_result(result_id):
    try:
        return jsonify({'ok': True, 'result': load_result(result_id)})
    except AnnouncementError as error:
        return jsonify({'ok': False, 'error': str(error)}), 404


@indicators_bp.route('/api/indicators/announcements/results/<result_id>/excel', methods=['GET'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def download_indicator_announcement_result(result_id):
    try:
        record = load_result(result_id)
    except AnnouncementError as error:
        return jsonify({'ok': False, 'error': str(error)}), 404
    return send_file(
        build_comparison_workbook(record), as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        download_name=f"指標公告比對_{record['old']['period_text']}_{record['new']['period_text']}.xlsx".replace(' ', ''),
    )
