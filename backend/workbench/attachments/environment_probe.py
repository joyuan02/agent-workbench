"""Standalone offline environment check. Invoked by the configured parser Python."""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path


def main():
    modules = {
        name: importlib.util.find_spec(name) is not None
        for name in (
            "PIL",
            "rapidocr",
            "numpy",
            "onnxruntime",
            "docling",
            "torch",
            "pypdfium2",
            "docx",
            "openpyxl",
            "pptx",
        )
    }
    root = Path(sys.argv[1]) if sys.argv[1] else None
    manifest = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    verified = set()
    if root and root.is_dir():
        for entry in manifest["files"]:
            path = (root / entry["path"]).resolve()
            if path.is_relative_to(root.resolve()) and path.is_file():
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() == entry["sha256"]:
                        verified.add(entry["path"])
    ocr_paths = {
        item["path"] for name, item in manifest["models"].items() if name.startswith("ocr_")
    }
    ocr = all(
        modules[name] for name in ("PIL", "rapidocr", "numpy", "onnxruntime")
    ) and ocr_paths.issubset(verified)
    pdf = (
        all(modules[name] for name in ("docling", "torch", "pypdfium2"))
        and ocr
        and len(verified) == len(manifest["files"])
    )
    print(
        json.dumps(
            {
                "ocr": ocr,
                "pdf": pdf,
                "pdf_native": modules["pypdfium2"] and modules["PIL"],
                "office": all(modules[name] for name in ("docx", "openpyxl", "pptx", "PIL")),
            }
        )
    )


if __name__ == "__main__":
    main()
