import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from codex_blender.jobs import write_json
from codex_blender.asset_manager import AssetManager


class RegistryIOTests(unittest.TestCase):
    def test_atomic_write_retries_transient_windows_reader_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'record.json';write_json(path,{'old':True})
            original=Path.replace;calls=[]
            def locked(source,destination):
                calls.append(source)
                if len(calls)<3:raise PermissionError('transient reader handle')
                return original(source,destination)
            with patch.object(Path,'replace',locked),patch('codex_blender.jobs.time.sleep'):
                write_json(path,{'complete':'new'})
            self.assertEqual(json.loads(path.read_text()),{'complete':'new'})
            self.assertEqual(len(calls),3)
            self.assertEqual(list(Path(temporary).glob('*.tmp')),[])

    def test_separate_processes_register_without_losing_assets(self):
        code="""import sys
from codex_blender.asset_manager import AssetManager,FIELDS
m=AssetManager(sys.argv[1])
for i in range(3):
    a={key:None for key in FIELDS}
    a.update(asset_id=sys.argv[2]+'-'+str(i),name='Shared',category='test',description='Test',tags=[],source_file='source.glb',dimensions=[1,1,1],version=1)
    m.register(a)
"""
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary)/'source.glb').write_bytes(b'fixture')
            processes=[subprocess.Popen([sys.executable,'-c',code,temporary,str(i)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for i in range(3)]
            try:
                for process in processes:
                    stdout,stderr=process.communicate(timeout=30)
                    self.assertEqual(process.returncode,0,stdout+stderr)
            finally:
                for process in processes:
                    if process.poll() is None:process.kill();process.wait()
            self.assertEqual(len(AssetManager(temporary).read()['assets']),9)
