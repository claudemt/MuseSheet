import unittest

import yaml

from app.score2audio import ustx, vocal_qa
from app.score2audio.score import Note, Part, Score


class PhraseTimingTest(unittest.TestCase):
    def render(self, notes, tempos=((0, 120),)):
        part = Part('P1', 'S', notes)
        score = Score({'P1': part}, list(tempos), [(0, 4, 4)], 8)
        project = yaml.safe_load(ustx.build(part, score, ustx.VoiceCfg('test', hum=True)))
        return project['voice_parts'][0]['notes'], vocal_qa.score_targets(part, score, 1)

    def test_common_cutoff_uses_previous_tempo_without_changing_attacks(self):
        for duration in (1, 2):
            notes, targets = self.render([
                Note(2-duration, duration, 60, lyric='山', arts=['breath-mark']),
                Note(2, 1, 62, lyric='海')], [(0, 80), (2, 140)])
            self.assertEqual(len(notes), 2)
            self.assertEqual(notes[0]['position'] + notes[0]['duration'], 960-109)
            self.assertEqual(notes[1]['position'], 960)
            self.assertAlmostEqual(targets[0].end, 1.5-109/640)

    def test_no_extra_breath_inside_slur_word_or_articulation_gap(self):
        for first, second, duration in [
                ({'slur_start': '1'}, {'slur_stop': '1'}, 480),
                ({'syllabic': 'begin'}, {'syllabic': 'end'}, 480),
                ({'arts': ['staccato']}, {}, 249), ({}, {}, 350)]:
            notes, _ = self.render([Note(0, 1, 60, lyric='山。', **first),
                                    Note(1, 1, 62, lyric='海', **second)])
            self.assertEqual([n['duration'] for n in notes], [duration, 480])

    def test_shared_mark_with_staggered_reentry_uses_shortest_tail(self):
        one = Part('P1', 'S', [Note(0, 2, 64, lyric='山', arts=['breath-mark'])])
        two = Part('P2', 'A', [Note(1.5, 0.5, 60, lyric='山', arts=['breath-mark']),
                               Note(2, 1, 62, lyric='海')])
        score = Score({'P1': one, 'P2': two}, [(0, 90)], [(0, 4, 4)], 3)
        for part in (one, two):
            target = vocal_qa.score_targets(part, score, 1)[0]
            self.assertAlmostEqual(target.end, (960-80)/720)

    def test_real_rest_and_comma_keep_their_lengths(self):
        notes, _ = self.render([Note(0, 1, 60, lyric='山，'), Note(1, 1, 62, lyric='海。'),
                                Note(3, 1, 60, lyric='天')])
        self.assertEqual([n['duration'] for n in notes], [480, 480, 211, 480])
        self.assertEqual(notes[2]['lyric'], 'AP')

    def test_grace_and_melisma_tail_stay_intact(self):
        notes, _ = self.render([Note(0, 1, 60, lyric='山。'), Note(1, 0.25, 62),
                                Note(1.25, 0, 63, grace=True), Note(1.25, 1, 64, lyric='海')])
        self.assertEqual([n['duration'] for n in notes], [560, 40, 480])
