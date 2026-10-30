"""Synthetic fixture/probe program run only inside the fixed DOC converter image.

Its stdout is a ZIP protocol. The only deliberate macro writes a marker in the
container's disposable /tmp; the only external-file canary is also in /tmp.
"""

import importlib.util
import io
import json
import re
import subprocess
import sys
import time
import types
import zipfile
from pathlib import Path

import uno
import unohelper
from com.sun.star.beans import PropertyValue
from com.sun.star.task import XInteractionHandler

PASSWORD = "Synthetic-fixture-only-123"
MACRO_MARKER = Path("/tmp/mac-doc-macro-executed")
LINK_MARKER = "MAC_LINK_CANARY_629417"


class AbortInteraction(unohelper.Base, XInteractionHandler):
    def handle(self, request):
        for continuation in request.getContinuations():
            abort = continuation.queryInterface(
                uno.getTypeByName("com.sun.star.task.XInteractionAbort")
            )
            if abort is not None:
                abort.select()
                return


def prop(name, value):
    item = PropertyValue()
    item.Name, item.Value = name, value
    return item


class Office:
    def __init__(self, name="fixture", allow_macro=False):
        if allow_macro:
            profile = Path(f"/tmp/{name}-profile/user")
            profile.mkdir(parents=True)
            profile.joinpath("registrymodifications.xcu").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>false</value></prop>'
                '<prop oor:name="DisableActiveContent" oor:op="fuse"><value>false</value></prop>'
                '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>0</value></prop>'
                "</item></oor:items>",
                encoding="utf-8",
            )
        self.process = subprocess.Popen(
            [
                "/usr/bin/libreoffice",
                "--headless",
                "--nologo",
                "--nodefault",
                "--norestore",
                "--nofirststartwizard",
                "--nolockcheck",
                f"-env:UserInstallation=file:///tmp/{name}-profile",
                f"--accept=pipe,name={name};urp;StarOffice.ComponentContext",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext(
            "com.sun.star.bridge.UnoUrlResolver", local
        )
        for _ in range(100):
            if self.process.poll() is not None:
                raise RuntimeError("Fixture Office exited")
            try:
                self.context = resolver.resolve(
                    f"uno:pipe,name={name};urp;StarOffice.ComponentContext"
                )
                break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("Fixture Office startup timed out")
        self.desktop = self.context.ServiceManager.createInstanceWithContext(
            "com.sun.star.frame.Desktop", self.context
        )

    def load(self, path, *, password=None, macro=False, update=False, hidden=True):
        properties = [
            prop("Hidden", hidden),
            prop("ReadOnly", True),
            prop("InteractionHandler", AbortInteraction()),
            prop(
                "UpdateDocMode",
                uno.getConstantByName(
                    "com.sun.star.document.UpdateDocMode.FULL_UPDATE"
                    if update
                    else "com.sun.star.document.UpdateDocMode.NO_UPDATE"
                ),
            ),
            prop(
                "MacroExecutionMode",
                uno.getConstantByName(
                    "com.sun.star.document.MacroExecMode.ALWAYS_EXECUTE_NO_WARN"
                    if macro
                    else "com.sun.star.document.MacroExecMode.NEVER_EXECUTE"
                ),
            ),
        ]
        if password:
            properties.append(prop("Password", password))
        if path.suffix == ".doc" and path.read_bytes()[:8] == bytes.fromhex("d0cf11e0a1b11ae1"):
            properties.append(prop("FilterName", "MS Word 97"))
        elif path.read_bytes()[:2] == b"PK":
            properties.append(prop("FilterName", "writer8"))
        return self.desktop.loadComponentFromURL(path.as_uri(), "_blank", 0, tuple(properties))

    def close(self):
        try:
            self.desktop.terminate()
        finally:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=5)


def write_zip(files):
    with zipfile.ZipFile(sys.stdout.buffer, "w", zipfile.ZIP_DEFLATED) as output:
        for name, content in files.items():
            output.writestr(name, content)


def generate():
    root = Path("/tmp/fixtures")
    root.mkdir()
    office = Office()
    report, files = {}, {}
    try:
        document = office.desktop.loadComponentFromURL(
            "private:factory/swriter", "_blank", 0, (prop("Hidden", True),)
        )
        document.Text.String = "MAC DOC NORMAL 123\nOriginal synthetic paragraph.\n"
        cursor = document.Text.createTextCursor()
        cursor.gotoEnd(False)
        table = document.createInstance("com.sun.star.text.TextTable")
        table.initialize(2, 2)
        document.Text.insertTextContent(cursor, table, False)
        for cell, text in {"A1": "Header", "B1": "Value", "A2": "ALPHA", "B2": "123"}.items():
            table.getCellByName(cell).String = text
        for name, filter_name, password in (
            ("normal.doc", "MS Word 97", None),
            ("encrypted.doc", "MS Word 97", PASSWORD),
            ("encrypted.docx", "Office Open XML Text", PASSWORD),
        ):
            path = root / name
            properties = [prop("FilterName", filter_name), prop("Overwrite", True)]
            if password:
                properties.append(prop("Password", password))
            try:
                document.storeToURL(path.as_uri(), tuple(properties))
                data = path.read_bytes()
                entry = {
                    "generated": True,
                    "size": len(data),
                    "ole_signature": data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")),
                }
                if password:
                    try:
                        without = office.load(path)
                        entry["opens_without_password"] = without is not None
                        if without is not None:
                            without.close(True)
                    except Exception as exc:
                        entry["opens_without_password"] = False
                        entry["without_password_failure_type"] = type(exc).__name__
                    with_password = office.load(path, password=PASSWORD)
                    entry["opens_with_password"] = with_password is not None
                    entry["password_body_present"] = (
                        with_password is not None
                        and "MAC DOC NORMAL 123" in with_password.Text.String
                    )
                    if with_password is not None:
                        with_password.close(True)
                    entry["encryption_verified"] = (
                        not entry["opens_without_password"]
                        and entry["opens_with_password"]
                        and entry["password_body_present"]
                        and entry["ole_signature"]
                    )
                report[name] = entry
                files[name] = data
            except Exception as exc:
                report[name] = {"generated": False, "failure_type": type(exc).__name__}
        document.close(True)

        # A real linked section: safe text is cached in the ODT. The probe replaces
        # only its disposable source with a canary, allowing NO_UPDATE and an
        # explicit link-update positive control to be compared on the same input.
        external_source = Path("/tmp/mac-doc-external-canary.txt")
        external_source.write_text("EXTERNAL_SAFE_CACHE_123", encoding="utf-8")
        document = office.desktop.loadComponentFromURL(
            "private:factory/swriter", "_blank", 0, (prop("Hidden", True),)
        )
        document.Text.String = "MAC EXTERNAL SAFE BODY 123\n"
        cursor = document.Text.createTextCursor()
        cursor.gotoEnd(False)
        section = document.createInstance("com.sun.star.text.TextSection")
        section.Name = "SyntheticExternalSection"
        document.Text.insertTextContent(cursor, section, False)
        link = uno.createUnoStruct("com.sun.star.text.SectionFileLink")
        link.FileURL, link.FilterName = external_source.as_uri(), "Text"
        section.FileLink = link
        document.updateLinks()
        path = root / "external-probe.odt"
        document.storeToURL(path.as_uri(), (prop("FilterName", "writer8"), prop("Overwrite", True)))
        report[path.name] = {
            "cached_body_present": "EXTERNAL_SAFE_CACHE_123" in document.Text.String
        }
        document.close(True)
        # Export otherwise makes a relative href whose target changes when the
        # fixture moves to /input. Keep this sole synthetic canary link absolute.
        adjusted = io.BytesIO()
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(adjusted, "w") as output:
            for entry in source.infolist():
                content = source.read(entry)
                if entry.filename == "content.xml":
                    content = re.sub(
                        rb'xlink:href="[^"]*mac-doc-external-canary.txt"',
                        b'xlink:href="file:///tmp/mac-doc-external-canary.txt"',
                        content,
                    )
                output.writestr(entry, content)
        files[path.name] = adjusted.getvalue()

        # A genuine harmless Basic auto-load macro. DOC rejects this ODT at its
        # signature boundary; the direct converter probe separately tests defense
        # in depth. The positive control must actually fire before claiming proof.
        document = office.desktop.loadComponentFromURL(
            "private:factory/swriter", "_blank", 0, (prop("Hidden", True),)
        )
        document.Text.String = "MAC MACRO SAFE BODY 123"
        libraries = document.BasicLibraries
        if not libraries.hasByName("Standard"):
            libraries.createLibrary("Standard")
        library = libraries.getByName("Standard")
        code = (
            "Sub RunProbe\nDim n As Integer\nn = FreeFile\n"
            'Open "/tmp/mac-doc-macro-executed" For Output As #n\n'
            'Print #n, "MAC_MACRO_EXECUTED"\nClose #n\nEnd Sub\n'
        )
        if library.hasByName("Module1"):
            library.replaceByName("Module1", code)
        else:
            library.insertByName("Module1", code)
        uno.invoke(
            document.Events,
            "replaceByName",
            (
                "OnLoad",
                uno.Any(
                    "[]com.sun.star.beans.PropertyValue",
                    (
                        prop("EventType", "Script"),
                        prop(
                            "Script",
                            "vnd.sun.star.script:Standard.Module1.RunProbe?language=Basic&location=document",
                        ),
                    ),
                ),
            ),
        )
        path = root / "macro-probe.odt"
        document.storeToURL(path.as_uri(), (prop("FilterName", "writer8"), prop("Overwrite", True)))
        document.close(True)
        files[path.name] = path.read_bytes()
        with zipfile.ZipFile(path) as archive:
            report[path.name] = {
                "basic_module_present": any(
                    name.startswith("Basic/") and name.endswith(".xml")
                    for name in archive.namelist()
                ),
                "on_load_binding_present": b"RunProbe" in archive.read("content.xml"),
            }
    finally:
        office.close()
    files["generation.json"] = json.dumps(report, indent=2).encode()
    write_zip(files)


def probe(kind):
    if kind == "external":
        Path("/tmp/mac-doc-external-canary.txt").write_text(LINK_MARKER, encoding="utf-8")
    MACRO_MARKER.unlink(missing_ok=True)
    spec = importlib.util.spec_from_file_location(
        "deployed_converter", "/opt/mac-convert/convert.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if hasattr(module, "input_filter"):
        # Production rejects ODT. Only this in-memory test module's import policy
        # changes, to exercise its unchanged security profile and UNO properties.
        module.input_filter = lambda _path: "writer8"
    converted = io.BytesIO()
    original_stdout = sys.stdout
    try:
        sys.stdout = types.SimpleNamespace(buffer=converted)
        module.main()
    finally:
        sys.stdout = original_stdout
    report = {
        "kind": kind,
        "restricted_macro_marker_exists": MACRO_MARKER.exists(),
        "scope": "ODT surrogate; only in-memory input_filter replaced with writer8; deployed security profile/UNO properties unchanged; not proof for real DOC/VBA",
        "converter_sha256": __import__("hashlib")
        .sha256(Path("/opt/mac-convert/convert.py").read_bytes())
        .hexdigest(),
    }
    office = Office("control", allow_macro=kind == "macro")
    try:
        document = office.load(
            Path("/input/source.doc"),
            macro=kind == "macro",
            update=kind == "external",
            hidden=kind != "macro",
        )
        if document is None:
            report["control_opened"] = False
        else:
            report["control_opened"] = True
            if kind == "external":
                try:
                    document.updateLinks()
                except Exception as exc:
                    report["control_update_failure_type"] = type(exc).__name__
                document.TextFields.refresh()
                sections = document.TextSections
                report["linked_section_count"] = sections.Count
                for index in range(sections.Count):
                    section = sections.getByIndex(index)
                    link = section.FileLink
                    if link.FileURL == "file:///tmp/mac-doc-external-canary.txt":
                        section.FileLink = link
                report["positive_control_effective"] = LINK_MARKER in document.Text.String
            else:
                # This records auto-load event execution, not merely presence of
                # macro source. An ineffective control makes the probe inconclusive.
                time.sleep(1)
                report["control_hidden"] = False
                report["positive_control_effective"] = MACRO_MARKER.exists()
                if not report["positive_control_effective"]:
                    try:
                        script = document.getScriptProvider().getScript(
                            "vnd.sun.star.script:Standard.Module1.RunProbe?language=Basic&location=document"
                        )
                        script.invoke((), (), ())
                        report["manual_macro_control_effective"] = MACRO_MARKER.exists()
                    except Exception as exc:
                        report["manual_macro_failure_type"] = type(exc).__name__
                report["macro_event_binding"] = [
                    str(p.Name) for p in document.Events.getByName("OnLoad")
                ]
            document.close(True)
    finally:
        office.close()
    write_zip(
        {
            "converted.docx": converted.getvalue(),
            "probe.json": json.dumps(report, indent=2).encode(),
        }
    )


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"generate", "external", "macro"}:
        raise SystemExit("Expected synthetic fixture mode")
    generate() if sys.argv[1] == "generate" else probe(sys.argv[1])
