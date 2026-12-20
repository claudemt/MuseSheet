import math
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from app.score2audio import post, render, vocal_qa
from app.score2audio.score import Note, Part, Score


class VocalWaveformTest(unittest.TestCase):
    def test_deessing_stereo_matches_processing_each_channel_in_time(self):
        t = np.arange(8820) / post.SR
        x = np.column_stack((0.4 * np.sin(2 * np.pi * 7600 * t),
                             0.05 * np.sin(2 * np.pi * 210 * t)))
        expected = np.column_stack([post.deess(channel) for channel in x.T])
        self.assertLess(np.linalg.norm(expected[:, 0]), np.linalg.norm(x[:, 0]))
        np.testing.assert_allclose(post.deess(x), expected, atol=1e-9)

    def test_reviewed_subharmonic_filter_keeps_the_written_harmonic_and_adjacent_notes(self):
        sr = 16000
        hz = 440 * 2 ** ((44 - 69) / 12)
        t = np.arange(3 * sr) / sr
        signal = 0.2 * np.sin(np.pi * hz * t) + 0.15 * np.sin(2 * np.pi * hz * t)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'voice.wav'
            sf.write(path, signal, sr, subtype='FLOAT')
            target = vocal_qa.PitchTarget(1, 2, 44, 3, 'ah')
            self.assertEqual(vocal_qa.measure_stem(path, [target])['counts'], {'octave': 1})
            render.suppress_subharmonics(str(path), [(1, 2, 44)])
            self.assertEqual(vocal_qa.measure_stem(path, [target])['counts'], {'match': 1})
            got, _ = sf.read(path)
            np.testing.assert_array_equal(got[:sr], signal[:sr].astype(np.float32))
            np.testing.assert_array_equal(got[2*sr:], signal[2*sr:].astype(np.float32))

    def test_missing_fundamental_is_not_reported_as_higher_octave(self):
        sr = 16000
        t = np.arange(int(sr * 0.078)) / sr
        strong_second = np.sin(2 * np.pi * 440 * t)
        weak_third = 0.14 * np.sin(2 * np.pi * 660 * t)
        self.assertAlmostEqual(vocal_qa.estimate_f0(strong_second + weak_third, sr), 220, delta=1)
        self.assertAlmostEqual(vocal_qa.estimate_f0(strong_second, sr), 440, delta=1)

    def test_discordant_high_formant_does_not_displace_the_fundamental(self):
        sr = 16000
        t = np.arange(int(sr * 0.078)) / sr
        fundamental = np.sin(2 * np.pi * 220 * t) + 0.27 * np.sin(2 * np.pi * 440 * t)
        formant = np.sin(2 * np.pi * 2410 * t) + 0.4 * np.sin(2 * np.pi * 2234 * t + 1.2)
        self.assertAlmostEqual(vocal_qa.estimate_f0(fundamental + formant, sr), 220, delta=2)

    def test_one_high_coda_peak_does_not_create_a_sub_octave(self):
        sr = 16000
        t = np.arange(int(sr * 0.078)) / sr
        hz = 493.88
        voice = (0.8 * np.sin(2 * np.pi * hz * t) + np.sin(4 * np.pi * hz * t)
                 + 0.35 * np.sin(6 * np.pi * hz * t))
        coda = 0.3 * np.linspace(0.2, 1.0, len(t)) * np.sin(2 * np.pi * 1251.57 * t)
        self.assertAlmostEqual(vocal_qa.estimate_f0(voice + coda, sr), hz, delta=2)
        low_odd_partial = 0.14 * np.sin(3 * np.pi * hz * t)
        self.assertAlmostEqual(vocal_qa.estimate_f0(voice + low_odd_partial, sr), hz / 2, delta=2)

    def test_a_melisma_is_measured_on_each_written_pitch_and_real_octave_is_reported(self):
        notes = [Note(0, 1, 57, lyric='啊'), Note(1, 1, 59), Note(2, 1, 57)]
        part = Part('P1', 'Tenor', notes)
        score = Score({'P1': part}, [(0, 100), (1.5, 150)], [(0, 4, 4)], 3)
        targets = vocal_qa.score_targets(part, score, 1)
        self.assertEqual([n.midi for n in targets], [57, 59, 57])
        self.assertAlmostEqual(targets[1].end - targets[1].start, 0.5)
        sr = 16000
        frames = []
        for target, sounded_midi in zip(targets, [57, 71, 57]):
            hz = 440 * 2 ** ((sounded_midi - 69) / 12)
            t = np.arange(round((target.end - target.start) * sr)) / sr
            frames.append(0.2 * np.sin(2 * math.pi * hz * t))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'voice.wav'
            sf.write(path, np.concatenate(frames), sr)
            result = vocal_qa.measure_stem(path, targets)
        self.assertEqual([n['status'] for n in result['notes']], ['match', 'octave', 'match'])
        self.assertAlmostEqual(result['notes'][1]['cents'], 1200, delta=2)

    def test_unpitched_waveform_does_not_invent_an_octave_error(self):
        sr = 16000
        noise = 0.1 * np.random.default_rng(0).standard_normal(sr)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'noise.wav'
            sf.write(path, noise, sr)
            result = vocal_qa.measure_stem(path, [vocal_qa.PitchTarget(0, 1, 57, 1, '啊')])
        self.assertEqual(result['counts'], {'unvoiced': 1})
        self.assertIsNone(result['notes'][0]['cents'])

    def test_glissando_f0_follows_the_declared_curve(self):
        sr = 16000
        duration = 0.65217
        t = np.arange(round(duration * sr)) / sr
        start, end = 76, 64
        expected_hz = 440 * 2 ** ((start + (end - start) * t / duration - 69) / 12)
        phase = np.cumsum(2 * np.pi * expected_hz / sr)
        target = vocal_qa.PitchTarget(0, duration, start, 36, 'via', end_midi=end)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'gliss.wav'
            sf.write(path, 0.32 * np.sin(phase), sr)
            self.assertEqual(vocal_qa.measure_stem(path, [target])['counts'], {'match': 1})
            sf.write(path, 0.32 * np.sin(2 * np.pi * expected_hz[0] * t), sr)
            self.assertNotIn('match', vocal_qa.measure_stem(path, [target])['counts'])
