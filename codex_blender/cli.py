import argparse
import json
import sys

from .models import SceneSpec


def main():
    parser = argparse.ArgumentParser(description="Codex ↔ Blender video tools")
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("serve", help="Run the MCP stdio server")
    subs.add_parser("doctor", help="Check Blender and paths")
    subs.add_parser("schema", help="Print the scene JSON schema")
    web = subs.add_parser("studio", help="Open the local video creation web interface")
    web.add_argument("--port", type=int, default=8765)
    render = subs.add_parser("render", help="Render a scene JSON file")
    render.add_argument("scene")
    render.add_argument("--mode", choices=["preview", "video"], default="preview")
    local = subs.add_parser('local-video', help='Validate and render local-video-v1 JSON without Codex')
    local.add_argument('document')
    local.add_argument('--mode', choices=['preview', 'video'], default='preview')
    status_parser = subs.add_parser("status", help="Check an existing render job")
    status_parser.add_argument("job_id")
    assets=subs.add_parser('library',help='Search, build, validate or compose reusable assets')
    asset_commands=assets.add_subparsers(dest='library_command',required=True)
    search=asset_commands.add_parser('search');search.add_argument('query',nargs='?',default='');search.add_argument('--category');search.add_argument('--root')
    sync=asset_commands.add_parser('sync');sync.add_argument('--root')
    for action in ('build','validate','compose'):
        command=asset_commands.add_parser(action);command.add_argument('--root')
        if action=='build':command.add_argument('--resume',action='store_true')
        if action=='compose':command.add_argument('input')
    args = parser.parse_args()
    try:
        if args.command=='library':
            from .asset_manager import AssetManager
            if args.library_command in {'search','sync'}:
                manager=AssetManager(args.root)
                result=manager.search(args.query,category=args.category) if args.library_command=='search' else manager.sync_existing()
                print(json.dumps(result,ensure_ascii=False,indent=2));return
            import subprocess
            from .config import ROOT,blender_command
            script={'build':'build_procedural_library.py','validate':'validate_procedural_library.py','compose':'compose_object.py'}[args.library_command]
            command=blender_command()+[str(ROOT/'scripts'/script),'--']
            if args.library_command=='compose':command.append(args.input)
            if args.root:command+=['--root',args.root]
            if args.library_command=='build' and args.resume:command.append('--resume')
            subprocess.run(command,cwd=ROOT,check=True);return
        if args.command == "studio":
            from .webapp import main as studio
            studio(args.port)
            return
        if args.command == 'local-video':
            from pathlib import Path
            from .studio import create_project, read_project, plan_scene
            from .local_video import compile_document
            from .config import assets_dir
            from .preferences import new_draft
            draft = new_draft({'generation_workflow':'local', 'voice_mode':'none',
                               'prompt':Path(args.document).read_text(encoding='utf-8')})
            compile_document(draft.prompt, assets_dir(), draft)
            project = create_project(draft)
            plan_scene(project['id'], draft, assets_dir(), auto_render=True, render_mode=args.mode)
            result = read_project(project['id'])
            print(json.dumps(result, ensure_ascii=True, indent=2))
            if result['state'] == 'error':
                sys.exit(1)
            return
        if args.command == "serve":
            from .server import main as serve
            serve()
            return
        if args.command == "schema":
            result = SceneSpec.model_json_schema()
        elif args.command == "doctor":
            from .server import blender_info
            result = blender_info()
        elif args.command == "render":
            from pathlib import Path
            from .jobs import submit
            result = submit(SceneSpec.model_validate_json(Path(args.scene).read_text(encoding="utf-8")), args.mode)
        else:
            from .jobs import status
            result = status(args.job_id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.command == "doctor" and not result["ready"]:
            sys.exit(1)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
