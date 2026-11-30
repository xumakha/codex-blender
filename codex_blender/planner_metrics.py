"""Record measured CLI usage and latency, without estimating costs or missing tokens."""
import json
import re
from .jobs import write_json


TOKEN_FIELDS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens')


def read_usage(output):
    totals = {}
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get('type') != 'turn.completed':
            continue
        usage = event.get('usage')
        if not isinstance(usage, dict):
            continue
        for key in TOKEN_FIELDS:
            number = usage.get(key)
            if type(number) is int and number >= 0:
                totals[key] = totals.get(key, 0)+number
    if not totals:
        legacy = re.findall(r'tokens used\s*\n\s*([\d,]+)', output)
        if legacy:
            totals['reported_tokens'] = sum(int(number.replace(',', '')) for number in legacy)
    return totals


def record_call(pid, choice, *, stage, elapsed, usage, input_bytes, returncode, timed_out):
    from . import studio
    record = {**choice.as_dict(), 'stage': stage, 'elapsed_seconds': round(elapsed, 3),
              'usage': usage, 'input_bytes': input_bytes, 'returncode': returncode, 'timed_out': timed_out}
    with studio.LOCK:
        path = studio.project_path(pid)/'planner-usage.json'
        try:
            document = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            document = {'version': 1, 'calls': []}
        if not isinstance(document, dict) or not isinstance(document.get('calls'), list):
            document = {'version': 1, 'calls': []}
        document['calls'].append(record)
        summary = {'calls': len(document['calls']), 'elapsed_seconds': 0, 'unknown_usage_calls': 0,
                   'input_tokens': 0, 'cached_input_tokens': 0, 'output_tokens': 0, 'by_model': {}}
        for call in document['calls']:
            seconds = call['elapsed_seconds']
            summary['elapsed_seconds'] += seconds
            summary['unknown_usage_calls'] += int(not call['usage'])
            item = summary['by_model'].setdefault(call['model'], {'calls': 0, 'elapsed_seconds': 0})
            item['calls'] += 1
            item['elapsed_seconds'] = round(item['elapsed_seconds']+seconds, 3)
            for key, number in call['usage'].items():
                summary[key] = summary.get(key, 0)+number
                item[key] = item.get(key, 0)+number
        summary['elapsed_seconds'] = round(summary['elapsed_seconds'], 3)
        document['summary'] = summary
        write_json(path, document)
        studio.save_project(pid, planner_usage=summary, planner_current={**choice.as_dict(), 'stage': stage, 'active': False})
