import unittest

from app.score2audio.piano import PEDAL_LIFT, PPQ, build_part_events
from app.score2audio.score import Note, Part, Score


class PianoPedalTest(unittest.TestCase):
    def controls(self, notes, pedal=True):
        piano = Part("P5", "Piano", notes, staves=2, pedal=pedal)
        score = Score({"P5": piano}, [(0, 76)], [], 8)
        tracks = build_part_events(score, piano, channel=3)
        return sorted((tick, message[2]) for track in tracks for tick, _, message in track
                      if message[:2] == bytes([0xB3, 64]))

    def test_cadence_clears_before_choir_and_pedal_returns_on_same_chord(self):
        notes = [Note(t, 1, pitch, staff=staff) for t in (0, 7)
                 for staff, pitch in ((1, 64), (2, 40))]
        events = self.controls(notes)
        self.assertIn((PPQ - PEDAL_LIFT, 0), events)
        self.assertFalse(any(PPQ <= tick < 7 * PPQ for tick, _ in events))
        self.assertIn((7 * PPQ, 127), events)
        self.assertFalse(self.controls(notes, pedal=False))

    def test_one_resting_hand_does_not_cut_a_tied_bass(self):
        notes = [Note(0, 1, 64), Note(0, 2, 40, staff=2, tie_start=True),
                 Note(2, 1, 40, staff=2, tie_stop=True), Note(4, 1, 64),
                 Note(4, 1, 40, staff=2)]
        events = self.controls(notes)
        self.assertFalse(any(tick < 3 * PPQ - PEDAL_LIFT and value == 0
                             for tick, value in events))
        self.assertIn((3 * PPQ - PEDAL_LIFT, 0), events)

    def test_short_gap_preserves_legato_but_eighth_rest_clears(self):
        events = self.controls([Note(0, 0.75, 64), Note(1, 0.5, 64), Note(2, 1, 64)])
        self.assertNotIn((3 * PPQ // 4 - PEDAL_LIFT, 0), events)
        self.assertIn((3 * PPQ // 2 - PEDAL_LIFT, 0), events)
