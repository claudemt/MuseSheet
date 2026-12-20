from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest

import pymupdf

from app.editor.pdf_quality import audit_pdf

FONT = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "times.ttf"


@unittest.skipUnless(FONT.is_file(), "需要可嵌入的 TrueType 字体")
class PdfQualityTests(unittest.TestCase):
    def _pdf(self, folder: str, *, embedded=True, page_number=True, image=False, outside=False):
        path = Path(folder) / "score.pdf"
        with pymupdf.open() as document:
            page = document.new_page(width=595.276, height=841.89)
            if embedded:
                kwargs = {"fontname": "F0", "fontfile": str(FONT)}
            else:
                kwargs = {"fontname": "helv"}
            page.insert_text((200, 100), "Test", **kwargs)
            page.draw_rect((50, 150, 500, 600))
            if page_number:
                page.insert_text((280, 810), "1 / 1", **kwargs)
            if image:
                pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 2, 2), False)
                pixmap.set_rect(pixmap.irect, (0, 0, 0))
                page.insert_image(pymupdf.Rect(100, 300, 120, 320), pixmap=pixmap)
            if outside:
                page.draw_line((-10, 10), (20, 20))
            document.set_metadata({"title": "Test"})
            document.save(path)
        return path

    def test_embedded_vector_pdf_with_page_number_passes(self):
        with TemporaryDirectory() as folder:
            report = audit_pdf(self._pdf(folder), expected_title="Test")
            self.assertTrue(report["ok"], report["errors"])
            self.assertTrue(report["checks"]["fonts_embedded"])
            self.assertTrue(report["checks"]["vector_only"])
            self.assertTrue(report["checks"]["page_numbers"])
            self.assertTrue(report["checks"]["ink_within_page"])

    def test_unembedded_font_raster_image_missing_footer_fail(self):
        with TemporaryDirectory() as folder:
            report = audit_pdf(self._pdf(folder, embedded=False, page_number=False, image=True),
                               expected_title="Wrong")
            self.assertFalse(report["ok"])
            joined = " ".join(report["errors"])
            self.assertIn("font_not_embedded", joined)
            self.assertIn("raster_images", joined)
            self.assertIn("page_numbers_missing", joined)
            self.assertIn("title_not_found_on_first_page", joined)

    def test_short_wedge_is_warning_not_error(self):
        with TemporaryDirectory() as folder:
            report = audit_pdf(self._pdf(folder), expected_title="Test",
                               engraving_findings=[{"kind": "short_engraved_wedge"}])
            self.assertTrue(report["ok"], report["errors"])
            self.assertIn("engraving_warnings:short_engraved_wedge:1", " ".join(report["warnings"]))

    def test_overflow_and_engraving_findings_fail(self):
        with TemporaryDirectory() as folder:
            path = self._pdf(folder, outside=True)
            report = audit_pdf(path, expected_title="Test",
                               engraving_findings=[{"kind": "text_collision"}])
            self.assertFalse(report["ok"])
            joined = " ".join(report["errors"])
            self.assertIn("ink_outside_page", joined)
            self.assertIn("engraving_finding:text_collision", joined)


if __name__ == "__main__":
    unittest.main()