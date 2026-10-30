import { useEffect, useRef, useState } from "react";
import { patch, post } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Field, Modal } from "../components/ui";
import { useNavigation } from "../framework/NavigationContext";
import type { Agent } from "../types";
import type { Conversation } from "../conversations/types";
import type { Project, SearchPage } from "../projects/types";
import { RuleEditor, StrategyEditor } from "./RuleEditor";
import {
  clone,
  identifier,
  type AgentPlan,
  type CenterRecord,
  type NegotiationPolicy,
  type NegotiationScenario,
  type Position,
  type RuleEnvironment,
  type Strategy,
  type Template,
} from "./types";

type WizardState = {
  templateId: string;
  title: string;
  projectId: string;
  mode: "rules" | "negotiation" | "agent";
  cases: RuleEnvironment[];
  positions: Record<string, Position>;
  strategies: Strategy[];
  agentPlans: AgentPlan[];
  repetitions: number;
  instruction: string;
  negScenario: NegotiationScenario;
  negCases: number;
  negPolicies: NegotiationPolicy[];
  includeBaseline: boolean;
  linkedTask: string;
};
const defaults: NegotiationScenario = {
  buyer_min: 80,
  buyer_max: 140,
  seller_min: 65,
  seller_max: 125,
  max_rounds: 8,
  seed: 42,
};
function base(template: Template, projectId: string): WizardState {
  const d = template.definition;
  return {
    templateId: template.id,
    title:
      template.kind === "negotiation"
        ? "采购谈判：固定报价与逐步让步"
        : template.title + "策略比较",
    projectId:
      projectId === "all" || projectId === "unassigned" ? "" : projectId,
    mode: template.kind,
    cases: d.environment ? [clone(d.environment)] : [],
    positions: clone(d.positions ?? {}),
    strategies: clone(d.strategies ?? []),
    agentPlans: [{ key: identifier(), name: "智能体方案一", bindings: [] }],
    repetitions: 1,
    instruction: "观察场景，依据可见规则选择动作，完成目标并核对最终状态。",
    negScenario: clone(d.scenario ?? defaults),
    negCases: d.cases ?? 30,
    negPolicies: clone(
      d.policies ?? [
        {
          key: "baseline",
          name: "固定报价",
          kind: "fixed",
          initial_fraction: d.initial_fraction ?? 0.55,
          concession_step: 0,
          accept_counter: true,
        },
        {
          key: "candidate",
          name: "逐步让步",
          kind: "concession",
          initial_fraction: d.initial_fraction ?? 0.55,
          concession_step: d.concession_step ?? 0.07,
          accept_counter: true,
        },
      ],
    ),
    includeBaseline: true,
    linkedTask: "",
  };
}
function positionsFor(env: RuleEnvironment) {
  return {
    planner: {
      observed_keys: Object.keys(env.initial),
      action_names: env.actions.map((a) => a.name),
    },
  };
}
function copied(
  record: CenterRecord,
  templates: Template[],
  projectId: string,
): WizardState {
  const config = record.config ?? {};
  const meta = (config._center ?? {}) as Record<string, unknown>;
  const template =
    templates.find((t) => t.id === meta.template_id) ??
    templates.find(
      (t) =>
        t.id === (record.kind === "negotiation" ? "negotiation" : "custom"),
    )!;
  const result = base(template, record.project_id ?? projectId);
  result.title = record.title + " · 副本";
  if (record.kind === "negotiation") {
    result.negScenario = clone(config.scenario as NegotiationScenario);
    result.negCases = Number(config.cases);
    result.negPolicies = clone(config.policies as NegotiationPolicy[]);
  } else {
    result.cases = clone(config.cases as RuleEnvironment[]);
    result.strategies = clone(
      (config.strategies ?? template.definition.strategies ?? []) as Strategy[],
    );
    result.positions = clone(
      (config.positions ?? positionsFor(result.cases[0])) as Record<
        string,
        Position
      >,
    );
    result.repetitions = Number(config.repetitions ?? 1);
    if (record.kind === "agent") {
      result.mode = "agent";
      result.agentPlans = clone(config.agent_plans as AgentPlan[]);
      result.instruction = String(config.instruction ?? result.instruction);
      result.includeBaseline = config.include_baseline !== false;
    }
  }
  return result;
}
function restore(key: string) {
  try {
    return JSON.parse(
      sessionStorage.getItem(key) ?? "null",
    ) as WizardState | null;
  } catch {
    return null;
  }
}

export function ExperimentWizard({
  projectId,
  templates,
  initial,
  templateId,
  editTemplate,
  onClose,
  onCreated,
  onTemplateSaved,
}: {
  projectId: string;
  templates: Template[];
  initial?: CenterRecord;
  templateId?: string;
  editTemplate?: Template;
  onClose: () => void;
  onCreated: (record: CenterRecord) => void;
  onTemplateSaved: () => void;
}) {
  const draftKey = "workbench-experiment-draft-" + projectId;
  const [state, setState] = useState<WizardState>(() =>
    editTemplate
      ? {
          ...base(editTemplate, editTemplate.project_id ?? "unassigned"),
          title: editTemplate.title,
        }
      : initial
        ? copied(initial, templates, projectId)
        : templateId
          ? base(
              templates.find((t) => t.id === templateId)!,
              projectId,
            )
          : (restore(draftKey) ??
            base(
              templates.find((t) => t.id === "negotiation")!,
              projectId,
            )),
  );
  const [step, setStep] = useState(0);
  const [caseIndex, setCaseIndex] = useState(0);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [importText, setImportText] = useState("");
  const projects = useQuery<Project[]>("/projects");
  const agents = useQuery<Agent[]>("/agents", 5000);
  const navigation = useNavigation();
  const linked = useQuery<SearchPage>(
    "/task-search?limit=100&project_id=" + (state.projectId || "unassigned"),
  );
  const pending = useRef<{ fingerprint: string; key: string } | undefined>(
    undefined,
  );
  const template =
    templates.find((t) => t.id === state.templateId) ??
    templates.find((t) => t.id === "custom")!;
  const environment = state.cases[caseIndex] ?? state.cases[0];
  const update = (values: Partial<WizardState>) => {
    setState((s) => ({ ...s, ...values }));
    setError(undefined);
  };
  useEffect(() => {
    try {
      sessionStorage.setItem(draftKey, JSON.stringify(state));
    } catch {
      /* Current in-memory state remains available. */
    }
  }, [draftKey, state]);
  const changeEnvironment = (next: RuleEnvironment) => {
    const old = environment;
    const cases = state.cases.map((c, i) => (i === caseIndex ? next : c));
    const allVisible =
      Object.keys(state.positions).length === 1 &&
      state.positions.planner &&
      JSON.stringify([...state.positions.planner.observed_keys].sort()) ===
        JSON.stringify(Object.keys(old.initial).sort()) &&
      state.positions.planner.action_names.length === old.actions.length;
    update({
      cases,
      positions: allVisible
        ? positionsFor(next)
        : Object.fromEntries(
            Object.entries(state.positions).map(([name, p]) => [
              name,
              {
                observed_keys: p.observed_keys.filter((k) => k in next.initial),
                action_names: p.action_names.filter((k) =>
                  next.actions.some((a) => a.name === k),
                ),
              },
            ]),
          ),
    });
  };
  const importJson = () => {
    try {
      const raw = JSON.parse(importText) as Record<string, unknown>;
      let next = base(
        templates.find((t) => t.id === "custom")!,
        state.projectId,
      );
      next.title = typeof raw.title === "string" ? raw.title : "导入实验";
      if (
        raw.scenario &&
        typeof raw.cases === "number" &&
        Array.isArray(raw.policies)
      ) {
        next = base(
          templates.find((t) => t.id === "negotiation")!,
          state.projectId,
        );
        next.title = String(raw.title ?? "导入谈判实验");
        next.negScenario = raw.scenario as NegotiationScenario;
        next.negCases = raw.cases;
        next.negPolicies = raw.policies as NegotiationPolicy[];
      } else if (Array.isArray(raw.cases) && Array.isArray(raw.strategies)) {
        next.cases = (raw.cases as RuleEnvironment[]).map((c) => ({
          ...c,
          max_steps: c.max_steps ?? 30,
        }));
        next.strategies = raw.strategies as Strategy[];
        next.repetitions = Number(raw.repetitions ?? 1);
        next.positions = positionsFor(next.cases[0]);
      } else if (raw.environment && raw.positions) {
        next.cases = [
          {
            ...(raw.environment as RuleEnvironment),
            max_steps: (raw.environment as RuleEnvironment).max_steps ?? 30,
          },
        ];
        next.positions = raw.positions as Record<string, Position>;
        const first = next.cases[0].actions[0]?.name ?? "";
        next.strategies = [
          { key: identifier(), name: "方案一", actions: first ? [first] : [] },
          {
            key: identifier(),
            name: "方案二",
            actions: first ? [first, first] : [],
          },
        ];
      } else throw new Error("type");
      if (!next.cases.length && next.mode !== "negotiation")
        throw new Error("cases");
      update(next);
      setCaseIndex(0);
      setNotice(
        "已识别输入类型并载入表单。请检查参数、参与方案和位置，再运行。默认导入不会修改原场景或历史结果。",
      );
    } catch {
      setError(
        "无法导入：请提供完整的谈判实验、规则场景或策略比较 JSON，并检查引号、逗号、状态和动作定义。",
      );
    }
  };
  const missingAgents = state.agentPlans.flatMap((plan) =>
    plan.bindings
      .map((b) => agents.data?.find((a) => a.id === b.agent_id))
      .filter(
        (a) =>
          a &&
          !["scenario.observe", "scenario.act"].every((cap) =>
            a.config.capability_ids?.includes(cap),
          ),
      ),
  );
  const validate = () => {
    if (!state.title.trim()) throw new Error("请填写实验名称");
    if (state.mode !== "negotiation") {
      if (
        !state.cases.length ||
        state.cases.some(
          (c) => !Object.keys(c.goals_at_least).length || !c.actions.length,
        )
      )
        throw new Error("每个案例至少需要一个目标和一个动作");
      if (state.mode === "rules" && state.strategies.length < 2)
        throw new Error("请配置至少两个比较方案");
      if (
        state.mode === "agent" &&
        (state.agentPlans.some(
          (p) =>
            !p.bindings.length ||
            p.bindings.some((b) => !b.agent_id || !b.position),
        ) ||
          missingAgents.length)
      )
        throw new Error(
          "请给每个智能体方案选择成员和位置，并在智能体功能中启用“观察场景”和“执行场景动作”",
        );
    }
  };
  const payload = () => ({
    title: state.title.trim(),
    project_id: state.projectId || null,
    template_id: state.templateId,
    template_revision: template.revision,
    mode: state.mode,
    ...(state.mode === "negotiation"
      ? {
          negotiation: {
            title: state.title,
            scenario: state.negScenario,
            cases: state.negCases,
            policies: state.negPolicies,
          },
        }
      : {
          cases: state.cases,
          positions: state.positions,
          strategies: state.strategies,
          repetitions: state.repetitions,
          agent_plans: state.mode === "agent" ? state.agentPlans : [],
          instruction: state.instruction,
          include_baseline: state.includeBaseline,
        }),
    linked_conversation_id: state.linkedTask || null,
  });
  const run = async () => {
    setBusy(true);
    setError(undefined);
    try {
      validate();
      const data = payload();
      const digest = JSON.stringify(data);
      if (pending.current?.fingerprint !== digest)
        pending.current = { fingerprint: digest, key: crypto.randomUUID() };
      const record = await post<CenterRecord>("/experiment-center", data, {
        "Idempotency-Key": pending.current.key,
      });
      try {
        sessionStorage.removeItem(draftKey);
      } catch {
        /* A successful execution must remain visible even when local storage is unavailable. */
      }
      onCreated(record);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "创建失败");
    } finally {
      setBusy(false);
    }
  };
  const saveTemplate = async () => {
    setBusy(true);
    setError(undefined);
    try {
      const definition =
        state.mode === "negotiation"
          ? {
              scenario: state.negScenario,
              cases: state.negCases,
              policies: state.negPolicies,
              initial_fraction: state.negPolicies[0]?.initial_fraction ?? 0.55,
              concession_step:
                state.negPolicies.find((p) => p.kind === "concession")
                  ?.concession_step ?? 0.07,
            }
          : {
              environment,
              positions: state.positions,
              strategies: state.strategies,
            };
      const templateData = {
        title: editTemplate ? state.title : state.title + "模板",
        kind: template.kind,
        project_id: state.projectId || null,
        definition,
      };
      if (editTemplate)
        await patch("/experiment-templates/" + editTemplate.id, {
          ...templateData,
          expected_revision: editTemplate.revision,
        });
      else await post("/experiment-templates", templateData);
      setNotice(
        "当前规则与方案已另存为模板；本次实验的案例和历史记录保持独立。",
      );
      onTemplateSaved();
      if (editTemplate) {
        try {
          sessionStorage.removeItem(draftKey);
        } catch {
          /* The server copy has been saved. */
        }
        onClose();
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "模板保存失败");
    } finally {
      setBusy(false);
    }
  };
  const total =
    state.mode === "negotiation"
      ? state.negCases * state.negPolicies.length
      : state.cases.length *
        state.repetitions *
        (state.mode === "agent"
          ? state.agentPlans.length
          : state.strategies.length);
  return (
    <Modal
      title={
        editTemplate
          ? "编辑场景模板"
          : initial
            ? "复制实验并修改"
            : "新建场景实验"
      }
      onClose={onClose}
      wide
    >
      <div className="experiment-wizard">
        <div className="wizard-steps" aria-label="创建步骤">
          {["选择模板与配置场景", "参与方案", "检查并运行"].map((label, i) => (
            <button
              key={label}
              className={step === i ? "active" : ""}
              onClick={() => setStep(i)}
            >
              {i + 1}. {label}
            </button>
          ))}
        </div>
        {step === 0 && (
          <>
            <Field label={editTemplate ? "模板名称" : "实验名称"}>
              <input
                required
                maxLength={200}
                value={state.title}
                onChange={(e) => update({ title: e.target.value })}
              />
            </Field>
            <div className="form-grid">
              <Field label="归属项目">
                <select
                  value={state.projectId}
                  onChange={(e) =>
                    update({ projectId: e.target.value, linkedTask: "" })
                  }
                >
                  <option value="">未归类</option>
                  {projects.data
                    ?.filter((p) => !p.archived || p.id === state.projectId)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.title}
                      </option>
                    ))}
                </select>
              </Field>
              <Field
                label="场景模板"
                help="内置模板可直接运行；修改参数产生新实验，已有记录保持原版本。"
              >
                <select
                  value={state.templateId}
                  disabled={!!editTemplate}
                  onChange={(e) => {
                    const t = templates.find((v) => v.id === e.target.value)!;
                    setState(base(t, state.projectId));
                    setCaseIndex(0);
                    setNotice(undefined);
                  }}
                >
                  {templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.title}
                      {t.builtin ? " · 内置" : ` · v${t.revision}`}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <p className="muted">{template.description}</p>
            {template.kind === "negotiation" ? (
              <>
                <div className="form-grid">
                  {(
                    [
                      ["buyer_min", "买方预算下限"],
                      ["buyer_max", "买方预算上限"],
                      ["seller_min", "卖方底价下限"],
                      ["seller_max", "卖方底价上限"],
                      ["max_rounds", "最大回合"],
                      ["seed", "环境随机种子"],
                    ] as const
                  ).map(([key, label]) => (
                    <Field key={key} label={label}>
                      <input
                        type="number"
                        min={key === "seed" ? 0 : 1}
                        max={key === "max_rounds" ? 30 : 2147483647}
                        value={state.negScenario[key]}
                        onChange={(e) =>
                          update({
                            negScenario: {
                              ...state.negScenario,
                              [key]: Number(e.target.value),
                            },
                          })
                        }
                      />
                    </Field>
                  ))}
                </div>
                <Field
                  label="场景数量"
                  help="生成相同的一组初始案例供所有报价策略比较；固定种子可以复现案例。"
                >
                  <input
                    type="number"
                    min={1}
                    max={100}
                    value={state.negCases}
                    onChange={(e) =>
                      update({ negCases: Number(e.target.value) })
                    }
                  />
                </Field>
              </>
            ) : (
              <>
                <div className="case-editor-heading">
                  <Field label="编辑案例">
                    <select
                      value={caseIndex}
                      onChange={(e) => setCaseIndex(Number(e.target.value))}
                    >
                      {state.cases.map((_, i) => (
                        <option key={i} value={i}>
                          案例 {i + 1}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <button
                    type="button"
                    className="button secondary small"
                    disabled={state.cases.length >= 20}
                    onClick={() => {
                      update({ cases: [...state.cases, clone(environment)] });
                      setCaseIndex(state.cases.length);
                    }}
                  >
                    复制为新案例
                  </button>
                  <button
                    type="button"
                    className="text-button"
                    disabled={state.cases.length <= 1}
                    onClick={() => {
                      update({
                        cases: state.cases.filter((_, i) => i !== caseIndex),
                      });
                      setCaseIndex(0);
                    }}
                  >
                    移除此案例
                  </button>
                </div>
                <RuleEditor
                  value={environment}
                  onChange={changeEnvironment}
                  strategies={state.strategies}
                  onStrategiesChange={(strategies) => update({ strategies })}
                />
              </>
            )}
            <details className="advanced">
              <summary>高级：JSON 导入与导出</summary>
              <p className="muted">
                支持原有谈判实验、规则场景和策略比较格式。导入后先检查表单再运行。
              </p>
              <textarea
                className="code-input"
                aria-label="实验 JSON"
                rows={8}
                maxLength={100000}
                value={importText}
                onChange={(e) => setImportText(e.target.value)}
              />
              <div className="button-group">
                <button
                  type="button"
                  className="button secondary small"
                  onClick={importJson}
                >
                  识别并载入表单
                </button>
                <button
                  type="button"
                  className="button secondary small"
                  onClick={() =>
                    setImportText(
                      JSON.stringify(
                        state.mode === "negotiation"
                          ? {
                              title: state.title,
                              scenario: state.negScenario,
                              cases: state.negCases,
                              policies: state.negPolicies,
                            }
                          : {
                              title: state.title,
                              cases: state.cases,
                              strategies: state.strategies,
                              repetitions: state.repetitions,
                            },
                        null,
                        2,
                      ),
                    )
                  }
                >
                  将当前配置放入 JSON 框
                </button>
              </div>
            </details>
          </>
        )}
        {step === 1 && (
          <>
            <Field
              label="参与方式"
              help="规则策略由程序按预设动作运行；智能体参与会调用所选模型，并按实际回执统计用量。"
            >
              <select
                value={state.mode}
                onChange={(e) =>
                  update({ mode: e.target.value as WizardState["mode"] })
                }
              >
                {template.kind === "negotiation" ? (
                  <option value="negotiation">规则策略对比 · 采购谈判</option>
                ) : (
                  <>
                    <option value="rules">规则策略对比 · 无模型费用</option>
                    <option value="agent">智能体参与 · 调用所选模型</option>
                  </>
                )}
              </select>
            </Field>
            {template.kind === "negotiation" ? (
              <div className="form-grid">
                {state.negPolicies.map((policy, index) => (
                  <section className="strategy-form-card" key={policy.key}>
                    <Field label="策略名称">
                      <input
                        value={policy.name}
                        onChange={(e) =>
                          update({
                            negPolicies: state.negPolicies.map((p, i) =>
                              i === index ? { ...p, name: e.target.value } : p,
                            ),
                          })
                        }
                      />
                    </Field>
                    <Field label="初始报价 / 自身预算">
                      <input
                        type="number"
                        min={0.05}
                        max={1}
                        step={0.01}
                        value={policy.initial_fraction}
                        onChange={(e) =>
                          update({
                            negPolicies: state.negPolicies.map((p, i) =>
                              i === index
                                ? {
                                    ...p,
                                    initial_fraction: Number(e.target.value),
                                  }
                                : p,
                            ),
                          })
                        }
                      />
                    </Field>
                    {policy.kind === "concession" && (
                      <Field label="每轮让步 / 自身预算">
                        <input
                          type="number"
                          min={0}
                          max={0.5}
                          step={0.01}
                          value={policy.concession_step}
                          onChange={(e) =>
                            update({
                              negPolicies: state.negPolicies.map((p, i) =>
                                i === index
                                  ? {
                                      ...p,
                                      concession_step: Number(e.target.value),
                                    }
                                  : p,
                              ),
                            })
                          }
                        />
                      </Field>
                    )}
                  </section>
                ))}
              </div>
            ) : (
              <>
                {state.mode === "agent" && (
                  <>
                    <Field
                      label="智能体任务说明"
                      help="只写参与者应知道的任务要求。隐藏状态由服务保管，默认说明和位置工具不会自动包含隐藏信息。"
                    >
                      <textarea
                        rows={3}
                        value={state.instruction}
                        maxLength={5000}
                        onChange={(e) =>
                          update({ instruction: e.target.value })
                        }
                      />
                    </Field>
                    {state.agentPlans.map((plan, index) => (
                      <section className="strategy-form-card" key={plan.key}>
                        <Field label={`智能体方案${index + 1}名称`}>
                          <input
                            value={plan.name}
                            onChange={(e) =>
                              update({
                                agentPlans: state.agentPlans.map((p, i) =>
                                  i === index
                                    ? { ...p, name: e.target.value }
                                    : p,
                                ),
                              })
                            }
                          />
                        </Field>
                        {plan.bindings.map((binding, j) => (
                          <div className="form-grid" key={j}>
                            <Field label={`方案${index + 1}参与智能体${j + 1}`}>
                              <select
                                value={binding.agent_id}
                                onChange={(e) =>
                                  update({
                                    agentPlans: state.agentPlans.map((p, i) =>
                                      i === index
                                        ? {
                                            ...p,
                                            bindings: p.bindings.map((b, k) =>
                                              k === j
                                                ? {
                                                    ...b,
                                                    agent_id: e.target.value,
                                                  }
                                                : b,
                                            ),
                                          }
                                        : p,
                                    ),
                                  })
                                }
                              >
                                <option value="">请选择智能体</option>
                                {agents.data?.map((a) => (
                                  <option key={a.id} value={a.id}>
                                    {a.name}
                                  </option>
                                ))}
                              </select>
                            </Field>
                            <Field label="场景位置">
                              <select
                                value={binding.position}
                                onChange={(e) =>
                                  update({
                                    agentPlans: state.agentPlans.map((p, i) =>
                                      i === index
                                        ? {
                                            ...p,
                                            bindings: p.bindings.map((b, k) =>
                                              k === j
                                                ? {
                                                    ...b,
                                                    position: e.target.value,
                                                  }
                                                : b,
                                            ),
                                          }
                                        : p,
                                    ),
                                  })
                                }
                              >
                                {Object.keys(state.positions).map((name) => (
                                  <option key={name} value={name}>
                                    {name}
                                  </option>
                                ))}
                              </select>
                            </Field>
                            <button
                              className="text-button"
                              onClick={() =>
                                update({
                                  agentPlans: state.agentPlans.map((p, i) =>
                                    i === index
                                      ? {
                                          ...p,
                                          bindings: p.bindings.filter(
                                            (_, k) => k !== j,
                                          ),
                                        }
                                      : p,
                                  ),
                                })
                              }
                            >
                              移除此成员
                            </button>
                          </div>
                        ))}
                        <div className="button-group">
                          <button
                            className="button secondary small"
                            disabled={plan.bindings.length >= 12}
                            onClick={() =>
                              update({
                                agentPlans: state.agentPlans.map((p, i) =>
                                  i === index
                                    ? {
                                        ...p,
                                        bindings: [
                                          ...p.bindings,
                                          {
                                            agent_id: "",
                                            position: Object.keys(
                                              state.positions,
                                            )[0],
                                          },
                                        ],
                                      }
                                    : p,
                                ),
                              })
                            }
                          >
                            添加参与者
                          </button>
                          <button
                            className="text-button"
                            disabled={state.agentPlans.length <= 1}
                            onClick={() =>
                              update({
                                agentPlans: state.agentPlans.filter(
                                  (_, i) => i !== index,
                                ),
                              })
                            }
                          >
                            移除智能体方案
                          </button>
                        </div>
                      </section>
                    ))}
                    <button
                      className="button secondary"
                      disabled={state.agentPlans.length >= 4}
                      onClick={() =>
                        update({
                          agentPlans: [
                            ...state.agentPlans,
                            {
                              key: identifier(),
                              name: `智能体方案${state.agentPlans.length + 1}`,
                              bindings: [],
                            },
                          ],
                        })
                      }
                    >
                      添加智能体对照方案
                    </button>
                    {!!missingAgents.length && (
                      <div className="notice">
                        {missingAgents.map((a) => a!.name).join("、")}
                        尚未启用场景观察和动作功能。
                        <button
                          className="text-button"
                          onClick={() =>
                            navigation?.navigate({
                              kind: "page",
                              page: "agents",
                            })
                          }
                        >
                          前往智能体配置（实验草稿会保留）
                        </button>
                      </div>
                    )}
                    <details className="advanced">
                      <summary>位置的信息与动作范围</summary>
                      <p className="muted">
                        同一试验中的参与者共享环境状态，但只读取自己的位置允许的信息；不同试验使用独立状态。
                      </p>
                      {Object.entries(state.positions).map(
                        ([name, position]) => (
                          <section className="position-editor" key={name}>
                            <strong>{name}</strong>
                            <p>可观察状态</p>
                            {Object.keys(environment.initial).map((key) => (
                              <label className="check-row" key={key}>
                                <input
                                  type="checkbox"
                                  checked={position.observed_keys.includes(key)}
                                  onChange={(e) =>
                                    update({
                                      positions: {
                                        ...state.positions,
                                        [name]: {
                                          ...position,
                                          observed_keys: e.target.checked
                                            ? [...position.observed_keys, key]
                                            : position.observed_keys.filter(
                                                (k) => k !== key,
                                              ),
                                        },
                                      },
                                    })
                                  }
                                />
                                {key}
                              </label>
                            ))}
                            <p>允许动作</p>
                            {environment.actions.map((action) => (
                              <label className="check-row" key={action.name}>
                                <input
                                  type="checkbox"
                                  checked={position.action_names.includes(
                                    action.name,
                                  )}
                                  onChange={(e) =>
                                    update({
                                      positions: {
                                        ...state.positions,
                                        [name]: {
                                          ...position,
                                          action_names: e.target.checked
                                            ? [
                                                ...position.action_names,
                                                action.name,
                                              ]
                                            : position.action_names.filter(
                                                (k) => k !== action.name,
                                              ),
                                        },
                                      },
                                    })
                                  }
                                />
                                {action.name}
                              </label>
                            ))}
                          </section>
                        ),
                      )}
                      <button
                        className="button secondary small"
                        onClick={() => {
                          let name =
                            "position_" +
                            (Object.keys(state.positions).length + 1);
                          while (state.positions[name]) name += "_";
                          update({
                            positions: {
                              ...state.positions,
                              [name]: {
                                observed_keys: Object.keys(environment.initial),
                                action_names: environment.actions.map(
                                  (a) => a.name,
                                ),
                              },
                            },
                          });
                        }}
                      >
                        添加位置
                      </button>
                    </details>
                    <label className="check-row">
                      <input
                        type="checkbox"
                        checked={state.includeBaseline}
                        onChange={(e) =>
                          update({ includeBaseline: e.target.checked })
                        }
                      />
                      同时运行相同案例的规则基线（本地，无模型费用）
                    </label>
                  </>
                )}
                {(state.mode === "rules" || state.includeBaseline) && (
                  <StrategyEditor
                    strategies={state.strategies}
                    actions={environment.actions.map((a) => a.name)}
                    onChange={(strategies) => update({ strategies })}
                  />
                )}
                <details className="advanced">
                  <summary>重复运行设置</summary>
                  <Field
                    label="每个案例重复次数"
                    help="确定性规则的重复不会增加独立样本。智能体的重复用于观察模型输出差异，并产生额外模型请求。"
                  >
                    <input
                      type="number"
                      min={1}
                      max={10}
                      value={state.repetitions}
                      onChange={(e) =>
                        update({ repetitions: Number(e.target.value) })
                      }
                    />
                  </Field>
                </details>
              </>
            )}
            <Field
              label="关联任务（可选）"
              help="建立导航关联。实验结果需要在详情中明确引用后，才会成为任务可选材料。"
            >
              <select
                value={state.linkedTask}
                onChange={(e) => update({ linkedTask: e.target.value })}
              >
                <option value="">暂不关联</option>
                {linked.data?.items.map((task: Conversation) => (
                  <option key={task.id} value={task.id}>
                    {task.task_code} {task.title}
                  </option>
                ))}
              </select>
            </Field>
          </>
        )}
        {step === 2 && (
          <div className="experiment-review">
            <h3>{state.title}</h3>
            <dl>
              <dt>场景模板</dt>
              <dd>
                {template.title} · v{template.revision}
              </dd>
              <dt>归属项目</dt>
              <dd>
                {projects.data?.find((p) => p.id === state.projectId)?.title ??
                  "未归类"}
              </dd>
              <dt>参与方式</dt>
              <dd>{state.mode === "agent" ? "智能体参与" : "规则策略对比"}</dd>
              <dt>执行规模</dt>
              <dd>
                {total} 局；
                {state.mode === "negotiation"
                  ? state.negCases
                  : state.cases.length}{" "}
                个配置案例
              </dd>
              <dt>费用</dt>
              <dd>
                {state.mode === "agent"
                  ? "将调用所选模型；实际用量按回执统计，规则基线无模型费用"
                  : "本地规则运行，无模型调用费用"}
              </dd>
            </dl>
            <p>
              每次运行使用独立初始状态。规则、案例、参与方案和模型配置随执行保存，历史结果不会被改写。
            </p>
            {state.mode === "agent" && (
              <p className="notice">
                启动前会校验智能体功能与模型工具支持；缺项时整次创建回滚。谈判模板暂使用内置规则策略。
              </p>
            )}
            <details>
              <summary>查看提交配置</summary>
              <pre className="json-view">
                {JSON.stringify(payload(), null, 2)}
              </pre>
            </details>
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() => void saveTemplate()}
            >
              {editTemplate
                ? "保存模板修改（历史实验保留原快照）"
                : "将当前规则与方案另存为模板"}
            </button>
          </div>
        )}
        {notice && <p className="notice">{notice}</p>}
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button
            className="button secondary"
            disabled={busy}
            onClick={onClose}
          >
            保留草稿并关闭
          </button>
          {step > 0 && (
            <button
              className="button secondary"
              disabled={busy}
              onClick={() => setStep((s) => s - 1)}
            >
              上一步
            </button>
          )}
          {step < 2 ? (
            <button
              className="button primary"
              onClick={() => {
                try {
                  if (step === 1) validate();
                  setStep((s) => s + 1);
                  setError(undefined);
                } catch (cause) {
                  setError(
                    cause instanceof Error ? cause.message : "请检查配置",
                  );
                }
              }}
            >
              下一步
            </button>
          ) : (
            <button
              className="button primary"
              disabled={busy}
              onClick={() => void (editTemplate ? saveTemplate() : run())}
            >
              {busy
                ? "正在保存…"
                : editTemplate
                  ? "保存模板修改"
                  : "开始对照实验"}
            </button>
          )}
        </div>
      </div>
    </Modal>
  );
}
