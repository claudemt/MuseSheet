import unittest
from collections import Counter

from app.score2audio.divisi import apply_divisi, apply_vocal_unison
from app.score2audio.pipeline import vocal_overlaps
from app.score2audio.score import Note, Part, Score
from app.score2audio.ustx import merge_ties


def repeat_score(notes):
    return Score({'P1': Part('P1', 'Choir', notes)}, [(0, 90)], [(0, 4, 4)], 16,
                 bars=[0, 4], bar_len=[4, 4], order=[0, 1, 0, 1], play_bars=[0, 4, 8, 12])


class VocalDivisiTests(unittest.TestCase):
    def test_documented_unison_copies_score_notes_at_the_same_playback_times(self):
        choir = [Note(4, 1, 69, measure=2, lyric='回', tie_start=True, dyn_val=30),
                 Note(5, 1, 69, measure=2, tie_stop=True, dyn_val=40)]
        solo = [Note(0, 1, 67, measure=1, lyric='家'), Note(4, 4, None, measure=2)]
        written = Score({'S': Part('S', 'Soprano', choir),
                         'Solo': Part('Solo', 'Soprano Solo', solo)}, [(0, 90)], [], 8,
                        bars=[0, 4], bar_len=[4, 4], order=[0, 1], play_bars=[0, 4])
        settings = {'Solo': {'source': 'S', 'measures': [2, 2]}}
        played = apply_vocal_unison(written, settings)
        self.assertEqual(played.parts['Solo'].voiced(), [solo[0], *choir])
        self.assertEqual(written.parts['Solo'].notes, solo)
        self.assertEqual(played.parts['S'].notes, choir)
        self.assertEqual(vocal_overlaps(played, ['S', 'Solo']), [])
        with self.assertRaisesRegex(ValueError, '已有发声'):
            apply_vocal_unison(played, settings)

    def test_repeat_keeps_note_times_ties_and_reviewed_shared_syllables(self):
        notes = [
            Note(0, 1, 72, measure=1, lyric='啊'),
            Note(0, 1, 67, measure=1, tie_start=True, dyn_val=42),
            Note(1, 1, 67, measure=1, voice=2, tie_stop=True),
            Note(4, 1, 71, measure=2, lyric='归'),
            Note(8, 1, 72, measure=1, lyric='啊'),
            Note(8, 1, 67, measure=1, tie_start=True, dyn_val=42),
            Note(9, 1, 67, measure=1, voice=2, tie_stop=True),
            Note(12, 1, 71, measure=2, lyric='归'),
        ]
        source = repeat_score(notes)
        mapped = apply_divisi(source, {'P1': {'lanes': {
            'P1_S': {'name': 'Soprano', 'voices': [[1, 1]]},
            'P1_A': {'name': 'Alto', 'voices': [[1, 2]]},
        }, 'notes': [[1, 0, 1, 1, 67, 1, 'P1_A', '啊']]}})

        self.assertEqual(Counter((n.on, n.dur, n.midi) for p in mapped.parts.values() for n in p.voiced()),
                         Counter((n.on, n.dur, n.midi) for n in notes))
        attacks = merge_ties(mapped.parts['P1_A'].voiced())
        self.assertEqual([(n.on, n.dur, n.lyric, n.dyn_val) for n in attacks],
                         [(0, 2, '啊', 42), (8, 2, '啊', 42)])
        self.assertEqual(vocal_overlaps(mapped, list(mapped.parts)), [])
        self.assertEqual(set(source.parts), {'P1'})
        self.assertEqual(source.parts['P1'].notes[1].lyric, '')

    def test_same_pitch_chord_and_unpitched_event_keep_source_occurrence(self):
        source = repeat_score([
            Note(0, 1, 60, measure=1, lyric='回'),
            Note(0, 1, 60, measure=1),
            Note(1, 1, None, measure=1, voice=2, unpitched=True, rhythmic_lyric='哈'),
        ])
        mapped = apply_divisi(source, {'P1': {'lanes': {
            'P1_T': {'name': 'Tenor', 'voices': [[1, 1]]},
            'P1_B': {'name': 'Bass', 'voices': [[1, 2]]},
        }, 'notes': [[1, 0, 1, 1, 60, 2, 'P1_B', '回']]}})
        self.assertEqual([n.lyric for n in mapped.parts['P1_B'].voiced()], ['回'])
        events = [n for n in mapped.parts['P1_B'].notes if n.unpitched]
        self.assertEqual([(n.on, n.dur, n.midi, n.rhythmic_lyric) for n in events], [(1, 1, None, '哈')])
        with self.assertRaisesRegex(ValueError, 'rhythmic_voice'):
            apply_divisi(source, {'P1': {'lanes': {'P1_T': {'name': 'Tenor', 'voices': [[1, 1], [1, 2]]}},
                                        'notes': [[1, 480, 1, 2, None, 1, 'P1_T', 'hello']]}})

    def test_rejects_stale_note_coordinate_and_split_tie(self):
        source = repeat_score([Note(0, 1, 60, measure=1, tie_start=True),
                               Note(1, 1, 60, measure=1, tie_stop=True)])
        lanes = {'P1_T': {'name': 'Tenor', 'voices': [[1, 1]]}, 'P1_B': {'name': 'Bass'}}
        with self.assertRaisesRegex(ValueError, '延音线'):
            apply_divisi(source, {'P1': {'lanes': lanes, 'notes': [[1, 0, 1, 1, 60, 1, 'P1_B']]}})
        with self.assertRaisesRegex(ValueError, '对应不到乐谱'):
            apply_divisi(source, {'P1': {'lanes': lanes, 'notes': [[1, 0, 1, 1, 61, 1, 'P1_B']]}})
