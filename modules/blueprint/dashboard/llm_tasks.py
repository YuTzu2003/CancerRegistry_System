from __future__ import annotations
import json
import logging
import os
import shutil
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from modules.blueprint.dashboard.definition.stage_systems import (STAGE_SYSTEM_CANCER_KEYS,cancer_key_applies_to_stage_system,)

# ── LLM 任務佇列、JSONL 保存、取消與重試 ────────────────────────────
TASK_ROOT = Path(__file__).resolve().parents[3] / 'tasks' / 'dashboard'
LEGACY_TASK_ROOT = Path(__file__).resolve().parents[3] / 'tasks' / 'llm_tasks'
SENSITIVE_KEYS = {'api_key', 'authorization', 'password', 'token', 'patient_name', 'patient_id', 'medical_record_number'}
TASK_TYPES = {'chart', 'compare', 'annual_report', 'comparison_report', 'indicator_report'}
COMPLETED_STATUSES = {'completed', 'partial_failed', 'failed'}
MAX_BATCH_ITEM_ATTEMPTS = 3
CANCELLED_TASK_ROOT = TASK_ROOT / '.cancelled'


def get_conn():
    """Load the database connection after Dashboard modules finish importing."""
    from modules.services.db import get_conn as database_get_conn
    return database_get_conn()


def _safe(value):
    if isinstance(value, dict):
        return {str(key): _safe(item) for key, item in value.items() if str(key).lower().replace('-', '_') not in SENSITIVE_KEYS}
    if isinstance(value, list):
        return [_safe(item) for item in value]
    return value


def _dir(task_type, task_id):
    return TASK_ROOT / str(task_type) / str(task_id)


def _cancel_marker(task_id):
    return CANCELLED_TASK_ROOT / str(task_id)


def _is_cancelled(task_id):
    return _cancel_marker(task_id).exists()


def _mark_cancelled(task_id):
    marker = _cancel_marker(task_id)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()


def _clear_cancellation(task_id):
    marker = _cancel_marker(task_id)
    marker.unlink(missing_ok=True)
    try:
        marker.parent.rmdir()
    except OSError:
        pass


def _remove_task_directory(task_type, task_id):
    path = _dir(task_type, task_id)
    for _ in range(3):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return True
        time.sleep(0.05)
    return False


def get_llm_task_directory(task_type, task_id):
    return _dir(task_type, task_id)


def _task_file(task_type, task_id):
    return _dir(task_type, task_id) / 'task.json'


def _write_task_data(task_type, task_id, data):
    path = _task_file(task_type, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, default=str, indent=2), encoding='utf-8')


def _read_task_data(task_type, task_id):
    path = _task_file(task_type, task_id)
    if not path.exists():
        return {'PayloadJson': {}, 'ProgressCurrent': 0}
    return json.loads(path.read_text(encoding='utf-8'))


def _set_progress(task_type, task_id, current):
    data = _read_task_data(task_type, task_id)
    data['ProgressCurrent'] = current
    _write_task_data(task_type, task_id, data)


def _write(task_type, task_id, filename, row):
    path = _dir(task_type, task_id) / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as file:
        file.write(json.dumps(row, ensure_ascii=False, default=str) + '\n')


def _rows(task_type, task_id, filename):
    path = _dir(task_type, task_id) / filename
    if not path.exists():
        return []
    rows = []
    for line_number, line in enumerate(path.read_bytes().splitlines(), 1):
        try:
            rows.append(json.loads(line.decode('utf-8')))
        except (UnicodeDecodeError, json.JSONDecodeError):
            logging.warning('Skipping invalid LLM task record in %s at line %s', path, line_number)
    return rows


def _rewrite(task_type, task_id, filename, rows):
    path = _dir(task_type, task_id) / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(row, ensure_ascii=False, default=str) + '\n' for row in rows), encoding='utf-8')


def _has_bilingual_insights(result):
    insights = result.get('insights')
    return bool(result.get('success')) and isinstance(insights, dict) and all(
        isinstance(insights.get(language), str) and insights[language].strip()
        for language in ('zh-TW', 'en')
    )


def _bilingual_progress(inputs, outputs):
    expected_ids = {entry.get('custom_id') for entry in inputs}
    return len({
        entry.get('custom_id') for entry in outputs
        if entry.get('custom_id') in expected_ids and _has_bilingual_insights(entry.get('result') or {})
    })


def _finished_outputs(outputs, custom_ids, *, require_bilingual=False):
    """Keep one usable result per item, so that an interrupted task continues where it stopped."""
    finished = {}
    for entry in outputs:
        result = entry.get('result') or {}
        if _has_bilingual_insights(result) if require_bilingual else result.get('success'):
            finished[entry.get('custom_id')] = entry
    return [finished[custom_id] for custom_id in dict.fromkeys(custom_ids) if custom_id in finished]


def _batched_task_status(inputs, outputs, expected_ids=None, *, require_bilingual=False):
    expected_ids = expected_ids or [entry.get('custom_id') for entry in inputs]
    output_ids = [entry.get('custom_id') for entry in outputs]
    is_complete = (
        len(outputs) == len(inputs)
        and len(set(expected_ids)) == len(expected_ids)
        and len(set(output_ids)) == len(output_ids)
        and set(output_ids) == set(expected_ids)
        and all(entry.get('result', {}).get('success') for entry in outputs)
    )
    if not is_complete:
        return 'failed'
    if require_bilingual and not all(_has_bilingual_insights(entry.get('result') or {}) for entry in outputs):
        return 'partial_failed'
    return 'completed'


def _resolved_task_status(task_type, status, inputs, outputs, payload=None):
    if task_type in {'annual_report', 'comparison_report', 'indicator_report'} and status == 'completed':
        expected_ids = [
            item.get('item_id') for item in (payload or {}).get('items', [])
            if item.get('item_id')
        ]
        return _batched_task_status(inputs, outputs, expected_ids, require_bilingual=task_type in {'annual_report', 'comparison_report'})
    return status


def _run_batched_item(handler, item, is_cancelled=None):
    errors = []
    for attempt in range(1, MAX_BATCH_ITEM_ATTEMPTS + 1):
        if is_cancelled and is_cancelled():
            return {'success': False, 'cancelled': True}
        try:
            result = handler(item)
        except Exception as exc:
            result = {'success': False, 'error': str(exc)}
        if is_cancelled and is_cancelled():
            return {'success': False, 'cancelled': True}
        if result.get('success'):
            result['attempts'] = attempt
            return result
        errors.append(str(result.get('error') or 'LLM did not return a result'))
    return {
        'success': False,
        'error': errors[-1],
        'attempts': MAX_BATCH_ITEM_ATTEMPTS,
        'attempt_errors': errors,
    }


def _insight_handler(task_type, payload=None):
    """Load prompt handlers only after the Dashboard task module is initialized."""
    if isinstance(payload, dict) and payload.get('insight_module') == 'indicators':
        from modules.blueprint.indicators.reply import get_indicator_insight_logic
        return get_indicator_insight_logic
    from modules.blueprint.dashboard.reply import get_chart_insight_logic, get_compare_insight_logic
    return get_chart_insight_logic if task_type in {'chart', 'annual_report'} else get_compare_insight_logic


def _row(cursor, row):
    return dict(zip([column[0] for column in cursor.description], row))


def _display_label(value):
    """Normalize punctuation used only in the task-information display."""
    return str(value or '').replace('（', '(').replace('）', ')')


def _task_item_is_applicable(item):
    """Hide obsolete specialised-stage items from annual-task information."""
    report_key = str(item.get('report_key') or '').strip()
    if not report_key or report_key == 'All_Cancers':
        return True
    field_key = str(item.get('field_key') or '')
    for system in STAGE_SYSTEM_CANCER_KEYS:
        if (
            field_key.startswith(f'{system} Stage Distribution')
            or f'（{system}期別）' in field_key
            or f'({system}期別)' in field_key
        ):
            return cancer_key_applies_to_stage_system(system, report_key)
    return True


def _analysis_item_label(item):
    label = _display_label(item.get('title') or item.get('analysis_item') or item.get('field_key'))
    if label.startswith('::'):
        parts = label.split('::')
        system = parts[1].strip() if len(parts) > 1 else ''
        return f'{system} 期別與手術術式'.strip()
    # field_key 是提供任務配對使用的英文識別碼；在中文「資訊」視窗中，
    # 顯示與年報頁籤一致的中文名稱即可，不變更實際的 field_key。
    for suffix, display_suffix in (
        (' Stage Distribution by Age Group', '年齡層期別'),
        (' Stage Distribution by Sex', '性別期別'),
        (' Stage Distribution', '期別'),
    ):
        if label.endswith(suffix):
            return f'{label[:-len(suffix)].strip()}{display_suffix}'
    if '|' not in label:
        return label
    topic, detail = label.split('|', 1)
    if topic != '期別與手術術式':
        return topic
    parts = detail.split('::')
    system = parts[1].strip() if len(parts) > 1 else ''
    return f'{system} 期別與手術術式'.strip()


# Same wording as the 敘述風格 menu on the report pages.
_STYLE_LABELS = {'balanced': '平穩客觀', 'formal': '正式報告', 'concise': '精簡摘要'}


def _style_label(payload, items):
    modes = [item.get('mode_ai') for item in items if isinstance(item, dict) and item.get('mode_ai')]
    modes = modes or [payload.get('mode_ai')]
    return '、'.join(dict.fromkeys(_STYLE_LABELS[mode] for mode in modes if mode in _STYLE_LABELS))


def _analysis_info(payload):
    items = payload.get('items') if isinstance(payload.get('items'), list) else []
    return {
        'narrative_style': _style_label(payload, items),
        'year_title': str(payload.get('year_title') or ''),
        'cancer_title': str(payload.get('cancer_title') or ''),
        'analysis_items': [
            '｜'.join(part for part in (
                _display_label(item.get('report_title')).strip(),
                _analysis_item_label(item),
            ) if part)
            for item in items if isinstance(item, dict)
            and _task_item_is_applicable(item)
            and (item.get('field_key') or item.get('analysis_item') or item.get('title'))
        ],
    }


def create_llm_task(owner_id, task_type, payload):
    if task_type not in TASK_TYPES:
        raise ValueError('Unsupported LLM task type')

    task_id = str(uuid.uuid4())
    payload = _safe(payload)
    batched = task_type in {'annual_report', 'comparison_report', 'indicator_report'}
    progress_total = max(len(payload.get('items', [])), 1) if batched else 1
    _write_task_data(task_type, task_id, {'PayloadJson': payload, 'ProgressCurrent': 0})

    if batched:
        insight_type = 'compare_insight' if task_type == 'comparison_report' else 'chart_insight'
        for item in payload.get('items', []):
            _write(task_type, task_id, 'input.jsonl', {
                'custom_id': item['item_id'], 'method': 'POST', 'url': '/v1/chat/completions',
                'body': {'task_type': insight_type, 'payload': item},
            })
    else:
        _write(task_type, task_id, 'input.jsonl', {
            'item_id': task_id, 'task_type': task_type, 'payload': payload,
            'created_at': datetime.now(timezone.utc).isoformat(),
        })

    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO dbo.LLMTaskWorker
               (TaskID, OwnerID, TaskType, Status, ProgressTotal, CreatedAt)
               VALUES (?, ?, ?, 'queued', ?, SYSDATETIMEOFFSET())""",
            (task_id, str(owner_id), task_type, progress_total),
        )
        conn.commit()
    finally:
        conn.close()
    return {'task_id': task_id, 'status': 'queued', 'progress_current': 0, 'progress_total': progress_total}


def _task(cursor, row):
    task = _row(cursor, row)
    task_data = _read_task_data(task['TaskType'], task['TaskID'])
    payload = task_data.get('PayloadJson') or {}
    inputs = _rows(task['TaskType'], task['TaskID'], 'input.jsonl')
    outputs = _rows(task['TaskType'], task['TaskID'], 'output.jsonl')
    task['Status'] = _resolved_task_status(task['TaskType'], task['Status'], inputs, outputs, payload)
    task['ProgressCurrent'] = (
        _bilingual_progress(inputs, outputs)
        if task['TaskType'] in {'annual_report', 'comparison_report'}
        else task_data.get('ProgressCurrent', 0)
    )
    task['DocumentLabel'] = payload.get('_document_label', '')
    task['TaskTitle'] = payload.get('job_title') or payload.get('field_key') or payload.get('analysis_item') or 'LLM 分析'
    task['AnalysisInfo'] = _analysis_info(payload)
    items = payload.get('items') if isinstance(payload.get('items'), list) else []
    first_item = items[0] if items and isinstance(items[0], dict) else {}
    task['InsightModule'] = payload.get('insight_module') or first_item.get('insight_module') or 'dashboard'
    task['result'] = outputs
    return task


def get_llm_task_payload(task_id, owner_id):
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT TaskType FROM dbo.LLMTaskWorker WHERE TaskID=? AND OwnerID=? AND TaskType <> 'export_render'", (str(task_id), str(owner_id)))
        row = cursor.fetchone()
        return (_read_task_data(row[0], task_id).get('PayloadJson') or {}) if row else None
    finally:
        conn.close()


def get_llm_task(task_id, owner_id):
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            'SELECT TaskID,TaskType,Status,ProgressTotal,WorkerID,CreatedAt,CompletedAt '
            "FROM dbo.LLMTaskWorker WHERE TaskID=? AND OwnerID=? AND TaskType <> 'export_render'",
            (str(task_id), str(owner_id)),
        )
        row = cursor.fetchone()
        return _task(cursor, row) if row else None
    finally:
        conn.close()


def find_reusable_llm_task(owner_id, task_type, request_key):
    """Return the newest matching queued, running, or completed task."""
    if not request_key:
        return None
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT TOP (50) TaskID,TaskType,Status,ProgressTotal,WorkerID,CreatedAt,CompletedAt
               FROM dbo.LLMTaskWorker
               WHERE OwnerID=? AND TaskType=? AND Status IN ('queued','running','completed')
               ORDER BY CreatedAt DESC""",
            (str(owner_id), str(task_type)),
        )
        for row in cursor.fetchall():
            task = _task(cursor, row)
            if task.get('Status') not in {'queued', 'running', 'completed'}:
                continue
            payload = _read_task_data(task['TaskType'], task['TaskID']).get('PayloadJson') or {}
            if payload.get('_request_key') == request_key:
                return task
        return None
    finally:
        conn.close()


def list_llm_tasks(owner_id, limit=20, offset=0):
    page_size = min(max(int(limit), 1), 20)
    page_offset = max(int(offset), 0)
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            '''WITH ordered_tasks AS (
                   SELECT TaskID,TaskType,Status,ProgressTotal,WorkerID,CreatedAt,CompletedAt,
                          ROW_NUMBER() OVER (ORDER BY CreatedAt DESC, TaskID DESC) AS row_number
                   FROM dbo.LLMTaskWorker WHERE OwnerID=? AND TaskType <> 'export_render'
               )
               SELECT TaskID,TaskType,Status,ProgressTotal,WorkerID,CreatedAt,CompletedAt
               FROM ordered_tasks
               WHERE row_number > ? AND row_number <= ?
               ORDER BY row_number''',
            (str(owner_id), page_offset, page_offset + page_size + 1),
        )
        rows = cursor.fetchall()
        return ([_task(cursor, row) for row in rows[:page_size]], len(rows) > page_size)
    finally:
        conn.close()


def claim_next_llm_task(worker_id):
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """;WITH candidate AS (
                    SELECT TOP (1) * FROM dbo.LLMTaskWorker WITH (UPDLOCK, READPAST, ROWLOCK)
                    WHERE Status='queued' AND TaskType <> 'export_render'
                    ORDER BY CreatedAt
                )
                UPDATE candidate SET Status='running', WorkerID=?
                OUTPUT inserted.TaskID, inserted.TaskType;""",
            (worker_id,),
        )
        row = cursor.fetchone()
        conn.commit()
        if not row:
            return None
        task_id, task_type = str(row[0]), row[1]
        logging.info("LLM worker %s claimed %s task %s", worker_id, task_type, task_id)
        return {'task_id': task_id, 'task_type': task_type, 'payload': _read_task_data(task_type, task_id).get('PayloadJson') or {}}
    finally:
        conn.close()


def _update(task_id, status=None):
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """UPDATE dbo.LLMTaskWorker
               SET Status=COALESCE(?, Status),
                   CompletedAt=CASE WHEN ? IN ('completed','partial_failed','failed') THEN SYSDATETIMEOFFSET() ELSE CompletedAt END
               WHERE TaskID=?""",
            (status, status, task_id),
        )
        conn.commit()
    finally:
        conn.close()


def process_next_llm_task(worker_id):
    task = claim_next_llm_task(worker_id)
    if not task:
        return None
    task_id, task_type = task['task_id'], task['task_type']
    try:
        if _is_cancelled(task_id):
            return {'task_id': task_id, 'status': 'cancelled'}
        if task_type in {'annual_report', 'comparison_report', 'indicator_report'}:
            retry_path = _dir(task_type, task_id) / 'retry.jsonl'
            retrying = retry_path.exists()
            requests = _rows(task_type, task_id, 'retry.jsonl' if retrying else 'input.jsonl')
            saved = [] if retrying else _rows(task_type, task_id, 'output.jsonl')
            if saved:
                # The worker was stopped during this task, for example by closing the terminal.
                finished = _finished_outputs(
                    saved, [request.get('custom_id') for request in requests],
                    require_bilingual=task_type in {'annual_report', 'comparison_report'},
                )
                _rewrite(task_type, task_id, 'output.jsonl', finished)
                _set_progress(task_type, task_id, len(finished))
                finished_ids = {entry['custom_id'] for entry in finished}
                requests = [request for request in requests if request.get('custom_id') not in finished_ids]
                logging.info("LLM task %s continues after %s finished item(s)", task_id, len(finished))
            for request in requests:
                if _is_cancelled(task_id):
                    return {'task_id': task_id, 'status': 'cancelled'}
                item = request['body']['payload']
                handler = _insight_handler(task_type, item)
                result = _run_batched_item(handler, item, lambda: _is_cancelled(task_id))
                if result.get('cancelled'):
                    return {'task_id': task_id, 'status': 'cancelled'}
                output = {'custom_id': request['custom_id'], 'field_key': item.get('field_key', ''), 'result': result}
                if _is_cancelled(task_id):
                    return {'task_id': task_id, 'status': 'cancelled'}
                if retrying:
                    _rewrite(task_type, task_id, 'output.jsonl', [
                        row for row in _rows(task_type, task_id, 'output.jsonl') if row.get('custom_id') != request['custom_id']
                    ] + [output])
                else:
                    _write(task_type, task_id, 'output.jsonl', output)
                _set_progress(task_type, task_id, len(_rows(task_type, task_id, 'output.jsonl')))

            if retrying:
                retry_path.unlink(missing_ok=True)
            outputs = _rows(task_type, task_id, 'output.jsonl')
            inputs = _rows(task_type, task_id, 'input.jsonl')
            expected_ids = [item.get('item_id') for item in task['payload'].get('items', []) if item.get('item_id')]
            status = _batched_task_status(inputs, outputs, expected_ids, require_bilingual=task_type in {'annual_report', 'comparison_report'})
            _update(task_id, status=status)
            return {'task_id': task_id, 'status': status}

        handler = _insight_handler(task_type, task['payload'])
        result = handler(task['payload'])
        if _is_cancelled(task_id):
            return {'task_id': task_id, 'status': 'cancelled'}
        if not result.get('success'):
            raise RuntimeError(str(result.get('error') or 'LLM did not return a result'))
        _write(task_type, task_id, 'output.jsonl', {'item_id': task_id, 'result': result})
        _set_progress(task_type, task_id, 1)
        _update(task_id, status='completed')
        return {'task_id': task_id, 'status': 'completed'}
    except Exception as exc:
        if _is_cancelled(task_id):
            return {'task_id': task_id, 'status': 'cancelled'}
        logging.exception("LLM task %s failed", task_id)
        _write(task_type, task_id, 'error.jsonl', {
            'item_id': task_id, 'error_type': type(exc).__name__, 'error': str(exc),
            'traceback': traceback.format_exc(), 'failed_at': datetime.now(timezone.utc).isoformat(),
        })
        _update(task_id, status='failed')
        return {'task_id': task_id, 'status': 'failed'}
    finally:
        if _is_cancelled(task_id):
            _remove_task_directory(task_type, task_id)
            _clear_cancellation(task_id)


def requeue_annual_report_item(task_id, owner_id, item_id):
    task_id, item_id = str(task_id), str(item_id)
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute('SELECT TaskType,Status FROM dbo.LLMTaskWorker WHERE TaskID=? AND OwnerID=?', (task_id, str(owner_id)))
        row = cursor.fetchone()
        if not row or row[0] not in {'annual_report', 'comparison_report'} or row[1] not in COMPLETED_STATUSES:
            return False
        task_type = row[0]
        request = next((entry for entry in _rows(task_type, task_id, 'input.jsonl') if entry.get('custom_id') == item_id), None)
        if not request:
            return False
        _rewrite(task_type, task_id, 'retry.jsonl', [request])
        _rewrite(task_type, task_id, 'output.jsonl', [
            entry for entry in _rows(task_type, task_id, 'output.jsonl') if entry.get('custom_id') != item_id
        ])
        _set_progress(task_type, task_id, len(_rows(task_type, task_id, 'output.jsonl')))
        cursor.execute(
            """UPDATE dbo.LLMTaskWorker
               SET Status='queued', WorkerID=NULL, CreatedAt=SYSDATETIMEOFFSET(), CompletedAt=NULL
               WHERE TaskID=? AND OwnerID=?""",
            (task_id, str(owner_id)),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def recover_running_llm_tasks(worker_id):
    """Requeue only this worker's own abandoned tasks, so restarting one worker
    never steals a task another worker is actively processing."""
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE dbo.LLMTaskWorker SET Status='queued', WorkerID=NULL "
            "WHERE Status='running' AND WorkerID=? AND TaskType <> 'export_render'",
            (worker_id,),
        )
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def _llm_task_retention_seconds():
    """How long a finished non-annual_report task is kept before cleanup.

    Defaults to one day (mirrors the export TTL); override with the
    LLM_TASK_RETENTION_DAYS env var (e.g. 7). annual_report tasks are the only
    analysis records meant to persist, so they are never swept.
    """
    raw = os.environ.get("LLM_TASK_RETENTION_DAYS")
    if raw and raw.strip():
        try:
            days = float(raw)
            if days > 0:
                return days * 24 * 3600
        except ValueError:
            pass
    return 24 * 3600


def cleanup_expired_llm_tasks(now=None):
    """Delete finished LLM tasks (row + files) older than the retention window.

    annual_report tasks are kept indefinitely; export_render tasks are swept by
    cleanup_expired_export_tasks instead. Only terminal rows
    (completed/partial_failed/failed) are removed, so queued/running payloads are
    never touched. Returns the number of tasks removed.
    """
    # Compute the cutoff ONCE and pass it to both statements so SELECT and DELETE
    # match exactly the same rows (no re-evaluated-clock window between them).
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    cutoff = current - timedelta(seconds=_llm_task_retention_seconds())
    terminal_filter = (
        "TaskType NOT IN ('annual_report', 'export_render') "
        "AND Status IN ('completed', 'partial_failed', 'failed') AND CompletedAt < ?"
    )
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(f"SELECT TaskID, TaskType FROM dbo.LLMTaskWorker WHERE {terminal_filter}", (cutoff,))
        tasks = [(str(row[0]), row[1]) for row in cursor.fetchall()]
        if not tasks:
            return 0
        # DELETE by the same predicate (not an id list): self-guarded against a
        # state change between the two statements, and never hits SQL Server's
        # 2100-parameter limit no matter how many rows expired.
        cursor.execute(f"DELETE FROM dbo.LLMTaskWorker WHERE {terminal_filter}", (cutoff,))
        conn.commit()
    finally:
        conn.close()
    for task_id, task_type in tasks:
        _remove_task_directory(task_type, task_id)
    return len(tasks)


def _default_worker_id():
    number = os.environ.get('LLM_WORKER_NUMBER')
    if number and number.strip():
        return f"worker-{int(number):02d}"
    return f"{os.environ.get('COMPUTERNAME', 'worker')}-{os.getpid()}"


def run_worker(worker_id=None, poll_seconds=2):
    worker_id = worker_id or _default_worker_id()
    recovered = recover_running_llm_tasks(worker_id)
    logging.info("LLM worker %s is ready; recovered %s running task(s)", worker_id, recovered)
    while True:
        result = process_next_llm_task(worker_id)
        if result:
            logging.info("LLM task %s finished with status %s", result['task_id'], result['status'])
        time.sleep(poll_seconds)


def delete_llm_task(task_id, owner_id):
    task_id = str(task_id)
    _mark_cancelled(task_id)
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT TaskType,Status FROM dbo.LLMTaskWorker WITH (UPDLOCK, HOLDLOCK) WHERE TaskID=? AND OwnerID=? AND TaskType <> 'export_render'",
            (task_id, str(owner_id)),
        )
        row = cursor.fetchone()
        if not row:
            _clear_cancellation(task_id)
            return False
        cursor.execute("DELETE FROM dbo.LLMTaskWorker WHERE TaskID=? AND OwnerID=? AND TaskType <> 'export_render'", (task_id, str(owner_id)))
        conn.commit()
        removed = _remove_task_directory(row[0], task_id)
        if row[1] != 'running':
            _clear_cancellation(task_id)
        return cursor.rowcount > 0 and (removed or row[1] == 'running')
    finally:
        conn.close()


# ── 舊版 LLM 任務檔案遷移 ────────────────────────────────────────────
def migrate_llm_task_files():
    """Move legacy LLM task folders and SQL payloads into Dashboard storage."""
    conn = get_conn()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT TaskID,TaskType,ProgressCurrent,PayloadJson FROM dbo.LLMTaskWorker WHERE TaskType <> 'export_render'")
        tasks = cursor.fetchall()
    finally:
        conn.close()

    for task_id, task_type, progress_current, payload_json in tasks:
        task_id = str(task_id)
        task_directory = _dir(task_type, task_id)
        legacy_directories = (
            LEGACY_TASK_ROOT / str(task_type) / task_id,
            LEGACY_TASK_ROOT / task_id,
            TASK_ROOT / task_id,
        )
        if not task_directory.exists():
            old_directory = next((path for path in legacy_directories if path.exists()), None)
            if old_directory:
                task_directory.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old_directory), str(task_directory))
        _write_task_data(task_type, task_id, {
            'PayloadJson': json.loads(payload_json or '{}'),
            'ProgressCurrent': progress_current,
        })
    return len(tasks)
