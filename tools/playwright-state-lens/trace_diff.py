# SPDX-License-Identifier: MIT
"""Compare explicitly recorded Playwright storageState results in a local trace ZIP."""

import argparse
from bisect import bisect_left, bisect_right
import json
import math
from pathlib import Path
from zipfile import BadZipFile, ZipFile


VERSION = '0.1.0-experimental.1'
TRACE_FORMATS = (8, 10)
TRACE_BYTES_LIMIT = 64 * 1024 * 1024
MISSING = object()
CAPTURE = ('BrowserContext', 'storageState')
RELOAD = ('Page', 'reload')


def inconclusive(reason):
    return {'status': 'INCONCLUSIVE', 'reason': reason}


def find(items, field, value):
    if not isinstance(items, list):
        raise TypeError(f'Missing list for {field}')
    matches = [item for item in items if type(item[field]) is type(value) and item[field] == value]
    if len(matches) > 1:
        raise ValueError(f'Ambiguous {field}')
    return matches[0] if matches else None


def recorded_state(result):
    state = result.get('result')
    return state if isinstance(state, dict) and not result.get('error') else None


def observe(call, result, origin, target):
    state = recorded_state(result)
    if state is None:
        return inconclusive('The storageState call has no successful result.')
    if target.indexeddb and call.get('params', {}).get('indexedDB') is not True:
        return inconclusive('This call did not request indexedDB: true.')

    try:
        scope = find(state.get('origins'), 'origin', origin)
        if scope is None:
            return inconclusive('The selected origin was not included in this result.')

        if target.indexeddb:
            database_name, store_name, key = target.indexeddb
            database = find(scope.get('indexedDB'), 'name', database_name)
            store = find(database.get('stores'), 'name', store_name) if database else None
            if store is None:
                return inconclusive('The selected IndexedDB database or store was not included.')
            record = find(store.get('records'), 'key', key)
            if record is not None and 'value' not in record:
                return inconclusive('The selected IndexedDB value was not stored as plain JSON.')
        else:
            record = find(scope.get('localStorage'), 'name', target.local_storage)

        if record is None:
            return {'status': 'ABSENT'}
        value = record['value']
        if target.parse_json:
            value = json.loads(value)
        return {'status': 'PRESENT', 'value': value}
    except (KeyError, TypeError, ValueError):
        return inconclusive('The selected storage data could not be read as expected.')


def differences(before, after, path=''):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            token = key.replace('~', '~0').replace('/', '~1')
            yield from differences(before.get(key, MISSING), after.get(key, MISSING), f'{path}/{token}')
    elif before is MISSING or after is MISSING:
        if before is not after:
            observed = {'after': after} if before is MISSING else {'before': before}
            yield {'path': path, **observed}
    elif json.dumps(before, sort_keys=True) != json.dumps(after, sort_keys=True):
        yield {'path': path, 'before': before, 'after': after}


def timestamp(row, name):
    value = row.get(name)
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return value


def trace_actions(rows):
    results = {row['callId']: row for row in rows if row.get('type') == 'after'}
    captures = []
    reloads = []
    for row in rows:
        method = row.get('class'), row.get('method')
        if row.get('type') == 'before' and method in (CAPTURE, RELOAD):
            result = results.get(row['callId'], {})
            start, end = timestamp(row, 'startTime'), timestamp(result, 'endTime')
            if method == CAPTURE:
                captures.append((row, result, start, end))
            elif not result.get('error') and start is not None and end is not None and start <= end:
                reloads.append((start, end))
    return captures, sorted(reloads)


def timeline(trace_start, captures, reloads, origin, target):
    reload_starts = [start for start, _ in reloads]

    checkpoints = []
    previous = None
    previous_end = None
    for row, result, start, end in captures:
        observation = observe(row, result, origin, target)
        checkpoint = {'callId': row['callId'], 'atMs': None if end is None else round(end - trace_start, 3),
                      **observation}
        if previous is None:
            checkpoint['comparison'] = 'BASELINE'
        elif (previous_end is None or start is None or end is None or previous_end > start or start > end
              or 'INCONCLUSIVE' in (previous['status'], observation['status'])):
            checkpoint['comparison'] = 'INCONCLUSIVE'
        else:
            changes = list(differences(previous.get('value', MISSING), observation.get('value', MISSING)))
            checkpoint['comparison'] = 'CHANGED' if changes else 'UNCHANGED'
            checkpoint['differences'] = changes
        if previous_end is not None and start is not None:
            first_reload = bisect_left(reload_starts, previous_end)
            last_reload = bisect_right(reload_starts, start)
            checkpoint['reloadsBetween'] = [
                {'startedMs': round(begin - trace_start, 3), 'endedMs': round(finish - trace_start, 3)}
                for begin, finish in reloads[first_reload:last_reload] if finish <= start
            ]
        checkpoints.append(checkpoint)
        previous, previous_end = observation, end
    return checkpoints


def read_contexts(archive_path):
    with ZipFile(archive_path) as archive:
        logs = [info for info in archive.infolist() if info.filename.endswith('.trace') and not info.is_dir()]
        if sum(info.file_size for info in logs) > TRACE_BYTES_LIMIT:
            raise ValueError('The trace event logs exceed 64 MiB.')
        for entry in logs:
            with archive.open(entry) as stream:
                rows = [json.loads(line) for line in stream if line.strip()]
            headers = [row for row in rows if row.get('type') == 'context-options']
            if (len(headers) != 1 or headers[0].get('origin') != 'library'
                    or headers[0].get('version') not in TRACE_FORMATS):
                continue
            trace_start = timestamp(headers[0], 'monotonicTime')
            if trace_start is not None:
                captures, reloads = trace_actions(rows)
                if captures:
                    yield entry.filename, trace_start, captures, reloads


def list_origins(archive_path):
    origins = set()
    for _, _, captures, _ in read_contexts(archive_path):
        for _, result, _, _ in captures:
            state = recorded_state(result)
            scopes = state.get('origins') if state is not None else None
            if isinstance(scopes, list):
                origins.update(scope['origin'] for scope in scopes
                               if isinstance(scope, dict) and isinstance(scope.get('origin'), str))
    status = {'status': 'OBSERVED'} if origins else inconclusive(
        'No origins were included in successful storageState results in a trace format 8 or 10 context.')
    return {'version': VERSION, **status, 'origins': sorted(origins)}


def inspect(archive_path, origin, target):
    contexts = [
        {'log': name, 'checkpoints': timeline(trace_start, captures, reloads, origin, target)}
        for name, trace_start, captures, reloads in read_contexts(archive_path)
    ]

    comparable = any(row['comparison'] in ('CHANGED', 'UNCHANGED')
                     for context in contexts for row in context['checkpoints'])
    status = {'status': 'OBSERVED'} if comparable else inconclusive(
        'No comparable storageState pair for this selection in a trace format 8 or 10 context.')
    return {'version': VERSION, 'origin': origin, **status, 'contexts': contexts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version=VERSION)
    parser.add_argument('trace', type=Path, help='Existing trace.zip')
    parser.add_argument('--origin', help='Exact app origin for comparison, e.g. http://localhost:3000')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--indexeddb', nargs=3, metavar=('DATABASE', 'STORE', 'STRING_KEY'))
    source.add_argument('--local-storage', metavar='KEY')
    source.add_argument('--list-origins', action='store_true', help='Show recorded origins without storage values')
    parser.add_argument('--json', dest='parse_json', action='store_true', help='Parse a localStorage value as JSON')
    args = parser.parse_args()
    if args.list_origins and args.origin is not None:
        parser.error('--origin applies only when comparing a storage key')
    if not args.list_origins and not args.origin:
        parser.error('comparison requires --origin (use --list-origins if the origin is unknown)')
    if args.parse_json and args.local_storage is None:
        parser.error('--json applies only to --local-storage')
    try:
        report = list_origins(args.trace) if args.list_origins else inspect(args.trace, args.origin, args)
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, BadZipFile, KeyError, RuntimeError, TypeError, ValueError) as error:
        parser.exit(2, f'Could not read the trace: {error}\n')


if __name__ == '__main__':
    main()
