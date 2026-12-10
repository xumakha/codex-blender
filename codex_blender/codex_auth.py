"""User-initiated Codex CLI browser login for the local Studio UI.

Credentials remain in the CLI's configured store. Never return raw CLI output or
tokens to the browser, and never log out or rotate accounts automatically.
"""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
from urllib.parse import urlsplit

import psutil

from .config import ROOT, codex_command, codex_environment

LOGIN_TIMEOUT = 300
ACTIVE = {'starting', 'waiting'}


def login_url(line):
    """Only expose the official OAuth entry point, never a callback or token URL."""
    for candidate in re.findall(r'https://[^\s<>\"\x1b]+', line):
        try:
            value = urlsplit(candidate)
            if (value.scheme == 'https' and value.netloc == 'auth.openai.com'
                    and value.path == '/oauth/authorize' and not value.fragment):
                return candidate
        except ValueError:
            continue
    return None


def account_email(env):
    """Read an optional display label; these unverified claims never authorize anything."""
    try:
        data = json.loads((Path(env['CODEX_HOME'])/'auth.json').read_text(encoding='utf-8'))
        token = data['tokens']['id_token']
        payload = token.split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        email = claims.get('email')
        if isinstance(email, str) and len(email) <= 254 and '@' in email:
            return email
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    return None


def stop_login(process):
    """Stop this login process and its Node/native children, never other Codex work."""
    if process.poll() is not None:
        return
    try:
        children = psutil.Process(process.pid).children(recursive=True)
    except psutil.Error:
        children = []
    for child in reversed(children):
        try:
            child.terminate()
        except psutil.Error:
            pass
    try:
        process.terminate()
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)
    except OSError:
        pass
    _, alive = psutil.wait_procs(children, timeout=1)
    for child in alive:
        try:
            child.kill()
        except psutil.Error:
            pass


class CodexAuth:
    def __init__(self):
        self._lock = threading.RLock()
        self._process = None
        self._timer = None
        self._checked_at = 0
        self._account = {'available': True, 'authenticated': False, 'method': None, 'email': None}
        self._login = {'state': 'idle', 'url': None, 'error': None}

    def _snapshot(self):
        return {**self._account, 'login': dict(self._login)}

    def _probe(self):
        self._account = {'available': True, 'authenticated': False, 'method': None, 'email': None}
        try:
            command, env = codex_command(), codex_environment()
        except (RuntimeError, ValueError, OSError):
            self._account['available'] = False
            return
        try:
            result = subprocess.run(command + ['login', 'status'], cwd=ROOT, env=env,
                stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8', errors='replace',
                timeout=8, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        except (OSError, subprocess.TimeoutExpired):
            self._account['status_error'] = 'Chưa kiểm tra được phiên Codex. Bấm Kiểm tra lại.'
            return
        if result.returncode == 0:
            chatgpt = 'chatgpt' in (result.stdout + result.stderr).casefold()
            self._account.update(authenticated=True, method='chatgpt' if chatgpt else 'api_key',
                                 email=account_email(env) if chatgpt else None)

    def status(self, refresh=False):
        with self._lock:
            if self._login['state'] not in ACTIVE and (refresh or time.monotonic() >= self._checked_at):
                self._probe()
                self._checked_at = time.monotonic() + 15
            return self._snapshot()

    def start(self):
        with self._lock:
            # Repeated clicks and multiple Studio tabs share one login attempt.
            if self._login['state'] in ACTIVE:
                return self._snapshot()
            process = subprocess.Popen(codex_command() + ['login'], cwd=ROOT, env=codex_environment(),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace', bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            self._process = process
            self._login = {'state': 'starting', 'url': None, 'error': None}
            self._timer = threading.Timer(LOGIN_TIMEOUT, self._expire, args=(process,))
            self._timer.daemon = True
            self._timer.start()
            threading.Thread(target=self._watch, args=(process,), daemon=True).start()
            return self._snapshot()

    def _watch(self, process):
        port_busy = False
        try:
            for line in process.stdout:
                port_busy |= 'address already in use' in line.casefold() or 'os error 10048' in line.casefold()
                url = login_url(line)
                if url:
                    with self._lock:
                        if self._process is process and self._login['state'] in ACTIVE:
                            self._login.update(state='waiting', url=url)
            returncode = process.wait()
            with self._lock:
                if self._process is not process or self._login['state'] not in ACTIVE:
                    return
                if returncode == 0:
                    self._login = {'state': 'completed', 'url': None, 'error': None}
                    from .planner_policy import clear_model_suppressions
                    clear_model_suppressions()
                else:
                    message = ('Một cửa sổ đăng nhập Codex khác đang mở. Hoàn tất hoặc đóng cửa sổ đó rồi thử lại.'
                               if port_busy else 'Chưa đăng nhập được Codex. Bấm Đổi tài khoản để thử lại trên trang OpenAI.')
                    self._login = {'state': 'failed', 'url': None, 'error': message}
                self._checked_at = 0
        except (OSError, ValueError):
            with self._lock:
                if self._process is process and self._login['state'] in ACTIVE:
                    stop_login(process)
                    self._login = {'state': 'failed', 'url': None, 'error': 'Kết nối đăng nhập bị ngắt. Hãy thử lại.'}
                    self._checked_at = 0
        finally:
            process.stdout.close()
            with self._lock:
                if self._process is process and self._timer:
                    self._timer.cancel()

    def _cancel(self, state):
        if self._login['state'] in ACTIVE:
            self._login = {'state': state, 'url': None, 'error': None}
            if self._timer:
                self._timer.cancel()
            stop_login(self._process)
            self._checked_at = 0
        return self._snapshot()

    def cancel(self):
        with self._lock:
            return self._cancel('cancelled')

    def _expire(self, process):
        with self._lock:
            if self._process is process:
                self._cancel('expired')


auth = CodexAuth()
