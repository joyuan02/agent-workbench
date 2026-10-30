"""Resolve an explicitly selected, immutable file export. Never use a later collect."""

import json
from types import SimpleNamespace

from workbench.errors import DomainError
from workbench.resources.files import decode_file
from workbench.runtime.context import build_request
from workbench.runtime.models import Artifact, IssueRun, RunStep


def selected_files(database, artifacts, context, artifact_id):
    with database.transaction() as session:
        run, step = (
            session.get(IssueRun, context["run_id"]),
            session.get(RunStep, context["step_id"]),
        )
        request = build_request(session, artifacts, run, step)
        if artifact_id not in request["input_ids"] and artifact_id not in request.get(
            "reference_ids", []
        ):
            raise DomainError("workspace_import_scope", "只能读取明确选入本步骤的工程成果", 403)
        artifact = session.get(Artifact, artifact_id)
        if not artifact:
            raise DomainError("workspace_import", "输入成果不存在")
        files = [
            json.loads(artifacts.read(SimpleNamespace(**ref)))
            for ref in artifact.validation.get("files", [])
        ]
    if not files:
        raise DomainError("workspace_import", "此成果没有正式导出的工程文件")
    for file in files:
        decode_file(file)
    return files
