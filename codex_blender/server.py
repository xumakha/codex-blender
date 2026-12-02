from typing import Literal
from mcp.server.fastmcp import FastMCP, Image

from .config import ASSETS, OUTPUTS, blender_command, assets_dir
from .models import SceneSpec
from .jobs import submit, status, job_path
from .library import catalog

INSTRUCTIONS = """For prompt-based videos prefer create_project_video, then poll project_video_status.
The prepared workflow defaults to reusable Blender assets -> Unity scene construction, animation
and rendering. Unity Editor must be open. The pipeline renders actual review frames, checks staging,
contact and motion, repairs failed shots and blocks full video output on unresolved critical issues.
It retains saved voice/music/caption settings and cached assets/approved scenes. Return artifact paths
only after the project and video job complete. Report remaining quality failures honestly.
The tools below also retain the legacy low-level Blender SceneSpec workflow for explicit Blender work.
You direct Blender videos from the user's prompt and supplied content.
First call blender_info and list_assets. Convert the user's intent to a SceneSpec using
scene_schema. Preserve supplied wording and use assets only from list_assets. Report
limitations honestly: this renderer supports primitives, extruded text, image planes,
GLB models, transform animation, a moving camera, studio lighting and optional audio;
it does not synthesize footage, voice, rigged characters or arbitrary Blender code.
Z is up; camera looks toward target. Rotations are degrees. Text lies in local XY:
use rotation [90,0,0] to face a camera on negative Y. All keyframes are in seconds.
Use multiple objects and keyframes to make a coherent composition, with readable text.
Generate preview first, poll video_job_status, then inspect video_preview. If the
user requested a video, continue to submit mode=video and poll to completion without
asking again. Use small resolution and short duration while iterating. Return the
absolute output paths. Do not claim completion on submission alone.
"""

mcp = FastMCP("codex-blender", instructions=INSTRUCTIONS)


@mcp.tool()
def blender_info() -> dict:
    """Check Blender availability and renderer capabilities before creating a video."""
    try:
        command, error = blender_command(), None
    except (RuntimeError, ValueError) as exc:
        command, error = None, str(exc)
    return {"ready": command is not None, "command": command, "error": error,
            "assets_directory": str(assets_dir()), "output_directory": str(OUTPUTS),
            "limits": {"duration_seconds": 120, "max_objects": 150, "max_side_pixels": 3840},
            "instructions": INSTRUCTIONS}


@mcp.tool()
def list_assets() -> list[dict]:
    """List user supplied image, GLB model, audio and font files in assets/."""
    return catalog()


@mcp.tool()
def scene_schema() -> dict:
    """Get the complete validated SceneSpec schema and animation fields."""
    return SceneSpec.model_json_schema()


@mcp.tool()
def create_video(scene: SceneSpec, mode: Literal["preview", "video"] = "preview") -> dict:
    """Build a Blender scene and start a background preview/video job. Poll status using returned id.

    Codex must turn the user's prompt/content into the structured scene argument.
    Include the original user prompt/content in their metadata fields; the renderer
    executes objects/keyframes, not free-form text. Preview mode returns PNG + .blend;
    video mode also encodes H.264 MP4 with optional audio. No API key is required here.
    """
    if scene.renderer == 'unity' and mode == 'video':
        raise ValueError('Video Unity cần kiểm tra bố cục và diễn hoạt. Dùng create_project_video hoặc xuất qua Studio.')
    return submit(scene, mode)


@mcp.tool()
def create_project_video(prompt: str, title: str = 'Video mới',
                         mode: Literal['preview','video'] = 'video',
                         renderer: Literal['unity','blender'] | None = None,
                         references: list[str] | None = None) -> dict:
    """Create a persistent project through the prepared asset and visual quality workflow.

    Uses saved video/voice settings and renderer default (Unity for new prepared videos).
    Blender creates missing reusable assets; Unity places, animates and renders them.
    Quality reviews use actual frames and may consume Codex quota. Poll project_video_status.
    """
    from .preferences import new_draft
    from . import studio
    values = {'prompt':prompt,'title':title,'generation_workflow':'prepared'}
    if renderer is not None:
        values['renderer'] = renderer
    if references is not None:
        values['references'] = references
    draft = new_draft(values)
    if draft.asset_generation_mode == 'full_ai' and draft.renderer == 'unity':
        draft.asset_generation_mode = 'auto'
    project = studio.create_project(draft)
    started = studio.start_plan(project['id'],auto_render=True,render_mode=mode)
    return {'project_id':project['id'],'state':started['state'],'renderer':draft.renderer,
            'next':'Poll project_video_status; Unity Editor must remain open for Unity rendering.'}


@mcp.tool()
def project_video_status(project_id: str) -> dict:
    """Read prepared video progress, visual quality issues and final artifact paths."""
    from .studio import read_project
    project = read_project(project_id)
    return {key:project.get(key) for key in ('id','state','error','planning_detail','progress',
        'progress_stage','unity_quality','current_job','job','pause_requested')}


@mcp.tool()
def video_job_status(job_id: str) -> dict:
    """Read render progress, failure details and absolute artifact paths."""
    return status(job_id)


@mcp.tool()
def video_preview(job_id: str) -> Image:
    """Read the rendered preview image for visual inspection."""
    path = job_path(job_id) / "preview.png"
    if not path.is_file():
        raise ValueError("Preview is not ready; check video_job_status")
    return Image(path=str(path))


@mcp.tool()
def video_job_log(job_id: str) -> str:
    """Read the last 12000 characters of a render log to diagnose errors."""
    path = job_path(job_id) / "render.log"
    if not path.exists():
        return "Log not available yet"
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 12000))
        return stream.read().decode("utf-8", errors="replace")


def main():
    from .unity_sync import start_background
    sync_stop = start_background()
    try:
        mcp.run(transport="stdio")
    finally:
        if sync_stop:
            sync_stop.set()


if __name__ == "__main__":
    main()
