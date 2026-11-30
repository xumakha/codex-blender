import hashlib
import io
import json
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from starlette.testclient import TestClient
from codex_blender import asset_transfer as transfer, config, library, studio
from codex_blender.asset_manager import AssetManager, FIELDS
from codex_blender.webapp import app


def glb(label='Body'):
    data = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'name': label, 'primitives': []}]}).encode()
    data += b' ' * (-len(data) % 4)
    return struct.pack('<4sIII4s', b'glTF', 2, len(data) + 20, len(data), b'JSON') + data


def package(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr(transfer.MANIFEST, json.dumps({'format': transfer.FORMAT, 'version': 1,
            'files': {name: {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                      for name, data in files.items()}}))
    stream.seek(0)
    return stream


class AssetTransferTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=config.ROOT / 'outputs')
        self.root = Path(self.temporary.name).resolve()
        self.source, self.destination = self.root / 'source', self.root / 'destination'
        self.source.mkdir(); self.destination.mkdir()
        self.patches = [patch.object(config, 'OUTPUTS', self.root / 'outputs'),
                        patch.object(config, 'DATA', self.root / 'data'),
                        patch.object(studio, 'DATA', self.root / 'data'),
                        patch.object(library, 'DATA', self.root / 'data'),
                        patch.object(config, 'ASSETS', self.destination)]
        for item in self.patches:
            item.start()
        self.client = TestClient(app, headers={'X-Studio-Request': '1'})

    def tearDown(self):
        self.client.close()
        for item in reversed(self.patches):
            item.stop()
        assert self.root.is_relative_to(config.ROOT.resolve() / 'outputs')
        self.temporary.cleanup()

    def fixture(self):
        files = {
            'parts/body.glb': glb(), 'assembly.glb': glb('Assembly'),
            'previews/toy.png': b'preview', 'sources/toy.blend': b'BLENDER-source',
            'music/song.wav': b'audio', 'fonts/test.ttf': b'font', 'LICENSE.md': b'Credits',
            'music/song.words.json': json.dumps([{'text': 'Hello', 'start': 0, 'end': .5}]).encode(),
            'assembly.json': json.dumps({'objects': [{'name': 'body', 'kind': 'model',
                'asset': 'parts/body.glb', 'parent': None, 'asset_id': 'body-id'}]}).encode(),
            'assembly.asset.json': json.dumps({'asset_id': 'toy-id', 'name': 'Đồ chơi',
                'preview': 'previews/toy.png', 'assembly_recipe': 'assembly.json',
                'component_assets': ['parts/body.glb'], 'blend': 'sources/toy.blend'}).encode(),
            'parts/body.asset.json': json.dumps({'asset_id': 'body-id', 'component_of': 'assembly.glb',
                'preview': 'previews/toy.png'}).encode(),
        }
        for name, data in files.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
        entry = dict.fromkeys(FIELDS)
        entry.update(asset_id='toy-id', name='Đồ chơi', description='Editable toy', category='Toys', tags=['toy'],
                     source_file='assembly.glb', object_name='Toy', dimensions=[1, 1, 1],
                     preview_image='previews/toy.png', assembly_recipe='assembly.json', version=1)
        AssetManager(self.source).register(entry)
        return files

    def exported(self):
        path = transfer.export_library(self.source)
        data = path.read_bytes(); path.unlink()
        return io.BytesIO(data)

    def test_roundtrip_preserves_files_registry_recipes_and_hidden_components(self):
        files = self.fixture()
        for name in ('.env', 'run.py', 'unfinished.partial.glb'):
            (self.source / name).write_text('not an asset')
        archive = self.exported()
        with zipfile.ZipFile(archive) as package_zip:
            self.assertFalse({'.env', 'run.py', 'unfinished.partial.glb', 'asset_registry.lock'} & set(package_zip.namelist()))
        result = transfer.import_library(archive, self.destination)
        self.assertEqual(result['imported'], len(files))
        for name, data in files.items():
            self.assertEqual((self.destination / name).read_bytes(), data)
        self.assertEqual(AssetManager(self.source).read(), AssetManager(self.destination).read())
        catalog = {item['path']: item for item in library.catalog(self.destination)}
        self.assertTrue(catalog['parts/body.glb']['internal'])
        self.assertEqual(catalog['assembly.glb']['preview'], 'previews/toy.png')

    def test_reimport_is_idempotent(self):
        self.fixture(); archive = self.exported()
        first = transfer.import_library(archive, self.destination)
        before = {p.relative_to(self.destination): p.read_bytes() for p in self.destination.rglob('*') if p.is_file()}
        second = transfer.import_library(archive, self.destination)
        self.assertEqual(second['imported'], 0)
        self.assertEqual(second['skipped'], first['imported'])
        self.assertEqual(second['registered'], 0)
        after = {p.relative_to(self.destination): p.read_bytes() for p in self.destination.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_conflicts_keep_both_versions_and_rewrite_all_dependencies(self):
        self.fixture(); original = self.exported()
        transfer.import_library(original, self.destination)
        (self.source / 'parts/body.glb').write_bytes(glb('Updated body'))
        changed = self.exported()
        result = transfer.import_library(changed, self.destination)
        prefix = result['directory']
        self.assertTrue(result['conflicts_preserved'])
        self.assertEqual((self.destination / 'parts/body.glb').read_bytes(), glb())
        self.assertEqual((self.destination / prefix / 'parts/body.glb').read_bytes(), glb('Updated body'))
        recipe = json.loads((self.destination / prefix / 'assembly.json').read_text())
        self.assertEqual(recipe['objects'][0]['asset'], prefix + 'parts/body.glb')
        meta = json.loads((self.destination / prefix / 'parts/body.asset.json').read_text())
        self.assertEqual(meta['component_of'], prefix + 'assembly.glb')
        self.assertEqual(meta['preview'], prefix + 'previews/toy.png')
        entries = AssetManager(self.destination).read()['assets']
        self.assertEqual(len(entries), 2)
        self.assertNotEqual(entries[0]['asset_id'], entries[1]['asset_id'])
        self.assertEqual(entries[1]['source_file'], prefix + 'assembly.glb')
        self.assertEqual(entries[1]['assembly_recipe'], prefix + 'assembly.json')
        self.assertEqual(transfer.import_library(changed, self.destination)['imported'], 0)

    def test_nonconflicting_library_merge_keeps_unrelated_assets(self):
        self.fixture()
        (self.destination / 'local.wav').write_bytes(b'local audio')
        result = transfer.import_library(self.exported(), self.destination)
        self.assertIsNone(result['directory'])
        self.assertEqual((self.destination / 'local.wav').read_bytes(), b'local audio')

    def test_reimport_preserves_registry_metadata_updated_by_planning(self):
        self.fixture(); archive = self.exported()
        transfer.import_library(archive, self.destination)
        AssetManager(self.destination).sync_existing()
        before = AssetManager(self.destination).read()
        result = transfer.import_library(archive, self.destination)
        self.assertEqual(result['imported'], 0)
        self.assertIsNone(result['directory'])
        self.assertEqual(AssetManager(self.destination).read(), before)

    def test_sidecar_ids_are_remapped_even_without_an_incoming_registry(self):
        self.fixture(); transfer.import_library(self.exported(), self.destination)
        (self.source / 'asset_registry.json').unlink()
        (self.source / 'parts/body.glb').write_bytes(glb('Changed'))
        result = transfer.import_library(self.exported(), self.destination)
        meta = json.loads((self.destination / result['directory'] / 'parts/body.asset.json').read_text())
        self.assertTrue(meta['asset_id'].startswith('body-id-import-'))

    def test_unsynced_local_sidecar_id_does_not_collide_with_imported_model(self):
        self.fixture()
        (self.destination / 'other.glb').write_bytes(glb('Local toy'))
        (self.destination / 'other.asset.json').write_text(json.dumps({'asset_id': 'toy-id', 'name': 'Local toy'}))
        result = transfer.import_library(self.exported(), self.destination)
        self.assertTrue(result['conflicts_preserved'])
        imported_meta = json.loads((self.destination / result['directory'] / 'assembly.asset.json').read_text())
        self.assertNotEqual(imported_meta['asset_id'], 'toy-id')
        AssetManager(self.destination).sync_existing()
        self.assertEqual(AssetManager(self.destination).get('toy-id')['source_file'], 'other.glb')

    def test_unsafe_archive_paths_are_rejected_without_writing_assets(self):
        for name in ('../escape.png', '/escape.png', 'C:/escape.png', 'folder\\escape.png',
                     'CON.txt', 'dir/NUL.png', 'dir./file.png', '.', 'a//b.png', 'image.png:stream'):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    transfer.import_library(package({name: b'data'}), self.destination)
                self.assertEqual(list(self.destination.iterdir()), [])

    def test_symlink_entries_and_case_collisions_are_rejected(self):
        archive = package({'a.png': b'a', 'A.png': b'b'})
        with self.assertRaisesRegex(ValueError, 'trùng'):
            transfer.import_library(archive, self.destination)
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as zipped:
            info = zipfile.ZipInfo('linked.png'); info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zipped.writestr(info, '../outside.png')
        with self.assertRaisesRegex(ValueError, 'liên kết'):
            transfer.import_library(stream, self.destination)

    def test_malformed_archives_json_and_invalid_models_are_rejected(self):
        for data in (io.BytesIO(b'not zip'), package({'recipe.json': b'{broken'}),
                     package({'model.glb': b'not glb'}), package({'script.py': b'code'})):
            with self.subTest():
                with self.assertRaises((ValueError, OSError)):
                    transfer.import_library(data, self.destination)
                self.assertEqual(list(self.destination.iterdir()), [])

    def test_hash_failure_and_missing_recipe_dependencies_are_rejected(self):
        archive = package({'a.png': b'good'})
        with zipfile.ZipFile(archive, 'a') as zipped:
            # Keep valid ZIP CRC but make the declared content checksum disagree.
            manifest = json.loads(zipped.read(transfer.MANIFEST))
            manifest['files']['a.png']['sha256'] = '0' * 64
            bad = io.BytesIO()
            with zipfile.ZipFile(bad, 'w') as replacement:
                replacement.writestr('a.png', b'good')
                replacement.writestr(transfer.MANIFEST, json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'bị hỏng'):
            transfer.import_library(bad, self.destination)
        recipe = package({'recipe.json': b'{"objects":[{"asset":"missing.glb"}]}'})
        with self.assertRaisesRegex(ValueError, 'thiếu file'):
            transfer.import_library(recipe, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_limits_are_checked_before_library_changes(self):
        archive = package({'image.png': b'123456'})
        with patch.object(transfer, 'MAX_ARCHIVE_BYTES', 5), self.assertRaisesRegex(ValueError, '2 GB'):
            transfer.import_library(archive, self.destination)
        with patch.object(transfer, 'MAX_EXPANDED_BYTES', 5), self.assertRaisesRegex(ValueError, 'giới hạn'):
            transfer.import_library(archive, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_registry_write_failure_rolls_back_new_files_only(self):
        self.fixture(); archive = self.exported()
        (self.destination / 'keep.wav').write_bytes(b'keep')
        with patch.object(transfer, 'write_json', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                transfer.import_library(archive, self.destination)
        self.assertEqual((self.destination / 'keep.wav').read_bytes(), b'keep')
        self.assertFalse((self.destination / 'assembly.glb').exists())
        self.assertFalse((self.destination / 'asset_registry.json').exists())

    def test_api_download_and_import_use_configured_library_and_cleanup_export(self):
        self.fixture()
        with patch.object(config, 'ASSETS', self.source):
            response = self.client.post('/api/library/export', json={})
        self.assertEqual(response.status_code, 200, response.text)
        url = response.json()['download_url']
        temporary = transfer.work_directory() / url.rsplit('/', 1)[1]
        self.assertTrue(temporary.exists())
        archive = self.client.get(url)
        self.assertEqual(archive.status_code, 200)
        self.assertIn('studio-assets.zip', archive.headers['content-disposition'])
        self.assertFalse(temporary.exists())
        imported = self.client.post('/api/library/import', files={'file': ('assets.zip', archive.content, 'application/zip')})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertTrue((self.destination / 'assembly.json').exists())
        self.assertIn('assembly.glb', {a['path'] for a in self.client.get('/api/library').json()['assets']})

    def test_import_requires_local_request_and_zip(self):
        self.assertEqual(self.client.post('/api/library/import', headers={'X-Studio-Request': ''}).status_code, 403)
        self.assertEqual(self.client.post('/api/library/import', files={'file': ('model.glb', glb())}).status_code, 400)
        self.assertEqual(self.client.post('/api/library/import', files={'file': ('broken.zip', b'broken')}).status_code, 400)

    def test_archive_upload_limit_does_not_raise_normal_upload_limit(self):
        length = str(211 * 1024**2)
        self.assertEqual(self.client.post('/api/uploads', headers={'Content-Length': length}).status_code, 413)
        response = self.client.post('/api/library/import', headers={'Content-Length': length})
        self.assertEqual(response.status_code, 400)
        response = self.client.post('/api/library/import', headers={'Content-Length': str(3 * 1024**3)})
        self.assertEqual(response.status_code, 413)


if __name__ == '__main__':
    unittest.main()
