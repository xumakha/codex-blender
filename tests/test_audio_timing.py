from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codex_blender import audio
from codex_blender.models import VideoPlan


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


if __name__ == '__main__':
    unittest.main()
