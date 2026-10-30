"""Parser-only checks: unittest invocation does not load production app fixtures."""

import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from workbench.attachments.parsers import parse_file


class ParserChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def parse(self, name, content, **options):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return parse_file(target, name, {"_asset_dir": self.root / "assets", **options})

    def archive(self, entries):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries:
                archive.writestr(name, data)
        return stream.getvalue()

    def test_utf8_utf16_and_gb18030_preserve_text(self):
        original = "# 标题\n\n  原文与数字 123\n"
        for encoding in ("utf-8", "utf-16", "gb18030"):
            result = self.parse("source.md", original.encode(encoding))
            self.assertEqual(result["status"], "ready")
            self.assertEqual("".join(s["text"] for s in result["segments"]), original)
            self.assertEqual(result["segments"][0]["locator"]["line_start"], 1)

    def test_binary_disguised_as_text_is_not_silently_replaced(self):
        result = self.parse("source.txt", b"text\x00binary")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "text_encoding")

    def test_cli_uses_job_local_home_and_reports_no_network_attempts(self):
        source = self.root / "source.blob"
        source.write_text("explicit input only", encoding="utf-8")
        output = self.root / "job" / "representation.json"
        environment = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
        }
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        process = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "workbench.attachments.parser_cli",
                "--input",
                str(source),
                "--filename",
                "source.txt",
                "--output",
                str(output),
            ],
            env=environment,
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["segments"][0]["text"], "explicit input only")
        self.assertEqual(result["parser"]["network"]["blocked_attempts"], 0)
        self.assertTrue((output.parent / "runtime-home").is_dir())

    def test_zip_lists_before_reading_and_only_explicit_selection(self):
        archive = self.archive([("folder/public.txt", b"PUBLIC"), ("private.txt", b"PRIVATE")])
        result = self.parse("pack.zip", archive)
        self.assertEqual(result["status"], "needs_selection")
        self.assertNotIn("PUBLIC", json.dumps(result))
        result = self.parse("pack.zip", archive, zip_members=["folder/public.txt"])
        text = "".join(s["text"] for s in result["segments"])
        self.assertIn("PUBLIC", text)
        self.assertNotIn("PRIVATE", text)
        public = next(s for s in result["segments"] if s["text"] == "PUBLIC")
        self.assertEqual(public["locator"]["member"], "folder/public.txt")

    def test_zip_rejects_traversal_absolute_collision_and_bombs(self):
        for entries, code in (
            ([("../outside.txt", b"x")], "archive_path"),
            ([("/outside.txt", b"x")], "archive_path"),
            ([("C:/outside.txt", b"x")], "archive_path"),
            ([("a.txt", b"x"), ("A.txt", b"y")], "archive_duplicate"),
            ([("bomb.txt", b"x" * (2 * 1024 * 1024))], "archive_ratio"),
        ):
            result = self.parse("bad.zip", self.archive(entries))
            self.assertEqual(result["error"]["code"], code)

    def test_zip_rejects_symlink_and_missing_selection(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "../outside")
        self.assertEqual(
            self.parse("bad.zip", stream.getvalue())["error"]["code"], "archive_special_file"
        )
        result = self.parse(
            "pack.zip", self.archive([("one.txt", b"one")]), zip_members=["missing.txt"]
        )
        self.assertEqual(result["error"]["code"], "archive_selection")

    def test_legacy_doc_never_executes_unrestricted_converter(self):
        result = self.parse("legacy.doc", b"legacy")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["error"]["code"], "legacy_doc_converter_unavailable")

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow not installed")
    def test_image_missing_ocr_keeps_safe_preview(self):
        from PIL import Image

        stream = io.BytesIO()
        Image.new("RGB", (80, 40), "white").save(stream, "PNG")
        with patch(
            "workbench.attachments.parser_image.model_directory",
            return_value=self.root / "missing-models",
        ):
            result = self.parse("image.png", stream.getvalue())
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["coverage"]["text"], "unavailable")
        self.assertEqual(result["assets"][0]["mime"], "image/png")
        self.assertTrue((self.root / result["assets"][0]["path"]).is_file())

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow not installed")
    def test_transparent_png_black_content_remains_visible_in_preview_and_ocr(self):
        from PIL import Image

        for mode in ("RGBA", "LA", "P"):
            with self.subTest(mode=mode):
                if mode == "RGBA":
                    source = Image.new(mode, (8, 8), (0, 0, 0, 0))
                    source.putpixel((4, 4), (0, 0, 0, 255))
                elif mode == "LA":
                    source = Image.new(mode, (8, 8), (0, 0))
                    source.putpixel((4, 4), (0, 255))
                else:
                    source = Image.new(mode, (8, 8), 0)
                    source.putpalette([0] * 768)
                    source.info["transparency"] = 0
                    source.putpixel((4, 4), 1)
                stream = io.BytesIO()
                source.save(stream, "PNG")
                original = stream.getvalue()
                observed = []
                with patch(
                    "workbench.attachments.parser_image.ocr_image",
                    side_effect=lambda _ctx, image, _locator, observed=observed: observed.append(
                        (image.getpixel((0, 0)), image.getpixel((4, 4)))
                    ),
                ):
                    result = self.parse(f"transparent-{mode}.png", original, ocr=True)
                self.assertEqual(result["status"], "ready", result.get("error"))
                asset = result["assets"][0]
                with Image.open(self.root / asset["path"]) as preview:
                    self.assertEqual(preview.getpixel((0, 0)), (255, 255, 255))
                    self.assertEqual(preview.getpixel((4, 4)), (0, 0, 0))
                self.assertEqual(observed, [((255, 255, 255), (0, 0, 0))])
                self.assertEqual(asset["metadata"]["normalization"]["background"], "#FFFFFF")
                self.assertEqual((self.root / f"transparent-{mode}.png").read_bytes(), original)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow not installed")
    def test_large_photo_preview_budget_and_original_ocr_coordinate_space(self):
        from PIL import Image

        # A 24 MP noisy photograph compresses as JPG but expands beyond 20 MiB as PNG.
        noise = Image.effect_noise((6000, 4000), 90).convert("RGB")
        stream = io.BytesIO()
        noise.save(stream, "JPEG", quality=90)
        original = stream.getvalue()
        observed_sizes = []
        with patch(
            "workbench.attachments.parser_image.ocr_image",
            side_effect=lambda _ctx, image, _locator: observed_sizes.append(image.size),
        ):
            result = self.parse("large.jpg", original, ocr=True)
        self.assertEqual(result["status"], "ready", result.get("error"))
        asset = result["assets"][0]
        self.assertLessEqual(asset["size"], 10 * 1024 * 1024)
        self.assertEqual(asset["mime"], "image/jpeg")
        preview = asset["metadata"]["preview"]
        self.assertEqual((preview["source_width"], preview["source_height"]), (6000, 4000))
        self.assertLess(preview["scale_x"], 1)
        self.assertEqual(preview["scale_x"], preview["width"] / 6000)
        self.assertEqual((self.root / "large.jpg").read_bytes(), original)
        self.assertEqual(observed_sizes, [(6000, 4000)])
        self.assertIn("preview_downscaled", [w["code"] for w in result["warnings"]])

    @unittest.skipUnless(importlib.util.find_spec("docx"), "python-docx not installed")
    def test_docx_preserves_paragraph_table_and_image(self):
        from docx import Document
        from PIL import Image

        document = Document()
        document.add_heading("Heading", 1)
        document.add_paragraph("Original paragraph")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = "left", "right"
        bitmap = io.BytesIO()
        Image.new("RGB", (20, 20), "red").save(bitmap, "PNG")
        bitmap.seek(0)
        document.add_picture(bitmap)
        target = self.root / "sample.docx"
        document.save(target)
        result = parse_file(target, target.name, {"ocr": False, "_asset_dir": self.root / "assets"})
        self.assertEqual(result["status"], "ready", result.get("error"))
        self.assertIn("Original paragraph", json.dumps(result))
        self.assertEqual(len([s for s in result["segments"] if s["kind"] == "table_cell"]), 2)
        self.assertEqual(len(result["assets"]), 1)

    @unittest.skipUnless(importlib.util.find_spec("docx"), "python-docx not installed")
    def test_docx_nested_body_table_marks_partial_without_reordering(self):
        from docx import Document

        document = Document()
        document.add_paragraph("before table")
        cell = document.add_table(rows=1, cols=1).cell(0, 0)
        cell.text = "outer cell"
        cell.add_table(rows=1, cols=1).cell(0, 0).text = "unread nested cell"
        document.add_paragraph("after table")
        stream = io.BytesIO()
        document.save(stream)
        result = self.parse("nested.docx", stream.getvalue(), ocr=False)
        self.assertEqual(result["status"], "partial", result.get("error"))
        self.assertFalse(result["complete"])
        self.assertIn("docx_nested_table_not_read", [w["code"] for w in result["warnings"]])
        self.assertEqual(
            [segment["text"].strip() for segment in result["segments"]],
            ["before table", "outer cell", "after table"],
        )

    @unittest.skipUnless(importlib.util.find_spec("docx"), "python-docx not installed")
    def test_docx_header_footer_table_variants_mark_partial(self):
        from docx import Document
        from docx.shared import Inches

        for area in ("header", "footer"):
            for variant in ("", "first_page_", "even_page_"):
                with self.subTest(area=area, variant=variant):
                    document = Document()
                    document.add_paragraph("body stays available")
                    document.sections[0].different_first_page_header_footer = True
                    document.settings.odd_and_even_pages_header_footer = True
                    part = getattr(document.sections[0], variant + area)
                    part.add_table(rows=1, cols=1, width=Inches(3)).cell(
                        0, 0
                    ).text = "unread table canary"
                    stream = io.BytesIO()
                    document.save(stream)
                    result = self.parse("header-footer.docx", stream.getvalue(), ocr=False)
                    self.assertEqual(result["status"], "partial", result.get("error"))
                    self.assertFalse(result["complete"])
                    warnings = [
                        warning
                        for warning in result["warnings"]
                        if warning["code"] == "docx_header_footer_table_not_read"
                    ]
                    self.assertEqual(len(warnings), 1)
                    self.assertEqual(warnings[0]["locator"], {"area": area})
                    self.assertEqual(result["segments"][0]["text"], "body stays available")
                    self.assertNotIn(
                        "unread table canary", "\n".join(s["text"] for s in result["segments"])
                    )

    @unittest.skipUnless(importlib.util.find_spec("docx"), "python-docx not installed")
    def test_docx_simple_table_and_header_footer_paragraphs_stay_ready(self):
        from docx import Document

        document = Document()
        document.add_paragraph("body")
        document.add_table(rows=1, cols=1).cell(0, 0).text = "ordinary cell"
        document.sections[0].header.paragraphs[0].text = "ordinary header"
        document.sections[0].footer.paragraphs[0].text = "ordinary footer"
        stream = io.BytesIO()
        document.save(stream)
        result = self.parse("ordinary.docx", stream.getvalue(), ocr=False)
        self.assertEqual(result["status"], "ready", result.get("error"))
        self.assertTrue(result["complete"])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(
            [segment["text"] for segment in result["segments"]],
            ["body", "ordinary cell", "ordinary header", "ordinary footer"],
        )

    @unittest.skipUnless(importlib.util.find_spec("openpyxl"), "openpyxl not installed")
    def test_xlsx_cell_granularity_formula_format_merge_and_no_recalculation(self):
        import openpyxl

        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Data"
        sheet["A1"], sheet["B1"], sheet["C1"] = "SELECTED", "OUTSIDE", "=1+2"
        sheet["C1"].number_format = "0.00"
        sheet.merge_cells("A2:B2")
        sheet["A2"] = "merged"
        target = self.root / "sample.xlsx"
        book.save(target)
        cas = self.root / "source.blob"
        cas.write_bytes(target.read_bytes())
        result = parse_file(cas, target.name)
        self.assertEqual(result["status"], "ready", result.get("error"))
        cells = {s["locator"]["cell"]: s for s in result["segments"] if s["kind"] == "cell"}
        self.assertEqual(cells["A1"]["text"], "SELECTED")
        self.assertNotIn("OUTSIDE", cells["A1"]["text"])
        self.assertEqual(cells["C1"]["metadata"]["formula"], "=1+2")
        self.assertIsNone(cells["C1"]["metadata"]["cached_value"])
        self.assertEqual(cells["A2"]["metadata"]["merged_range"], "A2:B2")

    @unittest.skipUnless(importlib.util.find_spec("pptx"), "python-pptx not installed")
    def test_pptx_preserves_slide_text_table_chart_notes(self):
        from pptx import Presentation
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
        from pptx.util import Inches

        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[5])
        slide.shapes.title.text = "Slide title"
        table = slide.shapes.add_table(1, 2, Inches(1), Inches(1), Inches(4), Inches(1)).table
        table.cell(0, 0).text = "CELL"
        chart_data = CategoryChartData()
        chart_data.categories = ["A", "B"]
        chart_data.add_series("Series", (2, 3))
        slide.shapes.add_chart(
            XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(3), Inches(5), Inches(3), chart_data
        )
        slide.notes_slide.notes_text_frame.text = "Speaker notes"
        target = self.root / "sample.pptx"
        presentation.save(target)
        result = parse_file(target, target.name)
        self.assertEqual(result["status"], "ready", result.get("error"))
        self.assertEqual(result["page_count"], 1)
        self.assertTrue(all(s["locator"]["slide"] == 1 for s in result["segments"]))
        self.assertIn("Speaker notes", json.dumps(result))
        self.assertTrue(any(s["kind"] == "chart" for s in result["segments"]))


if __name__ == "__main__":
    unittest.main()
