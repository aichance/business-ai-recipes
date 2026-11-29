import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


SCRIPT = Path(__file__).resolve().parents[1] / 'trace_diff.py'
ORIGIN = 'http://localhost:3000'
HEADER = {'type': 'context-options', 'version': 10, 'origin': 'library', 'monotonicTime': 100}
RELOAD = [
    {'type': 'before', 'callId': 'reload', 'class': 'Page', 'method': 'reload', 'startTime': 135},
    {'type': 'after', 'callId': 'reload', 'endTime': 142},
]


def capture(call, at, records, *, indexeddb=True, local_storage=()):
    return [
        {'type': 'before', 'callId': call, 'class': 'BrowserContext', 'method': 'storageState',
         'startTime': at - 5, 'params': {'indexedDB': indexeddb}},
        {'type': 'after', 'callId': call, 'endTime': at, 'result': {'origins': [
            {'origin': ORIGIN, 'localStorage': list(local_storage), 'indexedDB': [
                {'name': 'drafts', 'stores': [{'name': 'notes', 'records': records}]},
            ]},
        ]}},
    ]


class TraceDiffTest(unittest.TestCase):
    def inspect(self, streams, *selection):
        with tempfile.TemporaryDirectory() as temp:
            archive_path = Path(temp) / 'trace.zip'
            with ZipFile(archive_path, 'w') as archive:
                for filename, events in streams.items():
                    archive.writestr(filename, '\n'.join(map(json.dumps, events)))
            command = [sys.executable, str(SCRIPT), str(archive_path)]
            if selection != ('--list-origins',):
                command.extend(('--origin', ORIGIN))
            command.extend(selection or ('--indexeddb', 'drafts', 'notes', 'current'))
            result = subprocess.run(command, capture_output=True, text=True, check=True)
            return json.loads(result.stdout)

    def test_diff_and_reload_bracket(self):
        before = capture('before', 130, [{'key': 'current', 'value': {'body': 'draft', 'revision': 1}}])
        after = capture('after', 155, [{'key': 'current', 'value': {'body': '', 'revision': 2}}])
        report = self.inspect({'trace.trace': [HEADER, *before, *RELOAD, *after]})
        row = report['contexts'][0]['checkpoints'][1]
        self.assertEqual(row['comparison'], 'CHANGED')
        self.assertEqual(row['atMs'], 55)
        self.assertEqual(row['reloadsBetween'], [{'startedMs': 35, 'endedMs': 42}])
        self.assertEqual(row['differences'], [
            {'path': '/body', 'before': 'draft', 'after': ''},
            {'path': '/revision', 'before': 1, 'after': 2},
        ])

    def test_missing_idb_capture_prevents_comparison(self):
        before = capture('before', 130, [], indexeddb=False)
        after = capture('after', 155, [{'key': 'current', 'value': 'draft'}])
        report = self.inspect({'trace.trace': [HEADER, *before, *RELOAD, *after]})
        first, last = report['contexts'][0]['checkpoints']
        self.assertEqual(report['status'], 'INCONCLUSIVE')
        self.assertIn('indexedDB: true', first['reason'])
        self.assertEqual(last['comparison'], 'INCONCLUSIVE')
        self.assertNotIn('differences', last)

    def test_absent_record_and_stored_null_are_distinct(self):
        before = capture('before', 130, [])
        after = capture('after', 155, [{'key': 'current', 'value': None}])
        report = self.inspect({'trace.trace': [HEADER, *before, *after]})
        first, last = report['contexts'][0]['checkpoints']
        self.assertEqual(first['status'], 'ABSENT')
        self.assertEqual(last['status'], 'PRESENT')
        self.assertEqual(last['differences'], [{'path': '', 'after': None}])

    def test_equal_local_json_and_unselected_values(self):
        initial = [{'name': 'draft', 'value': '{"body":"draft"}'}]
        before = capture('before', 130, [], local_storage=initial)
        after = capture('after', 155, [], local_storage=[*initial, {'name': 'other', 'value': 'unused'}])
        report = self.inspect({'trace.trace': [HEADER, *before, *RELOAD, *after]}, '--local-storage', 'draft', '--json')
        row = report['contexts'][0]['checkpoints'][1]
        self.assertEqual(row['value'], {'body': 'draft'})
        self.assertEqual(row['comparison'], 'UNCHANGED')
        self.assertNotIn('unused', json.dumps(report))

    def test_never_compare_across_context_logs_or_without_captures(self):
        only = capture('same-id', 130, [])
        report = self.inspect({'0-trace.trace': [HEADER, *only], '1-trace.trace': [HEADER, *only]})
        self.assertEqual(report['status'], 'INCONCLUSIVE')
        self.assertTrue(all(len(ctx['checkpoints']) == 1 for ctx in report['contexts']))
        report = self.inspect({'trace.trace': [HEADER, *RELOAD]})
        self.assertEqual(report['status'], 'INCONCLUSIVE')
        self.assertEqual(report['contexts'], [])

    def test_lists_only_origins_from_successful_storage_captures(self):
        sample = capture('captured', 130, [{'key': 'current', 'value': 'synthetic-draft'}])
        sample[-1]['result']['origins'].append({'origin': 'https://secondary.example'})
        failed = capture('failed', 150, [])
        failed[-1]['result']['origins'][0]['origin'] = 'https://failed.example'
        failed[-1]['error'] = {'message': 'synthetic capture failure'}
        report = self.inspect({'trace.trace': [HEADER, *sample, *failed],
                               'other.trace': [HEADER, *sample]}, '--list-origins')
        self.assertEqual(report['status'], 'OBSERVED')
        self.assertEqual(report['origins'], [ORIGIN, 'https://secondary.example'])
        self.assertNotIn('synthetic-draft', json.dumps(report))
        report = self.inspect({'trace.trace': [HEADER, *failed]}, '--list-origins')
        self.assertEqual(report['status'], 'INCONCLUSIVE')
        self.assertEqual(report['origins'], [])

    def test_trace_format_eight_supports_only_plain_values(self):
        header = {**HEADER, 'version': 8}
        before = capture('before', 130, [{'key': 'current', 'value': {'body': 'draft'}}])
        after = capture('after', 155, [{'key': 'current', 'value': {'body': ''}}])
        report = self.inspect({'trace.trace': [header, *before, *RELOAD, *after]})
        self.assertEqual(report['contexts'][0]['checkpoints'][1]['differences'], [
            {'path': '/body', 'before': 'draft', 'after': ''},
        ])
        encoded = capture('encoded', 175, [{'key': 'current', 'valueEncoded': {'d': '2026-10-31T00:00:00Z'}}])
        report = self.inspect({'trace.trace': [header, *before, *encoded]})
        self.assertEqual(report['status'], 'INCONCLUSIVE')
        self.assertEqual(report['contexts'][0]['checkpoints'][1]['status'], 'INCONCLUSIVE')


if __name__ == '__main__':
    unittest.main()
