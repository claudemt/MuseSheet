from xml.etree import ElementTree as ET
import unittest

from app.editor.core import render_window
from app.tools.check_compat import notation_audit


class ScorePageTests(unittest.TestCase):
    def test_open_trill_and_pedal_are_reported_separately(self):
        root = ET.fromstring("""<score-partwise><part id="P1"><measure number="41">
            <attributes><divisions>1</divisions></attributes>
            <direction><direction-type><pedal type="start" line="yes"/></direction-type><staff>2</staff></direction>
            <note><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration>
            <notations><ornaments><trill-mark/><wavy-line type="start"/></ornaments></notations></note>
            </measure></part></score-partwise>""")
        issues = [i for i in notation_audit(root) if i["kind"] == "notation_endpoints"]
        self.assertEqual({i["symbol"] for i in issues}, {"pedal", "ornaments/wavy-line"})
        self.assertTrue(all(i["starts"] == ["41"] for i in issues))

    def test_pedal_continues_without_another_attack(self):
        source = b"""<score-partwise><part-list><score-part id="P1"><part-name>Piano</part-name>
          </score-part></part-list><part id="P1"><measure number="1">
          <attributes><divisions>4</divisions><staves>2</staves></attributes>
          <direction><direction-type><pedal line="yes" type="start" sign="yes"/></direction-type>
          <offset>4</offset><staff>2</staff></direction></measure>
          <measure number="2"><direction><direction-type><pedal line="yes" type="change"/></direction-type>
          <staff>2</staff></direction></measure>
          <measure number="3"><direction><direction-type><pedal line="yes" type="stop"/></direction-type>
          <offset>8</offset><staff>2</staff></direction></measure><measure number="4"/></part></score-partwise>"""
        first = ET.fromstring(render_window(source, 0, 1)).find(".//direction")
        self.assertNotIn("data-pedal-resumed", first.attrib)
        direction = ET.fromstring(render_window(source, 2, 1)).find(".//direction")
        self.assertEqual(direction.get("data-pedal-resumed"), "true")
        self.assertEqual(direction.findtext("staff"), "2")
        self.assertIsNone(direction.find("offset"))
        self.assertIsNone(ET.fromstring(render_window(source, 3, 1)).find(".//pedal"))
