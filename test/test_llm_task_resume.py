"""An interrupted report task must continue where it stopped instead of starting again."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import modules.services.dashboard  # noqa: E402,F401  (import order of the Dashboard package)
from modules.blueprint.dashboard import llm_tasks  # noqa: E402

TASK_ID = 'resume-test'


def output(item_id, text='敘述', success=True):
    result = {'success': success, 'insights': {'zh-TW': text, 'en': 'Text'}} if success else {'success': False, 'error': 'x'}
    return {'custom_id': item_id, 'field_key': 'f', 'result': result}


class LLMTaskResumeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for name, value in (('TASK_ROOT', root), ('CANCELLED_TASK_ROOT', root / '.cancelled')):
            patcher = patch.object(llm_tasks, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.handled, self.statuses = [], []

    def run_task(self, saved, count=4, task_type='annual_report', stop_at=None, tail='', retry=None):
        ids = [f'item-{number}' for number in range(1, count + 1)]
        requests = [{'custom_id': item_id, 'body': {'payload': {'item_id': item_id, 'field_key': 'f'}}} for item_id in ids]
        payload = {'items': [{'item_id': item_id} for item_id in ids]}
        llm_tasks._write_task_data(task_type, TASK_ID, {'PayloadJson': payload, 'ProgressCurrent': 0})
        llm_tasks._rewrite(task_type, TASK_ID, 'input.jsonl', requests)
        if saved is not None:
            llm_tasks._rewrite(task_type, TASK_ID, 'output.jsonl', saved)
        if tail:
            with (llm_tasks._dir(task_type, TASK_ID) / 'output.jsonl').open('a', encoding='utf-8') as file:
                file.write(tail)
        if retry:
            llm_tasks._rewrite(task_type, TASK_ID, 'retry.jsonl', [request for request in requests if request['custom_id'] == retry])

        def handler(item):
            if item['item_id'] == stop_at:
                raise KeyboardInterrupt  # The worker process ends here.
            self.handled.append(item['item_id'])
            return {'success': True, 'insights': {'zh-TW': '新敘述', 'en': 'New text'}}

        task = {'task_id': TASK_ID, 'task_type': task_type, 'payload': payload}
        with patch.object(llm_tasks, 'claim_next_llm_task', return_value=task), \
                patch.object(llm_tasks, '_insight_handler', return_value=handler), \
                patch.object(llm_tasks, '_update', side_effect=lambda task_id, status=None: self.statuses.append(status)):
            llm_tasks.process_next_llm_task('worker-test')
        return llm_tasks._rows(task_type, TASK_ID, 'output.jsonl')

    def ids(self, rows):
        return [row['custom_id'] for row in rows]

    def test_new_task_runs_every_item(self):
        rows = self.run_task(None)
        self.assertEqual(self.handled, ['item-1', 'item-2', 'item-3', 'item-4'])
        self.assertEqual((len(rows), self.statuses), (4, ['completed']))

    def test_stopped_task_continues(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_task(None, stop_at='item-3')
        saved = llm_tasks._rows('annual_report', TASK_ID, 'output.jsonl')
        self.assertEqual(self.ids(saved), ['item-1', 'item-2'])
        self.handled.clear()
        rows = self.run_task(saved)
        self.assertEqual(self.handled, ['item-3', 'item-4'])
        self.assertEqual(self.ids(rows), ['item-1', 'item-2', 'item-3', 'item-4'])
        self.assertEqual(self.statuses, ['completed'])
        self.assertEqual(llm_tasks._read_task_data('annual_report', TASK_ID)['ProgressCurrent'], 4)

    def test_repeated_results_of_an_earlier_restart_are_removed(self):
        rows = self.run_task([output('item-1', '舊'), output('item-2'), output('item-1', '後')])
        self.assertEqual(self.handled, ['item-3', 'item-4'])
        self.assertEqual(self.ids(rows), ['item-1', 'item-2', 'item-3', 'item-4'])
        self.assertEqual(rows[0]['result']['insights']['zh-TW'], '後')
        self.assertEqual(self.statuses, ['completed'])

    def test_failed_and_half_written_results_run_again(self):
        rows = self.run_task([output('item-1'), output('item-2', success=False)], tail='{"custom_id": "item-3", "resu')
        self.assertEqual(self.handled, ['item-2', 'item-3', 'item-4'])
        self.assertEqual((len(rows), self.statuses), (4, ['completed']))

    def test_task_stopped_after_its_last_item_is_completed(self):
        self.run_task([output(f'item-{number}') for number in range(1, 5)])
        self.assertEqual((self.handled, self.statuses), ([], ['completed']))

    def test_single_item_retry_is_unchanged(self):
        rows = self.run_task([output(f'item-{number}') for number in (1, 3, 4)], retry='item-2')
        self.assertEqual(self.handled, ['item-2'])
        self.assertEqual((len(rows), self.statuses), (4, ['completed']))

    def test_indicator_report_without_english_continues(self):
        saved = [{'custom_id': 'item-1', 'result': {'success': True, 'insight': '敘述'}}]
        self.run_task(saved, task_type='indicator_report')
        self.assertEqual(self.handled, ['item-2', 'item-3', 'item-4'])
        self.assertEqual(self.statuses, ['completed'])


if __name__ == '__main__':
    unittest.main()
