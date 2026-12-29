"""公告檔案與比對結果的存放。

放在 tasks/data/indicator_announcements，不使用資料庫，也不會碰到指標定義。
同一份檔案只讀取一次；同樣兩份公告對同一個指標版本重新比對時，會更新原本的結果。
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from modules.blueprint.indicators.announcement_parser import AnnouncementError, parse_announcement

BASE_DIR = Path(__file__).resolve().parents[3] / 'tasks' / 'data' / 'indicator_announcements'
MAX_FILE_BYTES = 30 * 1024 * 1024
# 讀取或比對的方式改變時加 1，舊的讀取結果就會重新產生。
PARSER_VERSION = 3


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.{uuid4().hex}.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    os.replace(temporary, path)


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _checked_id(value, length):
    if not re.fullmatch(rf'[0-9a-f]{{{length}}}', str(value or '')):
        raise AnnouncementError('找不到指定的資料，請重新整理頁面。')
    return str(value)


def period_text(period):
    return f'{period[0]} 年 {period[1]} 月修訂' if period else '修訂年月不明'


def save_announcement(uploaded_file):
    """存下上傳的公告並讀取內容；內容相同的檔案直接沿用。"""
    name = os.path.basename(str(uploaded_file.filename or '').replace('\\', '/')).strip()
    if not name.lower().endswith('.pdf'):
        raise AnnouncementError('請上傳 PDF 檔案。')
    content = uploaded_file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise AnnouncementError('公告檔案不可超過 30 MB。')
    if not content.startswith(b'%PDF'):
        raise AnnouncementError(f'「{name}」不是有效的 PDF 檔案。')
    file_id = hashlib.sha256(content).hexdigest()
    pdf_path = BASE_DIR / 'files' / f'{file_id}.pdf'
    existing = _read_json(pdf_path.with_suffix('.json'))
    if existing and existing.get('parser_version') == PARSER_VERSION:
        return existing
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = pdf_path.with_name(f'{file_id}.{uuid4().hex}.tmp')
    temporary.write_bytes(content)
    try:
        # 先讀取成功才留下檔案。
        record = _record(file_id, name[:200], temporary)
        os.replace(temporary, pdf_path)
    finally:
        temporary.unlink(missing_ok=True)
    _write_json(pdf_path.with_suffix('.json'), record)
    return record


def _record(file_id, name, path):
    return {'id': file_id, 'filename': name, 'parser_version': PARSER_VERSION,
            'uploaded_at': datetime.now().strftime('%Y/%m/%d %H:%M'), 'content': parse_announcement(path)}


def announcement_path(file_id):
    path = BASE_DIR / 'files' / f'{_checked_id(file_id, 64)}.pdf'
    if not path.is_file():
        raise AnnouncementError('找不到公告的 PDF 檔案，請重新上傳。')
    return path


def load_announcement(file_id):
    file_id = _checked_id(file_id, 64)
    path = BASE_DIR / 'files' / f'{file_id}.json'
    record = _read_json(path)
    if not record:
        raise AnnouncementError('找不到先前上傳的公告，請重新上傳。')
    if record.get('parser_version') != PARSER_VERSION:
        record = _record(file_id, record['filename'], path.with_suffix('.pdf'))
        _write_json(path, record)
    return record


def announcement_info(record):
    content = record['content']
    return {'id': record['id'], 'filename': record['filename'], 'uploaded_at': record['uploaded_at'],
            'period': content['period'], 'period_text': period_text(content['period']),
            'indicator_count': content['indicator_count']}


def list_announcements():
    """最新修訂的排在最前面。"""
    records = filter(None, map(_read_json, (BASE_DIR / 'files').glob('*.json')))
    return sorted(map(announcement_info, records),
                  key=lambda item: (item['period'] or [0, 0], item['uploaded_at']), reverse=True)


def save_result(old, new, version, result, user_name):
    result_id = hashlib.sha256(f"{old['id']}|{new['id']}|{version['id']}".encode()).hexdigest()[:32]
    record = {'id': result_id, 'created_at': datetime.now().strftime('%Y/%m/%d %H:%M'), 'created_by': user_name,
              'old': announcement_info(old), 'new': announcement_info(new),
              'version': {'id': version['id'], 'name': version['name']}, 'result': result}
    # 重新比對時，保留先前送審的紀錄。
    previous = _read_json(BASE_DIR / 'results' / f'{result_id}.json') or {}
    if previous.get('submission'):
        record['submission'] = previous['submission']
    _write_json(BASE_DIR / 'results' / f'{result_id}.json', record)
    return record


def save_submission(result_id, submission):
    """記下這份比對已經做成哪個版本。"""
    record = load_result(result_id)
    record['submission'] = submission
    _write_json(BASE_DIR / 'results' / f'{result_id}.json', record)


def load_result(result_id):
    record = _read_json(BASE_DIR / 'results' / f'{_checked_id(result_id, 32)}.json')
    if not record:
        raise AnnouncementError('找不到這筆比對結果，請重新比對。')
    return record


def list_results():
    records = filter(None, map(_read_json, (BASE_DIR / 'results').glob('*.json')))
    summaries = [{**{key: record[key] for key in ('id', 'created_at', 'created_by', 'old', 'new', 'version')},
                  'counts': record['result']['counts']} for record in records]
    return sorted(summaries, key=lambda item: item['created_at'], reverse=True)
