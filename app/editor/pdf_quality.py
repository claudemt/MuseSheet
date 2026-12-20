from __future__ import annotations

import re
from pathlib import Path


A4_POINTS = (210 * 72 / 25.4, 297 * 72 / 25.4)
PAGE_NUMBER = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")
ENGRAVING_WARNINGS = {"short_engraved_wedge"}


def _collapse(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def _curve_points(start, c1, c2, end, steps=16):
    points = []
    for step in range(1, steps + 1):
        t = step / steps
        u = 1 - t
        x = u ** 3 * start[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t ** 3 * end[0]
        y = u ** 3 * start[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t ** 3 * end[1]
        points.append((x, y))
    return points


def _drawing_bounds(page, width: float, height: float):
    left, top, right, bottom = width, height, 0.0, 0.0
    for drawing in page.get_drawings():
        rect = drawing["rect"]
        fill = drawing.get("fill")
        if (fill == (1.0, 1.0, 1.0) and rect.x0 <= 0 and rect.y0 <= 0
                and rect.x1 >= width - 0.5 and rect.y1 >= height - 0.5):
            continue
        start = None
        points = []
        for item in drawing.get("items", []):
            op = item[0]
            if op == "re":
                box = item[1]
                points.extend(((box.x0, box.y0), (box.x1, box.y1)))
                start = None
            elif op == "qu":
                quad = item[1]
                points.extend((quad.ul, quad.ur, quad.ll, quad.lr))
                start = None
            elif op == "l":
                p1, p2 = item[1], item[2]
                points.extend((p1, p2))
                start = p2
            elif op == "c":
                p1, p2, _, p4 = item[1], item[2], item[3], item[4]
                anchor = start if start is not None else p1
                points.extend(_curve_points(anchor, p1, p2, p4))
                start = p4
        if not points:
            points = ((rect.x0, rect.y0), (rect.x1, rect.y1))
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        left = min(left, *xs)
        top = min(top, *ys)
        right = max(right, *xs)
        bottom = max(bottom, *ys)
    return left, top, right, bottom


def _text_bounds(page, width: float, height: float):
    left, top, right, bottom = width, height, 0.0, 0.0
    data = page.get_text("dict")
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if not span.get("text", "").strip():
                    continue
                x0, y0, x1, y1 = span["bbox"]
                left = min(left, x0)
                top = min(top, y0)
                right = max(right, x1)
                bottom = max(bottom, y1)
    return left, top, right, bottom


def audit_pdf(path, expected_title=None, engraving_findings=None, expected_pages=None):
    import pymupdf

    path = Path(path)
    errors = []
    warnings = []
    checks = {}
    if not path.is_file():
        return {"ok": False, "pages": 0, "errors": [f"missing_pdf:{path}"], "warnings": [],
                "checks": {}, "fonts": [], "margins_mm": {}}
    with pymupdf.open(path) as pdf:
        pages = pdf.page_count
        if pages <= 0:
            errors.append("empty_pdf")
        if expected_pages is not None and pages != expected_pages:
            errors.append(f"page_count_mismatch:{pages}!={expected_pages}")
        fonts = {}
        image_pages = []
        missing_glyph_pages = []
        outside_pages = []
        margin_mm = []
        page_number_pages = []
        bar_number_pages = []
        title_found = False
        vector_drawings = 0
        target_title = _collapse(expected_title)
        for index, page in enumerate(pdf):
            width, height = page.rect.width, page.rect.height
            if abs(width - A4_POINTS[0]) > 1.0 or abs(height - A4_POINTS[1]) > 1.0:
                errors.append(f"page_size:{index + 1}:{width:.1f}x{height:.1f}")
            page_fonts = page.get_fonts(full=True)
            for font in page_fonts:
                fonts[font[0]] = font
            if not page_fonts:
                errors.append(f"no_fonts:{index + 1}")
            if page.get_images(full=True):
                image_pages.append(index + 1)
            text = page.get_text()
            if "\ufffd" in text or "□" in text:
                missing_glyph_pages.append(index + 1)
            for trace in page.get_texttrace():
                for char in trace["chars"]:
                    if char[1] == 0 and char[0] not in (0, 32, 9, 10, 13):
                        missing_glyph_pages.append(index + 1)
                        break
            drawings = page.get_drawings()
            vector_drawings += len(drawings)
            if not drawings and not text.strip():
                errors.append(f"blank_page:{index + 1}")
            dl, dt, dr, db = _drawing_bounds(page, width, height)
            tl, tt, tr, tb = _text_bounds(page, width, height)
            left = min(dl, tl)
            top = min(dt, tt)
            right = max(dr, tr)
            bottom = max(db, tb)
            if left < -0.5 or top < -0.5 or right > width + 0.5 or bottom > height + 0.5:
                outside_pages.append(index + 1)
            margins = (left, top, width - right, height - bottom)
            margin_mm.append([round(value * 25.4 / 72, 2) for value in margins])
            if any(value < 2.0 for value in margins):
                errors.append(f"margin_too_small:{index + 1}:{[round(v * 25.4 / 72, 1) for v in margins]}")
            if index == 0 and target_title and target_title in _collapse(text):
                title_found = True
            footer = [block for block in page.get_text("blocks")
                      if block[4].strip() and block[3] > height - 32]
            if any(PAGE_NUMBER.match(block[4]) for block in footer):
                page_number_pages.append(index + 1)
            tokens = [token.strip() for token in text.splitlines() if token.strip()]
            if any(re.fullmatch(r"\d{1,4}", token) for token in tokens):
                bar_number_pages.append(index + 1)
        embedded = []
        for _, ext, font_type, basefont, name, _, _ in fonts.values():
            if font_type == "Type3":
                continue
            ok = ext not in ("", "n/a") and bool(basefont)
            embedded.append({"name": basefont or name, "type": font_type, "ext": ext, "embedded": ok})
            if not ok:
                errors.append(f"font_not_embedded:{basefont or name}")
        if image_pages:
            errors.append(f"raster_images:{sorted(set(image_pages))}")
        if missing_glyph_pages:
            errors.append(f"missing_glyphs:{sorted(set(missing_glyph_pages))}")
        if outside_pages:
            errors.append(f"ink_outside_page:{sorted(set(outside_pages))}")
        if target_title and not title_found:
            errors.append("title_not_found_on_first_page")
        if len(page_number_pages) != pages:
            missing_pages = [index + 1 for index in range(pages) if index + 1 not in page_number_pages]
            errors.append(f"page_numbers_missing:{missing_pages}")
        if len(bar_number_pages) != pages:
            missing_pages = [index + 1 for index in range(pages) if index + 1 not in bar_number_pages]
            warnings.append(f"bar_numbers_not_detected:{missing_pages}")
        blocking_findings = []
        warning_findings = []
        for finding in engraving_findings or []:
            kind = finding.get("kind", "engraving") if isinstance(finding, dict) else str(finding)
            if kind in ENGRAVING_WARNINGS:
                warning_findings.append(kind)
            else:
                blocking_findings.append(kind)
                errors.append(f"engraving_finding:{kind}")
        if warning_findings:
            counts = {kind: warning_findings.count(kind) for kind in dict.fromkeys(warning_findings)}
            warnings.append("engraving_warnings:" + ",".join(f"{kind}:{count}" for kind, count in counts.items()))
        checks = {
            "page_size_a4": not any(item.startswith("page_size") for item in errors),
            "fonts_embedded": all(item["embedded"] for item in embedded),
            "vector_only": not image_pages,
            "no_missing_glyphs": not missing_glyph_pages,
            "ink_within_page": not outside_pages,
            "title_on_first_page": bool(title_found) if target_title else True,
            "page_numbers": len(page_number_pages) == pages,
            "bar_numbers": len(bar_number_pages) == pages,
            "engraving_findings": not blocking_findings,
        }
        return {
            "ok": not errors,
            "pages": pages,
            "errors": errors,
            "warnings": warnings,
            "checks": checks,
            "fonts": embedded,
            "vector_drawings": vector_drawings,
            "margins_mm": margin_mm,
            "metadata": pdf.metadata or {},
        }