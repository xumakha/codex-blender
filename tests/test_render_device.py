import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from codex_blender import render_device


def device(backend, name='Test GPU', *, compatible=True):
    return SimpleNamespace(type=backend, name=name, id=backend + ':' + name,
                           meets_driver_requirement=compatible, use=True)


def scene(mode='CPU', engine='CYCLES'):
    return SimpleNamespace(cycles=SimpleNamespace(device=mode, denoiser='OPENIMAGEDENOISE',
        use_denoising=True, denoising_use_gpu=False, preview_denoiser='AUTO', preview_denoising_use_gpu=False),
        render=SimpleNamespace(engine=engine, compositor_device='CPU'))


class RenderDeviceTests(unittest.TestCase):
    def setUp(self):
        self.scene = scene()
        self.cpu = device('CPU', 'Test CPU')
        self.preferences = SimpleNamespace(compute_device_type='NONE', devices=[self.cpu],
                                           get_device_types=Mock(return_value=[('CUDA',), ('OPTIX',)]),
                                           get_devices_for_type=Mock(return_value=[]),
                                           has_oidn_gpu_devices=Mock(return_value=False),
                                           has_optixdenoiser_gpu_devices=Mock(return_value=True))
        self.render = Mock()
        self.bpy = SimpleNamespace(context=SimpleNamespace(preferences=SimpleNamespace(
            addons={'cycles': SimpleNamespace(preferences=self.preferences)})),
            ops=SimpleNamespace(render=SimpleNamespace(render=self.render)),
            data=SimpleNamespace(scenes=[self.scene]))
        self.environ = patch.dict(os.environ, {'CODEX_BLENDER_DEVICE': 'AUTO'})
        self.environ.start()
        self.addCleanup(self.environ.stop)
        self.modules = patch.dict(sys.modules, {'bpy': self.bpy})
        self.modules.start()
        self.addCleanup(self.modules.stop)

    def available(self, *devices):
        self.preferences.devices += list(devices)
        self.preferences.get_devices_for_type.side_effect = lambda backend: [
            item for item in devices if item.type == backend] + [self.cpu]

    def test_gpu_only_enables_live_compatible_devices_and_prefers_optix(self):
        optix, cuda = device('OPTIX'), device('CUDA')
        outdated = device('OPTIX', 'Old GPU', compatible=False)
        stale = device('OPTIX', 'Removed GPU')
        self.preferences.devices.append(stale)
        self.available(optix, cuda, outdated)
        result = render_device.configure_cycles_device(self.scene)
        self.assertEqual((result['device'], result['backend'], result['devices']),
                         ('GPU', 'OPTIX', ['Test GPU']))
        self.assertEqual(self.scene.cycles.device, 'GPU')
        self.assertEqual([d.name for d in self.preferences.devices if d.use], ['Test GPU'])

    def test_old_optix_driver_can_fall_back_to_compatible_cuda(self):
        self.available(device('OPTIX', compatible=False), device('CUDA'))
        self.assertEqual(render_device.configure_cycles_device(self.scene)['backend'], 'CUDA')
        self.assertEqual(self.scene.cycles.device, 'GPU')

    def test_pre_rtx_gpu_uses_optix_denoising_for_new_and_saved_scenes(self):
        self.available(device('OPTIX'))
        for saved in (False, True):
            with self.subTest(saved=saved):
                self.scene.cycles.denoiser = 'OPENIMAGEDENOISE'
                self.scene.cycles.denoising_use_gpu = False
                result = render_device.configure_cycles_device(self.scene)
                self.assertEqual(result['denoising_device'], 'GPU')
                self.assertEqual(self.scene.cycles.denoiser, 'OPTIX')
                self.assertTrue(self.scene.cycles.denoising_use_gpu)
                self.assertEqual(self.scene.cycles.preview_denoiser, 'OPTIX')
                self.assertTrue(self.scene.cycles.preview_denoising_use_gpu)
                self.assertEqual(self.scene.render.compositor_device, 'GPU')

    def test_capable_gpu_preserves_openimagedenoise_quality_with_acceleration(self):
        self.available(device('OPTIX'))
        self.preferences.has_oidn_gpu_devices.return_value = True
        render_device.configure_cycles_device(self.scene)
        self.assertEqual(self.scene.cycles.denoiser, 'OPENIMAGEDENOISE')
        self.assertTrue(self.scene.cycles.denoising_use_gpu)

    def test_cpu_override_clears_saved_gpu_denoiser_and_keeps_denoising_disabled(self):
        os.environ['CODEX_BLENDER_DEVICE'] = 'CPU'
        self.scene.cycles.denoiser = 'OPTIX'
        self.scene.cycles.denoising_use_gpu = True
        self.scene.cycles.use_denoising = False
        render_device.configure_cycles_device(self.scene)
        self.assertEqual(self.scene.cycles.denoiser, 'OPENIMAGEDENOISE')
        self.assertFalse(self.scene.cycles.denoising_use_gpu)
        self.assertFalse(self.scene.cycles.use_denoising)

    def test_unsupported_gpu_denoiser_is_reported_instead_of_claiming_gpu(self):
        self.available(device('OPTIX'))
        self.preferences.has_optixdenoiser_gpu_devices.return_value = False
        result = render_device.configure_cycles_device(self.scene)
        self.assertEqual(result['device'], 'GPU')
        self.assertEqual(result['denoising_device'], 'CPU')
        self.assertFalse(self.scene.cycles.denoising_use_gpu)

    def test_all_incompatible_drivers_report_reason_and_restore_cpu(self):
        self.scene.cycles.device = 'GPU'
        self.available(device('OPTIX', compatible=False), device('CUDA', compatible=False))
        result = render_device.configure_cycles_device(self.scene)
        self.assertEqual(result['device'], 'CPU')
        self.assertIn('update GPU driver', result['reason'])
        self.assertEqual(self.scene.cycles.device, 'CPU')
        self.assertEqual(self.preferences.compute_device_type, 'NONE')

    def test_forced_cpu_skips_hardware_probe(self):
        os.environ['CODEX_BLENDER_DEVICE'] = 'CPU'
        self.scene.cycles.device = 'GPU'
        self.assertEqual(render_device.configure_cycles_device(self.scene)['device'], 'CPU')
        self.preferences.get_device_types.assert_not_called()
        self.preferences.get_devices_for_type.assert_not_called()
        self.assertEqual(self.scene.cycles.device, 'CPU')

    def test_requested_backend_is_honored_and_normalized(self):
        os.environ['CODEX_BLENDER_DEVICE'] = ' cuda '
        self.available(device('CUDA'), device('OPTIX'))
        self.assertEqual(render_device.configure_cycles_device(self.scene)['backend'], 'CUDA')
        self.preferences.get_devices_for_type.assert_called_once_with('CUDA')

    def test_unavailable_requested_backend_uses_cpu(self):
        os.environ['CODEX_BLENDER_DEVICE'] = 'HIP'
        self.available(device('CUDA'))
        self.assertEqual(render_device.configure_cycles_device(self.scene)['device'], 'CPU')
        self.preferences.get_devices_for_type.assert_not_called()

    def test_driver_probe_error_does_not_prevent_another_backend(self):
        cuda = device('CUDA')
        self.available(cuda)
        def query(backend):
            if backend == 'OPTIX':
                raise RuntimeError('driver unavailable')
            return [cuda, self.cpu]
        self.preferences.get_devices_for_type.side_effect = query
        self.assertEqual(render_device.configure_cycles_device(self.scene)['backend'], 'CUDA')

    def test_older_blender_without_driver_flag_can_still_use_gpu(self):
        cuda = device('CUDA')
        del cuda.meets_driver_requirement
        self.available(cuda)
        self.assertEqual(render_device.configure_cycles_device(self.scene)['backend'], 'CUDA')

    def test_missing_cycles_preferences_uses_cpu(self):
        self.bpy.context.preferences.addons.clear()
        self.assertEqual(render_device.configure_cycles_device(self.scene)['device'], 'CPU')

    def test_invalid_override_is_reported(self):
        os.environ['CODEX_BLENDER_DEVICE'] = 'TYPO'
        with self.assertRaisesRegex(ValueError, 'CODEX_BLENDER_DEVICE'):
            render_device.configure_cycles_device(self.scene)

    def test_gpu_memory_error_retries_frame_on_cpu_and_updates_other_shots(self):
        self.scene.cycles.device = 'GPU'
        other, eevee = scene('GPU'), scene('GPU', 'BLENDER_EEVEE')
        self.bpy.data.scenes += [other, eevee]
        self.render.side_effect = [RuntimeError('CUDA error: Out of memory'), None]
        render_device.render_still(self.scene)
        self.assertEqual(self.render.call_count, 2)
        self.assertEqual((self.scene.cycles.device, other.cycles.device, eevee.cycles.device),
                         ('CPU', 'CPU', 'GPU'))
        self.assertEqual(self.scene.cycles.denoiser, 'OPENIMAGEDENOISE')
        self.assertFalse(self.scene.cycles.denoising_use_gpu)

    def test_cpu_failure_or_scene_error_is_not_retried(self):
        for mode, message in [('CPU', 'Out of memory'), ('GPU', 'Camera not found in scene')]:
            with self.subTest(mode=mode):
                self.scene.cycles.device = mode
                self.render.reset_mock()
                self.render.side_effect = RuntimeError(message)
                with self.assertRaisesRegex(RuntimeError, message):
                    render_device.render_still(self.scene)
                self.assertEqual(self.render.call_count, 1)

    def test_failed_cpu_retry_propagates(self):
        self.scene.cycles.device = 'GPU'
        self.render.side_effect = [RuntimeError('Failed to create CUDA context'), RuntimeError('CPU failed')]
        with self.assertRaisesRegex(RuntimeError, 'CPU failed'):
            render_device.render_still(self.scene)
        self.assertEqual(self.render.call_count, 2)

    def test_module_can_be_imported_by_server_without_bpy(self):
        result = subprocess.run([sys.executable, '-c',
            "import sys; from codex_blender import render_device; assert 'bpy' not in sys.modules"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
