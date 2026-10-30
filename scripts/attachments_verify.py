"""Create synthetic public-safe samples and exercise the actual file-only CLI."""

import argparse
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def native_pdf(path):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pages = []
    for number in (1, 2):
        page_id = len(objects) + 1
        content_id = page_id + 1
        pages.append(page_id)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        text = f"BT /F1 18 Tf 50 740 Td (ATTACHMENT PDF PAGE {number}) Tj ET\n"
        for row in range(4):
            y = 680 - row * 40
            text += f"50 {y} m 450 {y} l S\n"
        for x in (50, 250, 450):
            text += f"{x} 560 m {x} 680 l S\n"
        for row, values in enumerate((("Name", "Value"), ("Alpha", "123"), ("Beta", "456"))):
            for column, value in enumerate(values):
                text += f"BT /F1 14 Tf {60 + column * 200} {650 - row * 40} Td ({value}) Tj ET\n"
        data = text.encode()
        objects.append(f"<< /Length {len(data)} >>\nstream\n".encode() + data + b"endstream")
    objects[1] = (
        "<< /Type /Pages /Kids [" + " ".join(f"{page} 0 R" for page in pages) + "] /Count 2 >>"
    ).encode()
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    path.write_bytes(output)


def samples(directory):
    import openpyxl
    from docx import Document
    from PIL import Image, ImageDraw, ImageFont
    from pptx import Presentation
    from pptx.util import Inches

    directory.mkdir(parents=True, exist_ok=True)
    (directory / "sample.md").write_text(
        "# Synthetic sample\n\nOriginal text 123.\n", encoding="utf-8"
    )
    image = Image.new("RGB", (850, 180), "white")
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 44)
    ImageDraw.Draw(image).text((25, 50), "ATTACHMENT TEST 123", fill="black", font=font)
    image.save(directory / "sample.png")
    native_pdf(directory / "native.pdf")
    image.save(directory / "scan.pdf", "PDF", resolution=120.0)
    document = Document()
    document.add_heading("Synthetic heading", 1)
    document.add_paragraph("Word paragraph 123")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "A", "B"
    document.add_picture(str(directory / "sample.png"))
    document.save(directory / "sample.docx")
    workbook = openpyxl.Workbook()
    workbook.active["A1"], workbook.active["B1"] = "CELL", "=1+2"
    workbook.active.merge_cells("A2:B2")
    workbook.active["A2"] = "MERGED"
    workbook.save(directory / "sample.xlsx")
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "Synthetic slide 123"
    slide.shapes.add_picture(str(directory / "sample.png"), Inches(1), Inches(2), width=Inches(6))
    slide.notes_slide.notes_text_frame.text = "Synthetic notes"
    presentation.save(directory / "sample.pptx")
    with zipfile.ZipFile(directory / "sample.zip", "w") as archive:
        archive.write(directory / "sample.md", "selected/sample.md")
        archive.writestr("unselected.txt", "UNSELECTED BODY MUST NOT BE READ")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--skip-pdf", action="store_true")
    parser.add_argument("--pdf-only", action="store_true")
    args = parser.parse_args()
    directory = args.directory.resolve()
    samples(directory / "samples")
    results = []
    cases = [
        (name, {})
        for name in ("sample.md", "sample.png", "sample.docx", "sample.xlsx", "sample.pptx")
    ]
    cases += [("sample.zip", {}), ("sample.zip", {"zip_members": ["selected/sample.md"]})]
    if args.pdf_only:
        cases = []
    if not args.skip_pdf:
        cases += [("native.pdf", {}), ("scan.pdf", {})]
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "MAC_ATTACHMENT_MODEL_DIR"}
    }
    environment.update(PYTHONPATH=str(ROOT / "backend"), PYTHONUTF8="1")
    for index, (name, options) in enumerate(cases):
        target = directory / "runs" / str(index) / "representation.json"
        command = [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "workbench.attachments.parser_cli",
            "--input",
            str(directory / "samples" / name),
            "--filename",
            name,
            "--output",
            str(target),
            "--options-json",
            json.dumps(options),
        ]
        try:
            process = subprocess.run(
                command, env=environment, capture_output=True, timeout=240, check=False
            )
            # This script generates its own synthetic inputs; retain diagnostic logs for local QA.
            (target.parent / "parser-stderr.log").write_bytes(process.stderr)
            result = json.loads(target.read_text(encoding="utf-8"))
            entry = {
                "file": name,
                "options": options,
                "exit_code": process.returncode,
                "status": result["status"],
                "segments": len(result["segments"]),
                "assets": len(result["assets"]),
                "coverage": result["coverage"],
                "error": result.get("error"),
                "warnings": [w["code"] for w in result["warnings"]],
                "parser": result["parser"],
            }
            if name == "sample.png":
                entry["recognized_test_marker"] = any(
                    "123" in node["text"] for node in result["segments"]
                )
            if name == "native.pdf":
                entry["table_nodes"] = sum(node["kind"] == "table" for node in result["segments"])
                entry["page_markers"] = [
                    any(f"PAGE {page}" in node["text"] for node in result["segments"])
                    for page in (1, 2)
                ]
            if name == "scan.pdf":
                entry["recognized_test_marker"] = any(
                    "123" in node["text"] for node in result["segments"]
                )
        except Exception as exc:
            entry = {
                "file": name,
                "status": "verification_failed",
                "error_type": type(exc).__name__,
            }
        results.append(entry)
        print(json.dumps(entry, ensure_ascii=False))
        (directory / "verification.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
