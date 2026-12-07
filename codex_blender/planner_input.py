"""Conservative limits for the CLI's 1,048,576-character input envelope."""
import json


# UTF-8 bytes also bound the number of characters, including escaped JSON and
# non-ASCII briefs. Leave room for instructions, runtime knowledge and retries.
MAX_INPUT_BYTES = 1_048_576
TASK_BUDGET_BYTES = 750_000


def task_json(task):
    return json.dumps(task, ensure_ascii=False, separators=(',', ':'))


def input_bytes(value):
    return len(value.encode('utf-8'))
