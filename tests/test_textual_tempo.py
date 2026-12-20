import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from app.score2audio.score import Note, Part, _fermata_tempo, _merge_tempo, _metronome_bpm, _words_tempo, load


class TextualTempoTest(unittest.TestCase):
    def test_fermata_release_preserves_the_next_written_tempo(self):
        part = Part("P1", "Piano", [Note(on=3, dur=1, midi=69, fermata=True)])
        written = [(0., 75.), (4., 138.)]
        holds = _fermata_tempo({"P1": part}, written, [0, 4], [4, 4])
        self.assertEqual(_merge_tempo(written, holds), [(0., 75.), (3., 46.5), (4., 138.)])

    def test_slow_fast_restore_is_one_continuous_timeline(self):
        marks = [(0., "Riten"), (0., "Riten"), (8., "accel."),
                 (12., "cresc."), (16., "Tempo primo")]
        events = dict(_words_tempo(marks, [(0., 80.)]))
        self.assertAlmostEqual(events[4.], 49.6)
        self.assertEqual([q for q in events if 4. < q < 8.], [])
        recovery = [events[q] for q in range(9, 17)]
        self.assertEqual(recovery, sorted(recovery))
        self.assertGreater(recovery[0], 49.6)
        self.assertLess(recovery[0], 55.)
        self.assertEqual(events[16.], 80.)

    def test_explicit_tempo_wins_when_next_marker_is_less_than_a_beat_away(self):
        events = _words_tempo([(4., "poco rit."), (4.5, "a tempo")],
                              [(0., 80.), (4.5, 72.)])
        self.assertTrue(all(4. < q < 4.5 for q, _ in events))
        self.assertEqual(len(events), 7)

    def test_negative_slowing_directions_hold_the_current_tempo(self):
        marks = [(4., "no rit."), (8., "non rallentando"), (12., "senza ritardando")]
        self.assertEqual(_words_tempo(marks, [(0., 108.)]), [])

    def test_metric_modulation_sound_tempo_wins_over_dotted_mark(self):
        mark = ET.fromstring(
            "<metronome><beat-unit>quarter</beat-unit><beat-unit-dot />"
            "<per-minute>120</per-minute></metronome>")
        self.assertAlmostEqual(_metronome_bpm(mark), 180.0)
        song = Path(__file__).resolve().parents[1] / "content" / "加勒比海盗" / "加勒比海盗.musicxml"
        if not song.exists():
            self.skipTest("private Pirates score not present")
        score = load(str(song))
        self.assertAlmostEqual(score.bpm_at(63.0), 180.0)
        self.assertAlmostEqual(score.bpm_at(66.0), 120.0)


if __name__ == "__main__":
    unittest.main()
