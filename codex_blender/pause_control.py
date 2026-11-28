"""File-based render checkpoints, also importable inside Blender."""
import time


def checkpoint(path):
    if (path/'.cancelled').exists():
        raise RuntimeError('Dự án đã được xóa; tác vụ đã hủy')
    requested = path / ".pause-requested"
    acknowledged = path / ".paused"
    if not requested.exists():
        return
    acknowledged.touch()
    try:
        while requested.exists():
            if (path/'.cancelled').exists():
                raise RuntimeError('Dự án đã được xóa; tác vụ đã hủy')
            time.sleep(.2)
    finally:
        acknowledged.unlink(missing_ok=True)
