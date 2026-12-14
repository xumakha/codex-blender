import base64
import json
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from starlette.testclient import TestClient

from codex_blender import codex_auth, planner_policy
from codex_blender.webapp import app


class LoginOutput:
    def __init__(self):
        self.lines = queue.Queue()

    def __iter__(self):
        while (line := self.lines.get()) is not None:
            yield line

    def close(self):
        pass


class LoginProcess:
    def __init__(self):
        self.stdout = LoginOutput()
        self.returncode = None
        self.done = threading.Event()

    def finish(self, code=0):
        self.returncode = code
        self.stdout.lines.put(None)
        self.done.set()

    def wait(self, timeout=None):
        if not self.done.wait(timeout):
            raise subprocess.TimeoutExpired('fake codex login', timeout)
        return self.returncode


class CodexAuthTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(temporary)
        self.env = {'CODEX_HOME': str(self.home), 'HOME': str(self.home)}
        self.process = LoginProcess()
        self.command = self.enterContext(patch.object(codex_auth, 'codex_command', return_value=['codex-test']))
        self.enterContext(patch.object(codex_auth, 'codex_environment', return_value=self.env))
        self.launch = self.enterContext(patch.object(codex_auth.subprocess, 'Popen', return_value=self.process))
        self.probe = self.enterContext(patch.object(codex_auth.subprocess, 'run', return_value=
            subprocess.CompletedProcess([], 0, '', 'Logged in using ChatGPT')))
        self.stop = self.enterContext(patch.object(codex_auth, 'stop_login', side_effect=lambda p:p.finish(1)))
        self.clear_models = self.enterContext(patch.object(planner_policy, 'clear_model_suppressions'))
        self.auth = codex_auth.CodexAuth()
        self.addCleanup(self.auth.cancel)

    def wait_for(self, state):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            value = self.auth.status()
            if value['login']['state'] == state:
                return value
            time.sleep(.005)
        self.fail(f'Login did not reach {state}')

    def test_account_status_exposes_only_display_email(self):
        payload = base64.urlsafe_b64encode(json.dumps({'email':'new@example.test'}).encode()).decode().rstrip('=')
        (self.home/'auth.json').write_text(json.dumps({'tokens':{'id_token':f'header.{payload}.signature',
            'access_token':'access-secret','refresh_token':'refresh-secret'}}))
        value = self.auth.status()
        self.assertTrue(value['authenticated'])
        self.assertEqual(value['email'], 'new@example.test')
        self.assertNotIn('secret', json.dumps(value))
        self.assertNotIn(payload, json.dumps(value))
        self.auth.status()
        self.probe.assert_called_once()
        self.auth.status(refresh=True)
        self.assertEqual(self.probe.call_count, 2)

    def test_api_key_status_never_returns_cli_output_or_stale_email(self):
        self.probe.return_value = subprocess.CompletedProcess([], 0, '', 'Logged in using API key: sk-secret')
        value = self.auth.status()
        self.assertTrue(value['authenticated'])
        self.assertEqual(value['method'], 'api_key')
        self.assertIsNone(value['email'])
        self.assertNotIn('sk-secret', json.dumps(value))

    def test_missing_cli_and_unresponsive_status_are_reported_without_raw_errors(self):
        self.command.side_effect = RuntimeError('not installed')
        self.assertFalse(self.auth.status()['available'])
        self.command.side_effect = None
        self.probe.side_effect = subprocess.TimeoutExpired('secret command', 8)
        value = self.auth.status(refresh=True)
        self.assertTrue(value['available'])
        self.assertIn('status_error', value)
        self.assertNotIn('secret', json.dumps(value))

    def test_single_background_login_and_official_link_survive_page_reload(self):
        first = self.auth.start()
        self.assertEqual(first['login']['state'], 'starting')
        self.auth.start()
        self.launch.assert_called_once()
        args, options = self.launch.call_args
        self.assertEqual(args[0], ['codex-test','login'])
        self.assertEqual(options['env'], self.env)
        self.assertEqual(options['stdin'], subprocess.DEVNULL)
        self.assertNotIn('shell', options)
        self.process.stdout.lines.put('Ignore http://localhost:1455/auth/callback?code=secret\n')
        self.process.stdout.lines.put('https://auth.openai.com/oauth/authorize?client_id=test&state=nonce\n')
        waiting = self.wait_for('waiting')
        self.assertTrue(waiting['login']['url'].startswith('https://auth.openai.com/oauth/authorize?'))
        self.probe.assert_not_called()
        self.process.finish()
        completed = self.wait_for('completed')
        self.assertTrue(completed['authenticated'])
        self.assertIsNone(completed['login']['url'])
        self.clear_models.assert_called_once()

    def test_cancel_and_timeout_stop_only_the_current_login(self):
        self.auth.start()
        self.assertEqual(self.auth.cancel()['login']['state'], 'cancelled')
        self.stop.assert_called_once_with(self.process)
        self.auth._expire(self.process)
        self.assertEqual(self.auth.status()['login']['state'], 'cancelled')
        other = LoginProcess()
        self.launch.return_value = other
        self.auth.start()
        self.auth._expire(self.process)  # A late timer from the previous attempt.
        self.assertEqual(self.auth.status()['login']['state'], 'starting')
        self.auth._expire(other)
        self.assertEqual(self.auth.status()['login']['state'], 'expired')
        self.clear_models.assert_not_called()

    def test_failed_login_redacts_diagnostics_and_can_be_retried(self):
        self.auth.start()
        self.process.stdout.lines.put('Error with refresh_token=secret and http://localhost:1455/?code=secret\n')
        self.process.finish(1)
        value = self.wait_for('failed')
        self.assertNotIn('secret', json.dumps(value))
        self.assertTrue(value['login']['error'])
        other = LoginProcess()
        self.launch.return_value = other
        self.auth.start()
        self.assertEqual(self.launch.call_count, 2)

    def test_busy_callback_port_has_actionable_error(self):
        self.auth.start()
        self.process.stdout.lines.put('Address already in use (os error 10048)\n')
        self.process.finish(1)
        self.assertIn('khác đang mở', self.wait_for('failed')['login']['error'])

    def test_start_failure_does_not_leave_a_pending_login(self):
        self.launch.side_effect = OSError('spawn failed')
        with self.assertRaises(OSError):
            self.auth.start()
        self.assertEqual(self.auth.status()['login']['state'], 'idle')
        self.stop.assert_not_called()

    def test_login_urls_reject_callbacks_credentials_and_lookalike_hosts(self):
        for url in ('http://auth.openai.com/oauth/authorize', 'https://auth.openai.com.evil.test/oauth/authorize',
                    'https://auth.openai.com@evil.test/oauth/authorize', 'http://localhost:1455/auth/callback?code=x',
                    'https://auth.openai.com/oauth/token?access_token=x', 'https://auth.openai.com/oauth/authorize#token=x'):
            self.assertIsNone(codex_auth.login_url(url), url)

    def test_malformed_account_metadata_is_optional(self):
        for value in ('bad json', json.dumps({'tokens':{'id_token':'not.a.jwt'}}), json.dumps({'tokens':None})):
            (self.home/'auth.json').write_text(value)
            self.assertIsNone(codex_auth.account_email(self.env))


class LoginProcessCleanupTests(unittest.TestCase):
    def test_cleanup_only_terminates_owned_process_tree(self):
        process = Mock(pid=1234)
        process.poll.return_value = None
        child = Mock()
        owner = Mock()
        owner.children.return_value = [child]
        process.wait.side_effect = [subprocess.TimeoutExpired('login',2), 1]
        with patch.object(codex_auth.psutil,'Process',return_value=owner) as lookup, \
                patch.object(codex_auth.psutil,'wait_procs',return_value=([],[child])):
            codex_auth.stop_login(process)
        lookup.assert_called_once_with(1234)
        child.terminate.assert_called_once()
        child.kill.assert_called_once()
        process.terminate.assert_called_once()
        process.kill.assert_called_once()

    def test_new_account_resets_only_its_model_availability(self):
        home = 'test-home'
        with patch.dict('os.environ', {'CODEX_HOME':home}), patch.dict(planner_policy._UNAVAILABLE,
                {(home,'model'):100, ('other-home','model'):100},clear=True):
            planner_policy.clear_model_suppressions()
            self.assertEqual(planner_policy._UNAVAILABLE, {('other-home','model'):100})


class CodexAccountAPITests(unittest.TestCase):
    def test_usage_filters_account_data_and_selects_windows_by_duration(self):
        from codex_blender.codex_usage import usage_windows
        data = {'accountId':'private', 'rateLimitsByLimitId':{'codex':{
            'primary':{'usedPercent':0,'windowDurationMins':10080,'resetsAt':1800000000},
            'secondary':{'usedPercent':100,'windowDurationMins':300,'extra':'private'}}}}
        self.assertEqual(usage_windows(data), {
            'weekly':{'used_percent':0,'resets_at':1800000000},
            'five_hour':{'used_percent':100,'resets_at':None}})
        empty = {'weekly':None, 'five_hour':None}
        for window in (None, {'usedPercent':5,'windowDurationMins':60},
                       {'usedPercent':-1,'windowDurationMins':300}):
            self.assertEqual(usage_windows({'rateLimits':{'primary':window}}),empty)
        self.assertEqual(usage_windows({'rateLimits':{'limitId':'other',
            'primary':{'usedPercent':5,'windowDurationMins':300}}}),empty)

    def test_usage_endpoint_ignores_inactive_sessions_and_handles_unavailable_cli(self):
        client = TestClient(app, headers={'X-Studio-Request':'1'})
        self.addCleanup(client.close)
        account = {'method':'api_key','login':{'state':'idle'}}
        with patch.object(codex_auth.auth,'status',return_value=account), \
             patch('codex_blender.codex_usage.read_usage',side_effect=OSError('private')) as read:
            self.assertEqual(client.post('/api/codex/usage').json(), {'weekly':None,'five_hour':None})
            account.update(method='chatgpt',login={'state':'waiting'})
            client.post('/api/codex/usage')
            read.assert_not_called()
            account['login']['state']='completed'
            self.assertEqual(client.post('/api/codex/usage').json(), {'weekly':None,'five_hour':None})
            self.assertEqual(client.post('/api/codex/usage',headers={'X-Studio-Request':''}).status_code,403)
            read.assert_called_once()

    def test_endpoints_and_existing_same_origin_guards(self):
        # Do not run app lifespan: it restores the user's persisted video jobs.
        client = TestClient(app, headers={'X-Studio-Request':'1'})
        self.addCleanup(client.close)
        with patch.object(codex_auth.auth,'start',return_value={'login':{'state':'starting'}}) as start, \
                patch.object(codex_auth.auth,'cancel',return_value={'login':{'state':'cancelled'}}) as cancel, \
                patch.object(codex_auth.auth,'status',return_value={'authenticated':True}) as status:
            self.assertEqual(client.get('/api/codex/account?refresh=1').json(), {'authenticated':True})
            status.assert_called_once_with(refresh=True)
            for method in ('POST','DELETE'):
                self.assertEqual(client.request(method,'/api/codex/account',headers={'X-Studio-Request':''}).status_code,403)
                self.assertEqual(client.request(method,'/api/codex/account',headers={'Origin':'https://evil.test'}).status_code,403)
            start.assert_not_called()
            cancel.assert_not_called()
            self.assertEqual(client.post('/api/codex/account',json={}).status_code,202)
            self.assertEqual(client.delete('/api/codex/account').json(),{'login':{'state':'cancelled'}})
            start.assert_called_once_with()
            cancel.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
