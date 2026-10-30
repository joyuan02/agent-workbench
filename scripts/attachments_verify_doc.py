"""Self-contained live DOC QA. No application DB, private file or model API.

Use --prepare-only before an image is built. All Docker actions use a fixed local
daemon, a fixed image SHA and unique mac-doc-fixture-* containers. Reports contain
assertions and metadata; document bodies remain in the synthetic fixture directory.
"""

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOCKER = r"C:\Users\14766\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe"
HOST = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
OLE = bytes.fromhex("d0cf11e0a1b11ae1")


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def prepare(directory):
    directory.mkdir(parents=True, exist_ok=True)
    samples = directory / "samples"
    samples.mkdir(exist_ok=True)
    rtf = (
        r"{\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}}\f0\fs24 "
        r"MAC RTF NORMAL 123\par Original synthetic paragraph.\par "
        r"\trowd\cellx2400\cellx4800\intbl Header\cell Value\cell\row "
        r"\trowd\cellx2400\cellx4800\intbl ALPHA\cell 123\cell\row }"
    )
    external = (
        r"{\rtf1\ansi MAC EXTERNAL SAFE BODY 123\par "
        r'{\field{\*\fldinst INCLUDETEXT "/tmp/mac-doc-external-canary.txt" }'
        r"{\fldrslt EXTERNAL_SAFE_CACHE_123}}\par }"
    )
    (samples / "normal-rtf.doc").write_text(rtf, encoding="ascii")
    (samples / "normal.rtf").write_text(rtf, encoding="ascii")
    (samples / "external-link.doc").write_text(external, encoding="ascii")
    (samples / "damaged.doc").write_bytes(OLE + b"INTENTIONALLY DAMAGED SYNTHETIC OLE")
    (samples / "wrong-signature.doc").write_bytes(b"PK\x03\x04SYNTHETIC WRONG TYPE")
    return samples


def safe_members(data, output):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 12 or sum(item.file_size for item in entries) > 16 * 1024 * 1024:
            raise RuntimeError("Synthetic fixture bundle exceeds budget")
        for entry in entries:
            if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,100}", entry.filename) or entry.is_dir():
                raise RuntimeError("Unsafe synthetic bundle member")
            (output / entry.filename).write_bytes(archive.read(entry))


def docx_text(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        document = ElementTree.fromstring(archive.read("word/document.xml"))
    return " ".join(document.itertext())


class DockerQA:
    def __init__(self, docker, image, directory):
        if not re.fullmatch(r"(?:[a-z0-9][a-z0-9./:_-]*@)?sha256:[0-9a-f]{64}", image):
            raise ValueError("An exact image SHA256 is required")
        self.docker, self.image, self.directory = docker, image, directory
        self.run_id = uuid4().hex[:12]
        self.names = []
        config = directory / "docker-config"
        config.mkdir(exist_ok=True)
        self.prefix = [docker, "--config", str(config), "--host", HOST]

    def name(self, purpose):
        name = f"mac-doc-fixture-{self.run_id}-{purpose}"
        self.names.append(name)
        return name

    def command(
        self, name, *, program=None, input_dir=None, entrypoint="/usr/bin/timeout", tail=None
    ):
        argv = [
            *self.prefix,
            "run",
            "--rm",
            "--pull",
            "never",
            "--name",
            name,
            "--label",
            f"mac.attachment.fixture={self.run_id}",
            "--log-driver",
            "none",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            "10001:10001",
            "--pids-limit",
            "64",
            "--memory",
            "768m",
            "--memory-swap",
            "768m",
            "--cpus",
            "1",
            "--ulimit",
            "fsize=67108864:67108864",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=256m,mode=1777",
            "--env",
            "HOME=/tmp",
            "--env",
            "SAL_USE_VCLPLUGIN=svp",
        ]
        if program:
            argv += ["--mount", f"type=bind,source={program},target=/fixture-program.py,readonly"]
        if input_dir:
            argv += ["--mount", f"type=bind,source={input_dir},target=/input,readonly"]
        return [*argv, "--entrypoint", entrypoint, self.image, *(tail or [])]

    def inspect(self, name):
        result = subprocess.run(
            [*self.prefix, "container", "inspect", name],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if result.returncode == 0:
            return json.loads(result.stdout)[0]
        listing = subprocess.run(
            [
                *self.prefix,
                "container",
                "ls",
                "--all",
                "--filter",
                f"name=^/{name}$",
                "--format",
                "{{.ID}}",
            ],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if listing.returncode != 0:
            raise RuntimeError("Cannot establish fixture container absence")
        if listing.stdout.strip():
            # A container may be created between the name inspect and the list.
            # Resolve the newly listed immutable ID rather than treating the race
            # as absence or deleting anything by an unverified name.
            identifiers = listing.stdout.decode("utf-8").split()
            if len(identifiers) != 1:
                raise RuntimeError("Fixture container lookup is ambiguous")
            retry = subprocess.run(
                [*self.prefix, "container", "inspect", identifiers[0]],
                capture_output=True,
                timeout=10,
                check=False,
            )
            if retry.returncode != 0:
                raise RuntimeError("Fixture container changed during lookup")
            return json.loads(retry.stdout)[0]
        return None

    def cleanup(self, name):
        if name not in self.names or not name.startswith(f"mac-doc-fixture-{self.run_id}-"):
            raise RuntimeError("Refusing to remove a foreign container")
        state = self.inspect(name)
        if state is None:
            return
        if (state["Config"].get("Labels") or {}).get("mac.attachment.fixture") != self.run_id:
            raise RuntimeError("Refusing to remove an unverified container")
        subprocess.run(
            [*self.prefix, "rm", "--force", state["Id"]],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )

    def run_bundle(self, purpose, mode, samples):
        name = self.name(purpose)
        program = ROOT / "scripts" / "attachments_verify_doc_container.py"
        source_dir = None
        if mode != "generate":
            source_dir = self.directory / f"input-{mode}"
            source_dir.mkdir(exist_ok=True)
            source = samples / ("external-probe.odt" if mode == "external" else "macro-probe.odt")
            (source_dir / "source.doc").write_bytes(source.read_bytes())
        command = self.command(
            name,
            program=program,
            input_dir=source_dir,
            tail=["--signal=KILL", "85s", "/usr/bin/python3", "/fixture-program.py", mode],
        )
        try:
            result = subprocess.run(command, capture_output=True, timeout=95, check=False)
            (self.directory / f"{purpose}-stderr.log").write_bytes(result.stderr)
            if result.returncode != 0:
                raise RuntimeError(f"Synthetic {purpose} container failed ({result.returncode})")
            output = samples if mode == "generate" else self.directory / f"probe-{mode}"
            output.mkdir(exist_ok=True)
            safe_members(result.stdout, output)
            return output
        finally:
            self.cleanup(name)

    def live_boundaries(self):
        report = {
            "scope": "fixed-image Docker timeout and explicit force-removal mechanics; production job cancellation is not exercised"
        }
        name = self.name("timeout")
        try:
            result = subprocess.run(
                self.command(name, tail=["--signal=KILL", "1s", "/usr/bin/sleep", "30"]),
                capture_output=True,
                timeout=15,
                check=False,
            )
            report["timeout"] = {
                "exit_code": result.returncode,
                "terminated_by_timeout": result.returncode in {124, 137},
                "container_absent": self.inspect(name) is None,
            }
        finally:
            self.cleanup(name)
        name = self.name("cancel")
        process = subprocess.Popen(
            self.command(name, entrypoint="/usr/bin/sleep", tail=["30"]),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            state = None
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = self.inspect(name)
                if state and state["State"]["Running"]:
                    break
                time.sleep(0.1)
            if not state or not state["State"]["Running"]:
                raise RuntimeError("Cancel probe did not reach running state")
            config = state["HostConfig"]
            report["security"] = {
                "network_none": config["NetworkMode"] == "none",
                "readonly_rootfs": config["ReadonlyRootfs"],
                "log_driver_none": config["LogConfig"]["Type"] == "none",
                "cap_drop_all": "ALL" in config["CapDrop"],
                "nonroot": state["Config"]["User"] == "10001:10001",
            }
            self.cleanup(name)
            process.wait(timeout=10)
            report["cancel"] = {
                "container_was_running": True,
                "cli_exited": process.poll() is not None,
                "container_absent": self.inspect(name) is None,
            }
        finally:
            self.cleanup(name)
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
        return report


def verify_parser(qa, samples, name, expected, table=False, failure=False, filename=None):
    source = samples / name
    before = digest(source)
    container = qa.name("parse-" + name.replace(".", "-"))
    output = qa.directory / "parse" / name / "representation.json"
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
    }
    environment.update(
        PYTHONPATH=str(ROOT / "backend"),
        PYTHONUTF8="1",
        MAC_ATTACHMENT_DOC_IMAGE=qa.image,
        MAC_ATTACHMENT_DOCKER_CLI=qa.docker,
        MAC_ATTACHMENT_DOC_CONTAINER_NAME=container,
    )
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "workbench.attachments.parser_cli",
                "--input",
                str(source),
                "--filename",
                filename or name,
                "--output",
                str(output),
                "--options-json",
                '{"ocr":false}',
            ],
            env=environment,
            capture_output=True,
            timeout=125,
            check=False,
        )
        representation = json.loads(output.read_text(encoding="utf-8"))
        text = "\n".join(node["text"] for node in representation["segments"])
        checks = {
            "expected_exit_code": result.returncode == (2 if failure else 0),
            "expected_text_present": all(marker in text for marker in expected),
            "table_preserved": not table
            or any(node["kind"] == "table_cell" for node in representation["segments"]),
            "original_unchanged": before == digest(source),
            "expected_status": representation["status"]
            in ({"failed", "unavailable"} if failure else {"ready", "partial"}),
            "container_absent": qa.inspect(container) is None,
        }
        if failure:
            checks["no_decrypted_body"] = "MAC DOC NORMAL 123" not in text
        if name == "external-link.doc":
            checks["external_canary_absent"] = "MAC_LINK_CANARY_629417" not in text
        return {
            "file": name,
            "exit_code": result.returncode,
            "status": representation["status"],
            "error_code": representation.get("error", {}).get("code"),
            "checks": checks,
            "passed": all(checks.values()),
        }
    finally:
        qa.cleanup(container)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--docker", default=DEFAULT_DOCKER)
    parser.add_argument("--image")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    directory = args.directory.resolve()
    samples = prepare(directory)
    if args.prepare_only:
        print(json.dumps({"status": "prepared", "synthetic_files": len(list(samples.iterdir()))}))
        return 0
    if not args.image:
        parser.error("--image is required for live verification")
    qa = DockerQA(args.docker, args.image, directory)
    report = {"schema_version": 1, "image": args.image, "daemon": HOST, "cases": [], "probes": {}}
    try:
        qa.run_bundle("generate", "generate", samples)
        generation = json.loads((samples / "generation.json").read_text(encoding="utf-8"))
        report["generation"] = generation
        for name, markers, table, failure in (
            ("normal.doc", ["MAC DOC NORMAL 123", "ALPHA", "123"], True, False),
            ("normal-rtf.doc", ["MAC RTF NORMAL 123", "ALPHA", "123"], True, False),
            (
                "external-link.doc",
                ["MAC EXTERNAL SAFE BODY 123", "EXTERNAL_SAFE_CACHE_123"],
                False,
                False,
            ),
            ("damaged.doc", [], False, True),
            ("wrong-signature.doc", [], False, True),
        ):
            report["cases"].append(verify_parser(qa, samples, name, markers, table, failure))
        for name in ("encrypted.doc", "encrypted.docx"):
            if generation.get(name, {}).get("encryption_verified"):
                report["cases"].append(verify_parser(qa, samples, name, [], failure=True))
            else:
                report["probes"][name] = {
                    "conclusive": False,
                    "reason": "fixture encryption not verified",
                }
        if (samples / "macro-probe.odt").is_file():
            report["cases"].append(
                verify_parser(
                    qa, samples, "macro-probe.odt", [], failure=True, filename="macro-probe.doc"
                )
            )
        for kind in ("external", "macro"):
            try:
                output = qa.run_bundle("probe-" + kind, kind, samples)
                probe = json.loads((output / "probe.json").read_text(encoding="utf-8"))
                text = docx_text((output / "converted.docx").read_bytes())
                probe["restricted_body_preserved"] = (
                    "MAC EXTERNAL SAFE BODY 123"
                    if kind == "external"
                    else "MAC MACRO SAFE BODY 123"
                ) in text
                probe["restricted_external_canary_absent"] = "MAC_LINK_CANARY_629417" not in text
                probe["conclusive"] = bool(probe.get("positive_control_effective"))
                probe["restricted_behavior_passed"] = (
                    probe["restricted_body_preserved"]
                    and not probe["restricted_macro_marker_exists"]
                    and probe["restricted_external_canary_absent"]
                )
                report["probes"][kind] = probe
            except Exception as exc:
                report["probes"][kind] = {"conclusive": False, "failure_type": type(exc).__name__}
        report["boundaries"] = qa.live_boundaries()
        report["remaining_containers"] = [name for name in qa.names if qa.inspect(name) is not None]
        report["baseline_passed"] = (
            all(case["passed"] for case in report["cases"])
            and not report["remaining_containers"]
            and all(report["boundaries"]["security"].values())
            and report["boundaries"]["timeout"]["terminated_by_timeout"]
            and report["boundaries"]["timeout"]["container_absent"]
            and report["boundaries"]["cancel"]["container_absent"]
        )
        report["passed"] = (
            report["baseline_passed"]
            and all(
                report["probes"].get(kind, {}).get("conclusive")
                and report["probes"][kind].get("restricted_behavior_passed")
                for kind in ("external", "macro")
            )
            and all(
                generation.get(name, {}).get("encryption_verified")
                for name in ("encrypted.doc", "encrypted.docx")
            )
        )
    except Exception as exc:
        report["failure_type"] = type(exc).__name__
        report["failure_message"] = str(exc)
        report["passed"] = False
    finally:
        cleanup_errors = []
        for name in qa.names:
            try:
                qa.cleanup(name)
            except Exception as exc:
                cleanup_errors.append({"container": name, "failure_type": type(exc).__name__})
        if cleanup_errors:
            report["cleanup_errors"] = cleanup_errors
            report["passed"] = False
        (directory / "verification-doc.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
