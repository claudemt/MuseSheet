import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from app.tools import normalize_layout
from app.tools.score_review import _mark_native_lyrics, _ms3_display_copy, _restore_native_lyrics


class NativeLyricEngravingTest(unittest.TestCase):
    def test_only_displayed_lyrics_are_marked_after_sharing_underlay(self):
        above = ('<lyric number="1" placement="above" color="#80306090">'
                 '<syllabic>begin</syllabic><text font-style="italic">sing</text>'
                 '<extend type="start"/></lyric>')
        stop = '<lyric number="1" print-object="no"><extend type="stop"/></lyric>'
        below = ('<lyric number="2"><syllabic>single</syllabic><text>answer</text></lyric>'
                 '<lyric number="3" placement="above" print-object="no"><text>hidden</text></lyric>')

        def note(duration, voice, lyrics):
            return ('<note><pitch><step>C</step><octave>4</octave></pitch>'
                    f'<duration>{duration}</duration><voice>{voice}</voice>'
                    f'<type>{"quarter" if duration == 4 else "half"}</type>{lyrics}</note>')

        source = ('<score-partwise><part-list><score-part id="P1"><part-name>Chorus</part-name>'
                  '</score-part></part-list><part id="P1"><measure number="1">'
                  '<attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type>'
                  '</time><clef><sign>G</sign><line>2</line></clef></attributes>'
                  f'{note(4, 1, above)}{note(4, 1, stop)}{note(8, 1, below)}'
                  '<backup><duration>16</duration></backup>'
                  f'{note(4, 2, above)}{note(4, 2, "")}{note(8, 2, "")}'
                  '</measure></part></score-partwise>').encode('utf-8')
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, {'app.tools.normalize_layout': normalize_layout}):
            authority = Path(folder) / 'authority.musicxml'
            display = Path(folder) / 'display.musicxml'
            authority.write_bytes(source)
            _ms3_display_copy(authority, display)
            written = ET.parse(display).getroot()
            markers = _mark_native_lyrics(written)
            self.assertEqual(authority.read_bytes(), source)

        self.assertEqual(len(markers), 1)
        marker, placement = next(iter(markers.items()))
        self.assertEqual(placement, (True, Fraction(1, 4)))
        self.assertEqual(len(written.findall('.//lyric[@placement="above"]')), 1)
        self.assertEqual(written.find('.//lyric[@placement="above"]').get('color'), '#80306090')
        self.assertEqual(written.findtext('.//lyric[@placement="above"]/text'), 'sing' + marker)
        self.assertEqual(written.findtext('.//lyric[@number="2"]/text'), 'answer')
        self.assertIsNone(written.find('.//lyric[@number="3"]'))

        native = ET.fromstring('<Score><Lyrics><syllabic>begin</syllabic><ticks>1920</ticks>'
                               f'<ticks_f>1/1</ticks_f><text><i>sing{marker}</i></text></Lyrics>'
                               '<Lyrics><no>1</no><text>answer</text></Lyrics></Score>')
        lyric, ordinary = native.findall('Lyrics')
        _restore_native_lyrics(native, markers)
        self.assertEqual(lyric.findtext('placement'), 'above')
        self.assertEqual(lyric.findtext('syllabic'), 'begin')
        self.assertEqual(lyric.findtext('text/i'), 'sing')
        self.assertEqual(lyric.findtext('ticks'), '480')
        self.assertEqual(lyric.findtext('ticks_f'), '1/4')
        self.assertEqual(ordinary.findtext('no'), '1')
        self.assertIsNone(ordinary.find('placement'))


if __name__ == '__main__':
    unittest.main()
