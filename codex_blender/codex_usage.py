"""Read the current Codex account's quota windows over local app-server stdio."""
import json
import os
import subprocess
import threading

from .codex_auth import stop_login
from .config import ROOT, codex_command, codex_environment


def usage_windows(result):
    windows = {'five_hour': None, 'weekly': None}
    if not isinstance(result, dict):
        return windows
    groups = result.get('rateLimitsByLimitId')
    limits = groups.get('codex') if isinstance(groups, dict) else None
    limits = limits or result.get('rateLimits')
    if not isinstance(limits, dict) or limits.get('limitId') not in (None, 'codex'):
        return windows
    for window in (limits.get('primary'), limits.get('secondary')):
        if not isinstance(window, dict):
            continue
        minutes = window.get('windowDurationMins')
        used = window.get('usedPercent')
        if type(minutes) is not int or type(used) not in (int, float) or not 0 <= used <= 100:
            continue
        name = {300:'five_hour', 10080:'weekly'}.get(minutes)
        if name:
            reset = window.get('resetsAt')
            windows[name] = {'used_percent': used,
                             'resets_at': reset if type(reset) is int and 0 < reset < 253402300800 else None}
    return windows


def read_usage():
    """Keep stdin open until the reply arrives. Never relay raw login or RPC data."""
    command = codex_command() + ['app-server', '-c', 'features.plugins=false',
                                 '-c', 'features.apps=false', '--listen', 'stdio://']
    with subprocess.Popen(command, cwd=ROOT, env=codex_environment(), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                          encoding='utf-8', errors='replace',
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0) as proc:
        def send(message):
            proc.stdin.write(json.dumps(message)+'\n')
            proc.stdin.flush()

        deadline = threading.Timer(12, stop_login, args=(proc,))
        deadline.daemon = True
        deadline.start()
        try:
            send({'id':1, 'method':'initialize', 'params':{'clientInfo':{
                'name':'frame_studio', 'title':'Frame Studio', 'version':'1.0'}}})
            for line in proc.stdout:
                message = json.loads(line)
                if not isinstance(message, dict) or message.get('id') not in (1, 2):
                    continue
                if 'error' in message:
                    break
                if message['id'] == 2:
                    return usage_windows(message.get('result'))
                send({'method':'initialized','params':{}})
                send({'id':2, 'method':'account/rateLimits/read', 'params':None})
        finally:
            deadline.cancel()
            try:
                proc.stdin.close()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                stop_login(proc)
    return usage_windows(None)
