import unittest
from codex_blender.models import Camera, CameraKeyframe
from codex_blender.unity_framing import fit_static_orthographic


class UnityFramingTests(unittest.TestCase):
    def test_portrait_fit_contains_measured_bounds_and_preserves_direction(self):
        camera=Camera(projection='orthographic',location=(.6,-16,3),target=(.6,0,1.2),ortho_scale=7.2)
        samples=[{'objects':[{'screen_rect':[-.2,.3,1.31,.65],'nearest_depth':14}]}]
        before=camera.model_dump()
        result=fit_static_orthographic(camera,samples,720,1280)
        self.assertGreater(result.ortho_scale,camera.ortho_scale)
        old_direction=[b-a for a,b in zip(camera.location,camera.target)]
        new_direction=[b-a for a,b in zip(result.location,result.target)]
        for a,b in zip(old_direction,new_direction):self.assertAlmostEqual(a,b)
        factor=result.ortho_scale/camera.ortho_scale
        for value in [-.2,1.31]:
            projected=.5+(value-(-.2+1.31)/2)/factor
            self.assertGreaterEqual(projected,.08-1e-8)
            self.assertLessEqual(projected,.92+1e-8)
        self.assertEqual(camera.model_dump(),before)

    def test_does_not_change_contained_shots_or_animated_cameras(self):
        camera=Camera(projection='orthographic')
        self.assertIsNone(fit_static_orthographic(camera,[{'objects':[{'screen_rect':[.2,.2,.8,.8]}]}],720,1280))
        camera.keyframes=[CameraKeyframe(time=0,location=(0,-5,3),target=(0,0,1))]
        self.assertIsNone(fit_static_orthographic(camera,[{'objects':[{'screen_rect':[-1,0,2,1]}]}],720,1280))

    def test_missing_or_unusable_measurements_are_not_guessed(self):
        camera=Camera(projection='orthographic')
        self.assertIsNone(fit_static_orthographic(camera,[],720,1280))
        self.assertIsNone(fit_static_orthographic(camera,[{'objects':[
            {'screen_rect':[-1,0,2,1],'nearest_depth':-1}]}],720,1280))
