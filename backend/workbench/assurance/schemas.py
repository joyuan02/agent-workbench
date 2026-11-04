from typing import Literal

from pydantic import Field, model_validator

from workbench.common import StrictModel


class Checkpoint(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,59}$")
    title: str = Field(min_length=1, max_length=500)
    kind: Literal["obligation", "preference", "conditional", "external"] = "preference"
    required: bool = False


class WorkContract(StrictModel):
    version: Literal[1] = 1
    mode: Literal["off", "adaptive", "required"] = "off"
    checkpoints: list[Checkpoint] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def distinct(self):
        if len({c.key for c in self.checkpoints}) != len(self.checkpoints):
            raise ValueError("检查点编号不能重复")
        if any(c.required and c.kind != "obligation" for c in self.checkpoints):
            raise ValueError("只有明确的方法义务可以配置为必需；偏好和现实验证不能自动变成硬门槛")
        return self


class Parameter(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,39}$")
    label: str = Field(min_length=1, max_length=100)
    value: str = Field(default="0", max_length=40)
    unit: Literal["数", "套", "人", "组", "元", "元/套", "分钟", "小时", "%"] = "数"
    basis: str = Field(default="", max_length=300)
    scenario: str = Field(default="基准", max_length=100)
    provenance: Literal["given", "assumption", "reported_observation"] = "assumption"
    source: str = Field(default="", max_length=300)
    expression: str = Field(default="", max_length=300)


class NumericCheck(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,59}$")
    title: str = Field(min_length=1, max_length=200)
    left: str = Field(min_length=1, max_length=300)
    operator: Literal["eq", "le", "ge"] = "le"
    right: str = Field(min_length=1, max_length=300)
    unit: Literal["数", "套", "人", "组", "元", "元/套", "分钟", "小时", "%"] = "数"
    hard: bool = False


class Claim(StrictModel):
    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,59}$")
    text: str = Field(min_length=1, max_length=3000)
    kind: Literal["reported_fact", "inference", "assumption"] = "inference"
    status: Literal["active", "revised", "withdrawn"] = "active"
    basis: str = Field(default="", max_length=2000)
    change_reason: str = Field(default="", max_length=1000)


class Question(StrictModel):
    source_artifact_id: str | None = None
    owner_decision: bool = False
    decision_for_artifact_id: str | None = None
    requires_external: bool = False
    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,59}$")
    claim: str = Field(default="", max_length=200)
    original: str = Field(default="", max_length=2000)
    question: str = Field(min_length=1, max_length=2000)
    resolution: str = Field(default="", max_length=1500)
    status: Literal[
        "open",
        "answered",
        "needs_revision",
        "pending_verification",
        "disputed",
        "closed",
        "not_applicable",
        "accepted_risk",
    ] = "open"
    basis: str = Field(default="", max_length=2000)
    blocks_stage: str = Field(default="", max_length=100)
    verification: Literal["not_verified", "calculation", "reported_evidence"] = "not_verified"

    @model_validator(mode="after")
    def explained_disposition(self):
        if self.status == "pending_verification":
            self.requires_external = True
        if self.status in {"closed", "not_applicable", "accepted_risk"} and not self.basis.strip():
            raise ValueError("关闭、不适用或接受风险时需要保留依据")
        return self


class Experience(StrictModel):
    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,59}$")
    lesson: str = Field(min_length=1, max_length=2000)
    scope: str = Field(default="仅本任务", max_length=200)
    basis: str = Field(min_length=1, max_length=2000)
    status: Literal["candidate", "adopted", "withdrawn"] = "candidate"
    expires_when: str = Field(default="", max_length=500)


class ReviewChain(StrictModel):
    root_conversation_id: str
    root_execution_id: str
    candidate_artifact_id: str
    phase: Literal["review", "revise"]
    cycle: int = Field(ge=1, le=3)


class ImprovementDraft(StrictModel):
    scope_kind: Literal["task", "project", "role"] = "task"
    scope_id: str
    id: str
    agent_id: str
    base_version_id: str
    base_revision: int
    experience_keys: list[str] = Field(max_length=8)
    additional_sop: str = Field(max_length=10000)
    status: Literal["draft", "published"] = "draft"
    published_version_id: str | None = None


class ImprovementCreate(StrictModel):
    expected_revision: int = Field(ge=0)
    agent_id: str
    experience_keys: list[str] = Field(min_length=1, max_length=8)


class ImprovementApply(StrictModel):
    expected_revision: int = Field(ge=1)
    additional_sop: str = Field(min_length=1, max_length=10000)


class LearnedRule(StrictModel):
    source_conversation_kind: Literal["workspace", "private"] = "workspace"
    source_conversation_id: str
    id: str
    scope_kind: Literal["task", "project", "role"]
    scope_id: str
    notebook_revision_id: str
    draft_id: str
    content_hash: str


class Notebook(StrictModel):
    share_project_parameters: bool = False
    improvements: list[ImprovementDraft] = Field(default_factory=list, max_length=20)
    allow_partial_sources: bool = False
    claims: list[Claim] = Field(default_factory=list, max_length=60)
    auto_review: bool = False
    review_agent_id: str | None = None
    revision_agent_id: str | None = None
    max_review_cycles: int = Field(default=1, ge=1, le=3)
    review_chain: ReviewChain | None = None
    required_task_ids: list[str] = Field(default_factory=list, max_length=20)
    parameters: list[Parameter] = Field(default_factory=list, max_length=60)
    checks: list[NumericCheck] = Field(default_factory=list, max_length=30)
    questions: list[Question] = Field(default_factory=list, max_length=60)
    experiences: list[Experience] = Field(default_factory=list, max_length=40)
    target_stage: str = Field(default="交付", min_length=1, max_length=100)
    adopted_artifact_id: str | None = None

    @model_validator(mode="after")
    def unique_keys(self):
        for values in (self.claims, self.parameters, self.checks, self.questions, self.experiences):
            if len({v.key for v in values}) != len(values):
                raise ValueError("同类记录的编号不能重复")
        self.required_task_ids = list(dict.fromkeys(self.required_task_ids))
        return self


class NotebookUpdate(StrictModel):
    expected_revision: int = Field(ge=0)
    data: Notebook


class SkillProfile(StrictModel):
    purpose: str = Field(default="", max_length=2000)
    use_when: str = Field(default="", max_length=2000)
    avoid_when: str = Field(default="", max_length=2000)
    inputs: str = Field(default="", max_length=2000)
    output: str = Field(default="", max_length=2000)
    dependencies: str = Field(default="", max_length=2000)
    verification: str = Field(default="", max_length=2000)


class ProfileUpdate(StrictModel):
    expected_revision: int = Field(ge=0)
    data: SkillProfile


class SkillDecision(StrictModel):
    skill_id: str
    use: bool
    reason: str = Field(min_length=1, max_length=600)


class WorkPlan(StrictModel):
    approach: str = Field(min_length=1, max_length=2000)
    skills: list[SkillDecision] = Field(default_factory=list, max_length=12)


class CheckpointResult(StrictModel):
    key: str
    status: Literal["addressed", "pending", "not_applicable"]
    evidence: str = Field(default="", max_length=2000)


class CalculationRequest(StrictModel):
    purpose: str = Field(min_length=1, max_length=500)
    parameters: list[Parameter] = Field(default_factory=list, max_length=60)
    checks: list[NumericCheck] = Field(default_factory=list, max_length=30)


class SkillApplication(StrictModel):
    skill_id: str
    status: Literal["applied", "partial", "not_applicable"]
    evidence: str = Field(default="", max_length=2000)
    reason: str = Field(default="", max_length=1000)


class WorkSubmission(StrictModel):
    claims: list[Claim] = Field(default_factory=list, max_length=60)
    calculation_ids: list[str] = Field(default_factory=list, max_length=10)
    skill_results: list[SkillApplication] = Field(default_factory=list, max_length=12)
    body: str = Field(min_length=1, max_length=100000)
    outcome: Literal["ready", "partial", "needs_revision", "needs_evidence"]
    checkpoints: list[CheckpointResult] = Field(default_factory=list, max_length=20)
    questions: list[Question] = Field(default_factory=list, max_length=60)
    lessons: list[str] = Field(default_factory=list, max_length=8)


class Reanalysis(StrictModel):
    use_current_notebook: bool = True
    execution_id: str
    mode: Literal["original", "latest", "new"] = "original"
    content: str = Field(
        default="重新独立分析原始资料，排除上一轮答案。", min_length=1, max_length=20000
    )
    allow_partial: bool = False


class ReviewRequest(StrictModel):
    artifact_id: str
    agent_id: str
    action: Literal["review", "revise"] = "review"
    instruction: str = Field(default="", max_length=5000)


class FinalizeRevision(StrictModel):
    artifact_id: str
    expected_revision: int = Field(ge=0)


class ComparisonRequest(StrictModel):
    execution_id: str
    agent_version_ids: list[str] = Field(min_length=2, max_length=4)
