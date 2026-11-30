import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from codex_blender import caption_alignment as alignment, captions, fonts
from codex_blender import audio


class CaptionAlignmentTests(unittest.TestCase):
    def test_transcription_recovery_preserves_measured_times_and_script_punctuation(self):
        result = SimpleNamespace(all_words=lambda: [
            SimpleNamespace(word=' xin', start=.24, end=.34),
            SimpleNamespace(word=' chào,', start=.34, end=.66)])
        words = alignment.transcribed_words(result, 'Xin chào!')
        self.assertEqual([w['text'] for w in words], ['Xin', 'chào!'])
        self.assertEqual([w['start'] for w in words], [.24, .34])
        self.assertEqual({w['timing'] for w in words}, {'transcribed'})

    def test_transcription_recovery_rejects_different_or_missing_spoken_words(self):
        for words in [[], [SimpleNamespace(word='sai', start=.2, end=.4)],
                      [SimpleNamespace(word='Xin', start=.2, end=.2)]]:
            with self.subTest(words=words), self.assertRaises(RuntimeError):
                alignment.transcribed_words(SimpleNamespace(all_words=lambda: words), 'Xin')

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.audio = self.root / 'voice.wav'
        self.audio.write_bytes(b'test audio')
        self.words = [{'text': 'Xin', 'start': .2, 'end': .5, 'timing': 'aligned'},
                      {'text': 'chào!', 'start': .7, 'end': 1.1, 'timing': 'aligned'}]

    def test_real_provider_boundaries_are_preserved_without_loading_model(self):
        captions.save_words(self.audio, self.words)
        with patch.object(alignment, 'align_words') as run:
            self.assertEqual(alignment.ensure_words(self.audio, 'Xin chào!'), self.words)
        run.assert_not_called()

    def test_alignment_cache_keeps_original_provider_sidecar_and_invalidates_for_new_audio(self):
        original = [{'text': 'different', 'start': .1, 'end': .9}]
        captions.save_words(self.audio, original)
        with patch.object(alignment, 'align_words', return_value=self.words) as run:
            self.assertEqual(alignment.ensure_words(self.audio, 'Xin chào!'), self.words)
            self.assertEqual(alignment.ensure_words(self.audio, 'Xin chào!'), self.words)
            self.assertEqual(run.call_count, 1)
            self.audio.write_bytes(b'changed audio')
            alignment.ensure_words(self.audio, 'Xin chào!')
            self.assertEqual(run.call_count, 2)
        self.assertEqual(captions.load_words(self.audio), original)

    def test_multiword_boundary_is_not_claimed_to_be_word_accurate(self):
        captions.save_words(self.audio, [{'text': 'Xin chào!', 'start': .2, 'end': 1.1}])
        with patch.object(alignment, 'align_words', return_value=self.words) as run:
            alignment.ensure_words(self.audio, 'Xin chào!')
        run.assert_called_once()

    def test_alignment_failure_reports_action_and_never_caches_estimated_words(self):
        with patch.object(alignment, 'align_words', side_effect=RuntimeError('internal detail')):
            with self.assertRaisesRegex(RuntimeError, 'Kiểm tra nội dung') as error:
                alignment.ensure_words(self.audio, 'Xin chào!')
        self.assertNotIn('internal detail', str(error.exception))
        self.assertEqual(list(self.root.glob('*.alignment-*.json')), [])

    def test_partial_text_mismatch_keeps_measured_anchors(self):
        words = [{'text': 'Xin', 'start': .2, 'end': .4},
                 {'text': 'bạn!', 'start': 1.2, 'end': 1.5}]
        events = captions.word_events('Xin chào bạn!', 3, 5, words)
        self.assertEqual([word['timing'] for word in events], ['provider', 'estimated', 'provider'])
        self.assertEqual(events[0]['start'], 3.2)
        self.assertEqual(events[-1]['start'], 4.2)
        self.assertEqual(events[0]['end'], 3.4)

    def test_highlighting_stops_at_word_end_and_never_overlaps_next_word(self):
        words = [{'text': 'Xin', 'start': .1, 'end': .8},
                 {'text': 'chào!', 'start': .5, 'end': .7}]
        events = captions.word_events('Xin chào!', 0, 2, words)
        self.assertEqual(events[0]['end'], .5)
        self.assertEqual(events[1]['end'], .7)

    def test_bundled_font_is_static_black_900_and_supports_vietnamese(self):
        source = fonts.caption_font()
        self.assertTrue(fonts.supports_vietnamese(source))
        self.assertEqual(captions.font_family(source), 'Montserrat Black')
        data = source.read_bytes()
        tables = {data[12+i*16:16+i*16]: struct.unpack_from('>I', data, 20+i*16)[0]
                  for i in range(struct.unpack_from('>H', data, 4)[0])}
        self.assertNotIn(b'fvar', tables)
        self.assertEqual(struct.unpack_from('>H', data, tables[b'OS/2']+4)[0], 900)
        path = fonts.ensure_font(self.root)
        self.assertEqual((self.root / path).read_bytes(), data)
        self.assertEqual(fonts.ensure_font(self.root), path)

    def test_ass_is_uppercase_and_large_but_does_not_change_spoken_text(self):
        text = 'Xin chào các bạn!'
        events = captions.word_events(text, 0, 2)
        target = self.root / 'captions.ass'
        captions.write_ass(target, events, 1080, 1920, 'Montserrat Black', fonts.caption_font())
        result = target.read_text(encoding='utf-8')
        self.assertIn('Style: Word,Montserrat Black,80,', result)
        self.assertIn('CHÀO', result)
        self.assertNotIn('chào', result)
        self.assertEqual(events[1]['text'], 'chào')

    def test_alignment_dependencies_are_not_imported_with_server_modules(self):
        result = subprocess.run([sys.executable, '-c',
            "import sys; from codex_blender import caption_alignment; assert 'torch' not in sys.modules; assert 'bpy' not in sys.modules"],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_initial_word_onset_comes_from_audio_including_leading_silence(self):
        import numpy as np
        samples = np.zeros(16000, dtype=np.float32)
        samples[1600:6400] = .04 * np.sin(np.arange(4800) * .12)
        onset = alignment.speech_onset(samples, .42)
        self.assertGreaterEqual(onset, .08)
        self.assertLessEqual(onset, .11)
        self.assertIsNone(alignment.speech_onset(np.zeros(16000, dtype=np.float32), .42))

    def test_whole_video_subtitles_keep_timeline_voice_offsets_and_limiter_compensation(self):
        captions.save_words(self.audio, self.words)
        spec = {'duration': 6, 'fps': 30, 'width': 540, 'height': 960,
                'subtitles': 'Xin chào! Xin chào!', 'shots': [
                    {'narration': [{'text': 'Xin chào!', 'audio': 'voice.wav', 'start': 1, 'end': 3}]},
                    {'narration': [{'text': 'Xin chào!', 'audio': 'voice.wav', 'start': 4, 'end': 6}]}]}
        with patch.object(audio.subprocess, 'run') as run, \
             patch.object(audio.imageio_ffmpeg, 'get_ffmpeg_exe', return_value='ffmpeg'):
            audio.encode_video(self.root, spec, self.root)
        result = json.loads((self.root / 'caption-timing.json').read_text())
        self.assertFalse(result['estimated'])
        self.assertEqual([word['text'] for word in result['words']], ['XIN', 'CHÀO!', 'XIN', 'CHÀO!'])
        self.assertEqual([word['start'] for word in result['words']], [1.2, 1.7, 4.2, 4.7])
        self.assertIn('latency=1', run.call_args.args[0][run.call_args.args[0].index('-filter_complex')+1])


if __name__ == '__main__':
    unittest.main()
