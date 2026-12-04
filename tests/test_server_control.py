import unittest
import sys
from unittest.mock import Mock, patch

import psutil
from codex_blender import server_control


class ServerControlTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Windows HTTP loop')
    def test_windows_http_uses_selector_without_changing_worker_event_loop_policy(self):
        import asyncio
        from codex_blender import webapp
        policy = asyncio.get_event_loop_policy()
        loops = []
        async def serve():
            loops.append(asyncio.get_running_loop())
        server = Mock()
        server.serve.side_effect = serve
        with patch('uvicorn.Server', return_value=server), \
             patch('codex_blender.unity_sync.start_background', return_value=None):
            webapp.main(port=0)
        self.assertEqual(len(loops), 1)
        self.assertIsInstance(loops[0], asyncio.SelectorEventLoop)
        self.assertTrue(loops[0].is_closed())
        self.assertIs(asyncio.get_event_loop_policy(), policy)

    def test_shutdown_stops_only_own_descendants_and_exits(self):
        first, second = Mock(), Mock()
        process=Mock()
        process.children.return_value=[first,second]
        with patch.object(server_control.psutil,'Process',return_value=process) as lookup, \
             patch.object(server_control.psutil,'wait_procs',return_value=([first],[second])), \
             patch.object(server_control.os,'getpid',return_value=123), \
             patch.object(server_control.os,'_exit') as exit_process:
            server_control.stop_server()
        lookup.assert_called_once_with(123)
        process.children.assert_called_once_with(recursive=True)
        first.terminate.assert_called_once()
        second.terminate.assert_called_once()
        first.kill.assert_not_called()
        second.kill.assert_called_once()
        exit_process.assert_called_once_with(0)

    def test_already_exited_child_does_not_prevent_shutdown(self):
        child=Mock()
        child.terminate.side_effect=psutil.NoSuchProcess(123)
        with patch.object(server_control.psutil,'Process') as process, \
             patch.object(server_control.psutil,'wait_procs',return_value=([],[])), \
             patch.object(server_control.os,'_exit') as exit_process:
            process.return_value.children.return_value=[child]
            server_control.stop_server()
        exit_process.assert_called_once_with(0)

    def test_schedule_is_delayed_and_idempotent(self):
        with patch.object(server_control,'_scheduled',False), \
             patch.object(server_control.threading,'Timer') as timer:
            server_control.schedule_shutdown()
            server_control.schedule_shutdown()
            timer.assert_called_once_with(.5,server_control.stop_server)
            self.assertTrue(timer.return_value.daemon)
            timer.return_value.start.assert_called_once()
