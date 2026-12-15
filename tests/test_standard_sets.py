import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import standard_sets as sets, studio, unity_planner, unity_quality
from codex_blender.asset_preparation import AssetPreparation
from codex_blender.cinematography import project
from codex_blender.models import Camera, ShotBrief, VideoPlan
from codex_blender.planning import prompt_contract
from codex_blender.screenplay_planning import OutlineScene, StoryOutline, plan_screenplay
from codex_blender.unity_backend import compile_packet
from codex_blender.unity_framing import fit_static_orthographic
from codex_blender.unity_layout_cache import brief_contract
from scripts.standard_set_recipes import Recipe


class StandardSetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(studio, 'DATA', self.root/'data'))
        self.draft = studio.Draft(renderer='unity', prompt='Show the actor in the park.', voice_mode='none')
        self.catalog = {'actor': {'asset': 'actor.glb', 'bounds': [[-.4,-.3,-.2],[.4,.3,1.5]]}}
        self.brief = dict(title='Test', start=0, end=1, setting='garden', actions=[], animate=False)
        self.layout = unity_planner.UnityLayouts(shots=[dict(shot_index=0, background='#121212',
            ambient=.2, lights=[], camera={}, placements=[dict(name='Lead', requirement='actor',
            on_stage=True, location=(0,0,1), keyframes=[dict(time=0, location=(0,0,1))])],
            framing=dict(shot='medium', subjects=['Lead'], side='front'))])
        self.outline = dict(id='A', title='Test', source=self.draft.prompt, section_ids=[0],
                            goal='Introduce actor', requirement_ids=['actor'], location_id='garden')
        # Static imported GLBs need no Unity sidecar.
        payload = b'{"asset":{"version":"2.0"},"meshes":[{"primitives":[]}],"nodes":[]}'
        payload += b' ' * (-len(payload) % 4)
        for name in ('actor.glb', sets.asset('park')):
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 20+len(payload), len(payload), b'JSON')+payload)

    def scene(self, key):
        shot = ShotBrief(**self.brief, standard_set=key)
        plan = VideoPlan(title='Test', style='Warm', duration=1, shots=[shot])
        return unity_planner.build_scene(self.layout, plan, self.catalog, self.draft)

    def test_metadata(self):
        for key in sets.IDS:
            objects, meta = Recipe(key).build()
            self.assertEqual(set(meta.layers), {'foreground','midground','background'})
            self.assertEqual({o['name'] for o in objects}, set(sum(meta.layers.values(), [])))
            for changes in [dict(hideable=['unknown']), dict(hideable=[meta.stage.surface]),
                            dict(set_id='none'), dict(cameras={}), dict(layers={}),
                            dict(stage=dict(surface='x',size=(1,0,1)))]:
                with self.assertRaises(ValueError):
                    sets.SetMetadata.model_validate({**meta.model_dump(), **changes})

    def test_schema_and_location_continuity(self):
        schema = studio.strict_schema(StoryOutline.model_json_schema())
        self.assertIn('standard_set', schema['$defs']['OutlineScene']['required'])
        for key in (*sets.IDS,'none'):
            self.assertEqual(OutlineScene(**self.outline, standard_set=key).standard_set, key)
        with self.assertRaises(ValueError):
            OutlineScene(**self.outline, standard_set='unknown')
        shots = [dict(self.brief, start=i, end=i+1, location_id='garden', standard_set=key)
                 for i,key in enumerate(('park','room'))]
        with self.assertRaisesRegex(ValueError,'one standard set'):
            VideoPlan(title='Test', style='Warm', duration=2, shots=shots)

    def test_planner_to_render_packet_and_round_trip(self):
        self.assertFalse(sets.available(self.root,self.draft))
        row = dict(asset_id='park', source_file=sets.asset('park'),
                   standard_set=Recipe('park').build()[1].model_dump())
        (self.root/'asset_registry.json').write_text(json.dumps({'assets':[row]}))
        pid = studio.create_project(self.draft)['id']
        studio.save_project(pid, state='planning')
        preparation = AssetPreparation(requirements=[dict(id='actor', label='actor', role='character',
            source='actor', reason='Lead', objects=[dict(kind='model', name='Lead', asset='actor.glb')])])

        def planner(pid, draft, root, schema, task, instructions, stage, validate, **kwargs):
            if schema is StoryOutline:
                self.assertEqual(list(task['standard_sets']), ['park'])
                data = dict(title='Test', style='Warm', shots=[
                    dict(self.outline, id=i, standard_set='park') for i in ('A','B')])
            else:
                data = dict(scenes=[dict(scene_id=s['id'],setting='garden',actions=[],
                             elements=[dict(requirement_id='actor')]) for s in task['scenes']])
                kwargs['on_response'](json.dumps(data))
            result = schema.model_validate(data)
            validate(result)
            return result

        plan = plan_screenplay(pid, self.draft, self.root, {'output_defaults':{}, 'voices':[]},
            prompt_contract(self.draft.prompt), planner, lambda plan: None, preparation)
        self.layout.shots.append(self.layout.shots[0].model_copy(update={'shot_index':1}, deep=True))
        scene = unity_planner.build_scene(self.layout,plan,self.catalog,self.draft)
        packet = compile_packet(scene,self.root)
        self.assertEqual(len(packet['shots']),2)
        for shot in packet['shots']:
            self.assertEqual(shot['objects'][-1]['asset'],sets.asset('park'))
            self.assertEqual(shot['objects'][0]['assembly_metadata'],{})
            self.assertEqual(shot['objects'][0]['location'][2],.2)
            self.assertEqual(shot['objects'][0]['keyframes'][0]['location'][2],.2)
            self.assertEqual(shot['camera']['subjects'],['Lead'])
            self.assertEqual(shot['background'],sets.look('park').background)
        restored = unity_quality.layouts_from_scene(scene,self.catalog)
        self.assertEqual(unity_planner.build_scene(restored,plan,self.catalog,self.draft),scene)
        unity_planner.validate_render_scene(scene,self.catalog,self.draft,self.root)

    def test_portrait_subject_height_and_closeup(self):
        for key in sets.IDS:
            heights = []
            for shot in ('wide','medium','close_up'):
                self.layout.shots[0].framing.shot = shot
                camera = self.scene(key).shots[0].camera
                rect = project(camera.location,camera.target,camera.lens,720/1280,
                               [[-.4,-.3,0],[.4,.3,1.7]])
                heights.append(rect[3]-rect[1])
            self.assertLess(heights[0],heights[1])
            self.assertTrue(.30 <= heights[1] <= .45, heights)
            self.assertGreater(heights[2],heights[1])

    def test_subjects_and_stage_survive_repair_without_readmitting_background(self):
        scene = self.scene('park')
        layout = unity_quality.layouts_from_scene(scene,self.catalog).shots[0]
        task = unity_quality.repair_task(scene.shots[0],layout,[],self.catalog,
            samples=[dict(objects=[dict(name=sets.ROOT),dict(name='Lead')])])
        self.assertEqual(task['samples'][0]['objects'],[dict(name='Lead')])
        self.assertEqual(task['stage']['surface'],'path')
        self.layout.shots[0].framing.subjects = [sets.ROOT]
        with self.assertRaises(ValueError):
            self.scene('park')

    def test_measurements_ignore_set(self):
        camera = Camera(projection='orthographic', subjects=['Lead'])
        lead = dict(name='Lead',screen_rect=[-.1,.3,.8,.7])
        huge = dict(name=sets.ROOT,screen_rect=[-50,-50,50,50])
        def fit(objects):
            return fit_static_orthographic(camera,[dict(objects=objects)],720,1280)
        self.assertEqual(fit([lead,huge]),fit([lead]))
        self.assertIsNone(fit([huge]))

    def test_none_and_legacy_keep_transforms(self):
        for key in ('none',None):
            shot = self.scene(key).shots[0]
            self.assertEqual(len(shot.objects),1)
            self.assertEqual(shot.objects[0].location[2],1)
            self.assertEqual(shot.background,'#121212')
            if key is None:
                self.assertNotIn('standard_set',shot.model_dump())
                self.assertNotIn('location_id',brief_contract(shot))

    def test_transformed_footprint_and_airborne_opt_out(self):
        p = self.layout.shots[0].placements[0]
        p.location = (10,0,1)
        p.rotation = (0,0,90)
        p.scale = (1,2,1)
        self.assertEqual(self.scene('room').shots[0].objects[0].location,(1.4,0,.2))
        p.on_stage = False
        self.assertEqual(self.scene('room').shots[0].objects[0].location,p.location)
        p.on_stage = True
        p.scale = (4,4,4)
        with self.assertRaisesRegex(ValueError,'exceeds'):
            self.scene('room')

    def test_custom_location_drives_ground_and_cache(self):
        with self.assertRaises(ValueError):
            OutlineScene(**self.outline, setting_type='guess')
        self.brief.update(setting_type='outdoor', setting='Interior words are irrelevant')
        p = self.layout.shots[0].placements[0]
        p.scale = (2,3,2)
        p.keyframes.append(type(p.keyframes[0])(time=1, location=(200,0,-2)))
        shot = self.scene('none').shots[0]
        ground = shot.objects[-1]
        self.assertEqual(ground.asset, sets.asset('auto-ground'))
        self.assertAlmostEqual(ground.location[2], -2.4)
        self.layout.shots[0].placements.append(unity_planner.Placement(
            name='Unused', requirement='actor', visible=False, location=(0,0,-100)))
        self.assertEqual(self.scene('none').shots[0].objects[-1].location, ground.location)
        self.layout.shots[0].placements.pop()
        self.assertAlmostEqual(ground.location[0], 100)
        self.assertGreater(ground.scale[0], 1)
        self.assertEqual(shot.camera.subjects, ['Lead'])
        self.assertEqual(brief_contract(shot)['setting_type'], 'outdoor')
        self.brief['setting_type'] = 'indoor'
        self.assertEqual(self.scene('none').shots[0].objects[-1].asset, sets.asset('studio'))
        self.brief['setting_type'] = 'abstract'
        self.assertEqual(len(self.scene('none').shots[0].objects), 1)

    def test_valley_clearance_and_base_selection(self):
        self.brief['setting_type'] = 'outdoor'
        self.catalog['actor']['bounds'] = [[-40,-30,-4],[40,30,42]]
        shot = self.scene('countryside').shots[0]
        self.assertEqual(shot.objects[0].location[2], 4)
        self.assertEqual([o.asset for o in shot.objects], ['actor.glb', sets.asset('countryside')])
        rows = []
        for key in ('auto-ground','countryside'):
            objects, meta = Recipe(key).build()
            self.assertEqual(any(o['name']=='dirt_road' for o in objects), key=='countryside')
            self.assertGreater(next(o for o in objects if o['name']=='meadow')['scale'][0], 2000)
            path = self.root/sets.asset(key)
            path.parent.mkdir(parents=True)
            path.write_bytes((self.root/'actor.glb').read_bytes())
            rows.append(dict(asset_id=key, source_file=sets.asset(key), standard_set=meta.model_dump()))
        (self.root/'asset_registry.json').write_text(json.dumps({'assets':rows}))
        self.assertEqual(list(sets.available(self.root,self.draft)), ['countryside'])

    def test_failed_shot_base_and_rescale_round_trip(self):
        for key in ('auto-ground','countryside'):
            path = self.root/sets.asset(key)
            path.parent.mkdir(parents=True)
            path.write_bytes((self.root/'actor.glb').read_bytes())
        scene = self.scene('none')
        approved = scene.shots[0].model_copy(deep=True, update={'start':1,'end':2})
        scene.shots.append(approved)
        scene.duration = 2
        for key in ('auto-ground','countryside'):
            layouts = unity_quality.layouts_from_scene(scene,self.catalog)
            patch = unity_quality.UnityShotRepair(shot_index=0, repair_base=key,
                placements=[dict(name='Lead', location=(0,0,1), rotation=(0,0,0), scale=(2,2,2))])
            fixed = unity_quality.apply_shot_repair(layouts.shots[0],patch,self.catalog)
            scene = unity_quality.replace_failed(scene,layouts,unity_quality.UnityRepairs(shots=[fixed]),
                                                [0],self.catalog,self.draft,self.root)
            self.assertEqual(scene.shots[1],approved)
            self.assertEqual(scene.shots[0].objects[-1].asset,sets.asset(key))
            restored = unity_quality.layouts_from_scene(scene,self.catalog).shots[0]
            self.assertEqual(restored.repair_base,key)
            self.assertEqual(len(restored.placements),1)
            self.assertEqual(restored.placements[0].scale,(2,2,2))
            unity_planner.validate_render_scene(scene,self.catalog,self.draft,self.root)

    def test_repeated_direction_failure_requires_restaging(self):
        for marker in ('no standard set and plain sky', 'primary screen share'):
            issues = ['1.20s: '+marker]
            self.assertFalse(unity_quality.needs_restaging(issues, []))
            self.assertFalse(unity_quality.needs_restaging(issues, [dict(issues=['occluded'])]))
            self.assertTrue(unity_quality.needs_restaging(issues, [dict(issues=['0.00s: '+marker])]))

    def test_opaque_section_faces(self):
        from codex_blender.asset_preparation import PreparedRequirement, validate_requirement
        row = PreparedRequirement(id='rock', label='solid', source='solid', role='prop',
            reason='section', section_faces=['Face'], objects=[dict(name='Face', kind='model', asset='actor.glb')])
        def validate():
            validate_requirement(row,[dict(path='actor.glb')],'solid',self.root)
        validate()
        for opacity, transmission in ((.3,0),(1,.5)):
            row.objects[0].opacity, row.objects[0].transmission = opacity, transmission
            with self.assertRaisesRegex(ValueError,'opaque'):
                validate()
        row.section_faces = ['missing']
        with self.assertRaisesRegex(ValueError,'opaque'):
            validate()
