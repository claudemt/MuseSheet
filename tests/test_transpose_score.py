import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from app.editor.audit import inspect_audit
from app.editor.core import apply
from app.server import Draft, Song
from app.tools.check_compat import range_audit
from app.tools.score_review import cmd_transpose


SCORE = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
 <part-list>
  <score-part id="P1"><part-name>Soprano</part-name></score-part>
  <score-part id="P2"><part-name>Piano</part-name></score-part>
 </part-list>
 <part id="P1">
  <measure number="1">
   <attributes><divisions>4</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
   <direction placement="below"><direction-type><dynamics><mf/></dynamics></direction-type><voice>1</voice><staff>1</staff></direction>
   <note><grace/><pitch><step>D</step><octave>5</octave></pitch><voice>1</voice><type>16th</type><staff>1</staff></note>
   <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><tie type="start"/><voice>1</voice><type>quarter</type><staff>1</staff><notations><tied type="start"/></notations><lyric number="1"><text>la</text></lyric></note>
   <note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
   <note><chord/><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
   <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><tie type="stop"/><voice>1</voice><type>quarter</type><staff>1</staff><notations><tied type="stop"/></notations></note>
   <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff><accidental>sharp</accidental></note>
   <note><rest/><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
  </measure>
  <measure number="2">
   <note><pitch><step>G</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
  </measure>
 </part>
 <part id="P2">
  <measure number="1">
   <attributes><divisions>4</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
   <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><staff>1</staff></note>
   <note><chord/><pitch><step>E</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><staff>1</staff></note>
   <note><pitch><step>G</step><octave>2</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><staff>1</staff></note>
  </measure>
  <measure number="2">
   <note><rest measure="yes"/><duration>16</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
  </measure>
 </part>
</score-partwise>"""

SCALE_FSHARP = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
 <part-list><score-part id="P1"><part-name>Voice</part-name></score-part></part-list>
 <part id="P1"><measure number="1">
  <attributes><divisions>4</divisions><key><fifths>6</fifths></key><time><beats>7</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
  <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
  <note><pitch><step>G</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
  <note><pitch><step>A</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
  <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
  <note><pitch><step>C</step><alter>1</alter><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
  <note><pitch><step>D</step><alter>1</alter><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
  <note><pitch><step>E</step><alter>1</alter><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
 </measure></part>
</score-partwise>"""


def pitches(xml):
    root = ET.fromstring(xml)
    return [(n.findtext("pitch/step"), n.findtext("pitch/alter"), n.findtext("pitch/octave"),
             n.findtext("accidental")) for n in root.findall(".//note") if n.find("pitch") is not None]


def keys(xml):
    return [int(k.findtext("fifths")) for k in ET.fromstring(xml).findall(".//key")]


class TransposeScoreTests(unittest.TestCase):
    def test_whole_score_transpose_keeps_chords_ties_grace_lyrics_dynamics_and_rhythm(self):
        out = apply(SCORE, {"type": "transpose_score", "delta": 2})
        root = ET.fromstring(out)
        self.assertEqual(keys(out), [2, 2])
        notes = root.findall(".//note")
        grace = notes[0]
        self.assertIsNotNone(grace.find("grace"))
        self.assertEqual((grace.findtext("pitch/step"), grace.findtext("pitch/alter"), grace.findtext("pitch/octave")),
                         ("E", None, "5"))
        tied = notes[1]
        self.assertEqual(tied.find("tie").get("type"), "start")
        self.assertEqual((tied.findtext("pitch/step"), tied.findtext("pitch/alter"), tied.findtext("pitch/octave")),
                         ("D", None, "5"))
        self.assertEqual(tied.findtext("lyric/text"), "la")
        self.assertEqual(tied.findtext("duration"), "4")
        self.assertEqual((notes[2].findtext("pitch/step"), notes[2].findtext("pitch/octave")), ("F", "4"))
        self.assertEqual(notes[2].findtext("pitch/alter"), "1")
        self.assertEqual((notes[3].findtext("pitch/step"), notes[3].findtext("pitch/octave")), ("A", "4"))
        stop = notes[4]
        self.assertEqual(stop.find("tie").get("type"), "stop")
        self.assertEqual((stop.findtext("pitch/step"), stop.findtext("pitch/alter"), stop.findtext("pitch/octave")),
                         ("D", None, "5"))
        self.assertEqual((notes[5].findtext("pitch/step"), notes[5].findtext("pitch/alter"), notes[5].findtext("accidental")),
                         ("G", "1", "sharp"))
        self.assertIsNotNone(root.find(".//dynamics/mf"))
        self.assertEqual(root.find(".//note/rest/..").findtext("duration"), "4")
        piano = root.find("part[@id='P2']")
        self.assertEqual([(n.findtext("pitch/step"), n.findtext("pitch/alter"), n.findtext("pitch/octave"))
                          for n in piano.findall(".//note") if n.find("pitch") is not None],
                         [("D", None, "3"), ("F", "1", "3"), ("A", None, "2")])
        self.assertEqual(len(root.findall(".//note")), len(ET.fromstring(SCORE).findall(".//note")))

    def test_key_spelling_avoids_double_accidentals_and_replaces_stale_accidentals(self):
        out = apply(SCORE, {"type": "transpose_score", "delta": 1})
        self.assertEqual(keys(out), [-5, -5])
        root = ET.fromstring(out)
        self.assertEqual((root.findtext(".//note[2]/pitch/step"), root.findtext(".//note[2]/pitch/alter"),
                          root.findtext(".//note[2]/accidental")), ("D", "-1", None))
        self.assertEqual((root.findtext(".//note[6]/pitch/step"), root.findtext(".//note[6]/pitch/alter"),
                          root.findtext(".//note[6]/accidental")), ("G", None, "natural"))
        sharp_key = apply(SCALE_FSHARP, {"type": "transpose_score", "delta": 2})
        self.assertEqual(keys(sharp_key), [-4])
        self.assertEqual(pitches(sharp_key)[:7],
                         [("A", "-1", "4", None), ("B", "-1", "4", None), ("C", None, "5", None),
                          ("D", "-1", "5", None), ("E", "-1", "5", None), ("F", None, "5", None),
                          ("G", None, "5", None)])

    def test_optional_target_key_resolves_enharmonic_spelling(self):
        sharp = apply(SCORE, {"type": "transpose_score", "delta": 6, "fifths": 6})
        flat = apply(SCORE, {"type": "transpose_score", "delta": 6, "fifths": -6})
        self.assertEqual(keys(sharp), [6, 6])
        self.assertEqual(keys(flat), [-6, -6])
        self.assertEqual((pitches(sharp)[1][0], pitches(sharp)[1][1]), ("F", "1"))
        self.assertEqual((pitches(flat)[1][0], pitches(flat)[1][1]), ("G", "-1"))

    def test_octave_transpose_keeps_key_and_grace_and_tie_chain(self):
        out = apply(SCORE, {"type": "transpose_score", "delta": 12})
        self.assertEqual(keys(out), [0, 0])
        self.assertEqual([(p[0], p[2]) for p in pitches(out)[:7]],
                         [("D", "6"), ("C", "6"), ("E", "5"), ("G", "5"), ("C", "6"), ("F", "5"), ("G", "5")])

    def test_invalid_delta_batch_and_midi_range_are_rejected_atomically(self):
        for command in ({"type": "transpose_score", "delta": 0},
                        {"type": "transpose_score", "delta": "x"},
                        {"type": "transpose_score", "delta": 1, "fifths": 6}):
            with self.assertRaises(ValueError):
                apply(SCORE, command)
        with self.assertRaisesRegex(ValueError, "独立编辑"):
            apply(SCORE, {"type": "batch", "commands": [
                {"type": "pitch", "id": "0:0:2", "delta": 1},
                {"type": "transpose_score", "delta": 2},
            ]})
        high = SCORE.replace(b'<pitch><step>G</step><octave>4</octave></pitch><duration>16</duration>',
                             b'<pitch><step>G</step><octave>9</octave></pitch><duration>16</duration>')
        with self.assertRaisesRegex(ValueError, "MIDI"):
            apply(high, {"type": "transpose_score", "delta": 1})

    def test_key_on_note_free_measure_is_persisted(self):
        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Voice</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>4</divisions><key><fifths>-1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>16</duration><voice>1</voice></note></measure></part></score-partwise>"""
        out = apply(xml, {"type": "transpose_score", "delta": 2})
        self.assertEqual(keys(out), [1])
        self.assertEqual(ET.fromstring(out).findtext(".//key/fifths"), "1")

    def test_undo_redo_and_single_atomic_edit(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            directory = root / "content" / "Song"
            directory.mkdir(parents=True)
            (directory / "Song.musicxml").write_bytes(SCORE)
            work = root / "build" / "wash" / "Song"
            work.mkdir(parents=True)
            draft = Draft(Song("Song", directory.resolve(), work.resolve()))
            opened = draft.open()
            result = draft.action("apply", {"version": opened["version"],
                                            "command": {"type": "transpose_score", "delta": 2}})
            self.assertTrue(result["can_undo"])
            transposed = draft.bytes()
            self.assertNotEqual(transposed, SCORE)
            undone = draft.action("undo", {"version": result["version"]})
            self.assertTrue(undone["can_redo"])
            self.assertEqual(draft.bytes(), SCORE)
            redone = draft.action("redo", {"version": undone["version"]})
            self.assertEqual(draft.bytes(), transposed)
            self.assertEqual(redone["version"], result["version"] + 2)

    def test_vocal_range_warning_and_cli_transpose(self):
        self.assertEqual(keys(apply(SCALE_FSHARP, {"type": "transpose_score", "delta": 1})), [1])
        high = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Soprano</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>4</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
</measure><measure number="2"><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note></measure>
</part></score-partwise>"""
        moved = apply(high, {"type": "transpose_score", "delta": 12})
        codes = {issue["kind"] for issue in range_audit(ET.fromstring(moved))}
        self.assertIn("part_octave_suspect", codes)
        audit_codes = {issue["code"] for issue in inspect_audit(moved)["issues"]}
        self.assertIn("part_octave_suspect", audit_codes)
        with TemporaryDirectory() as folder:
            source = Path(folder) / "in.musicxml"
            target = Path(folder) / "out.musicxml"
            source.write_bytes(SCORE)
            self.assertEqual(cmd_transpose(str(source), 2, str(target)), 0)
            self.assertEqual(keys(target.read_bytes()), [2, 2])
            self.assertEqual(source.read_bytes(), SCORE)


if __name__ == "__main__":
    unittest.main()