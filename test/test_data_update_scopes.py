"""資料維護金鑰的範圍檢查，不需要連線資料庫。

執行：.venv\\Scripts\\python test\\test_data_update_scopes.py
"""
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import modules.services  # noqa: F401  先載入，避免循環匯入
from flask import Flask, get_flashed_messages, session
from modules.blueprint.auth import key_access
from modules.blueprint.auth.key_application import parse_period


class ScopeTextTest(unittest.TestCase):
    def test_old_applications_keep_every_scope(self):
        self.assertEqual(key_access.parse_scopes(None), ['indicator', 'histology', 'national'])

    def test_only_known_scopes(self):
        self.assertEqual(key_access.parse_scopes('national,indicator,other'), ['indicator', 'national'])
        self.assertEqual(key_access.parse_scopes(''), [])
        self.assertEqual(key_access.scope_text('indicator,national'), '指標定義、全國資料')


class PeriodTest(unittest.TestCase):
    now = datetime(2026, 12, 28, 15, 12, 40)

    def test_chosen_times_are_kept(self):
        start, end = parse_period('2026-12-29T09:00', '2026-12-30T17:30', self.now)
        self.assertEqual((start, end), (datetime(2026, 12, 29, 9), datetime(2026, 12, 30, 17, 30)))
        self.assertEqual(key_access.duration_text(start, end), '1 天 8 小時 30 分鐘')

    def test_filling_the_form_slowly_keeps_the_full_period(self):
        self.assertEqual(key_access.duration_text(*parse_period('2026-12-28T15:05', '2026-12-29T15:05', self.now)), '1 天')

    def test_invalid_periods(self):
        late = f'{self.now + timedelta(days=30, minutes=1):%Y-%m-%dT%H:%M}'
        for start, end in (('', ''), ('2026-12-28T15:12', 'x'), ('2026-12-29T09:00', '2026-12-29T09:00'),
                           ('2026-12-27T09:00', '2026-12-28T15:12'), ('2026-12-28T15:12', late)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                parse_period(start, end, self.now)


class AccessTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.secret_key = 'test'
        app.add_url_rule('/access', 'auth.data_update_access', lambda: '')
        self.app = app

    def call(self, path, applications, destination, position='User', method='GET', verified=()):
        view = key_access.data_update_key_required(destination=destination)(lambda: 'ok')
        with self.app.test_request_context(path, method=method), \
                patch.object(key_access, '_active_applications', return_value=applications):
            session['position'] = position
            session[key_access.VERIFIED_APPLICATIONS] = list(verified)
            response = view()
            self.messages = get_flashed_messages()
            return response

    def test_scope_must_match_the_page(self):
        self.assertEqual(self.call('/x', {'1': ['indicator']}, 'indicator_definitions'), 'ok')
        self.assertEqual(self.call('/x', {'1': ['indicator'], '2': ['national']}, 'national_import'), 'ok')
        self.assertEqual(self.call('/x', {'1': ['indicator']}, 'national_import').status_code, 302)

    def test_report_menu_needs_histology_or_national(self):
        self.assertEqual(self.call('/x', {'1': ['indicator']}, None).status_code, 302)
        for scope in ('histology', 'national'):
            self.assertEqual(self.call('/x', {'1': [scope]}, None), 'ok')

    def test_nothing_active(self):
        self.assertEqual(self.call('/x', {}, 'histology_code').status_code, 302)
        self.assertEqual(self.call('/x', {}, None).status_code, 302)
        response, status = self.call('/api/x', {}, 'indicator_definitions')
        self.assertEqual((status, response.get_json()['ok']), (403, False))

    def test_first_visit_shows_no_error(self):
        self.call('/x', {}, 'indicator_definitions')
        self.assertEqual(self.messages, [])
        self.call('/x', {}, 'indicator_definitions', verified=['1'])
        self.assertIn('已到期', self.messages[0])
        self.call('/x', {'1': ['indicator']}, 'national_import', verified=['1'])
        self.assertIn('不能修改「全國資料」', self.messages[0])
        self.call('/x', {}, 'national_import', method='POST')
        self.assertEqual(len(self.messages), 1)

    def test_admin_needs_no_key(self):
        self.assertEqual(self.call('/x', {}, 'national_import', position='Admin'), 'ok')

    def test_unsaved_changes_are_kept_after_expiry(self):
        response = self.call('/x', {}, 'national_import', method='POST')
        self.assertIn('draft=1', response.location)


if __name__ == '__main__':
    unittest.main()
