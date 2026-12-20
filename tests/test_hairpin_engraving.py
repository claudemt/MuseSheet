import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

import pymupdf

from app.score2audio.score import load
from app.tools import wedge_unify
from app.tools.score_review import (_dynamic_text_value, _file_sha256, _inject_style,
                                    _ms3_unshift_ottava_voices, _pdf_proof, _share_chord_articulations)
from app.tools.wedge_unify import (encode_hairpin_cursors, insert_native_hairpins, native_hairpin_spans,
                              native_hairpin_stats, planned_hairpin_spans)


def direction(kind, offset="", placement="above"):
    return (f'<direction placement="{placement}"><direction-type><wedge type="{kind}" '
            f'number="1"/></direction-type>{offset}</direction>')


def note(duration, note_type="quarter"):
    return (f"<note><pitch><step>C</step><octave>4</octave></pitch>"
            f"<duration>{duration}</duration><type>{note_type}</type></note>")


def new_score(*bars):
    metadata = ('<part-list><score-part id="P1"><part-name>Soprano</part-name></score-part>'
                '</part-list><part id="P1">')
    attributes = '<attributes><divisions>256</divisions></attributes>'
    measures = [f'<measure number="{index}">{attributes if index == 1 else ""}{body}</measure>'
                for index, body in enumerate(bars, 1)]
    return ET.fromstring(f'<score-partwise>{metadata}{"".join(measures)}</part></score-partwise>')


class HairpinEngravingTest(unittest.TestCase):
    def test_display_shares_identical_marks_within_a_chord_and_staff(self):
        def head(staff, articulations, chord=False):
            return (f'<note>{"<chord/>" if chord else ""}<staff>{staff}</staff>'
                    f'<notations><articulations>{articulations}</articulations></notations></note>')

        ordinary = '<accent/><staccato/>'
        measure = new_score(head(1, ordinary)
                            + head(1, ordinary + '<tenuto/><accent placement="above"/>', chord=True)
                            + head(2, ordinary, chord=True)
                            + head(1, ordinary)).find('part/measure')
        self.assertEqual(_share_chord_articulations(measure), 2)
        self.assertEqual([[m.tag for m in n.findall('notations/articulations/*')] for n in measure.findall('note')],
                         [['accent', 'staccato'], ['tenuto', 'accent'], ['accent', 'staccato'], ['accent', 'staccato']])

    def test_native_ottava_compensation_obeys_voice_staff_and_endpoint(self):
        def pitched(voice, staff):
            return (f'<note><pitch><step>B</step><octave>3</octave></pitch><duration>256</duration>'
                    f'<voice>{voice}</voice><type>quarter</type><staff>{staff}</staff></note>')

        def octave_line(kind, offset):
            return (f'<direction><direction-type><octave-shift type="{kind}" number="1" size="8"/>'
                    f'</direction-type><offset>{offset}</offset><voice>1</voice><staff>1</staff></direction>')

        backup = '<backup><duration>768</duration></backup>'
        voices = pitched(1,1) * 3 + backup + pitched(2,1) * 3 + backup + pitched(2,2) * 3
        root = new_score(octave_line('down',256) + voices, octave_line('stop',256) + voices)
        self.assertEqual(_ms3_unshift_ottava_voices(root, [('P1',1,1,1,2)]), 3)
        result = [[n.findtext('pitch/octave') for n in measure.findall('note')]
                  for measure in root.findall('part/measure')]
        self.assertEqual(result, [list('333344333'),list('333433333')])

    def test_cursor_encoding_keeps_playback_and_supports_signed_offset(self):
        root = new_score(direction("crescendo") + note(256) * 3
                         + direction("stop", '<offset>-256</offset>') + note(256))
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp) / "original.musicxml"
            encoded = Path(tmp) / "encoded.musicxml"
            ET.ElementTree(root).write(original, encoding="UTF-8")
            moved, spans = encode_hairpin_cursors(root)
            self.assertEqual((moved, spans), (1, []))
            self.assertIsNone(root.find(".//offset"))
            self.assertEqual(root.findtext(".//backup/duration"), "256")
            self.assertEqual(root.findtext(".//forward/duration"), "256")
            ET.ElementTree(root).write(encoded, encoding="UTF-8")
            self.assertEqual(load(original), load(encoded))
            notes = load(encoded).parts["P1"].notes
            self.assertGreater(notes[1].dyn_val, notes[0].dyn_val)

    def test_explicit_visual_offset_remains_unchanged_in_authority(self):
        root = new_score(direction("crescendo") + note(256) * 3
                         + direction("stop", '<offset sound="no">-256</offset>') + note(256))
        source = ET.tostring(root)
        self.assertEqual(encode_hairpin_cursors(root), (0, []))
        self.assertEqual(ET.tostring(root), source)
        self.assertEqual(encode_hairpin_cursors(root, display=True), (1, []))

    def test_native_span_keeps_fractional_positions_across_bars(self):
        root = new_score(direction("crescendo", '<offset>128</offset>') + note(1024, "whole"),
                         direction("stop", '<offset>341</offset>') + note(1024, "whole"))
        moved, spans = encode_hairpin_cursors(root, display=True, native=True)
        self.assertEqual((moved, len(spans)), (0, 1))
        self.assertIsNone(root.find(".//wedge"))
        self.assertEqual((spans[0].start.position, spans[0].stop.position),
                         (Fraction(1, 2), Fraction(341, 256)))
        native_source = ('<museScore><Score><Staff id="1">'
                         '<Measure><voice/></Measure><Measure><voice/><voice/></Measure>'
                         '</Staff></Score></museScore>')
        with tempfile.TemporaryDirectory() as tmp:
            native = Path(tmp) / "score.mscx"
            native.write_text(native_source, encoding="UTF-8")
            self.assertTrue(insert_native_hairpins(native, spans, staff_count=1))
            patched = ET.parse(native).getroot()
            self.assertEqual(patched.findtext(".//next/location/measures"), "1")
            self.assertEqual(patched.findtext(".//next/location/voices"), "1")
            self.assertEqual(patched.findtext(".//next/location/fractions"), "213/1024")
            self.assertEqual(patched.findtext(".//prev/location/fractions"), "-213/1024")
            self.assertEqual([rest.findtext("visible") for rest in patched.findall(".//Rest")],
                             ["0", "0", "0", "0"])
            self.assertEqual(native_hairpin_spans(patched), planned_hairpin_spans(spans))
            patched.find(".//Rest/duration").text = "1/16"
            self.assertEqual(native_hairpin_stats(patched)["positive"], 1)
            self.assertNotEqual(native_hairpin_spans(patched), planned_hairpin_spans(spans))

    def test_native_bar_padding_does_not_move_hairpin(self):
        root = new_score(direction("crescendo") + direction("stop", "<offset>256</offset>")
                         + note(1024, "whole"))
        _, spans = encode_hairpin_cursors(root, display=True, native=True)
        head = '<museScore><Score><Staff id="1">'
        tail = '<voice/></Measure></Staff></Score></museScore>'
        with tempfile.TemporaryDirectory() as tmp:
            native = Path(tmp) / "score.mscx"
            native.write_text(head + '<Measure len="5/4">' + tail, encoding="UTF-8")
            self.assertTrue(insert_native_hairpins(native, spans, staff_count=1))
            patched = ET.parse(native).getroot()
            self.assertEqual(patched.findtext(".//next/location/fractions"), "1/4")
            self.assertEqual([rest.findtext("duration") for rest in patched.findall(".//Rest")],
                             ["1/4", "1/1"])
            unfit = head + '<Measure len="1/8">' + tail
            native.write_text(unfit, encoding="UTF-8")
            self.assertFalse(insert_native_hairpins(native, spans, staff_count=1))
            self.assertEqual(native.read_text(encoding="UTF-8"), unfit)

    def test_hide_empty_staves_uses_serialized_musescore_key_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            native = Path(tmp) / "score.mscx"
            native.write_text("<museScore><Score/></museScore>", encoding="UTF-8")
            for _ in range(2):
                _inject_style(native, {"hideEmptyStaves": 0}, hide_empty=True)
            style = ET.parse(native).getroot().find("Score/Style")
            self.assertEqual([e.text for e in style.findall("hideEmptyStaves")], ["1"])
            self.assertEqual(style.findtext("dontHidStavesInFirstSystm"), "0")

    def test_native_text_can_represent_fortissimo_as_symbols(self):
        text = ET.fromstring("<text>&lt;sym&gt;dynamicForte&lt;/sym&gt;"
                             "&lt;sym&gt;dynamicForte&lt;/sym&gt;</text>")
        self.assertEqual(_dynamic_text_value(text), "ff")

    def test_no_hairpin_proof_requires_native_dynamics(self):
        dynamics = "<direction><direction-type><dynamics><ff/></dynamics></direction-type></direction>"
        root = new_score(dynamics + note(1024, "whole"))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"app.tools.wedge_unify": wedge_unify}):
            xml = Path(tmp) / "source.musicxml"
            native = Path(tmp) / "native.mscx"
            pdf = Path(tmp) / "score.pdf"
            ET.ElementTree(root).write(xml, encoding="UTF-8")
            with pymupdf.open() as doc:
                doc.new_page()
                doc.save(pdf)
            args = (xml, _file_sha256(xml), pdf)
            unavailable = _pdf_proof(*args, None, [], hairpin_readback=False)
            self.assertFalse(unavailable["native_style_imported"])
            self.assertFalse(unavailable["dynamics_checked"])
            self.assertIsNone(unavailable["missing_dynamics"])
            self.assertFalse(unavailable["hairpin_endpoints_equivalent"])

            native.write_text("<museScore><Score><Style/><Dynamic><subtype>ff</subtype></Dynamic>"
                              "</Score></museScore>", encoding="UTF-8")
            proof = _pdf_proof(*args, native, [], hairpin_readback=False)
            self.assertTrue(proof["native_style_imported"])
            self.assertTrue(proof["dynamics_checked"])
            self.assertFalse(proof["hairpin_readback"])
            self.assertTrue(proof["hairpin_endpoints_equivalent"])
            self.assertEqual(proof["missing_dynamics"], {})
            self.assertEqual(proof["native_dynamics"], {"ff": 1})


if __name__ == "__main__":
    unittest.main()
