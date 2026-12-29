"""指標公告比對：上傳兩份公告、查看結果，逐項確認建議規則後送審。

送審只會新增「待審核」的版本，不會修改已啟用的版本；要管理員核准後才會用在分析。
"""
from datetime import datetime
from io import BytesIO
import logging
import os

from flask import jsonify, render_template, request, send_file, session

from modules.blueprint.auth.key_access import data_update_key_required
from modules.blueprint.indicators.announcement_check import check_announcements, render_unit
from modules.blueprint.indicators.announcement_compare import OTHER_FIELDS, RULE_FIELDS, STATUS_LABELS, compare_announcements
from modules.blueprint.indicators.announcement_excel import build_comparison_workbook
from modules.blueprint.indicators.announcement_parser import AnnouncementError
from modules.blueprint.indicators.announcement_store import (
    announcement_path, list_announcements, list_results, load_announcement, load_result, save_announcement, save_result, save_submission,
)
from modules.blueprint.indicators.announcement_suggest import apply_decisions, build_draft, summarize
from modules.blueprint.indicators.announcement_trial import compare_rules
from modules.blueprint.indicators.catalog import CANCER_SPECS
from modules.blueprint.indicators.definition_versions import load_definition
from modules.blueprint.indicators.indicator_definitions import RULE_FIELD_LABELS
from modules.services.audit import write_audit_log
from modules.services.auth import login_required
from modules.services.db import get_conn
from modules.services.indicators import (
    _definition_text, _definition_year, _insert_definition_version, _read_uploaded_file, _require_complete_definition,
    _revision_name, _snapshot_definition_texts, _stored_sources, indicators_bp,
)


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
                           status_labels=STATUS_LABELS,
                           field_groups={'rule': RULE_FIELDS, 'other': OTHER_FIELDS})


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


def _load_draft(result_id):
    """用目前的規則重新擬出建議，避免規則改過後還用舊的建議。"""
    record = load_result(result_id)
    definition, version = _latest_published_definition()
    if str(version['id']) != str(record['version']['id']):
        raise AnnouncementError(f"目前使用的版本已改為「{version['name']}」，請重新比對後再確認。")
    items = build_draft(*_contents(record), definition)
    return record, definition, version, items


def _contents(record):
    return tuple(load_announcement(record[side]['id'])['content'] for side in ('old', 'new'))


@indicators_bp.route('/api/indicators/announcements/results/<result_id>/images/<int:unit>/<any(old, new):side>', methods=['GET'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def get_indicator_announcement_image(result_id, unit, side):
    """公告截圖；預設只截有更動的格子，full=1 是整張表。"""
    try:
        record = load_result(result_id)
        image = render_unit(record['old']['id'], record['new']['id'], unit, side, request.args.get('full') == '1')
    except AnnouncementError as error:
        return jsonify({'ok': False, 'error': str(error)}), 404
    except Exception:
        logging.exception('Unable to render indicator announcement')
        return jsonify({'ok': False, 'error': '無法產生公告截圖。'}), 500
    response = send_file(BytesIO(image), mimetype='image/png')
    response.headers['Cache-Control'] = 'private, max-age=3600'
    return response


@indicators_bp.route('/api/indicators/announcements/results/<result_id>/pdf/<any(old, new):side>', methods=['GET'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def get_indicator_announcement_pdf(result_id, side):
    try:
        info = load_result(result_id)[side]
        return send_file(announcement_path(info['id']), mimetype='application/pdf', download_name=info['filename'])
    except AnnouncementError as error:
        return jsonify({'ok': False, 'error': str(error)}), 404


def _shorten(text, limit=1000):
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _submission(record):
    """先前送審的版本；版本已刪除時不顯示。"""
    submission = record.get('submission')
    if not submission:
        return None
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute('SELECT version_name, status FROM dbo.IndicatorDefinitionVersion WHERE version_id = ?',
                       (int(submission['version_id']),))
        row = cursor.fetchone()
    finally:
        conn.close()
    return {**submission, 'name': row[0], 'status': str(row[1] or 'DRAFT').upper()} if row else None


@indicators_bp.route('/api/indicators/announcements/results/<result_id>/draft', methods=['GET'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def get_indicator_announcement_draft(result_id):
    try:
        record, definition, version, items = _load_draft(result_id)
        check = check_announcements(*_contents(record), definition)
    except (AnnouncementError, ValueError) as error:
        return jsonify({'ok': False, 'error': str(error)}), 400
    period = record['new']['period']
    return jsonify({'ok': True, 'items': items, 'check': check, 'field_labels': RULE_FIELD_LABELS,
                    'version': {'id': version['id'], 'name': version['name']},
                    'definition_year': period[0] if period else None, 'submission': _submission(record)})


@indicators_bp.route('/api/indicators/announcements/results/<result_id>/trial', methods=['POST'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def try_indicator_announcement_draft(result_id):
    payload = request.get_json(silent=True) or {}
    try:
        _, definition, _, items = _load_draft(result_id)
        changed, records = apply_decisions(definition, items, payload.get('decisions'), complete=False)
        targets = [item for item in records if item['changed']]
        if not targets:
            raise ValueError('請先在上面選擇「採用建議」或「自己改」，才有新舊規則可以試算。')
        try:
            first, last = int(payload.get('year_start')), int(payload.get('year_end'))
        except (TypeError, ValueError):
            raise ValueError('請填寫起始與結束診斷年度。') from None
        if not 1 <= first <= last <= 9999:
            raise ValueError('請確認診斷年度區間。')
        source = next((item for item in _stored_sources() if item['file_id'] == payload.get('file_id')), None)
        if source is None:
            raise ValueError('找不到選擇的資料檔，請重新整理頁面。')
        frame = _read_uploaded_file(source['path'], os.path.splitext(source['path'])[1].lower(), nrows=None)
        rows = compare_rules(frame, definition, changed, targets, first, last)
    except (AnnouncementError, ValueError) as error:
        return jsonify({'ok': False, 'error': str(error)}), 400
    except Exception:
        logging.exception('Unable to try suggested indicator rules')
        return jsonify({'ok': False, 'error': '試算時發生問題，請確認資料檔後再試一次。'}), 500
    return jsonify({'ok': True, 'rows': rows, 'filename': source['filename']})


@indicators_bp.route('/api/indicators/announcements/results/<result_id>/submit', methods=['POST'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def submit_indicator_announcement_draft(result_id):
    payload = request.get_json(silent=True) or {}
    try:
        record, definition, version, items = _load_draft(result_id)
        changed, records = apply_decisions(definition, items, payload.get('decisions'), complete=True)
        if not any(item['changed'] or item['texts'] for item in records):
            raise ValueError('每一項都選了不用改，沒有內容需要送審。')
        year = _definition_year(payload.get('definition_year'))
        summary = summarize(records)
        # 沒有填說明時，列出每一項的決定，審核的人才看得到改了什麼。
        description = (_definition_text(payload.get('description'), '版本說明')
                       or _shorten(f"依{record['new']['period_text']}的公告更新：{summary}"))
        changed = _snapshot_definition_texts(changed)
        _require_complete_definition(changed)
        reason = f"依公告比對（{record['old']['period_text']} → {record['new']['period_text']}）建立：{summary}"
        conn = get_conn()
        try:
            cursor = conn.cursor()
            name = _revision_name(cursor, version, year, record['new']['period'])
            version_id = _insert_definition_version(
                cursor, changed, name=name, definition_year=year, description=description, action='REVISED', reason=_shorten(reason))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    except (AnnouncementError, ValueError) as error:
        return jsonify({'ok': False, 'error': str(error)}), 400
    except Exception:
        logging.exception('Unable to submit suggested indicator rules')
        return jsonify({'ok': False, 'error': '送審時發生問題，沒有建立版本，請稍後再試。'}), 500
    write_audit_log('indicator_announcement_draft_submitted', {
        'result_id': result_id, 'version_id': version_id, 'name': name, 'base_version': version['id'], 'decisions': records,
    })
    submission = {'version_id': str(version_id), 'name': name, 'status': 'PENDING',
                  'at': datetime.now().strftime('%Y/%m/%d %H:%M'),
                  'by': str(session.get('name') or session.get('userid') or '')}
    try:
        save_submission(result_id, submission)
    except OSError:
        # 版本已經建立，只是少了頁面上的提示。
        logging.exception('Unable to remember the submitted version')
    return jsonify({'ok': True, 'submission': submission})


@indicators_bp.route('/api/indicators/announcements/results/<result_id>/excel', methods=['GET'])
@login_required
@data_update_key_required(destination='indicator_definitions')
def download_indicator_announcement_result(result_id):
    try:
        record = load_result(result_id)
        contents = _contents(record)
        # 用比對當時的版本，內容才會和比對結果一致。
        definition, _ = load_definition(record['version']['id'], get_conn, allow_unpublished=True)
        items, check = build_draft(*contents, definition), check_announcements(*contents, definition)
    except (AnnouncementError, ValueError) as error:
        return jsonify({'ok': False, 'error': str(error)}), 404
    return send_file(
        build_comparison_workbook(record, items, check), as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        download_name=f"指標公告比對_{record['old']['period_text']}_{record['new']['period_text']}.xlsx".replace(' ', ''),
    )
