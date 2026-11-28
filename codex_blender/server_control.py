"""Stop this Studio server and its subprocesses after acknowledging the UI request."""
import os
import threading

import psutil

_lock = threading.Lock()
_scheduled = False


def stop_server():
    # Only descendants of this server are stopped. Saved projects, checkpoints,
    # library assets and rendered frames remain on disk for the next launch.
    try:
        children = psutil.Process(os.getpid()).children(recursive=True)
        for child in reversed(children):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        _, remaining = psutil.wait_procs(children, timeout=3)
        for child in remaining:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
    finally:
        # Thread-pool workers may be waiting on long planner/audio operations;
        # normal interpreter exit would wait for them indefinitely.
        os._exit(0)


def schedule_shutdown():
    global _scheduled
    with _lock:
        if _scheduled:
            return
        _scheduled = True
        timer = threading.Timer(.5, stop_server)
        timer.daemon = True
        timer.start()
