from sqlalchemy import select

from tests.test_project_workflow_impact import plans
from tests.test_project_workflow_result_reuse import make_baseline, preview_change
from tests.test_project_workflows import find_node, post
from workbench.runtime.models import Artifact, StepAttempt


async def test_reuse_requires_proven_actual_inputs_and_a_single_clean_attempt(
    client, database, settings
):
    flow, baseline, _ = await make_baseline(client, database, settings)
    path, request = preview_change(client, flow, baseline["id"])
    preview_path = path.removesuffix("/runs") + "/run-preview"
    request = {key: value for key, value in request.items() if key != "preview_hash"}
    identity = find_node(baseline, "evidence")["output"]["id"]

    def choice():
        response = post(client, preview_path, request, "eligibility")
        assert response.status_code == 200 and response.json()["valid"], response.text
        return plans(response.json())["evidence"]

    with database.transaction() as db:
        artifact = db.get(Artifact, identity)
        attempt = db.scalar(
            select(StepAttempt).where(StepAttempt.step_id == artifact.producer_step_id)
        )
        attempt_id = attempt.id
        original = attempt.request
        attempt.request = {**original, "context_manifest": {"loaded": {}}}
    insufficient = choice()
    assert insufficient["status"] == "unchanged" and insufficient["execution"] == "run"
    assert insufficient["reuse_reason"]["code"] == "reuse_bindings"
    assert "reuse" not in insufficient

    with database.transaction() as db:
        attempt = db.get(StepAttempt, attempt_id)
        attempt.request = original
        artifact = db.get(Artifact, identity)
        previous_validation = artifact.validation
        artifact.validation = {**previous_validation, "human_review": "accepted"}
    assert choice()["reuse_reason"]["code"] == "reuse_scope"

    with database.transaction() as db:
        db.get(Artifact, identity).validation = previous_validation
        db.add(
            StepAttempt(
                step_id=db.get(StepAttempt, attempt_id).step_id,
                number=2,
                status="not_sent",
                request={},
            )
        )
    ambiguous = choice()
    assert ambiguous["execution"] == "run" and ambiguous["reuse_reason"]["code"] == "reuse_origin"
