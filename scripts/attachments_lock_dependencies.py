"""Turn pip's resolved install report into a reproducible platform wheel hash lock."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    entries = []
    for entry in report["install"]:
        metadata = entry["metadata"]
        hashes = entry["download_info"].get("archive_info", {}).get("hashes", {})
        digest = hashes.get("sha256")
        if not digest:
            raise RuntimeError("Resolved artifact lacks SHA256: " + metadata["name"])
        entries.append(
            (metadata["name"], f"{metadata['name']}=={metadata['version']} --hash=sha256:{digest}")
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    header = "# Resolved on Windows x64 / CPython 3.12; CPU-only torch/torchvision.\n# Generated from install-report.json, not a cross-platform lock.\n--extra-index-url https://download.pytorch.org/whl/cpu\n--only-binary=:all:\n"
    args.output.write_text(
        header
        + "\n".join(row for _, row in sorted(entries, key=lambda pair: pair[0].lower()))
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"locked_packages": len(entries)}))


if __name__ == "__main__":
    main()
