from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import audio
from codex_blender.models import VideoPlan, SceneSpec, Shot, Object, NodeTrack, Keyframe, CameraKeyframe


class AudioTimingTests(unittest.TestCase):
    def test_measured_global_speech_end_fits_shot_without_float_overflow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            durations = [1.35, 4.13, 1.7, 4.04]
            cues = []
            for index in range(len(durations)):
                name = f'cue-{index}.wav'
                (root / name).write_bytes(b'audio')
                cues.append({'text':f'Line {index}', 'start':66.04, 'end':77.04, 'audio':name})
            plan = VideoPlan(title='Measured speech', style='Warm', duration=80, shots=[
                {'title':'Opening', 'setting':'Sky', 'actions':[], 'start':0, 'end':66.04},
                {'title':'Speech', 'setting':'Sky', 'actions':[], 'start':66.04, 'end':77.04,
                 'narration':cues},
                {'title':'Ending', 'setting':'Sky', 'actions':[], 'start':77.04, 'end':80}],
                effects=[{'kind':'chime', 'start':77.04, 'end':80}])
            with patch.object(audio, 'audio_duration', side_effect=durations):
                paced = audio.pace_plan_to_speech(plan, root)
            speech, ending = paced.shots[1:]
            self.assertEqual(speech.end, speech.narration[-1].end)
            self.assertAlmostEqual(ending.start, speech.end)
            self.assertEqual(paced.duration, ending.end)
            self.assertAlmostEqual(paced.effects[0].start, ending.start)
            for cue, duration in zip(speech.narration, durations):
                self.assertGreaterEqual(cue.start, speech.start)
                self.assertLessEqual(cue.end, speech.end)
                self.assertAlmostEqual(cue.end-cue.start, duration)

    def test_silent_shots_remain_valid(self):
        plan = VideoPlan(title='Silent', style='Warm', duration=5, shots=[
            {'title':'Hold', 'setting':'Sky', 'actions':[], 'start':0, 'end':5}])
        with patch.object(audio, 'audio_duration') as duration:
            paced = audio.pace_plan_to_speech(plan, Path('.'))
        duration.assert_not_called()
        self.assertEqual(paced.duration, 5)

    def test_measured_speech_retimes_native_motion_and_snaps_float_endpoints(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'speech.wav').write_bytes(b'audio')
            scene = SceneSpec(renderer='unity', title='Voice', duration=80, shots=[
                Shot(title='Opening',setting='Sky',actions=[],start=0,end=66.04,objects=[Object(name='start',kind='empty')]),
                Shot(title='Speech',setting='Sky',actions=[],start=66.04,end=77.04,
                    narration=[{'text':'Voice','start':66.04,'end':77.04,'audio':'speech.wav'}],
                    objects=[Object(name='actor',kind='empty')],
                    node_tracks=[NodeTrack(object='actor',node='arm',keyframes=[Keyframe(time=11,rotation=(80,0,0))])],
                    camera={'keyframes':[CameraKeyframe(time=11,location=(0,-5,2),target=(0,0,1))]}),
                Shot(title='Ending',setting='Sky',actions=[],start=77.04,end=80,objects=[Object(name='end',kind='empty')])])
            with patch.object(audio,'audio_duration',return_value=11.22):
                paced = audio.pace_plan_to_speech(scene,root)
            shot = paced.shots[1]
            self.assertEqual(shot.node_tracks[0].keyframes[-1].time,shot.end-shot.start)
            self.assertEqual(shot.camera.keyframes[-1].time,shot.end-shot.start)
            self.assertEqual(shot.node_tracks[0].keyframes[-1].rotation,(80,0,0))


if __name__ == '__main__':
    unittest.main()
