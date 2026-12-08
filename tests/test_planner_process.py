import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import psutil

from codex_blender.planner_process import capacity_diagnostic, rate_limit_diagnostic, run_planner, startup_access_denied, stop_planner_call


class PlannerProcessTests(unittest.TestCase):
    def test_timeout_stops_orphaned_native_cli_and_preserves_the_timeout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);result=root/'result.json';log_path=root/'log';pidfile=root/'child.pid'
            script=('import subprocess,sys,time,pathlib;'
                    'child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(20)","-o",sys.argv[1]]);'
                    'pathlib.Path(sys.argv[2]).write_text(str(child.pid));time.sleep(20)')
            with log_path.open('w') as log:
                with self.assertRaises(subprocess.TimeoutExpired):
                    run_planner([sys.executable,'-c',script,str(result),str(pidfile)],
                        log_path=log_path,offset=0,result=result,stdout=log,stderr=log,timeout=1)
            self.assertTrue(pidfile.exists())
            try:
                child=psutil.Process(int(pidfile.read_text()))
                psutil.wait_procs([child],timeout=2)
                self.assertTrue(not child.is_running() or child.status()==psutil.STATUS_ZOMBIE)
            except psutil.NoSuchProcess:
                pass

    def test_output_path_match_does_not_stop_unrelated_calls(self):
        with tempfile.TemporaryDirectory() as temporary:
            result=Path(temporary)/'result.json'
            matching=Mock();matching.cmdline.return_value=['codex','-o',str(result)]
            matching.children.return_value=[]
            unrelated=Mock();unrelated.cmdline.return_value=['codex','-o',str(result.with_name('other.json'))]
            with patch('codex_blender.planner_process.psutil.process_iter',return_value=[matching,unrelated]):
                self.assertTrue(stop_planner_call(result))
            matching.terminate.assert_called_once()
            unrelated.terminate.assert_not_called()

    def test_startup_access_denied_ignores_nonfatal_warnings_and_model_prose(self):
        error='Error: failed to initialize in-process app-server client: Access is denied. (os error 5)'
        self.assertTrue(startup_access_denied(error))
        self.assertTrue(startup_access_denied(json.dumps({'type':'error','message':error})))
        self.assertFalse(startup_access_denied('WARNING: failed to clean up stale arg0 temp dirs: Access is denied.'))
        self.assertFalse(startup_access_denied('failed to open memories DB: unable to open database file'))
        self.assertFalse(startup_access_denied(json.dumps({'type':'item.completed','item':{
            'type':'agent_message','text':error}})))

    def test_diagnostic_distinguishes_overload_from_quota_and_model_prose(self):
        warning='WARN responses_retry: Selected model is at capacity. Please try a different model.'
        self.assertTrue(capacity_diagnostic(warning))
        self.assertTrue(capacity_diagnostic(json.dumps({'type':'turn.failed','error':{'message':warning}})))
        self.assertFalse(capacity_diagnostic(json.dumps({'type':'item.completed','item':{
            'type':'agent_message','text':'Selected model is at capacity.'}})))
        self.assertFalse(capacity_diagnostic('Model usage limit reached'))
        self.assertFalse(capacity_diagnostic('Model rate limit reached'))
        self.assertTrue(rate_limit_diagnostic('{"type":"error","message":"last status: 429 Too Many Requests"}'))
        self.assertFalse(rate_limit_diagnostic('HTTP 429 insufficient_quota'))
        self.assertFalse(rate_limit_diagnostic(json.dumps({'type':'item.completed','item':{
            'type':'agent_message','text':'HTTP 429 Too Many Requests'}})))

    def test_live_capacity_warning_stops_backoff_instead_of_waiting(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);log_path=folder/'planning.log';result=folder/'unique-output.json'
            script="import time;print('WARN responses_retry: Selected model is at capacity.',flush=True);time.sleep(15)"
            started=time.monotonic()
            with log_path.open('w',encoding='utf-8') as log:
                process=run_planner([sys.executable,'-c',script,'-o',str(result)],
                    log_path=log_path,offset=0,result=result,stdout=log,stderr=log,timeout=6)
            self.assertNotEqual(process.returncode,0)
            self.assertLess(time.monotonic()-started,4)

    def test_old_overload_log_does_not_cancel_new_successful_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);log_path=folder/'planning.log';result=folder/'output.json'
            log_path.write_text('Selected model is at capacity.\n',encoding='utf-8')
            offset=log_path.stat().st_size
            with log_path.open('a',encoding='utf-8') as log:
                process=run_planner([sys.executable,'-c','import time;time.sleep(.4)'],
                    log_path=log_path,offset=offset,result=result,stdout=log,stderr=log,timeout=4)
            self.assertEqual(process.returncode,0)


if __name__=='__main__':
    unittest.main()
