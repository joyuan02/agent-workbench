import { useState } from "react";
import { ErrorNote } from "../../components/ui";
import type { Conversation } from "../../conversations/types";
import type { Agent } from "../../types";
import type { Definition, Link, SourceKind, Step, Workflow } from "./types";

export function WorkflowEditor({
  flow,
  agents,
  tasks,
  save,
  busy,
}: {
  flow: Workflow;
  agents: Agent[];
  tasks: Conversation[];
  save: (flow: Workflow) => Promise<void>;
  busy: boolean;
}) {
  const [draft, setDraft] = useState(flow);
  const [error, setError] = useState("");
  const [json, setJson] = useState<string>();
  const [sourceName, setSourceName] = useState("");
  const [sourceKind, setSourceKind] = useState<SourceKind>("attachment");
  const definition = draft.definition;
  const update = (definition: Definition) =>
    setDraft((value) => ({ ...value, definition }));
  const updateStep = (key: string, change: Partial<Step>) =>
    update({
      ...definition,
      nodes: definition.nodes.map((node) =>
        node.key === key ? { ...node, ...change } : node,
      ),
    });

  function addStep(kind: Step["kind"]) {
    const keys = new Set(definition.nodes.map((node) => node.key));
    let index = definition.nodes.length + 1;
    while (keys.has(`step${index}`)) index += 1;
    const key = `step${index}`;
    const node: Step = {
      key,
      kind,
      title: {
        agent: "新智能体步骤",
        human_input: "人工输入",
        review: "成果确认",
      }[kind],
      depends_on: [],
      inputs: {},
    };
    if (kind === "agent")
      Object.assign(node, {
        role_key: key,
        instruction: "请按照项目要求交付成果。",
        output_key: "report",
      });
    if (kind === "human_input")
      Object.assign(node, {
        output_key: "values",
        fields: [
          { key: "note", label: "补充信息", type: "text", required: true },
        ],
      });
    if (kind === "review") {
      const previous = [...definition.nodes]
        .reverse()
        .find((entry) => entry.kind === "agent");
      node.final = !definition.nodes.some((entry) => entry.final);
      if (previous?.output_key) {
        node.depends_on = node.final
          ? definition.nodes.map((entry) => entry.key)
          : [previous.key];
        node.inputs = {
          candidate: {
            node_key: previous.key,
            output_key: previous.output_key,
          },
        };
        node.review_input_key = "candidate";
      }
    }
    update({
      ...definition,
      nodes: [...definition.nodes, node],
      roles:
        kind === "agent"
          ? [...definition.roles, { key, label: `${node.title} ${index}` }]
          : definition.roles,
    });
  }

  function setLink(node: Step, input: string, value: string) {
    const inputs = { ...node.inputs };
    if (!value) delete inputs[input];
    else if (value.startsWith("source/"))
      inputs[input] = { source_key: value.slice(7) };
    else {
      const [, key, output] = value.split("/");
      inputs[input] = { node_key: key, output_key: output };
    }
    const link = inputs[input];
    updateStep(node.key, {
      inputs,
      depends_on:
        link && "node_key" in link
          ? [...new Set([...node.depends_on, link.node_key])]
          : node.depends_on,
    });
  }

  async function commit() {
    try {
      setError("");
      const parsed =
        json === undefined ? definition : (JSON.parse(json) as Definition);
      const nodeKeys = new Set(parsed.nodes.map((node) => node.key));
      const roles = new Set(parsed.roles.map((role) => role.key));
      await save({
        ...draft,
        definition: parsed,
        mapping: Object.fromEntries(
          Object.entries(draft.mapping).filter(
            ([key, value]) => nodeKeys.has(key) && value,
          ),
        ),
        role_bindings: Object.fromEntries(
          Object.entries(draft.role_bindings).filter(
            ([key, value]) => roles.has(key) && value,
          ),
        ),
      });
    } catch (cause) {
      setError(String(cause instanceof Error ? cause.message : cause));
    }
  }

  const linkValue = (link?: Link) =>
    !link
      ? ""
      : "source_key" in link
        ? `source/${link.source_key}`
        : `node/${link.node_key}/${link.output_key}`;
  return (
    <section className="workflow-stack" aria-label="工作流编辑器">
      <label>
        流程名称
        <input
          value={draft.title}
          onChange={(event) =>
            setDraft({ ...draft, title: event.target.value })
          }
          maxLength={200}
        />
      </label>
      <h3>分配职责</h3>
      {definition.roles.map((role) => (
        <label key={role.key}>
          {role.label}
          <select
            value={draft.role_bindings[role.key] || ""}
            onChange={(event) =>
              setDraft({
                ...draft,
                role_bindings: {
                  ...draft.role_bindings,
                  [role.key]: event.target.value,
                },
              })
            }
          >
            <option value="">选择你创建的智能体</option>
            {agents.map((agent) => (
              <option key={agent.id} value={agent.version_id}>
                {agent.name} · v{agent.revision}
              </option>
            ))}
            {draft.role_bindings[role.key] &&
              !agents.some(
                (agent) => agent.version_id === draft.role_bindings[role.key],
              ) && (
                <option value={draft.role_bindings[role.key]}>
                  已绑定的历史版本
                </option>
              )}
          </select>
        </label>
      ))}
      <details className="workflow-card">
        <summary>声明运行时资料</summary>
        <div className="workflow-stack">
          {definition.sources.map((source) => (
            <div className="workflow-actions" key={source.key}>
              <span>
                {source.key} ·{" "}
                {
                  { attachment: "附件", artifact: "成果", material: "材料" }[
                    source.kind
                  ]
                }
              </span>
              <button
                className="button"
                onClick={() =>
                  update({
                    ...definition,
                    sources: definition.sources.filter(
                      (item) => item.key !== source.key,
                    ),
                    nodes: definition.nodes.map((item) => ({
                      ...item,
                      inputs: Object.fromEntries(
                        Object.entries(item.inputs).filter(
                          ([, link]) =>
                            !(
                              "source_key" in link &&
                              link.source_key === source.key
                            ),
                        ),
                      ),
                    })),
                  })
                }
              >
                移除来源
              </button>
            </div>
          ))}
          <div className="workflow-actions">
            <input
              aria-label="资料标识"
              placeholder="例如 brief"
              value={sourceName}
              onChange={(event) => setSourceName(event.target.value)}
            />
            <select
              aria-label="资料类型"
              value={sourceKind}
              onChange={(event) =>
                setSourceKind(event.target.value as SourceKind)
              }
            >
              <option value="attachment">附件</option>
              <option value="artifact">成果</option>
              <option value="material">材料</option>
            </select>
            <button
              className="button"
              disabled={
                !/^[a-zA-Z0-9_-]{1,60}$/.test(sourceName) ||
                definition.sources.some((source) => source.key === sourceName)
              }
              onClick={() => {
                update({
                  ...definition,
                  sources: [
                    ...definition.sources,
                    { key: sourceName, kind: sourceKind },
                  ],
                });
                setSourceName("");
              }}
            >
              添加资料项
            </button>
          </div>
        </div>
      </details>
      <h3>步骤与交接</h3>
      {definition.nodes.map((node) => (
        <details className="workflow-card" key={node.key}>
          <summary>
            {node.title} <small>{node.key}</small>
          </summary>
          <div className="workflow-stack">
            <label>
              步骤名称
              <input
                value={node.title}
                onChange={(event) =>
                  updateStep(node.key, { title: event.target.value })
                }
              />
            </label>
            <label>
              对应任务
              <select
                value={draft.mapping[node.key] || ""}
                onChange={(event) =>
                  setDraft({
                    ...draft,
                    mapping: {
                      ...draft.mapping,
                      [node.key]: event.target.value,
                    },
                  })
                }
              >
                <option value="">保存时新建任务</option>
                {tasks
                  .filter(
                    (item) =>
                      item.id !== flow.parent_conversation_id &&
                      (!Object.values(draft.mapping).includes(item.id) ||
                        item.id === draft.mapping[node.key]),
                  )
                  .map((item) => (
                    <option value={item.id} key={item.id}>
                      {item.task_code} {item.title}
                    </option>
                  ))}
                {draft.mapping[node.key] &&
                  !tasks.some(
                    (item) => item.id === draft.mapping[node.key],
                  ) && (
                    <option value={draft.mapping[node.key]}>
                      保留当前任务
                    </option>
                  )}
              </select>
            </label>
            {node.kind === "agent" && (
              <>
                <label>
                  职责
                  <select
                    value={node.role_key || ""}
                    onChange={(event) =>
                      updateStep(node.key, { role_key: event.target.value })
                    }
                  >
                    <option value="">选择职责</option>
                    {definition.roles.map((role) => (
                      <option key={role.key} value={role.key}>
                        {role.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  执行指令
                  <textarea
                    rows={3}
                    value={node.instruction}
                    onChange={(event) =>
                      updateStep(node.key, { instruction: event.target.value })
                    }
                  />
                </label>
                <label className="workflow-check">
                  <input
                    type="checkbox"
                    checked={node.use_project_background !== false}
                    onChange={(event) =>
                      updateStep(node.key, {
                        use_project_background: event.target.checked,
                      })
                    }
                  />
                  使用项目背景
                </label>
                <label className="workflow-check">
                  <input
                    type="checkbox"
                    checked={node.use_shared_parameters !== false}
                    onChange={(event) =>
                      updateStep(node.key, {
                        use_shared_parameters: event.target.checked,
                      })
                    }
                  />
                  使用共享参数
                </label>
              </>
            )}
            {node.kind !== "review" && (
              <label>
                输出名称
                <input
                  value={node.output_key || ""}
                  onChange={(event) =>
                    updateStep(node.key, { output_key: event.target.value })
                  }
                />
              </label>
            )}
            {node.kind === "human_input" && (
              <fieldset>
                <legend>表单字段</legend>
                {node.fields?.map((field, index) => (
                  <div className="workflow-actions" key={index}>
                    <input
                      aria-label="字段标识"
                      value={field.key}
                      onChange={(event) =>
                        updateStep(node.key, {
                          fields: node.fields?.map((entry, i) =>
                            i === index
                              ? { ...entry, key: event.target.value }
                              : entry,
                          ),
                        })
                      }
                    />
                    <input
                      aria-label="字段名称"
                      value={field.label}
                      onChange={(event) =>
                        updateStep(node.key, {
                          fields: node.fields?.map((entry, i) =>
                            i === index
                              ? { ...entry, label: event.target.value }
                              : entry,
                          ),
                        })
                      }
                    />
                    <select
                      aria-label="字段类型"
                      value={field.type}
                      onChange={(event) =>
                        updateStep(node.key, {
                          fields: node.fields?.map((entry, i) =>
                            i === index
                              ? {
                                  ...entry,
                                  type: event.target.value as typeof field.type,
                                }
                              : entry,
                          ),
                        })
                      }
                    >
                      <option value="text">文字</option>
                      <option value="number">数值</option>
                      <option value="boolean">是否</option>
                    </select>
                    <button
                      className="button"
                      type="button"
                      onClick={() =>
                        updateStep(node.key, {
                          fields: node.fields?.filter((_, i) => i !== index),
                        })
                      }
                    >
                      移除字段
                    </button>
                  </div>
                ))}
                <button
                  className="button"
                  onClick={() =>
                    updateStep(node.key, {
                      fields: [
                        ...(node.fields || []),
                        {
                          key: `field${Date.now()}`,
                          label: "新字段",
                          type: "text",
                          required: true,
                        },
                      ],
                    })
                  }
                >
                  添加字段
                </button>
              </fieldset>
            )}
            <fieldset>
              <legend>
                等待哪些步骤{" "}
                <span title="等待决定何时开始。下方成果引用决定可以读取什么。">
                  ⓘ
                </span>
              </legend>
              {definition.nodes
                .filter((entry) => entry.key !== node.key)
                .map((entry) => (
                  <label className="workflow-check" key={entry.key}>
                    <input
                      type="checkbox"
                      checked={node.depends_on.includes(entry.key)}
                      onChange={(event) =>
                        updateStep(node.key, {
                          depends_on: event.target.checked
                            ? [...node.depends_on, entry.key]
                            : node.depends_on.filter(
                                (key) => key !== entry.key,
                              ),
                        })
                      }
                    />
                    {entry.title}
                  </label>
                ))}
            </fieldset>
            <fieldset>
              <legend>会读取哪些资料</legend>
              {[...new Set([...Object.keys(node.inputs), "new_input"])].map(
                (input) => (
                  <div className="workflow-stack" key={input}>
                    <label>
                      {input === "new_input" ? "添加来源" : input}
                      <select
                        value={
                          input === "new_input"
                            ? ""
                            : linkValue(node.inputs[input])
                        }
                        onChange={(event) =>
                          setLink(
                            node,
                            input === "new_input"
                              ? `input${Date.now()}`
                              : input,
                            event.target.value,
                          )
                        }
                      >
                        <option value="">
                          {input === "new_input" ? "选择来源" : "移除来源"}
                        </option>
                        {definition.sources.map((source) => (
                          <option
                            key={source.key}
                            value={`source/${source.key}`}
                          >
                            {source.key} · 项目资料
                          </option>
                        ))}
                        {definition.nodes
                          .filter(
                            (entry) =>
                              entry.key !== node.key && entry.output_key,
                          )
                          .map((entry) => (
                            <option
                              key={entry.key}
                              value={`node/${entry.key}/${entry.output_key}`}
                            >
                              {entry.title} · {entry.output_key}
                            </option>
                          ))}
                      </select>
                    </label>
                    {(() => {
                      const link = node.inputs[input];
                      if (!link || !("node_key" in link)) return null;
                      const gates = definition.nodes.filter((gate) => {
                        const candidate =
                          gate.inputs[gate.review_input_key || ""];
                        return (
                          gate.key !== node.key &&
                          gate.kind === "review" &&
                          candidate &&
                          "node_key" in candidate &&
                          candidate.node_key === link.node_key &&
                          candidate.output_key === link.output_key
                        );
                      });
                      if (!gates.length) return null;
                      return (
                        <label>
                          读取前需要确认
                          <select
                            value={link.approved_by || ""}
                            onChange={(event) => {
                              const gate = event.target.value;
                              updateStep(node.key, {
                                inputs: {
                                  ...node.inputs,
                                  [input]: {
                                    ...link,
                                    approved_by: gate || null,
                                  },
                                },
                                depends_on: gate
                                  ? [...new Set([...node.depends_on, gate])]
                                  : node.depends_on,
                              });
                            }}
                          >
                            <option value="">交付后可读取</option>
                            {gates.map((gate) => (
                              <option key={gate.key} value={gate.key}>
                                {gate.title}
                              </option>
                            ))}
                          </select>
                        </label>
                      );
                    })()}
                  </div>
                ),
              )}
            </fieldset>
            {node.kind === "review" && (
              <>
                <label>
                  待确认成果
                  <select
                    value={node.review_input_key || ""}
                    onChange={(event) =>
                      updateStep(node.key, {
                        review_input_key: event.target.value,
                      })
                    }
                  >
                    <option value="">从引用中选择</option>
                    {Object.keys(node.inputs).map((name) => (
                      <option key={name}>{name}</option>
                    ))}
                  </select>
                </label>
                <label className="workflow-check">
                  <input
                    type="checkbox"
                    checked={node.final || false}
                    onChange={(event) =>
                      updateStep(node.key, { final: event.target.checked })
                    }
                  />
                  作为最终验收
                </label>
              </>
            )}
            <button
              className="button"
              onClick={() =>
                update({
                  ...definition,
                  nodes: definition.nodes
                    .filter((entry) => entry.key !== node.key)
                    .map((entry) => ({
                      ...entry,
                      depends_on: entry.depends_on.filter(
                        (key) => key !== node.key,
                      ),
                      inputs: Object.fromEntries(
                        Object.entries(entry.inputs).filter(
                          ([, link]) =>
                            !(
                              "node_key" in link &&
                              (link.node_key === node.key ||
                                link.approved_by === node.key)
                            ),
                        ),
                      ),
                    })),
                })
              }
            >
              移除步骤
            </button>
          </div>
        </details>
      ))}
      <div className="workflow-actions">
        <button className="button" onClick={() => addStep("agent")}>
          添加智能体步骤
        </button>
        <button className="button" onClick={() => addStep("human_input")}>
          添加人工输入
        </button>
        <button className="button" onClick={() => addStep("review")}>
          添加成果确认
        </button>
      </div>
      <details>
        <summary>高级定义与静态资料声明</summary>
        <textarea
          aria-label="工作流定义 JSON"
          rows={12}
          spellCheck={false}
          value={json ?? JSON.stringify(definition, null, 2)}
          onChange={(event) => setJson(event.target.value)}
        />
        <button
          className="button"
          onClick={() => {
            try {
              if (json) {
                const value = JSON.parse(json) as Definition;
                if (
                  !Array.isArray(value.nodes) ||
                  !Array.isArray(value.roles) ||
                  !Array.isArray(value.sources)
                )
                  throw new Error("缺少节点、职责或资料定义");
                update(value);
                setJson(undefined);
                setError("");
              }
            } catch (cause) {
              setError(String(cause));
            }
          }}
        >
          应用定义
        </button>
      </details>
      <ErrorNote message={error} />
      <button
        className="button primary"
        disabled={busy || !draft.title.trim()}
        onClick={() => void commit()}
      >
        保存工作流
      </button>
    </section>
  );
}
