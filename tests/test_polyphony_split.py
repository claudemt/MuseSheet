import unittest
from pathlib import Path

from app.score2audio import cli, polyphony
from app.score2audio.pipeline import vocal_overlaps
from app.score2audio.score import Note, Part, Score

ROOT = Path(__file__).resolve().parents[1]


def _score(part: Part, end: float = 8.0) -> Score:
    return Score({'P1': part}, [(0, 90)], [(0, 4, 4)], end)


class PolyphonySplitTests(unittest.TestCase):
    def test_simultaneous_chord_is_split_into_non_overlapping_lanes(self):
        part = Part('P1', 'Chorus', [
            Note(0, 2, 65, voice=1, measure=1, lyric='啊'),
            Note(0, 2, 60, voice=1, measure=1, lyric='啊'),
            Note(2, 2, 62, voice=1, measure=2, lyric='啊'),
        ])
        replacement = polyphony.split_part(part)
        self.assertIsNotNone(replacement)
        self.assertEqual(set(replacement), {'P1', 'P1_L2'})
        score = _score(Part('P1', 'x', []))
        score.parts = replacement
        self.assertEqual(vocal_overlaps(score, list(replacement)), [])
        lanes = {pid: [n.midi for n in p.notes] for pid, p in replacement.items()}
        self.assertNotEqual(lanes['P1'], lanes['P1_L2'])

    def test_staggered_overlap_is_separated(self):
        part = Part('P1', 'Chorus', [
            Note(0, 3, 65, voice=1, measure=1, lyric='啊'),
            Note(1, 2, 60, voice=1, measure=1, lyric='啊'),
        ])
        replacement = polyphony.split_part(part)
        self.assertIsNotNone(replacement)
        self.assertEqual(len(replacement), 2)
        score = _score(Part('P1', 'x', []))
        score.parts = replacement
        self.assertEqual(vocal_overlaps(score, list(replacement)), [])

    def test_tie_chain_is_kept_in_the_same_lane(self):
        part = Part('P1', 'Chorus', [
            Note(0, 1, 60, voice=1, measure=1, lyric='啊', tie_start=True),
            Note(1, 1, 60, voice=1, measure=1, tie_stop=True),
            Note(0, 2, 64, voice=1, measure=1, lyric='啊'),
        ])
        replacement = polyphony.split_part(part)
        self.assertIsNotNone(replacement)
        tied = [n for p in replacement.values() for n in p.notes
                if n.tie_start or n.tie_stop]
        self.assertEqual(len(tied), 2)
        same = [pid for pid, p in replacement.items()
                if any(n.tie_start for n in p.notes) and any(n.tie_stop for n in p.notes)]
        self.assertEqual(len(same), 1)
        score = _score(Part('P1', 'x', []))
        score.parts = replacement
        self.assertEqual(vocal_overlaps(score, list(replacement)), [])

    def test_three_note_tie_chain_stays_together(self):
        part = Part('P1', 'Chorus', [
            Note(0, 0.5, 60, voice=2, measure=1, lyric='い', tie_start=True),
            Note(0.5, 3, 60, voice=2, measure=1, lyric='ー', tie_start=True, tie_stop=True),
            Note(3.5, 3, 60, voice=2, measure=2, lyric='ー', tie_stop=True),
            Note(0, 4, 64, voice=1, measure=1, lyric='あ'),
        ])
        replacement = polyphony.split_part(part)
        self.assertIsNotNone(replacement)
        tied = [n for p in replacement.values() for n in p.notes if n.tie_start or n.tie_stop]
        self.assertEqual(len(tied), 3)
        same = [pid for pid, p in replacement.items()
                if len([n for n in p.notes if n.tie_start or n.tie_stop]) == 3]
        self.assertEqual(len(same), 1, replacement)

    def test_rest_and_unpitched_notes_are_preserved(self):
        part = Part('P1', 'Chorus', [
            Note(0, 2, 65, voice=1, measure=1, lyric='啊'),
            Note(0, 1, 60, voice=2, measure=1, lyric='啊'),
            Note(1, 1, None, voice=1, measure=1),
            Note(3, 1, None, voice=1, measure=1, unpitched=True, rhythmic_lyric='哈'),
        ])
        replacement = polyphony.split_part(part)
        self.assertIsNotNone(replacement)
        all_notes = [n for p in replacement.values() for n in p.notes]
        self.assertEqual(len(all_notes), 4)
        self.assertIn('哈', [n.rhythmic_lyric for n in all_notes])

    def test_generated_pids_are_unique(self):
        part = Part('P1', 'Chorus', [
            Note(0, 2, 65, voice=1, measure=1, lyric='啊'),
            Note(0, 2, 60, voice=1, measure=1, lyric='啊'),
            Note(0, 2, 57, voice=1, measure=1, lyric='啊'),
        ])
        score = _score(part)
        out = polyphony.apply_polyphony(score)
        self.assertEqual(len(out.parts), len(set(out.parts)))
        self.assertTrue(all(pid.startswith('P1') for pid in out.parts))


class RealScorePolyphonyTests(unittest.TestCase):
    def _load(self, rel: str) -> Score:
        cfg = cli._cfg(None)
        return cli.load_performance(str(ROOT / rel), cfg)

    def test_lux_aurumque_preflight_has_no_overlap_errors(self):
        score = self._load(Path('content') / 'Lux Aurumque' / 'Lux Aurumque.musicxml')
        vps, _roles, _piano = cli.render_parts(score, cli._cfg(None), None)
        problems = vocal_overlaps(score, vps)
        self.assertEqual(problems, [])

    def test_yes_part3_lyrics_and_tie_chain_survive_split(self):
        score = self._load(Path('content') / '是否' / '是否.musicxml')
        group = [p for p in score.parts.values() if p.source_pid == 'P3' or p.pid == 'P3']
        self.assertGreaterEqual(len(group), 2)
        lyrics = sorted(n.lyric for p in group for n in p.notes if n.lyric.strip())
        self.assertIn('是', lyrics)
        self.assertIn('否', lyrics)
        tied = [n for p in group for n in p.notes if n.tie_start or n.tie_stop]
        self.assertEqual(len([n for n in tied if n.tie_start]),
                         len([n for n in tied if n.tie_stop]))
        for p in group:
            self.assertTrue(any(n.tie_start for n in p.notes)
                            == any(n.tie_stop for n in p.notes)
                            or not any(n.tie_start or n.tie_stop for n in p.notes))

    def test_all_seven_target_scores_have_no_overlap_onsets(self):
        scores = [
            Path('content') / '群青' / '群青.musicxml',
            Path('content') / 'Ritmo' / 'Ritmo.musicxml',
            Path('content') / 'Abendlied' / 'Abendlied.musicxml',
            Path('content') / 'Beauty And The Beast' / 'Beauty And The Beast.musicxml',
            Path('content') / 'The Water Dance Of Lluvia' / 'The Water Dance Of Lluvia.musicxml',
            Path('content') / '是否' / '是否.musicxml',
            Path('content') / 'Lux Aurumque' / 'Lux Aurumque.musicxml',
        ]
        cfg = cli._cfg(None)
        for rel in scores:
            score = cli.load_performance(str(ROOT / rel), cfg)
            vps, _roles, _piano = cli.render_parts(score, cfg, None)
            self.assertEqual(vocal_overlaps(score, vps), [], msg=str(rel))


if __name__ == '__main__':
    unittest.main()
