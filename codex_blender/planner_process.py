"""Interrupt a CLI capacity backoff without changing global Codex configuration."""
import json
from pathlib import Path
import subprocess
import threading

import psutil

from .planner_policy import model_at_capacity, transient_rate_limit


def _diagnostic(text, matches):
    for line in text.splitlines():
        if line.lstrip().startswith('{'):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            # Model-generated prose can mention overload as ordinary task data.
            if event.get('type') not in {'error', 'turn.failed', 'response.failed', 'response.error'}:
                continue
        if matches(line):
            return True
    return False


def capacity_diagnostic(text):
    return _diagnostic(text, model_at_capacity)


def rate_limit_diagnostic(text):
    return _diagnostic(text, transient_rate_limit)


def startup_access_denied(text):
    def matches(line):
        value = line.casefold()
        return ('failed to initialize in-process app-server client' in value
                and any(reason in value for reason in ('access is denied', 'permission denied', 'os error 5')))
    return _diagnostic(text, matches)


def has_planner_output(result):
    """Codex can create the output file at startup, before writing any JSON."""
    try:
        return Path(result).stat().st_size > 0
    except OSError:
        return False


def stop_planner_call(result):
    """Stop only processes identified by this call's unique -o output path."""
    expected = str(Path(result).resolve()).casefold()
    stopped = False
    for process in psutil.process_iter():
        try:
            args = process.cmdline()
            matches = any(arg == '-o' and i + 1 < len(args)
                          and str(Path(args[i+1].strip('"')).resolve()).casefold() == expected
                          for i, arg in enumerate(args))
            if not matches:
                continue
            for child in reversed(process.children(recursive=True)):
                try:
                    child.terminate()
                except psutil.NoSuchProcess:
                    pass
            process.terminate()
            stopped = True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return stopped


def run_planner(command, *, log_path, offset, result, **kwargs):
    """Watch live diagnostics while subprocess.run retains its existing contract."""
    done = threading.Event()
    def watch():
        while not done.wait(.2):
            if has_planner_output(result):
                return
            try:
                with Path(log_path).open('rb') as stream:
                    stream.seek(max(offset, Path(log_path).stat().st_size - 2_000_000))
                    tail = stream.read().decode('utf-8', errors='replace')
                if (capacity_diagnostic(tail) or rate_limit_diagnostic(tail)) and stop_planner_call(result):
                    return
            except (OSError, psutil.Error):
                # Monitoring must never discard a valid model response.
                continue
    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        return subprocess.run(command, **kwargs)
    except subprocess.TimeoutExpired:
        # On Windows subprocess.run can kill the Node launcher while its native
        # Codex child continues running. Match this call's unique output path so
        # an orphan cannot survive the time limit or overlap the next retry.
        stop_planner_call(result)
        raise
    finally:
        done.set()
        watcher.join(timeout=1)
