import struct
import unittest

import yaml

from app.score2audio import audio_selection, cli, piano, ustx
from app.score2audio.score import Note, Part, Score


class AudioSelectionTests(unittest.TestCase):
    def score(self):
        return Score({
            'S': Part('S', 'Soprano', [
                Note(0, 1, 60, lyric='light', tie_start=True),
                Note(1, 1, 60, tie_stop=True),
                Note(2, 1, 64, lyric='day'),
            ]),
            'A': Part('A', 'Alto', [Note(0, 3, 57, lyric='day')]),
            'K': Part('K', 'Piano', [Note(0, 3, 60), Note(0, 3, 48, staff=2)]),
        }, [(0, 96)], [(0, 4, 4)], 4)

    def test_selected_vowel_and_one_keyboard_staff_preserve_score_events(self):
        score = self.score()
        raw_piano = piano.midi_data(score, score.parts['K'])
        voices, roles, keys = cli.render_parts(score, {'_editor_audio': [
            {'id': 'S:1', 'gainDb': 2, 'lyrics': False},
            {'id': 'K:2', 'gainDb': -6},
        ]})
        self.assertEqual((voices, roles, keys), (['S'], {'S': 'soprano'}, 'K'))
        self.assertEqual(set(score.parts), {'S', 'K'})
        self.assertEqual(score.parts['S'].notes[0].lyric, 'light')
        self.assertEqual(score.parts['S'].export_gain_db, 2)
        self.assertEqual(score.parts['K'].selected_piano_gains, {2: -6})
        document = yaml.safe_load(ustx.build(score.parts['S'], score, ustx.VoiceCfg('sample')))
        voice = document['voice_parts'][0]['notes']
        self.assertEqual([(n['tone'], n['duration'], n['lyric']) for n in voice],
                         [(60, 960, 'a'), (64, 480, 'a')])
        track_count = lambda data: struct.unpack_from('>H', data, 10)[0]
        self.assertEqual(track_count(raw_piano), 3)
        self.assertEqual(track_count(piano.midi_data(score, score.parts['K'], staff=2)), 2)

    def test_only_explicitly_lyric_only_reviews_can_pass_wordless(self):
        score = self.score()
        voices, _, _ = cli.render_parts(score, {'_editor_audio': [
            {'id': 'S:1', 'lyrics': False},
        ]})
        caution = {'audio_review': ['需检查音符']}
        self.assertEqual(audio_selection.pending_review(caution, score, voices), ['需检查音符'])
        self.assertEqual(audio_selection.pending_review({
            'audio_review': ['原件无歌词'], 'audio_review_scope': 'lyrics',
        }, score, voices), [])

    def test_audio_controls_validate_known_lane_and_range(self):
        score = self.score()
        voices, _, keys = cli.split_parts(score)
        available = audio_selection.lanes(score, voices, keys)
        for row in ({'id': 'K:2', 'lyrics': False}, {'id': 'S:1', 'gainDb': 13}, {'id': 'nope'}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                audio_selection.validate({'tracks': [row]}, available)


if __name__ == '__main__':
    unittest.main()
