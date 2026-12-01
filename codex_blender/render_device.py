"""Choose Cycles hardware at render time; importing this module does not load bpy."""
import os


BACKENDS = ('OPTIX', 'CUDA', 'HIP', 'ONEAPI', 'METAL')


def configure_denoising(scene, preferences=None):
    """Select a denoiser supported by the enabled devices, including pre-RTX NVIDIA GPUs."""
    def supported(name):
        probe = getattr(preferences, name, None)
        try:
            return bool(probe and probe())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return False

    gpu = scene.cycles.device == 'GPU'
    denoiser = 'OPENIMAGEDENOISE'
    accelerated = gpu and supported('has_oidn_gpu_devices')
    if gpu and not accelerated and supported('has_optixdenoiser_gpu_devices'):
        denoiser, accelerated = 'OPTIX', True
    scene.cycles.denoiser = denoiser
    if hasattr(scene.cycles, 'denoising_use_gpu'):
        scene.cycles.denoising_use_gpu = accelerated
    if hasattr(scene.cycles, 'preview_denoiser'):
        scene.cycles.preview_denoiser = denoiser
    if hasattr(scene.cycles, 'preview_denoising_use_gpu'):
        scene.cycles.preview_denoising_use_gpu = accelerated
    if hasattr(scene.render, 'compositor_device'):
        scene.render.compositor_device = 'GPU' if gpu else 'CPU'
    device = 'GPU' if accelerated else 'CPU'
    print(f'Cycles denoising device: {device} / {denoiser}' +
          (' (no compatible GPU denoiser)' if gpu and not accelerated else ''), flush=True)
    return {'denoiser': denoiser, 'denoising_device': device}


def configure_cycles_device(scene):
    """Use a compatible GPU, falling back to CPU without saving user preferences."""
    requested = os.environ.get('CODEX_BLENDER_DEVICE', 'AUTO').strip().upper()
    if requested not in ('AUTO', 'CPU', *BACKENDS):
        raise ValueError('CODEX_BLENDER_DEVICE must be AUTO, CPU, or one of ' + ', '.join(BACKENDS))
    scene.cycles.device = 'CPU'

    def cpu(reason):
        print(f'Cycles render device: CPU ({reason})', flush=True)
        return {'device': 'CPU', 'backend': 'NONE', 'devices': [], 'reason': reason,
                **configure_denoising(scene)}

    if requested == 'CPU':
        return cpu('selected by CODEX_BLENDER_DEVICE')

    import bpy
    try:
        preferences = bpy.context.preferences.addons['cycles'].preferences
        supported = {item[0] for item in preferences.get_device_types(bpy.context)}
    except (AttributeError, KeyError, RuntimeError) as exc:
        return cpu(f'Cycles GPU preferences unavailable: {exc}')

    reasons = []
    for backend in BACKENDS if requested == 'AUTO' else (requested,):
        if backend not in supported:
            continue
        try:
            preferences.compute_device_type = backend
            # Query the live backend instead of trusting saved/stale device entries.
            devices = preferences.get_devices_for_type(backend)
            candidates = [device for device in devices if device.type == backend]
            usable = [device for device in candidates
                      if getattr(device, 'meets_driver_requirement', True)]
            if not usable:
                if candidates:
                    reasons.append(f'{backend}: update GPU driver for ' + ', '.join(d.name for d in candidates))
                continue
            selected = {(device.type, device.id) for device in usable}
            for device in preferences.devices:
                device.use = (device.type, device.id) in selected
            scene.cycles.device = 'GPU'
            names = [device.name for device in usable]
            print(f'Cycles render device: GPU / {backend} ({", ".join(names)})', flush=True)
            return {'device': 'GPU', 'backend': backend, 'devices': names, 'reason': '',
                    **configure_denoising(scene, preferences)}
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            reasons.append(f'{backend}: {exc}')
    preferences.compute_device_type = 'NONE'
    return cpu('; '.join(reasons) or f'no compatible GPU for {requested}')


def render_still(scene):
    """Retry GPU allocation/driver failures on CPU; propagate ordinary scene errors."""
    import bpy
    try:
        bpy.ops.render.render(write_still=True)
    except RuntimeError as exc:
        hardware_errors = ('out of memory', 'failed to allocate', 'cuda error', 'cuda driver',
                           'optix', 'hip error', 'hiprt', 'oneapi', 'metal device',
                           'no device found', 'no valid device', 'failed to create cuda')
        if scene.cycles.device != 'GPU' or not any(marker in str(exc).lower() for marker in hardware_errors):
            raise
        print(f'WARNING: GPU render failed; retrying this frame on CPU: {exc}', flush=True)
        scene.cycles.device = 'CPU'
        # A video can contain multiple scenes. Avoid repeating the same GPU error per shot.
        for other in bpy.data.scenes:
            if other.render.engine == 'CYCLES':
                other.cycles.device = 'CPU'
                configure_denoising(other)
        bpy.ops.render.render(write_still=True)
