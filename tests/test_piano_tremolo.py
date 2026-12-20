import tempfile
import unittest
from pathlib import Path

from app.score2audio.piano import build_part_events
from app.score2audio.score import Note, Part, Score, load


def attacks(events):
    return sorted((on, message[1]) for on, rank, message in events if rank == 2)


def piano_events(notes, channel=0):
    part = Part('P1', 'Piano', notes, pedal=False)
    return build_part_events(Score({'P1': part}, [(0, 100)], [], 4), part, channel=channel)


class PianoTremoloTest(unittest.TestCase):
    def test_two_note_tremolo_alternates_thirty_second_notes(self):
        def note(octave, tremolo_type):
            return (f'<note><pitch><step>G</step><octave>{octave}</octave></pitch>'
                    '<duration>24</duration><type>whole</type><time-modification>'
                    '<actual-notes>2</actual-notes><normal-notes>1</normal-notes>'
                    '</time-modification><notations><ornaments>'
                    f'<tremolo type="{tremolo_type}">3</tremolo></ornaments></notations></note>')

        fixture = ('<score-partwise><part id="P1"><measure number="1">'
                   '<attributes><divisions>12</divisions></attributes>'
                   f'{note(2, "start")}{note(3, "stop")}</measure></part></score-partwise>')
        build = Path(__file__).resolve().parents[1] / 'runtime' / 'editor' / 'qa'
        build.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as temp:
            xml = Path(temp) / 'tremolo.musicxml'
            xml.write_text(fixture, encoding='utf-8')
            notes = load(xml).parts['P1'].voiced()

        self.assertEqual([(n.tremolo_type, n.tremolo, n.dur) for n in notes],
                         [('start', 3, 2), ('stop', 3, 2)])
        events, = piano_events(notes, channel=4)
        self.assertEqual(attacks(events), [(i * 60, 43 if i % 2 == 0 else 55) for i in range(32)])
        self.assertTrue(all(message[0] & 0x0f == 4 for _, _, message in events))
        self.assertEqual(max(tick for tick, _, _ in events), 1915)

    def test_chord_tremolo_uses_attached_beam_and_keeps_other_staff(self):
        notes = [
            Note(0, 0.25, 60, tremolo=2, tremolo_type='start', tremolo_beams=1),
            Note(0, 0.25, 64),
            Note(0.25, 0.25, 62, tremolo=2, tremolo_type='stop', tremolo_beams=1),
            Note(0.25, 0.25, 65),
            Note(0, 0.5, 48, staff=2),
        ]
        right, left = piano_events(notes)
        self.assertEqual(attacks(right), [(0, 60), (0, 64), (60, 62), (60, 65),
                                         (120, 60), (120, 64), (180, 62), (180, 65)])
        self.assertEqual(attacks(left), [(0, 48)])

    def test_unmatched_tremolo_keeps_attacks_and_single_tremolo_unchanged(self):
        notes = [
            Note(0, 1, 60, tremolo=1),
            Note(1, 1, 62, tremolo=3, tremolo_type='start'),
            Note(2, 1, 64, voice=2, tremolo=3, tremolo_type='stop'),
            Note(3, 1, 65, arts=['staccato']),
        ]
        events, = piano_events(notes)
        self.assertEqual(attacks(events), [(0, 60), (120, 60), (240, 60), (360, 60),
                                          (480, 62), (960, 64), (1440, 65)])
        self.assertIn((1704, 1, bytes([0x80, 65, 0])), events)

    def test_tremolo_follows_the_dynamic_curve_on_its_own_channel(self):
        notes = [Note(0, 2, 60, dyn_val=-60, dyn_end=0, tremolo=3, tremolo_type='start'),
                 Note(2, 2, 62, dyn_val=0, dyn_end=60, tremolo=3, tremolo_type='stop'),
                 Note(4, 1, 64, dyn_val=60, dyn_end=-60, trill=True)]
        events, = piano_events(notes, channel=5)
        strikes = [(tick, message[2]) for tick, rank, message in events if rank == 2]
        tremolo = [v for tick, v in strikes if tick < 1920]
        trill = [v for tick, v in strikes if tick >= 1920]
        self.assertEqual(tremolo, sorted(tremolo))
        self.assertGreater(tremolo[-1] - tremolo[0], 35)
        self.assertGreater(trill[0] - trill[-1], 20)
        self.assertTrue(all(message[0] & 0x0f == 5 for _, _, message in events))


if __name__ == '__main__':
    unittest.main()
