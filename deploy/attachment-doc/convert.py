"""Runs inside the disposable converter image, never on the API host."""

import subprocess
import sys
import time
from pathlib import Path

import uno
import unohelper
from com.sun.star.beans import PropertyValue
from com.sun.star.task import XInteractionHandler
from com.sun.star.uno import RuntimeException


def prop(name, value):
    item = PropertyValue()
    item.Name, item.Value = name, value
    return item


class AbortAllInteractions(unohelper.Base, XInteractionHandler):
    """No repair, password, authentication or format approval during conversion."""

    def __init__(self):
        self.seen = False

    def handle(self, request):
        self.seen = True
        abort_type = uno.getTypeByName("com.sun.star.task.XInteractionAbort")
        for continuation in request.getContinuations():
            abort = continuation.queryInterface(abort_type)
            if abort is not None:
                abort.select()
                return
        raise RuntimeException("Document interaction is disabled", None)


def require_restricted_profile(context):
    provider = context.ServiceManager.createInstanceWithContext(
        "com.sun.star.configuration.ConfigurationProvider", context
    )
    access = provider.createInstanceWithArguments(
        "com.sun.star.configuration.ConfigurationAccess",
        (prop("nodepath", "/org.openoffice.Office.Common/Security/Scripting"),),
    )
    for name in ("DisableMacrosExecution", "DisableActiveContent", "BlockUntrustedRefererLinks"):
        if access.getPropertyValue(name) is not True:
            raise RuntimeError("Required document conversion policy is not active: " + name)
    if access.getPropertyValue("MacroSecurityLevel") != 3:
        raise RuntimeError("Required document macro policy is not active")


def input_filter(path):
    with path.open("rb") as source:
        signature = source.read(8)
    if signature == bytes.fromhex("d0cf11e0a1b11ae1"):
        return "MS Word 97"
    if signature.startswith(b"{\\rtf"):
        return "Rich Text Format"
    raise RuntimeError("Input is not a binary Word document or RTF")


def main():
    import_filter = input_filter(Path("/input/source.doc"))
    profile = Path("/tmp/mac-profile/user")
    profile.mkdir(parents=True)
    profile.joinpath("registrymodifications.xcu").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
        '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>'
        '<prop oor:name="DisableActiveContent" oor:op="fuse"><value>true</value></prop>'
        '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
        '<prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop>'
        "</item></oor:items>",
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [
            "/usr/bin/libreoffice",
            "--headless",
            "--nologo",
            "--nodefault",
            "--norestore",
            "--nofirststartwizard",
            "--nolockcheck",
            "-env:UserInstallation=file:///tmp/mac-profile",
            "--accept=pipe,name=mac_converter;urp;StarOffice.ComponentContext",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext(
            "com.sun.star.bridge.UnoUrlResolver", local
        )
        context = None
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Converter did not start")
            try:
                context = resolver.resolve(
                    "uno:pipe,name=mac_converter;urp;StarOffice.ComponentContext"
                )
                break
            except Exception:
                time.sleep(0.2)
        if context is None:
            raise RuntimeError("Converter connection timed out")
        require_restricted_profile(context)
        desktop = context.ServiceManager.createInstanceWithContext(
            "com.sun.star.frame.Desktop", context
        )
        interaction = AbortAllInteractions()
        document = desktop.loadComponentFromURL(
            "file:///input/source.doc",
            "_blank",
            0,
            (
                prop("FilterName", import_filter),
                prop("Hidden", True),
                prop("ReadOnly", True),
                prop("InteractionHandler", interaction),
                prop("AuthenticationHandler", interaction),
                prop(
                    "MacroExecutionMode",
                    uno.getConstantByName("com.sun.star.document.MacroExecMode.NEVER_EXECUTE"),
                ),
                prop(
                    "UpdateDocMode",
                    uno.getConstantByName("com.sun.star.document.UpdateDocMode.NO_UPDATE"),
                ),
            ),
        )
        if interaction.seen:
            if document is not None:
                document.dispose()
            raise RuntimeError("Input requested a disabled document interaction")
        if document is None or not document.supportsService("com.sun.star.text.TextDocument"):
            raise RuntimeError("Input is not a supported Word document")
        actual_filter = next(
            (item.Value for item in document.getArgs() if item.Name == "FilterName"), None
        )
        if actual_filter != import_filter:
            document.dispose()
            raise RuntimeError("Input requires an unexpected document import filter")
        document.storeToURL(
            "file:///tmp/converted.docx",
            (
                prop("FilterName", "Office Open XML Text"),
                prop("Overwrite", True),
            ),
        )
        document.close(True)
        desktop.terminate()
        output = Path("/tmp/converted.docx")
        if not 0 < output.stat().st_size <= 50 * 1024 * 1024:
            raise RuntimeError("Converted output exceeds its limit")
        with output.open("rb") as source:
            while block := source.read(65536):
                sys.stdout.buffer.write(block)
        sys.stdout.buffer.flush()
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)


if __name__ == "__main__":
    main()
