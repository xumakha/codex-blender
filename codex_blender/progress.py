"""Persist completed work units; never estimate AI token progress."""
def update(pid, stage, completed, total, detail='', state=None):
    from . import studio
    with studio.LOCK:
        project=studio.read_project(pid)
        stages=project.get('progress',{})
        stages[stage]={'completed':completed,'total':total,'detail':detail,
                       'state':state or ('completed' if completed>=total else 'running')}
        studio.save_project(pid,progress=stages,progress_stage=stage)
