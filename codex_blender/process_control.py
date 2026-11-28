"""Pause project workflows at durable stage boundaries."""


class ProcessPaused(Exception):
    pass


def checkpoint(pid):
    from . import studio
    project = studio.read_project(pid)
    if project.get('pause_requested'):
        studio.save_project(pid,state='paused',interrupted_stage=project['state'],error=None)
        raise ProcessPaused()
