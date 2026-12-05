from typing import Annotated, Literal

from pydantic import Field, model_validator

from workbench.common import StrictModel

Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")]
CapabilityId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{1,80}$")]
Id = Annotated[str, Field(min_length=1, max_length=36)]
Title = Annotated[str, Field(min_length=1, max_length=200)]
SourceKind = Literal["material", "artifact", "attachment"]


class Role(StrictModel):
    key: Key
    label: Title


class Source(StrictModel):
    key: Key
    kind: SourceKind


class StaticInput(StrictModel):
    source_key: Key


class NodeInput(StrictModel):
    node_key: Key
    output_key: Key
    approved_by: Key | None = None


class InputField(StrictModel):
    key: Key
    label: Title
    type: Literal["text", "number", "boolean"]
    required: bool = True
    min: float | None = None
    max: float | None = None
    max_length: int = Field(default=4000, ge=1, le=10000)


class Step(StrictModel):
    key: Key
    kind: Literal["agent", "human_input", "review"]
    title: Title
    depends_on: list[Key] = Field(default_factory=list, max_length=29)
    inputs: dict[Key, StaticInput | NodeInput] = Field(default_factory=dict, max_length=40)
    role_key: Key | None = None
    instruction: str = Field(default="", max_length=10000)
    output_key: Key | None = None
    fields: list[InputField] = Field(default_factory=list, max_length=20)
    review_input_key: Key | None = None
    final: bool = False
    required_capability_ids: list[CapabilityId] = Field(default_factory=list, max_length=30)
    use_project_background: bool = True
    use_shared_parameters: bool = True


class Definition(StrictModel):
    schema_version: Literal[1] = 1
    roles: list[Role] = Field(default_factory=list, max_length=30)
    distinct_roles: list[tuple[Key, Key]] = Field(default_factory=list, max_length=60)
    sources: list[Source] = Field(default_factory=list, max_length=40)
    nodes: list[Step] = Field(default_factory=list, max_length=30)


class TemplateCreate(StrictModel):
    title: Title
    definition: Definition = Field(default_factory=Definition)


class Revision(StrictModel):
    expected_revision: int = Field(ge=1)


class TemplateEdit(Revision):
    definition: Definition


class Setup(StrictModel):
    mode: Literal["empty", "template", "import"]
    title: Title
    parent_conversation_id: Id | None = None
    template_version_id: Id | None = None
    definition: Definition | None = None
    role_bindings: dict[Key, Id] = Field(default_factory=dict, max_length=30)
    mapping: dict[Key, Id] = Field(default_factory=dict, max_length=30)

    @model_validator(mode="after")
    def require_source(self):
        if self.mode == "template" and not self.template_version_id:
            raise ValueError("请选择已发布的模板版本")
        if self.mode == "import" and not self.parent_conversation_id:
            raise ValueError("请选择父任务")
        return self


class WorkflowCreate(Setup):
    preview_hash: str | None = Field(default=None, min_length=64, max_length=64)


class WorkflowEdit(Revision):
    title: Title
    definition: Definition
    role_bindings: dict[Key, Id] = Field(default_factory=dict, max_length=30)
    mapping: dict[Key, Id] = Field(default_factory=dict, max_length=30)


class StaticBinding(StrictModel):
    kind: SourceKind
    id: Id
    version: Id | None = None
    scope: dict = Field(default_factory=dict, max_length=10)


class ChangeReview(StrictModel):
    baseline_run_id: Id
    force_rerun_node_keys: list[Key] = Field(default_factory=list, max_length=30)
    strategy: Literal["full", "affected_only"] = "full"


class RunPreview(Revision):
    static_bindings: dict[Key, StaticBinding] = Field(default_factory=dict, max_length=40)
    predecessor_run_id: Id | None = None
    next_authorizations: list[Key] = Field(default_factory=list, max_length=30)
    change_review: ChangeReview | None = None

    @model_validator(mode="after")
    def distinct_baseline_modes(self):
        if self.predecessor_run_id and self.change_review:
            raise ValueError("退回修订和变更复审需要分别启动")
        return self


class RunStart(RunPreview):
    preview_hash: str = Field(min_length=64, max_length=64)


class Submit(Revision):
    values: dict[Key, str | float | bool | None] = Field(max_length=20)


class Risk(StrictModel):
    key: Key
    reason: str = Field(min_length=1, max_length=2000)


class Decision(Revision):
    artifact_id: Id
    expected_hash: str = Field(min_length=64, max_length=64)
    action: Literal["approve", "accept_with_conditions", "request_changes"]
    note: str = Field(default="", max_length=4000)
    unresolved_items: list[Risk] = Field(default_factory=list, max_length=40)
    target_node_key: Key | None = None


class Command(Revision):
    action: Literal["cancel", "retry_failed_node", "recheck_blocked_node", "continue_node"]
    node_key: Key | None = None
