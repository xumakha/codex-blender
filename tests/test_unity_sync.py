import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from codex_blender import config, unity_sync


def write_glb(path, label='triangle'):
    document = {'asset': {'version': '2.0'}, 'buffers': [{'byteLength': 36}],
                'bufferViews': [{'buffer': 0, 'byteOffset': 0, 'byteLength': 36, 'target': 34962}],
                'accessors': [{'bufferView': 0, 'componentType': 5126, 'count': 3, 'type': 'VEC3',
                               'min': [0, 0, 0], 'max': [1, 1, 0]}],
                'meshes': [{'primitives': [{'attributes': {'POSITION': 0}}]}],
                'nodes': [{'name': label, 'mesh': 0}], 'scenes': [{'nodes': [0]}], 'scene': 0}
    data = json.dumps(document).encode()
    data += b' ' * (-len(data) % 4)
    vertices = struct.pack('<9f', 0, 0, 0, 1, 0, 0, 0, 1, 0)
    total = 12 + 8 + len(data) + 8 + len(vertices)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack('<4sII', b'glTF', 2, total)
                     + struct.pack('<I4s', len(data), b'JSON') + data
                     + struct.pack('<I4s', len(vertices), b'BIN\0') + vertices)


class UnitySyncTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / 'library'
        self.source.mkdir()
        self.project = self.root / 'Unity'
        (self.project / 'ProjectSettings').mkdir(parents=True)
        (self.project / 'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.0.85f2')
        (self.project / 'Packages').mkdir()
        (self.project / 'Packages/manifest.json').write_text(
            json.dumps({'dependencies': {'com.unity.cloud.gltfast': '6.21.0'}}))
        self.data = self.root / 'data'
        self.destination = self.project / unity_sync.ASSET_FOLDER
        self.patches = [patch.object(config, 'DATA', self.data),
                        patch.object(config, 'assets_dir', return_value=self.source)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temporary.cleanup()

    def enable(self):
        unity_sync.configure(self.project)

    def test_disabled_sync_has_no_effect(self):
        write_glb(self.source / 'model.glb')
        self.assertEqual(unity_sync.sync_once(), {'enabled': False})
        self.assertFalse(self.destination.exists())

    def test_copies_models_recipes_timings_and_media_without_blender_sources_or_staging(self):
        self.enable()
        write_glb(self.source / 'assembly.glb')
        write_glb(self.source / 'parts/hinge.glb')
        recipe = {'objects': [{'name': 'door', 'asset': 'parts/hinge.glb', 'parent': 'cabinet',
                               'asset_pivot': [0, 0, 1], 'rotation': [0, 0, 90]}]}
        (self.source / 'assembly.json').write_text(json.dumps(recipe))
        (self.source / 'speech.words.json').write_text('{"words":[{"text":"hello","start":0.1,"end":0.4}]}')
        (self.source / 'speech.wav').write_bytes(b'voice fixture')
        (self.source / 'original.blend').write_bytes(b'original Blender file')
        (self.source / 'assembly.glb.meta').write_text('source GUID must not be copied')
        write_glb(self.source / '.asset-generation-staging/unfinished.glb')
        write_glb(self.source / 'unfinished.partial.glb')
        report = unity_sync.sync_once()
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['counts']['model'], 2)
        self.assertEqual(report['copied'], 5)
        for relative in ('assembly.glb', 'parts/hinge.glb', 'assembly.json', 'speech.words.json', 'speech.wav'):
            self.assertEqual((self.destination / relative).read_bytes(), (self.source / relative).read_bytes())
        self.assertFalse((self.destination / 'original.blend').exists())
        self.assertFalse((self.destination / 'assembly.glb.meta').exists())
        self.assertFalse((self.destination / 'unfinished.partial.glb').exists())
        self.assertFalse((self.destination / '.asset-generation-staging').exists())
        self.assertEqual((self.source / 'original.blend').read_bytes(), b'original Blender file')

    def test_updates_only_changed_assets_and_keeps_unity_guid(self):
        self.enable()
        write_glb(self.source / 'model.glb')
        unity_sync.sync_once()
        target = self.destination / 'model.glb'
        meta = target.with_suffix('.glb.meta')
        meta.write_text('guid: keep-this-guid')
        before = target.stat().st_mtime_ns
        report = unity_sync.sync_once()
        self.assertEqual(report['copied'], 0)
        self.assertEqual(target.stat().st_mtime_ns, before)
        write_glb(self.source / 'model.glb', 'updated mesh node')
        report = unity_sync.sync_once()
        self.assertEqual(report['copied'], 1)
        self.assertEqual(target.read_bytes(), (self.source / 'model.glb').read_bytes())
        self.assertEqual(meta.read_text(), 'guid: keep-this-guid')

    def test_existing_matching_assets_are_adopted_and_local_edits_are_preserved(self):
        self.enable()
        write_glb(self.source / 'model.glb')
        target = self.destination / 'model.glb'
        target.parent.mkdir(parents=True)
        target.write_bytes((self.source / 'model.glb').read_bytes())
        self.assertEqual(unity_sync.sync_once()['adopted'], 1)
        target.write_bytes(b'edited in Unity')
        write_glb(self.source / 'model.glb', 'new Blender version')
        write_glb(self.source / 'new.glb')
        report = unity_sync.sync_once()
        self.assertEqual(target.read_bytes(), b'edited in Unity')
        self.assertTrue((self.destination / 'new.glb').is_file())
        self.assertEqual([e['path'] for e in report['errors']], ['model.glb'])

    def test_unmanaged_different_asset_is_not_overwritten(self):
        self.enable()
        write_glb(self.source / 'model.glb')
        self.destination.mkdir(parents=True)
        (self.destination / 'model.glb').write_bytes(b'existing user model')
        report = unity_sync.sync_once()
        self.assertEqual(report['copied'], 0)
        self.assertEqual(len(report['errors']), 1)
        self.assertEqual((self.destination / 'model.glb').read_bytes(), b'existing user model')

    def test_invalid_files_are_deferred_and_source_deletion_does_not_delete_unity_assets(self):
        self.enable()
        write_glb(self.source / 'good.glb')
        (self.source / 'broken.glb').write_bytes(b'incomplete GLB')
        (self.source / 'assembly.json').write_text('{"objects":')
        report = unity_sync.sync_once()
        self.assertEqual(report['copied'], 1)
        self.assertEqual(len(report['errors']), 2)
        self.assertFalse((self.destination / 'broken.glb').exists())
        self.assertFalse((self.destination / 'assembly.json').exists())
        (self.source / 'good.glb').unlink()
        unity_sync.sync_once()
        self.assertTrue((self.destination / 'good.glb').is_file())

    def test_source_changing_during_copy_leaves_previous_unity_asset_intact(self):
        self.enable()
        write_glb(self.source / 'model.glb')
        unity_sync.sync_once()
        target = self.destination / 'model.glb'
        before = target.read_bytes()
        write_glb(self.source / 'model.glb', 'updated Blender asset')
        original_copy = unity_sync.shutil.copyfile
        def changing_copy(source, destination):
            original_copy(source, destination)
            stamp = source.stat()
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000_000))
        with patch.object(unity_sync.shutil, 'copyfile', side_effect=changing_copy):
            report = unity_sync.sync_once()
        self.assertEqual(len(report['errors']), 1)
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(list(target.parent.glob('.*.partial')), [])

    def test_configuration_checks_project_importer_source_identity_and_paths(self):
        with self.assertRaises(ValueError):
            unity_sync.configure(self.source)
        (self.project / 'Packages/manifest.json').write_text('{"dependencies":{}}')
        with self.assertRaisesRegex(ValueError, 'gltfast'):
            self.enable()
        with self.assertRaisesRegex(ValueError, 'escapes'):
            unity_sync._target(self.destination, '../outside.glb')

    def test_background_worker_discovers_a_new_asset_without_reregistering(self):
        self.enable()
        stop = threading.Event()
        worker = threading.Thread(target=unity_sync.watch, args=(stop,))
        worker.start()
        try:
            deadline = time.monotonic() + 3
            while not (self.data / 'unity-sync-state.json').exists() and time.monotonic() < deadline:
                time.sleep(.02)
            write_glb(self.source / 'newly-finished.glb')
            deadline = time.monotonic() + 7
            target = self.destination / 'newly-finished.glb'
            while not target.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_bytes(), (self.source / 'newly-finished.glb').read_bytes())
        finally:
            stop.set()
            worker.join(timeout=3)
        self.assertFalse(worker.is_alive())

    def test_importing_sync_module_does_not_import_blender(self):
        result = subprocess.run([sys.executable, '-c',
            'import sys; import codex_blender.unity_sync; assert "bpy" not in sys.modules'],
            capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
