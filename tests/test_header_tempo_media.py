from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

from app.editor.core import apply, inspect
from app.editor.video import HEIGHT, WIDTH, _render_page_png


SCORE = b'''<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <work><work-title>Old</work-title></work>
  <movement-title>Old
Old Subtitle</movement-title>
  <identification>
    <creator type="composer">Composer A</creator>
    <creator type="lyricist">Lyricist B</creator>
  </identification>
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <direction><direction-type><words>Andante</words><metronome><beat-unit>quarter</beat-unit><per-minute>90</per-minute></metronome></direction-type><sound tempo="90"/></direction>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
  </measure></part>
</score-partwise>'''


class HeaderAndTempoTests(unittest.TestCase):
    def test_header_parses_subtitle_credits_and_multiline_editing(self):
        self.assertEqual(inspect(SCORE)['header'], {
            'title': 'Old', 'composer': 'Composer A', 'openingWords': '', 'openingBpm': '90',
            'subtitle': 'Old Subtitle', 'credits': ['Words: Lyricist B'],
        })
        command = {'type': 'metadata', 'title': 'New', 'subtitle': '副标题\n第二行',
                   'composer': '甲\n乙', 'credits': ['词：乙', '编配：丙']}
        updated = apply(SCORE, command)
        result = inspect(updated)['header']
        self.assertEqual(result['title'], 'New')
        self.assertEqual(result['subtitle'], '副标题\n第二行')
        self.assertEqual(result['composer'], '甲\n乙')
        self.assertEqual(result['credits'], ['词：乙'])
        self.assertEqual(apply(updated, command), updated)
        root = ET.fromstring(updated)
        self.assertEqual(root.findtext('movement-title'), '副标题\n第二行')
        self.assertEqual(root.findtext("identification/creator[@type='composer']"), '甲\n乙')
        cleared = apply(updated, {'type': 'metadata', 'subtitle': ''})
        self.assertNotIn('subtitle', inspect(cleared)['header'])
        self.assertNotIn(b'movement-title', cleared)

    def test_tempo_uses_printed_beat_unit_and_dotted_conversion(self):
        dotted = apply(SCORE, {'type': 'mark', 'mark': 'tempo', 'id': '0:0:0', 'at': '0',
                               'bpm': 120, 'beatUnit': 'quarter', 'dots': 1})
        root = ET.fromstring(dotted)
        metro = root.find('part/measure/direction/direction-type/metronome')
        self.assertEqual(metro.findtext('beat-unit'), 'quarter')
        self.assertEqual(len(metro.findall('beat-unit-dot')), 1)
        self.assertEqual(metro.findtext('per-minute'), '120')
        self.assertEqual(root.find('part/measure/direction/sound').get('tempo'), '180')
        event = inspect(dotted)['tempos'][0]
        self.assertEqual((event['perMinute'], event['beatUnit'], event['dots'], event['bpm']),
                         ('120', 'quarter', 1, 180))
        half = apply(dotted, {'type': 'mark', 'mark': 'tempo', 'id': '0:0:0', 'at': '0',
                              'bpm': 60, 'beatUnit': 'half', 'dots': 1})
        root = ET.fromstring(half)
        metro = root.find('part/measure/direction/direction-type/metronome')
        self.assertEqual((metro.findtext('beat-unit'), len(metro.findall('beat-unit-dot')),
                          metro.findtext('per-minute')), ('half', 1, '60'))
        self.assertEqual(root.find('part/measure/direction/sound').get('tempo'), '180')
        plain = apply(dotted, {'type': 'mark', 'mark': 'tempo', 'id': '0:0:0', 'at': '0',
                               'bpm': 84})
        root = ET.fromstring(plain)
        metro = root.find('part/measure/direction/direction-type/metronome')
        self.assertEqual((metro.findtext('beat-unit'), len(metro.findall('beat-unit-dot')),
                          metro.findtext('per-minute')), ('quarter', 1, '56'))
        self.assertEqual(root.find('part/measure/direction/sound').get('tempo'), '84')


class VideoFrameTests(unittest.TestCase):
    def test_video_page_is_exact_size_with_pure_white_letterbox(self):
        import pymupdf

        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / 'page.pdf'
            png = Path(folder) / 'page.png'
            document = pymupdf.open()
            page = document.new_page(width=300, height=500)
            page.draw_rect(pymupdf.Rect(120, 200, 180, 300), color=(0, 0, 0), fill=(0, 0, 0))
            document.save(pdf)
            document.close()
            with pymupdf.open(pdf) as opened:
                _render_page_png(opened[0], png)
            pixmap = pymupdf.Pixmap(str(png))
            self.assertEqual((pixmap.width, pixmap.height, pixmap.n), (WIDTH, HEIGHT, 3))
            def pixel(x, y):
                offset = y * pixmap.stride + x * pixmap.n
                return tuple(pixmap.samples[offset:offset + 3])
            for point in ((0, 0), (WIDTH - 1, 0), (0, HEIGHT - 1), (WIDTH - 1, HEIGHT - 1)):
                self.assertEqual(pixel(*point), (255, 255, 255))
            self.assertEqual(pixel(WIDTH // 2, HEIGHT // 2), (0, 0, 0))


if __name__ == '__main__':
    unittest.main()
