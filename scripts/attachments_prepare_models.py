"""Explicit public-model preparation command; never called by an attachment job."""

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--ocr-only", action="store_true")
    args = parser.parse_args()
    root = args.directory.resolve()
    root.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ["HF_HUB_DOWNLOAD_TIMEOUT"] = "60"
    os.environ["HF_HUB_ETAG_TIMEOUT"] = "30"
    inventory = {
        "schema_version": 1,
        "docling_artifacts_path": "docling",
        "device": "cpu",
        "models": {},
        "files": [],
        "sources": [],
    }
    bundled = Path(sys.prefix) / "Lib/site-packages/rapidocr/models"
    rapid_files = {
        "ocr_det": (
            "PP-OCRv6_det_small.onnx",
            "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
        ),
        "ocr_rec": (
            "PP-OCRv6_rec_small.onnx",
            "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
        ),
        "ocr_cls": (
            "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
            "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
        ),
    }
    for purpose, (filename, expected) in rapid_files.items():
        source = bundled / filename
        if not source.is_file() or sha(source) != expected:
            raise RuntimeError("Bundled OCR model missing or hash mismatch: " + filename)
        destination = root / "rapidocr" / filename
        destination.parent.mkdir(exist_ok=True)
        shutil.copyfile(source, destination)
        inventory["models"][purpose] = {
            "path": destination.relative_to(root).as_posix(),
            "sha256": expected,
            "license": "Apache-2.0",
            "source": "RapidOCR==3.10.0 bundled PaddleOCR-derived model",
        }
    # Save the OCR subset first so picture OCR can be verified independently.
    (root / "manifest.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")
    if not args.ocr_only:
        from huggingface_hub import HfApi, snapshot_download

        api = HfApi(token=False)
        for purpose, repo, revision, patterns, weight, expected, license_name in (
            (
                "pdf_layout",
                "docling-project/docling-layout-heron",
                "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8",
                ["*.json", "*.safetensors", "README.md", "LICENSE*"],
                "model.safetensors",
                "00333a43451945aaf89db8ca9c0a17e75d1537c17db60fdb91aa95f4c7929e0c",
                "Apache-2.0",
            ),
            (
                "pdf_table",
                "docling-project/docling-models",
                "fc0f2d45e2218ea24bce5045f58a389aed16dc23",
                ["model_artifacts/tableformer/accurate/*", "README.md", "LICENSE*"],
                "model_artifacts/tableformer/accurate/tableformer_accurate.safetensors",
                "2a7d6c924b3cd12fb99a09280ca9c33a89c5d60b93253617d2e088c1a40374d9",
                "CDLA-Permissive-2.0",
            ),
        ):
            revision_sha = api.model_info(repo, revision=revision).sha
            folder = root / "docling" / repo.replace("/", "--")
            snapshot_download(
                repo,
                revision=revision_sha,
                local_dir=folder,
                allow_patterns=patterns,
                token=False,
                max_workers=2,
            )
            target = folder / weight
            if not target.is_file() or sha(target) != expected:
                raise RuntimeError("Pinned model missing or hash mismatch: " + purpose)
            inventory["models"][purpose] = {
                "path": target.relative_to(root).as_posix(),
                "sha256": sha(target),
                "repo": repo,
                "revision": revision_sha,
                "license": license_name,
            }
            inventory["sources"].append({"repo": repo, "revision": revision_sha})
    for item in root.rglob("*"):
        if item.is_file() and ".cache" not in item.parts and item.name != "manifest.json":
            inventory["files"].append(
                {
                    "path": item.relative_to(root).as_posix(),
                    "sha256": sha(item),
                    "size": item.stat().st_size,
                }
            )
    (root / "manifest.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")
    print(json.dumps({"models": sorted(inventory["models"]), "files": len(inventory["files"])}))


if __name__ == "__main__":
    main()
