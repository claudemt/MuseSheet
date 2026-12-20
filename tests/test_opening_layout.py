from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf

from app.tools.score_review import _align_opening_expression


class OpeningLayoutTests(unittest.TestCase):
    def _place_header(self, *, expression="", composer="", printed_tempo=True):
        work = Path(__file__).resolve().parents[1] / "runtime" / "editor" / "qa"
        work.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=work) as directory:
            path = Path(directory) / "opening.pdf"
            with pymupdf.open() as document:
                page = document.new_page()
                if printed_tempo:
                    page.insert_text((64, 100), "= 96", fontname="tiro")
                page.draw_line((42, 128), (552, 128))
                if expression:
                    page.insert_text((88, 120), expression, fontname="china-s")
                if composer:
                    page.insert_text((435, 72), composer, fontname="china-s")
                document.save(path)
            proof = _align_opening_expression(str(path), expression, "96.0", composer)
            with pymupdf.open(path) as document:
                flags = pymupdf.TEXTFLAGS_DICT | pymupdf.TEXT_INHIBIT_SPACES
                spans = [span for block in document[0].get_text('dict', flags=flags)['blocks']
                         for line in block.get('lines', []) for span in line['spans']]
        return proof, spans

    def test_opening_word_follows_tempo_and_author_aligns_to_right(self):
        proof, spans = self._place_header(expression="滑稽地", composer="示例作曲者")
        by_text = {span["text"].strip(): span for span in spans}
        tempo = by_text["= 96"]
        word = by_text["滑稽地"]
        author = by_text["示例作曲者"]
        self.assertAlmostEqual(word["origin"][1], tempo["origin"][1], places=3)
        self.assertAlmostEqual(word["origin"][0] - tempo["bbox"][2], 6, places=3)
        self.assertAlmostEqual(author["origin"][1], tempo["origin"][1], places=3)
        self.assertAlmostEqual(author["bbox"][2], 552, places=3)
        self.assertEqual(proof["composer_right"], 552)
        self.assertEqual(sum(span["text"] == "示例作曲者" for span in spans), 1)

    def test_opening_without_composer_has_no_added_credit(self):
        proof, spans = self._place_header(expression="滑稽地")
        self.assertIsNone(proof["composer_right"])
        self.assertEqual([span["text"] for span in spans], ["= 96", "滑稽地"])

    def test_composer_without_expression_still_aligns_when_tempo_is_printed(self):
        proof, spans = self._place_header(composer="示例作曲者")
        self.assertIsNone(proof["expression_left"])
        author, = [span for span in spans if span["text"] == "示例作曲者"]
        self.assertAlmostEqual(author["origin"][1], 100, places=3)
        self.assertAlmostEqual(author["bbox"][2], 552, places=3)

    def test_without_printed_tempo_keeps_native_author(self):
        proof, spans = self._place_header(composer="示例作曲者", printed_tempo=False)
        self.assertIsNone(proof)
        self.assertEqual(spans[0]["origin"], (435, 72))


if __name__ == "__main__":
    unittest.main()
