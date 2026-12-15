import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from codex_blender import config, jobs, unity_backend
from codex_blender.models import SceneSpec, Shot, Object, Camera, Keyframe, NodeTrack, AnimationClipUse


class UnityBackendTests(unittest.TestCase):
    def test_bake_timeout_retries_only_unfinished_assemblies(self):
        from codex_blender import unity_assets
        work = self.root / 'bake-work'
        items = [{'name': 'Complete'}, {'name': 'Pending'}]
        batches = []

        def bake(command, **kwargs):
            request = json.loads(Path(command[-1]).read_text(encoding='utf-8'))
            batches.append(request['assets'])
            if len(batches) == 1:
                jobs.write_json(Path(request['progress']), {'token': request['token'], 'completed': 1})
                raise subprocess.TimeoutExpired(command, kwargs['timeout'])
            return subprocess.CompletedProcess(command, 0)

        with patch.object(unity_assets.config, 'blender_command', return_value=['blender']), \
             patch.object(unity_assets.subprocess, 'run', side_effect=bake):
            unity_assets._run_bakes(items, self.assets, work)
        self.assertEqual(batches, [items, items[1:]])

    def test_missing_node_recovers_then_retries_same_output(self):
        with patch.object(unity_backend,'_render_once',side_effect=[RuntimeError('Missing asset node: hinge'),None]) as render, \
             patch('codex_blender.unity_assets.repair_scene_node_metadata',return_value=['assembly.glb']) as repair, \
             patch.object(unity_backend,'checkpoint'):
            unity_backend.render(self.root,self.scene,self.assets,'preview',lambda **kwargs:None)
        self.assertEqual(render.call_count,2)
        self.assertEqual(render.call_args_list[0],render.call_args_list[1])
        repair.assert_called_once()
        report=json.loads((self.root/'unity-recovery.json').read_text())
        self.assertEqual(report['state'],'completed')
        self.assertEqual(len(report['attempts']),1)

    def test_node_recovery_is_bounded_durable_and_keeps_frames(self):
        frame=self.root/'frame_0001.png';frame.write_bytes(b'existing completed frame')
        with patch.object(unity_backend,'_render_once',side_effect=RuntimeError('Missing asset node: hinge')) as render, \
             patch('codex_blender.unity_assets.repair_scene_node_metadata',return_value=['assembly.glb']) as repair, \
             patch.object(unity_backend,'checkpoint'):
            for expected_calls in (3,4):
                with self.assertRaisesRegex(RuntimeError,'Missing asset node'):
                    unity_backend.render(self.root,self.scene,self.assets,'video',lambda **kwargs:None)
                self.assertEqual(render.call_count,expected_calls)
            self.assertEqual(repair.call_count,2)
        self.assertEqual(frame.read_bytes(),b'existing completed frame')
        self.assertEqual(len(json.loads((self.root/'unity-recovery.json').read_text())['attempts']),2)

    def test_unrelated_errors_are_not_retried(self):
        with patch.object(unity_backend,'_render_once',side_effect=RuntimeError('Shader compilation failed')) as render, \
             patch('codex_blender.unity_assets.repair_scene_node_metadata') as repair, \
             patch.object(unity_backend,'checkpoint'):
            with self.assertRaisesRegex(RuntimeError,'Shader compilation'):
                unity_backend.render(self.root,self.scene,self.assets,'preview',lambda **kwargs:None)
            render.assert_called_once();repair.assert_not_called()

    def test_stale_node_metadata_is_rejected_before_queueing_unity(self):
        from codex_blender.unity_assets import UnityNodeMetadataError
        metadata=json.loads(self.model.with_suffix('.unity.json').read_text())
        metadata['node_aliases']={'hinge':'hinge.404'}
        self.model.with_suffix('.unity.json').write_text(json.dumps(metadata))
        with self.assertRaises(UnityNodeMetadataError):
            unity_backend.compile_packet(self.scene,self.assets)

    def test_node_repair_updates_metadata_only_and_deduplicates_assets(self):
        from codex_blender.unity_assets import repair_scene_node_metadata
        source=self.assets/'generated/unity-prepared/test/assembly.glb'
        source.parent.mkdir(parents=True)
        source.write_bytes(self.model.read_bytes())
        source.with_name('assembly.json').write_text('{"objects":[],"rigs":[]}')
        source.with_suffix('.unity.json').write_text('{"name":"Assembly","nodes":["hinge"]}')
        scene=self.scene.model_copy(deep=True)
        scene.shots[0].objects[0].asset=source.relative_to(self.assets).as_posix()
        scene.shots.append(scene.shots[0].model_copy(deep=True))
        before=source.read_bytes()
        with patch('codex_blender.unity_assets._run_bakes') as bake:
            self.assertEqual(repair_scene_node_metadata(scene,self.assets,self.root/'repair'),
                             [scene.shots[0].objects[0].asset])
            items=bake.call_args.args[0]
            self.assertEqual(len(items),1)
            self.assertTrue(items[0]['metadata_only'])
        self.assertEqual(source.read_bytes(),before)

    def test_preparation_repairs_stale_alias_cache_without_rebaking_geometry(self):
        from codex_blender.unity_assets import prepare
        requirement={'id':'test','label':'Test','objects':[{'name':'hinge','kind':'model','asset':'assembly.glb'}],'rigs':[]}
        def bake(items,root,work):
            for item in items:
                target=Path(item['output']);target.parent.mkdir(parents=True,exist_ok=True)
                if not item.get('metadata_only'):
                    target.write_bytes(self.model.read_bytes())
                target.with_suffix('.unity.json').write_text(json.dumps({
                    'nodes':['hinge'],'node_aliases':{'hinge':'hinge'},'spatial_version':2,'rig_geometry':{}}))
        with patch('codex_blender.unity_assets._run_bakes',side_effect=bake) as exporter:
            result=prepare([requirement],self.assets,self.root/'work')
            target=self.assets/result['test']['asset']
            before=target.read_bytes()
            prepare([requirement],self.assets,self.root/'work')
            self.assertEqual(exporter.call_count,1)
            metadata=json.loads(target.with_suffix('.unity.json').read_text())
            metadata['node_aliases']={'hinge':'hinge.404'}
            target.with_suffix('.unity.json').write_text(json.dumps(metadata))
            repaired=prepare([requirement],self.assets,self.root/'work')
            self.assertEqual(exporter.call_count,2)
            self.assertTrue(exporter.call_args.args[0][0]['metadata_only'])
            self.assertEqual(repaired['test']['node_aliases'],{'hinge':'hinge'})
            self.assertEqual(target.read_bytes(),before)

    def test_exported_aliases_keep_actual_wrapper_not_similar_mesh_or_repeat(self):
        from codex_blender.unity_assets import exported_node_aliases
        document={'nodes':[{'name':name} for name in [
            'mountain_root','mountain_mass.001','mountain_mass.002','mountain_mass__R1_1',
            'pelvis','pelvis']]}
        aliases={'mountain_root':'mountain_root','mountain_mass':'mountain_mass.002',
                 'mountain_mass__R1_1':'mountain_mass__R1_1','pelvis':'pelvis'}
        self.assertEqual(exported_node_aliases(document,aliases),aliases)
        with self.assertRaisesRegex(ValueError,'mountain_mass'):
            exported_node_aliases(document,{'mountain_mass':'mountain_mass'})
        with self.assertRaises(ValueError):
            exported_node_aliases(document,{'a':'pelvis'})
        with self.assertRaises(ValueError):
            exported_node_aliases(document,{'a':'mountain_mass.002','b':'mountain_mass.002'})

    def test_register_only_rendered_validated_assemblies_and_skip_text(self):
        from codex_blender.unity_assets import register_scene_assets
        from codex_blender.asset_manager import AssetManager
        asset = 'generated/unity-prepared/test/assembly.glb'
        source = self.assets / asset
        source.parent.mkdir(parents=True)
        source.write_bytes(self.model.read_bytes())
        metadata = {'name':'Assembly','bounds':[[0,0,0],[1,1,1]],'rigs':{},'validation':{'errors':[]}}
        source.with_suffix('.unity.json').write_text(json.dumps(metadata))
        source.with_name('assembly.json').write_text('{"objects":[],"rigs":[]}')
        review = self.root/'review'
        review.mkdir()
        Image.new('RGB',(2,2)).save(review/'shot_01_0.50.png')
        packet = {'shots':[{'objects':[{'kind':'text','asset':None},{'kind':'model','asset':asset}]}]}
        self.assertEqual(register_scene_assets(packet,self.assets,self.root,'preview'),[asset])
        original_thumbnail = source.with_suffix('.png').read_bytes()
        Image.new('RGB',(2,2),'red').save(review/'shot_01_0.50.png')
        register_scene_assets(packet,self.assets,self.root,'preview')
        self.assertEqual(len(AssetManager(self.assets).read()['assets']),1)
        self.assertEqual(source.with_suffix('.png').read_bytes(),original_thumbnail)
        metadata['validation']={'errors':['missing material']}
        source.with_suffix('.unity.json').write_text(json.dumps(metadata))
        with self.assertRaisesRegex(ValueError,'validated geometry'):
            register_scene_assets(packet,self.assets,self.root,'preview')

    def test_voice_extension_retimes_native_node_tracks_with_camera(self):
        from codex_blender.audio import extend_scene_to_audio
        result = extend_scene_to_audio(self.scene, 2.2)
        self.assertEqual(result.shots[0].node_tracks[0].keyframes[-1].time, 2.2)
        self.assertEqual(result.shots[0].node_tracks[0].keyframes[-1].rotation, (0, 0, 720))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.assets = self.root / 'assets'
        self.assets.mkdir()
        data = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}],
                           'nodes':[{'name':name} for name in ['hinge','rig','arm']]}).encode()
        data += b' ' * (-len(data) % 4)
        self.model = self.assets / 'assembly.glb'
        self.model.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20 + len(data), len(data), b'JSON') + data)
        self.model.with_suffix('.unity.json').write_text(json.dumps({
            'nodes': ['hinge'], 'rigs': {'rig': ['arm']},
            'bone_axes': {'rig/arm': [[1,0,0], [0,1,0], [0,0,1]]}}))
        self.shot = Shot(title='Test', start=0, end=1.1, setting='Test', actions=[], ground=False,
            objects=[Object(name='assembly', kind='model', asset='assembly.glb', location=(0,0,0))],
            node_tracks=[NodeTrack(object='assembly', node='hinge', keyframes=[
                Keyframe(time=0, rotation=(0,0,0)), Keyframe(time=1.1, rotation=(0,0,720))])])
        self.scene = SceneSpec(renderer='unity', title='Test', duration=1.1, fps=30, shots=[self.shot])

    def tearDown(self):
        self.temporary.cleanup()

    def idle_packet(self, *, humanoid=True, blocked=(), verified=True):
        from codex_blender import mixamo
        if humanoid:
            bones = list(mixamo.PROCEDURAL.values())
            self.model.with_suffix('.unity.json').write_text(json.dumps({
                'nodes': ['hinge'], 'rigs': {'rig': bones},
                'rig_geometry': {'rig': {b: {'head':[0,0,0], 'tail':[0,1,0]} for b in bones}}}))
        clips = [dict(id=key*24, name=name, human_motion=verified or key == 'a', length=1,
                      asset_path='Assets/FrameStudio/Library/animations/mixamo/'+name+'.fbx',
                      clip_name=name) for key, name in [('a','Wave'), ('b','BreathingIdle'),
                                                        ('c','HappyIdle'), ('d','SadIdle')]]
        scene = self.scene.model_dump(mode='json')
        with patch.object(mixamo, 'catalog', return_value={'clips': clips}), \
             patch.object(mixamo, 'motion_review', return_value=blocked):
            result = unity_backend.compile_packet(self.scene, self.assets)
        self.assertEqual(scene, self.scene.model_dump(mode='json'))
        return result['shots'][0]['animation_clips']

    def test_idle_fills_only_visible_gaps_and_preserves_planner_mapping(self):
        from codex_blender.mixamo import PROCEDURAL
        shot = self.scene.shots[0]
        shot.objects[0].visible = False
        shot.objects[0].keyframes = [Keyframe(time=.1, visible=True), Keyframe(time=1, visible=False)]
        shot.animation_clips = [AnimationClipUse(object='assembly', clip='a'*24, rig='rig',
                                humanoid_bones=PROCEDURAL, start=a, end=b)
                                for a, b in [(.6, .8), (.2, .4)]]
        uses = self.idle_packet()
        self.assertEqual([u['clip_name'] for u in uses[:2]], ['Wave', 'Wave'])
        self.assertEqual([(u['start'], u['end']) for u in uses[2:]], [(.1,.2), (.4,.6), (.8,1)])
        for use in uses[2:]:
            self.assertEqual(use['humanoid_bones'], PROCEDURAL)
            self.assertEqual(use['clip_name'], 'BreathingIdle')
            self.assertTrue(use['loop'] and use['ground_feet'])

    def test_idle_respects_profiles_tracks_exclusions_and_visibility(self):
        self.assertEqual(self.idle_packet(humanoid=False), [])
        self.assertEqual(self.idle_packet(verified=False), [])
        self.assertEqual(self.idle_packet(blocked={'b'*24}), [])
        self.assertEqual(self.idle_packet()[0]['end'], 1.1)  # independent hinge is fine
        shot = self.scene.shots[0]
        shot.objects[0].visible = False
        self.assertEqual(self.idle_packet(), [])
        shot.objects[0].visible = True
        shot.node_tracks.append(NodeTrack(object='assembly', rig='rig', node='head',
                                          keyframes=[Keyframe(time=0, rotation=(1,0,0))]))
        self.assertTrue(self.idle_packet()[0]['ground_feet'])

    def test_partial_idle_keeps_avatar_and_respects_keyed_hips_and_full_pose(self):
        from codex_blender.mixamo import PROCEDURAL
        shot = self.scene.shots[0]
        for bone in PROCEDURAL.values():
            shot.node_tracks.append(NodeTrack(object='assembly', rig='rig', node=bone,
                                              keyframes=[Keyframe(time=0, rotation=(1,0,0))]))
            if bone == PROCEDURAL['Hips']:
                use, = self.idle_packet()
                self.assertEqual(use['humanoid_bones'], PROCEDURAL)
                self.assertFalse(use['ground_feet'])
        self.assertEqual(self.idle_packet(), [])

    def test_explicit_clip_still_rejects_keyed_bone(self):
        from codex_blender.mixamo import PROCEDURAL
        shot = self.scene.shots[0]
        shot.node_tracks.append(NodeTrack(object='assembly', rig='rig', node='head',
                                          keyframes=[Keyframe(time=0, rotation=(1,0,0))]))
        shot.animation_clips = [AnimationClipUse(object='assembly', clip='a'*24, rig='rig',
                                humanoid_bones=PROCEDURAL, start=.2, end=.8)]
        with self.assertRaisesRegex(ValueError, 'node track'):
            self.idle_packet()

    def test_idle_only_uses_explicit_emotion_and_falls_back_to_breathing(self):
        from codex_blender.models import ShotDirection
        shot = self.scene.shots[0]
        shot.direction = ShotDirection(purpose='Act', main_action='Wave', silent_read='Wave',
                                       emotion='happy', shot='close_up')
        self.assertEqual(self.idle_packet()[0]['clip_name'], 'HappyIdle')
        self.assertEqual(self.idle_packet(blocked={'c'*24})[0]['clip_name'], 'BreathingIdle')
        shot.direction.emotion = 'sad'
        self.assertEqual(self.idle_packet()[0]['clip_name'], 'SadIdle')
        shot.direction.emotion = 'sad to happy'
        self.assertEqual(self.idle_packet()[0]['clip_name'], 'BreathingIdle')

    def test_idle_respects_grip_prop_and_cannot_supply_missing_reach_coverage(self):
        from codex_blender.mixamo import PROCEDURAL
        from codex_blender.models import ReachUse
        shot = self.scene.shots[0]
        shot.objects.append(shot.objects[0].model_copy(update={'name': 'prop'}))
        shot.animation_clips = [AnimationClipUse(
            object='assembly', rig='rig', humanoid_bones=PROCEDURAL, clip='a'*24, start=.2, end=.8,
            grip={'prop':'prop', 'hand':'LeftHand', 'handle':[0,0,0]})]
        shot.reaches = [ReachUse(object='assembly', target='prop', hand='RightHand',
                                 start=.3, contact=.4, release=.6, end=.7)]
        uses = self.idle_packet()
        self.assertEqual([(u['object'], u['start'], u['end']) for u in uses],
                         [('assembly', .2, .8), ('assembly', 0, .2), ('assembly', .8, 1.1)])
        self.assertEqual(uses[0]['grip']['prop'], 'prop')
        shot.reaches[0].end = 1
        with self.assertRaisesRegex(ValueError, 'Reach'):
            self.idle_packet()

    def test_bridge_installs_shader_idempotently(self):
        project = self.root/'project'
        unity_backend.install(project)
        shader = project/'Assets/FrameStudio/Runtime/SoftSky.shader'
        self.assertTrue(shader.is_file())
        self.assertEqual(unity_backend.install(project)['installed'], [])

    def test_packet_preserves_native_pivots_hierarchy_keys_and_coordinate_contract(self):
        packet = unity_backend.compile_packet(self.scene, self.assets)
        self.assertEqual(packet['frames_total'], 33)
        self.assertEqual(packet['shots'][0]['frame_count'], 33)
        self.assertEqual(packet['shots'][0]['objects'][0]['unity_asset'], 'Assets/FrameStudio/Library/assembly.glb')
        self.assertEqual(packet['shots'][0]['node_tracks'][0]['keyframes'][-1]['rotation'], [0., 0., 720.])
        self.assertIn('Z-up', packet['coordinate_system'])
        self.assertIn('rig/arm', packet['shots'][0]['objects'][0]['assembly_metadata']['bone_axes'])

    def test_packet_resolves_verified_clip_without_mutating_saved_scene(self):
        clip_id='c'*24
        self.scene.shots[0].animation_clips=[AnimationClipUse(object='assembly',clip=clip_id,end=1)]
        before=self.scene.model_dump(mode='json')
        clip={'id':clip_id,'human_motion':True,'asset_path':'Assets/FrameStudio/Library/animations/mixamo/walk.fbx','clip_name':'Walk'}
        with patch('codex_blender.mixamo.catalog',return_value={'clips':[clip]}):
            packet=unity_backend.compile_packet(self.scene,self.assets)
        self.assertEqual(packet['shots'][0]['animation_clips'][0]['asset_path'],clip['asset_path'])
        self.assertEqual(packet['shots'][0]['animation_clips'][0]['clip_name'],'Walk')
        self.assertEqual(self.scene.model_dump(mode='json'),before)
        with patch('codex_blender.mixamo.catalog',return_value={'clips':[]}):
            with self.assertRaises(ValueError):unity_backend.compile_packet(self.scene,self.assets)

    def test_rejects_unknown_nodes_duplicate_tracks_and_out_of_shot_times(self):
        invalid = self.scene.model_copy(deep=True)
        invalid.shots[0].node_tracks[0].node = 'invented-part'
        with self.assertRaisesRegex(ValueError, 'Unknown movable'):
            unity_backend.compile_packet(invalid, self.assets)
        invalid = self.scene.model_copy(deep=True)
        invalid.shots[0].node_tracks.append(invalid.shots[0].node_tracks[0].model_copy(deep=True))
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            unity_backend.compile_packet(invalid, self.assets)
        invalid = self.scene.model_copy(deep=True)
        invalid.shots[0].node_tracks[0].keyframes[-1].time = 2
        with self.assertRaisesRegex(ValueError, 'fit their shot'):
            unity_backend.compile_packet(invalid, self.assets)

    def test_unity_render_rejects_unbaked_geometry_instead_of_silently_omitting_it(self):
        invalid = self.scene.model_copy(deep=True)
        invalid.shots[0].objects = [Object(name='new_geometry', kind='cube')]
        with self.assertRaisesRegex(ValueError, 'Blender must export'):
            unity_backend.compile_packet(invalid, self.assets)

    def test_submit_uses_unity_without_launching_blender_and_retains_backend_for_resume(self):
        output = self.root / 'outputs'
        output.mkdir()
        with patch.object(jobs, 'OUTPUTS', output), patch.object(jobs, 'launch_worker'), \
             patch.object(jobs, 'blender_command', side_effect=AssertionError('Blender used for Unity render')), \
             patch.object(unity_backend, 'project_directory', return_value=self.root):
            result = jobs.submit(self.scene, 'preview', self.assets)
            self.assertEqual(result['renderer'], 'unity')
            saved = json.loads((output / result['id'] / 'scene.json').read_text())
            self.assertEqual(saved['renderer'], 'unity')

    def test_completed_unity_job_does_not_require_a_blend_file(self):
        path = self.root / ('a' * 32)
        path.mkdir()
        (path / 'unity-scene.json').write_text('{"renderer":"unity"}')
        (path / 'unity-scenes.json').write_text('{"scenes":[{"scene_path":"Assets/Scenes/Test.unity"}]}')
        Image.new('RGB', (2, 2)).save(path / 'preview.png')
        jobs.write_json(path / 'status.json', {'id':path.name,'title':'Test','state':'completed',
            'renderer':'unity','mode':'preview','frames_total':1})
        with patch.object(jobs, 'OUTPUTS', self.root):
            self.assertEqual(jobs.status(path.name)['state'], 'completed')
            self.assertIn('unity-scenes.json', jobs.status(path.name)['artifacts'])
        self.assertFalse((path / 'scene.blend').exists())

    def test_worker_exit_after_completion_write_is_not_reported_as_interruption(self):
        import psutil
        path=self.root/('b'*32);path.mkdir()
        (path/'unity-scene.json').write_text('{"renderer":"unity"}')
        (path/'unity-scenes.json').write_text('{"scenes":[{"scene_path":"Assets/Test.unity"}]}')
        Image.new('RGB',(2,2)).save(path/'preview.png')
        status={'id':path.name,'title':'Test','state':'rendering','renderer':'unity',
                'mode':'preview','frames_total':1,'pid':99,'process_created':123}
        jobs.write_json(path/'status.json',status)
        def worker_exited(pid):
            jobs.write_json(path/'status.json',{**status,'state':'completed'})
            raise psutil.NoSuchProcess(pid)
        with patch.object(jobs,'OUTPUTS',self.root),patch('psutil.Process',side_effect=worker_exited):
            result=jobs.status(path.name)
        self.assertEqual(result['state'],'completed')
        self.assertEqual(result['frames_rendered'],1)
        self.assertNotIn('error',result)

    def test_worker_exit_does_not_mask_its_final_failure_message(self):
        import psutil
        path=self.root/('b'*32);path.mkdir()
        status={'id':path.name,'title':'Test','state':'rendering','renderer':'unity',
                'mode':'preview','frames_total':1,'pid':99,'process_created':123}
        jobs.write_json(path/'status.json',status)
        def worker_exited(pid):
            jobs.write_json(path/'status.json',{**status,'state':'failed','error':'Native renderer diagnostic'})
            raise psutil.NoSuchProcess(pid)
        with patch.object(jobs,'OUTPUTS',self.root),patch('psutil.Process',side_effect=worker_exited):
            result=jobs.status(path.name)
        self.assertEqual(result['error'],'Native renderer diagnostic')

    def test_missing_worker_still_fails_but_access_denied_does_not_prove_exit(self):
        import psutil
        path=self.root/('b'*32);path.mkdir()
        jobs.write_json(path/'status.json',{'id':path.name,'title':'Test','state':'rendering',
            'renderer':'unity','mode':'preview','frames_total':1,'pid':99,'process_created':123})
        with patch.object(jobs,'OUTPUTS',self.root):
            with patch('psutil.Process',side_effect=psutil.NoSuchProcess(99)):
                self.assertEqual(jobs.status(path.name)['state'],'failed')
            with patch('psutil.Process',side_effect=psutil.AccessDenied(99)):
                self.assertEqual(jobs.status(path.name)['state'],'rendering')

    def test_speech_float_endpoints_are_snapped_without_retiming_narration(self):
        from codex_blender.unity_planner import UnityLayouts, UnityLayout, Placement, build_scene
        from codex_blender.models import VideoPlan, ShotBrief, ActionBinding
        from codex_blender.studio import Draft
        duration = 10.899999999999999
        plan = VideoPlan(title='Test',duration=duration,fps=30,width=720,height=1280,style='Soft',
            shots=[ShotBrief(title='Test',start=0,end=duration,setting='Test',actions=['Turn'])])
        layouts = UnityLayouts(shots=[UnityLayout(shot_index=0,background='#101010',ambient=.5,lights=[],
            camera=Camera(),placements=[Placement(name='assembly',requirement='assembly',
                keyframes=[Keyframe(time=0,rotation=(0,0,0)),Keyframe(time=10.9,rotation=(0,0,90))])],
            bindings=[ActionBinding(action_index=0,objects=['assembly'],start=0,end=10.9)])])
        scene = build_scene(layouts, plan, {'assembly':{'asset':'assembly.glb'}}, Draft(renderer='unity'))
        self.assertEqual(scene.shots[0].objects[0].keyframes[-1].time, duration)
        self.assertEqual(scene.duration, duration)
        self.assertEqual(layouts.shots[0].placements[0].keyframes[-1].time, 10.9)


if __name__ == '__main__':
    unittest.main()
