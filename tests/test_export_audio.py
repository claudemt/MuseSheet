import os
import tempfile
import unittest

import numpy as np
import soundfile as sf

from app.score2audio import cli


class ExportAudioTest(unittest.TestCase):
    def test_export_keeps_opening_alignment_and_sample_rate(self):
        sr = 44100
        t = np.arange(sr * 2) / sr
        start = int(0.010 * sr)
        burst = np.zeros(len(t), dtype=np.float32)
        seg = t[start:] - t[start]
        env = np.exp(-seg / 0.4)
        burst[start:] = (0.5 * np.sin(2 * np.pi * 440 * t[start:])
                         + 0.25 * np.sin(2 * np.pi * 880 * t[start:])) * env
        stereo = np.stack([burst, burst * 0.8], axis=1)
        with tempfile.TemporaryDirectory() as folder:
            raw = os.path.join(folder, 'mix.wav')
            out = os.path.join(folder, 'mix.mp3')
            sf.write(raw, stereo, sr)
            cli.export_mp3(raw, out, lufs=-16.0, title='test')
            decoded, rate = sf.read(out, always_2d=True)
        self.assertEqual(rate, sr)
        self.assertEqual(decoded.shape[1], 2)
        self.assertLessEqual(abs(len(decoded) - len(stereo)), 66)
        mono = np.abs(decoded.mean(axis=1))
        onset = int(np.argmax(mono > 0.01))
        self.assertLess(abs(onset - start), 44)


if __name__ == '__main__':
    unittest.main()
