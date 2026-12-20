import unittest

from app.score2audio.divisi import apply_note_language_lanes
from app.score2audio.score import Note, Part, Score


def _score(parts):
    return Score(parts, [(0, 120)], [(0, 4, 4)], 4, bars=[0], bar_len=[4],
                 order=[0], play_bars=[0])


def _mixed_word_part():
    notes = [
        Note(0, 1, 60, lyric='Hello', language='en', measure=1),
        Note(1, 1, 62, lyric='bon', syllabic='begin', language='fr', measure=1),
        Note(2, 1, 64, lyric='jour', syllabic='end', language='en', measure=1),
    ]
    return Part('P1', 'Choir', notes, lyric_language='en')


class SyllableLaneWiringTests(unittest.TestCase):
    def test_mixed_language_word_splits_by_syllable_language(self):
        logs = []
        out = apply_note_language_lanes(_score({'P1': _mixed_word_part()}), log=logs.append)

        self.assertEqual(set(out.parts), {'P1', 'P1_fr'})
        self.assertEqual([n.lyric for n in out.parts['P1'].notes], ['Hello', 'jour'])
        self.assertEqual([n.lyric for n in out.parts['P1_fr'].notes], ['bon'])
        self.assertTrue(any('词内逐音节语言切换' in line and 'bonjour(fr/en)' in line
                            for line in logs))

    def test_registered_whole_word_word_stays_in_dominant_lane(self):
        settings = {'pronunciations': {'P1': {'bonjour': ['fr/b', 'fr/on', 'fr/j']}}}
        out = apply_note_language_lanes(
            _score({'P1': _mixed_word_part()}), pronunciations=settings)

        self.assertEqual(set(out.parts), {'P1'})
        self.assertEqual([n.lyric for n in out.parts['P1'].notes],
                         ['Hello', 'bon', 'jour'])

    def test_english_field_pronunciation_is_recognized(self):
        part = Part('P1', 'Choir', [
            Note(0, 1, 60, lyric='bon', syllabic='begin', language='fr', measure=1),
            Note(1, 1, 62, lyric='jour', syllabic='end', language='en', measure=1),
        ], lyric_language='fr')
        settings = {'english_pronunciations': {'P1': {'bonjour': ['en/b']}}}
        out = apply_note_language_lanes(_score({'P1': part}), pronunciations=settings)

        self.assertEqual(set(out.parts), {'P1'})
        self.assertEqual([n.lyric for n in out.parts['P1'].notes], ['bon', 'jour'])


if __name__ == '__main__':
    unittest.main()
