from copy import deepcopy
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch
from types import SimpleNamespace

from codex_blender import caption_alignment as alignment, captions, fonts
from codex_blender import audio


class CaptionAlignmentTests(unittest.TestCase):
    @staticmethod
    def collapsed_fixture():
        text = 'Xin bạn, có một cây cầu.'
        intervals = [(.2, .4), (.7, .7), (.8, 1), (1, 1.2), (1.3, 1.5), (1.6, 1.9)]
        aligned = [{'text': token, 'start': start, 'end': end, 'timing': 'aligned'}
                   for token, (start, end) in zip(text.split(), intervals)]
        recognized = [SimpleNamespace(word=word['text'], start=word['start'], end=word['end'])
                      for word in aligned]
        recognized[1] = SimpleNamespace(word=' bạn', start=.5, end=.7)
        # A mistake elsewhere must not discard a valid acoustic measurement of "bạn".
        recognized[4].word = 'cai'
        return text, aligned, recognized

    def test_collapsed_word_recovery_keeps_other_aligned_anchors_despite_unrelated_asr_error(self):
        text, aligned, recognized = self.collapsed_fixture()
        original_aligned, original_recognized = deepcopy(aligned), deepcopy(recognized)
        result = SimpleNamespace(all_words=lambda: recognized)
        words = alignment.recover_collapsed_words(aligned, result, text)
        self.assertTrue(alignment.complete_timings(text, words))
        self.assertEqual(words[1], {'text': 'bạn,', 'start': .5, 'end': .7, 'timing': 'transcribed'})
        self.assertEqual(words[:1] + words[2:], aligned[:1] + aligned[2:])
        self.assertEqual(aligned, original_aligned)
        self.assertEqual(recognized, original_recognized)

    def test_collapsed_word_recovery_rejects_unverified_or_out_of_bounds_measurements(self):
        def wrong_target(words):
            words[1].word = 'ban'

        def wrong_previous(words):
            words[0].word = 'Chào'

        def wrong_next(words):
            words[2].word = 'không'

        def missing_word(words):
            words.pop()

        def before_previous_end(words):
            words[1].start = .3

        def after_next_start(words):
            words[1].end = .9

        def collapsed_measurement(words):
            words[1].end = words[1].start

        def nan_start(words):
            words[1].start = float('nan')

        def infinite_end(words):
            words[1].end = float('inf')

        for change in [wrong_target, wrong_previous, wrong_next, missing_word,
                       before_previous_end, after_next_start, collapsed_measurement,
                       nan_start, infinite_end]:
            with self.subTest(change=change.__name__):
                text, aligned, recognized = self.collapsed_fixture()
                change(recognized)
                original = deepcopy(aligned)
                with self.assertRaises(RuntimeError):
                    alignment.recover_collapsed_words(
                        aligned, SimpleNamespace(all_words=lambda: recognized), text)
                self.assertEqual(aligned, original)

    def test_collapsed_word_recovery_falls_back_to_complete_matching_transcription(self):
        text, aligned, recognized = self.collapsed_fixture()
        recognized[4].word = 'cây'
        # An initial collapsed word has no two-sided anchors, so use the strict fallback.
        aligned[0]['end'] = aligned[0]['start']
        words = alignment.recover_collapsed_words(
            aligned, SimpleNamespace(all_words=lambda: recognized), text)
        self.assertTrue(alignment.complete_timings(text, words))
        self.assertEqual({word['timing'] for word in words}, {'transcribed'})
        self.assertEqual([(word['start'], word['end']) for word in words],
                         [(word.start, word.end) for word in recognized])

    def test_alignment_recovers_only_collapsed_word_from_independent_transcription(self):
        import numpy as np
        text, aligned, recognized = self.collapsed_fixture()
        aligned_result = SimpleNamespace(all_words=lambda: [
            SimpleNamespace(word=word['text'], start=word['start'], end=word['end'])
            for word in aligned])
        model = SimpleNamespace(align=lambda *args, **kwargs: aligned_result,
                                transcribe=lambda *args, **kwargs:
                                    SimpleNamespace(all_words=lambda: recognized))
        samples = np.zeros(32000, dtype=np.float32).tobytes()
        with patch.object(alignment, 'get_model', return_value=model), \
             patch.object(alignment.subprocess, 'run', return_value=SimpleNamespace(stdout=samples)), \
             patch.object(alignment.imageio_ffmpeg, 'get_ffmpeg_exe', return_value='ffmpeg'):
            words = alignment.align_words(self.audio, text)
        self.assertTrue(alignment.complete_timings(text, words))
        self.assertEqual(words[1]['start'], .5)
        self.assertEqual(words[1]['end'], .7)
        self.assertEqual(words[1]['timing'], 'transcribed')
        self.assertEqual(words[:1] + words[2:], aligned[:1] + aligned[2:])

    def test_padding_retry_preserves_audio_and_removes_only_measured_padding_offset(self):
        import numpy as np
        samples = np.ones(32000, dtype=np.float32)
        original = samples.copy()
        calls = []

        def padded_alignment(padded, text, **kwargs):
            offset_samples = int(np.flatnonzero(padded)[0])
            offset = offset_samples / 16000
            calls.append((padded.copy(), offset_samples))
            return SimpleNamespace(all_words=lambda: [
                SimpleNamespace(word=' Xin', start=offset + .2, end=offset + .5),
                SimpleNamespace(word=' chào!', start=offset + .7, end=offset + 1.1)])

        model = SimpleNamespace(align=padded_alignment)
        words = alignment.align_with_padding(model, samples, 'Xin chào!', 'vi')
        self.assertTrue(alignment.complete_timings('Xin chào!', words))
        for actual, expected in zip(words, self.words):
            self.assertEqual(actual['text'], expected['text'])
            self.assertAlmostEqual(actual['start'], expected['start'], places=5)
            self.assertAlmostEqual(actual['end'], expected['end'], places=5)
            self.assertNotEqual(actual['timing'], 'estimated')
        self.assertEqual(len(calls), 1)
        padded, leading = calls[0]
        self.assertGreater(leading, 0)
        self.assertGreater(len(padded), leading + len(samples))
        np.testing.assert_array_equal(padded[leading:leading + len(samples)], original)
        np.testing.assert_array_equal(samples, original)
        self.assertEqual(list(self.root.iterdir()), [self.audio])

    def test_padding_retry_rejects_missing_collapsed_or_out_of_audio_timings(self):
        import numpy as np
        cases = [('collapsed', .2, .2), ('before_audio', -.2, .4),
                 ('after_audio', .2, 2.1), ('nonfinite', .2, float('inf'))]
        for name, start, end in cases:
            with self.subTest(case=name):
                def padded_alignment(padded, text, **kwargs):
                    offset = int(np.flatnonzero(padded)[0]) / 16000
                    return SimpleNamespace(all_words=lambda: [
                        SimpleNamespace(word='Xin', start=offset + start, end=offset + end)])

                with self.assertRaises(RuntimeError):
                    alignment.align_with_padding(
                        SimpleNamespace(align=padded_alignment), np.ones(32000, dtype=np.float32), 'Xin', 'vi')

    def test_incomplete_alignment_tries_acoustic_padding_after_transcription_recovery_fails(self):
        import numpy as np
        collapsed = SimpleNamespace(all_words=lambda: [
            SimpleNamespace(word='Xin', start=.2, end=.2),
            SimpleNamespace(word='chào!', start=.7, end=1.1)])
        transcript = SimpleNamespace(all_words=lambda: [
            SimpleNamespace(word='Sai', start=.2, end=.5)])
        model = SimpleNamespace(align=lambda *args, **kwargs: collapsed,
                                transcribe=lambda *args, **kwargs: transcript,
                                detect_language=lambda **kwargs: ('vi', 1))
        samples = np.ones(32000, dtype=np.float32).tobytes()
        with patch.object(alignment, 'get_model', return_value=model), \
             patch.object(alignment.subprocess, 'run', return_value=SimpleNamespace(stdout=samples)), \
             patch.object(alignment.imageio_ffmpeg, 'get_ffmpeg_exe', return_value='ffmpeg'), \
             patch.object(alignment, 'align_with_padding', return_value=self.words) as retry:
            words = alignment.align_words(self.audio, 'Xin chào!')
        self.assertEqual(words, self.words)
        retry.assert_called_once()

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
                      [SimpleNamespace(word='Xin', start=.2, end=.2)],
                      [SimpleNamespace(word='Xin', start=-.1, end=.4)],
                      [SimpleNamespace(word='Xin', start=float('nan'), end=.4)],
                      [SimpleNamespace(word='Xin', start=.2, end=float('inf'))]]:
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

    def make_voice(self):
        import numpy as np
        samples = np.zeros(32000, dtype=np.int16)
        samples[3200:25600] = (3000 * np.sin(np.arange(22400) * .12)).astype(np.int16)
        with wave.open(str(self.audio), 'wb') as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(16000)
            stream.writeframes(samples.tobytes())

    def test_alignment_failure_caches_honest_estimates_and_keeps_measured_provider_anchors(self):
        self.make_voice()
        provider = [self.words[0]]
        captions.save_words(self.audio, provider)
        source = self.audio.read_bytes()
        with patch.object(alignment, 'align_words', side_effect=RuntimeError('internal detail')), \
             self.assertLogs(alignment.__name__, level='WARNING') as logs:
            words = alignment.ensure_words(self.audio, 'Xin chào!')
        self.assertEqual(words[0], self.words[0])
        self.assertEqual(words[1]['timing'], 'estimated')
        self.assertLessEqual(words[1]['end'], 1.65)
        self.assertFalse(alignment.complete_timings('Xin chào!', words))
        self.assertIn('internal detail', '\n'.join(logs.output))
        self.assertIn('Traceback', '\n'.join(logs.output))
        cache, = self.root.glob('*.alignment-*.json')
        saved = json.loads(cache.read_text(encoding='utf-8'))
        self.assertTrue(saved['estimated'])
        self.assertIn('internal detail', saved['reason'])
        with patch.object(alignment, 'align_words') as retry:
            self.assertEqual(alignment.ensure_words(self.audio, 'Xin chào!'), words)
        retry.assert_not_called()
        self.assertEqual(captions.load_words(self.audio), provider)
        self.assertEqual(self.audio.read_bytes(), source)

    def test_model_availability_failure_uses_estimates_without_stopping_render(self):
        self.make_voice()
        with patch.object(alignment, 'align_words', side_effect=alignment.ModelLoadError('model missing')), \
             self.assertLogs(alignment.__name__, level='WARNING'):
            words = alignment.ensure_words(self.audio, 'Xin chào!')
        self.assertEqual([word['text'] for word in words], ['Xin', 'chào!'])
        self.assertEqual({word['timing'] for word in words}, {'estimated'})
        self.assertGreaterEqual(words[0]['start'], .17)
        self.assertLessEqual(words[-1]['end'], 1.65)

    def test_failed_acoustic_retry_keeps_valid_spans_and_estimates_collapsed_word(self):
        self.make_voice()
        text, aligned, _ = self.collapsed_fixture()
        with patch.object(alignment, 'align_words', side_effect=alignment.CaptionTimingError('collapsed', aligned)), \
             self.assertLogs(alignment.__name__, level='WARNING'):
            words = alignment.ensure_words(self.audio, text)
        self.assertEqual(len(words), len(text.split()))
        self.assertEqual(words[1]['timing'], 'estimated')
        self.assertEqual(words[:1] + words[2:], aligned[:1] + aligned[2:])

    def test_unreadable_voice_still_fails_without_creating_fake_caption_cache(self):
        with patch.object(alignment, 'align_words', side_effect=RuntimeError('cannot decode')), \
             self.assertLogs(alignment.__name__, level='WARNING'):
            with self.assertRaises(subprocess.CalledProcessError):
                alignment.ensure_words(self.audio, 'Xin chào!')
        self.assertEqual(list(self.root.glob('*.alignment-*.json')), [])

    def test_adjacent_anchors_never_omit_an_unaligned_script_word(self):
        self.make_voice()
        anchors = [{'text': 'Xin', 'start': .2, 'end': .5},
                   {'text': 'bạn!', 'start': .5, 'end': 1.1}]
        words = alignment.estimated_words(self.audio, 'Xin chào bạn!', anchors)
        self.assertEqual([word['text'] for word in words], ['Xin', 'chào', 'bạn!'])
        self.assertEqual({word['timing'] for word in words}, {'estimated'})
        self.assertTrue(all(0 <= word['start'] < word['end'] <= 2 for word in words))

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

    def test_estimated_cue_timings_keep_voice_offsets_without_realigning_entire_video(self):
        words = [{**word, 'timing': 'estimated'} for word in self.words]
        spec = {'duration': 6, 'fps': 30, 'width': 540, 'height': 960,
                'subtitles': 'Xin chào! Xin chào!', 'shots': [
                    {'narration': [{'text': 'Xin chào!', 'audio': 'voice.wav', 'start': 1, 'end': 3}]},
                    {'narration': [{'text': 'Xin chào!', 'audio': 'voice.wav', 'start': 4, 'end': 6}]}]}
        with patch.object(alignment, 'ensure_words', return_value=words) as align, \
             patch.object(audio.subprocess, 'run'), \
             patch.object(audio.imageio_ffmpeg, 'get_ffmpeg_exe', return_value='ffmpeg'):
            audio.encode_video(self.root, spec, self.root)
        self.assertEqual(align.call_count, 2)
        result = json.loads((self.root / 'caption-timing.json').read_text())
        self.assertTrue(result['estimated'])
        self.assertEqual([word['start'] for word in result['words']], [1.2, 1.7, 4.2, 4.7])
        self.assertFalse((self.root / 'caption-voice.wav').exists())


if __name__ == '__main__':
    unittest.main()
