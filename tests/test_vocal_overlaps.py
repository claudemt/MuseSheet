import unittest
import yaml

from app.score2audio import ustx
from app.score2audio.pipeline import vocal_overlaps
from app.score2audio.score import Note, Part, Score


class VocalOverlapsTest(unittest.TestCase):
    def test_grace_note_preserves_main_onsets_without_overlapping_lyrics(self):
        part = Part('P1', 'Vocal', [
            Note(0, 1, 68, lyric='sac'),
            Note(1, 0, 68, grace=True),
            Note(1, 1, 66, lyric='ra'),
            Note(2, 0, 66, grace=True),
            Note(2, 1, 68, lyric='ment'),
        ])
        score = Score({'P1': part}, [(0, 100)], [(0, 4, 4)], 3)
        project = yaml.safe_load(ustx.build(part, score, ustx.VoiceCfg(singer='Fixture')))
        notes = project['voice_parts'][0]['notes']
        self.assertEqual([(n['position'], n['duration'], n['tone']) for n in notes], [
            (0, 425, 68), (425, 55, 68), (480, 425, 66), (905, 55, 66), (960, 480, 68),
        ])

    def test_reports_chord_and_voice_overlaps_on_the_same_staff(self):
        choir = Part('P1', 'Chorus', [
            Note(0, 2, 65, staff=2, measure=25, lyric='啊'),
            Note(0, 1, 60, staff=2, measure=25, lyric='啊'),
            Note(1, 1, 62, staff=2, voice=2, measure=26, lyric='啊'),
        ], staves=2)
        score = Score({'P1': choir}, [(0, 100)], [], 2)

        problem, = vocal_overlaps(score, ['P1'])
        self.assertIn('P1 Chorus 谱表 2 有 2 个重叠起音', problem)
        self.assertIn('m25 v1 MIDI 60 与 m25 v1 MIDI 65', problem)
        self.assertIn('m25 v1 MIDI 65 与 m26 v2 MIDI 62', problem)

    def test_ignores_piano_other_staves_grace_and_one_tick_rounding(self):
        choir = Part('P1', 'Chorus', [
            Note(0, 1, 65, lyric='啊', tie_start=True),
            Note(1, 1, 65, tie_stop=True),
            Note(2 - 1 / 480, 1, 67, lyric='啊'),
            Note(0, 0, 71, grace=True),
            Note(0, 2, 57, staff=2, lyric='啊'),
        ], staves=2)
        piano = Part('P2', 'Piano', [Note(0, 2, 48), Note(0, 2, 52)])
        score = Score({'P1': choir, 'P2': piano}, [(0, 100)], [], 3)

        self.assertEqual(vocal_overlaps(score, ['P1']), [])


if __name__ == '__main__':
    unittest.main()
