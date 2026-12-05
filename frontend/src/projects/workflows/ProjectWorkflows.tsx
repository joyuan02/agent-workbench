import { useEffect, useRef, useState } from "react";
import { post, request } from "../../api";
import type { AttachmentSummary } from "../../attachments/types";
import type { Conversation } from "../../conversations/types";
import { ErrorNote } from "../../components/ui";
import { isDesktop } from "../../desktop/bridge";
import { ProjectFilesDialog } from "../../desktop/ProjectFilesDialog";
import { useQuery } from "../../hooks";
import type { Agent } from "../../types";
import type { SearchPage } from "../types";
import { WorkflowEditor } from "./WorkflowEditor";
import { WorkflowRun } from "./WorkflowRun";
import {
  labels,
  type Binding,
  type Output,
  type Preview,
  type RunSummary,
  type Source,
  type Template,
  type Workflow,
} from "./types";
import "./workflows.css";

type SetupData = {
  mode: "empty" | "template" | "import";
  title: string;
  parent_conversation_id?: string;
  template_version_id?: string;
  role_bindings?: Record<string, string>;
};
type SetupPreview = {
  preview_hash: string;
  tasks: {
    key: string;
    title: string;
    conversation_id: string | null;
    add_member: boolean;
  }[];
};

export function SourcePicker({
  source,
  flow,
  tasks,
  value,
  onChange,
}: {
  source: Source;
  flow: Workflow;
  tasks: Conversation[];
  value: Binding | undefined;
  onChange: (value?: Binding) => void;
}) {
  const [taskId, setTaskId] = useState("");
  const base = taskId ? `/conversations/${taskId}` : null;
  const [projectFiles, setProjectFiles] = useState(false);
  const [importedVersion, setImportedVersion] = useState("");
  const [waitingForParse, setWaitingForParse] = useState(false);
  const projectId = isDesktop()
    ? tasks.find((task) => task.id === taskId)?.project_id
    : null;
  const files = useQuery<AttachmentSummary[]>(
    base && source.kind === "attachment" ? `${base}/attachments` : null,
    waitingForParse ? 1500 : 0,
  );
  const artifacts = useQuery<Output[]>(
    base && source.kind === "artifact"
      ? `${base}/artifacts?current=false`
      : null,
  );
  const materials = useQuery<{ materials: { id: string; name: string }[] }>(
    base && source.kind === "material" ? base : null,
  );
  const [scope, setScope] = useState("");
  const [vision, setVision] = useState(false);
  const [error, setError] = useState("");
  const file = files.data?.find(
    (item) => item.id === value?.id && item.version_id === value.version,
  );
  const imported = files.data?.find(
    (item) => item.version_id === importedVersion,
  );
  const importReady =
    imported?.representation &&
    ["ready", "partial"].includes(imported.representation.status);
  useEffect(() => {
    if (
      imported &&
      (importReady ||
        !["queued", "running", "cancel_requested"].includes(imported.status))
    )
      setWaitingForParse(false);
  }, [imported, importReady]);
  return (
    <div className="workflow-card workflow-stack">
      <strong>{source.key}</strong>
      {
        <>
          <label>
            来源任务
            <select
              value={taskId}
              onChange={(event) => {
                setTaskId(event.target.value);
                setImportedVersion("");
                setWaitingForParse(false);
                onChange(undefined);
                setScope("");
              }}
            >
              <option value="">选择任务</option>
              {(source.kind === "attachment"
                ? tasks.filter((item) =>
                    Object.values(flow.mapping).includes(item.id),
                  )
                : tasks
              ).map((item) => (
                <option key={item.id} value={item.id}>
                  {item.task_code} {item.title}
                </option>
              ))}
            </select>
          </label>
          {source.kind === "material" && (
            <label>
              材料
              <select
                value={value?.id || ""}
                onChange={(event) =>
                  onChange(
                    event.target.value
                      ? { kind: "material", id: event.target.value }
                      : undefined,
                  )
                }
              >
                <option value="">选择材料</option>
                {materials.data?.materials.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {source.kind === "artifact" && (
            <label>
              成果版本
              <select
                value={value?.id || ""}
                onChange={(event) =>
                  onChange(
                    event.target.value
                      ? { kind: "artifact", id: event.target.value }
                      : undefined,
                  )
                }
              >
                <option value="">选择正式成果</option>
                {artifacts.data?.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.title} · v{item.version}
                  </option>
                ))}
              </select>
            </label>
          )}
          {source.kind === "attachment" && (
            <>
              {projectId && (
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => setProjectFiles(true)}
                >
                  从项目文件导入
                </button>
              )}
              {projectId && projectFiles && (
                <ProjectFilesDialog
                  projectId={projectId}
                  destination={{
                    conversationId: taskId,
                    availableCount: 1,
                    availableBytes: 100 * 1024 * 1024,
                    onImport: ([item]) => {
                      if (item) {
                        setImportedVersion(item.version_id);
                        setWaitingForParse(true);
                        if (
                          item.id === value?.id &&
                          item.version_id !== value.version
                        ) {
                          onChange(undefined);
                          setScope("");
                          setVision(false);
                        }
                      }
                      files.refresh();
                      setProjectFiles(false);
                    },
                  }}
                  onClose={() => setProjectFiles(false)}
                />
              )}
              {importedVersion && (
                <p className="muted" role="status">
                  {importReady
                    ? "文件可用，请选择附件版本。"
                    : waitingForParse
                      ? "文件已导入，正在解析。"
                      : "文件尚不可读取，请到来源任务检查附件。"}
                </p>
              )}
              <label>
                已解析附件
                <select
                  value={value?.version || ""}
                  onChange={(event) => {
                    const item = files.data?.find(
                      (entry) => entry.version_id === event.target.value,
                    );
                    onChange(
                      item
                        ? {
                            kind: "attachment",
                            id: item.id,
                            version: item.version_id,
                            scope: {
                              representation_id: item.representation?.id,
                            },
                          }
                        : undefined,
                    );
                    setScope("");
                    setVision(false);
                  }}
                >
                  <option value="">选择附件版本</option>
                  {files.data
                    ?.filter((item) => item.representation)
                    .map((item) => (
                      <option key={item.version_id} value={item.version_id}>
                        {item.name} · v{item.version}
                      </option>
                    ))}
                </select>
              </label>
              {file && (
                <>
                  <label>
                    选取范围 JSON（可选）
                    <input
                      value={scope}
                      placeholder='{"pages":[1,2]}'
                      onChange={(event) => {
                        setScope(event.target.value);
                      }}
                    />
                  </label>
                  <label className="workflow-check">
                    <input
                      type="checkbox"
                      checked={vision}
                      onChange={(event) => setVision(event.target.checked)}
                    />
                    同时读取图像
                  </label>
                  <button
                    type="button"
                    className="button"
                    onClick={() => {
                      try {
                        const selector: unknown = scope.trim()
                          ? JSON.parse(scope)
                          : {};
                        if (
                          !selector ||
                          typeof selector !== "object" ||
                          Array.isArray(selector)
                        )
                          throw new Error("范围须为 JSON 对象");
                        onChange({
                          kind: "attachment",
                          id: file.id,
                          version: file.version_id,
                          scope: {
                            representation_id: file.representation?.id,
                            selector,
                            include_images: vision,
                          },
                        });
                        setError("");
                      } catch (cause) {
                        setError(String(cause));
                      }
                    }}
                  >
                    应用范围
                  </button>
                </>
              )}
            </>
          )}
        </>
      }
      <ErrorNote
        message={error || files.error || artifacts.error || materials.error}
      />
    </div>
  );
}

export function ProjectWorkflows({
  projectId,
  agents,
  openTask,
  parentHint,
}: {
  projectId: string;
  agents: Agent[];
  openTask: (id: string) => void;
  parentHint?: string;
}) {
  const flows = useQuery<Workflow[]>(`/projects/${projectId}/workflows`);
  const templates = useQuery<Template[]>("/workflow-templates");
  const tasks = useQuery<SearchPage>(
    `/task-search?project_id=${projectId}&limit=100`,
  );
  const [flowId, setFlowId] = useState(
    () => new URLSearchParams(location.search).get("workflow") || "",
  );
  const [runId, setRunId] = useState(
    () => new URLSearchParams(location.search).get("workflow_run") || "",
  );
  const [editor, setEditor] = useState(false);
  const [creating, setCreating] = useState(Boolean(parentHint));
  const [setup, setSetup] = useState<SetupData>({
    mode: parentHint ? "import" : "template",
    title: "",
    parent_conversation_id: parentHint,
  });
  const [setupResult, setSetupResult] = useState<SetupPreview>();
  const [preview, setPreview] = useState<Preview>();
  const [bindings, setBindings] = useState<Record<string, Binding>>({});
  const [nextAuthorizations, setNextAuthorizations] = useState<string[]>([]);
  const [predecessor, setPredecessor] = useState("");
  const [launch, setLaunch] = useState(false);
  const [templateTitle, setTemplateTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const mutation = useRef<{ payload: string; key: string } | undefined>(
    undefined,
  );
  const flow =
    flows.data?.find((item) => item.id === flowId) ||
    (!flowId && parentHint
      ? flows.data?.find((item) => item.parent_conversation_id === parentHint)
      : undefined) ||
    undefined;
  const history = useQuery<RunSummary[]>(
    flow ? `/project-workflows/${flow.id}/runs` : null,
    3200,
  );
  const selectedTemplate = templates.data
    ?.flatMap((item) => item.versions)
    .find((version) => version.id === setup.template_version_id);

  function select(id: string, run = "") {
    const url = new URL(location.href);
    url.searchParams.set("workflow_project", projectId);
    url.searchParams.delete("workflow");
    url.searchParams.delete("workflow_run");
    if (id) url.searchParams.set("workflow", id);
    if (run) url.searchParams.set("workflow_run", run);
    window.history.replaceState(window.history.state, "", url);
    setFlowId(id);
    setRunId(run);
  }

  function changeSetup(change: Partial<SetupData>) {
    setSetup((value) => ({ ...value, ...change }));
    setSetupResult(undefined);
  }

  async function perform<T>(work: () => Promise<T>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      return await work();
    } catch (cause) {
      setError(String(cause instanceof Error ? cause.message : cause));
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  function change<T>(path: string, body: unknown) {
    const payload = path + JSON.stringify(body);
    if (mutation.current?.payload !== payload)
      mutation.current = { payload, key: crypto.randomUUID() };
    return post<T>(path, body, { "Idempotency-Key": mutation.current.key });
  }

  const runParameters = flow
    ? {
        expected_revision: flow.draft_revision,
        static_bindings: bindings,
        predecessor_run_id: predecessor || null,
        next_authorizations: nextAuthorizations,
      }
    : null;
  return (
    <div className="project-workflows workflow-stack">
      <div className="workflow-actions">
        <h2>项目工作流</h2>
        <button
          className="button primary"
          onClick={() => {
            setCreating(true);
            setEditor(false);
            setSetupResult(undefined);
          }}
        >
          新建工作流
        </button>
      </div>
      <ErrorNote
        message={error || flows.error || templates.error || history.error}
      />
      {notice && <p role="status">{notice}</p>}
      {!!flows.data?.length && (
        <label>
          当前工作流
          <select
            value={flow?.id || ""}
            onChange={(event) => {
              select(event.target.value);
              setEditor(false);
              setCreating(false);
              setLaunch(false);
              setPreview(undefined);
              setBindings({});
              setNextAuthorizations([]);
            }}
          >
            <option value="">选择工作流</option>
            {flows.data.map((item) => (
              <option key={item.id} value={item.id}>
                {item.title}
              </option>
            ))}
          </select>
        </label>
      )}
      {creating && (
        <section
          className="workflow-card workflow-stack"
          aria-label="新建工作流"
        >
          <label>
            创建方式
            <select
              value={setup.mode}
              onChange={(event) =>
                changeSetup({ mode: event.target.value as SetupData["mode"] })
              }
            >
              <option value="template">使用模板</option>
              <option value="import">使用现有父子任务</option>
              <option value="empty">空白流程</option>
            </select>
          </label>
          <label>
            名称
            <input
              value={setup.title}
              onChange={(event) => changeSetup({ title: event.target.value })}
              maxLength={200}
            />
          </label>
          {setup.mode === "template" && (
            <label>
              选择模板
              <select
                value={setup.template_version_id || ""}
                onChange={(event) => {
                  const item = templates.data?.find((entry) =>
                    entry.versions.some(
                      (version) => version.id === event.target.value,
                    ),
                  );
                  changeSetup({
                    template_version_id: event.target.value,
                    title: setup.title || item?.title || "",
                    role_bindings: {},
                  });
                }}
              >
                <option value="">选择已发布模板</option>
                {templates.data?.flatMap((item) =>
                  item.versions.map((version) => (
                    <option key={version.id} value={version.id}>
                      {item.title} · v{version.version}
                    </option>
                  )),
                )}
              </select>
            </label>
          )}
          {setup.mode === "template" &&
            selectedTemplate?.definition.roles.map((role) => (
              <label key={role.key}>
                {role.label}
                <select
                  value={setup.role_bindings?.[role.key] || ""}
                  onChange={(event) => {
                    const values = { ...setup.role_bindings };
                    if (event.target.value)
                      values[role.key] = event.target.value;
                    else delete values[role.key];
                    changeSetup({ role_bindings: values });
                  }}
                >
                  <option value="">稍后绑定</option>
                  {agents.map((agent) => (
                    <option key={agent.id} value={agent.version_id}>
                      {agent.name} · v{agent.revision}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          {setup.mode === "import" && (
            <label>
              父任务
              <select
                value={setup.parent_conversation_id || ""}
                onChange={(event) =>
                  changeSetup({
                    parent_conversation_id: event.target.value,
                    title:
                      setup.title ||
                      tasks.data?.items.find(
                        (item) => item.id === event.target.value,
                      )?.title ||
                      "",
                  })
                }
              >
                <option value="">选择父任务</option>
                {tasks.data?.items.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.task_code} {item.title}
                  </option>
                ))}
              </select>
            </label>
          )}
          {setupResult && (
            <div>
              <strong>任务安排</strong>
              {setupResult.tasks.map((item) => (
                <div key={item.key}>
                  {item.title} ·{" "}
                  {item.conversation_id ? "复用任务" : "新建任务"}
                  {item.add_member && " · 添加所选智能体"}
                </div>
              ))}
            </div>
          )}
          <div className="workflow-actions">
            <button
              className="button"
              disabled={!setup.title.trim() || busy}
              onClick={() =>
                void perform(async () => {
                  const body = {
                    mode: setup.mode,
                    title: setup.title,
                    ...(setup.mode === "template"
                      ? {
                          template_version_id: setup.template_version_id,
                          role_bindings: setup.role_bindings,
                        }
                      : {}),
                    ...(setup.mode === "import"
                      ? { parent_conversation_id: setup.parent_conversation_id }
                      : {}),
                  };
                  if (!setupResult && setup.mode !== "empty") {
                    setSetupResult(
                      await post(
                        `/projects/${projectId}/workflow-setup-preview`,
                        body,
                      ),
                    );
                    return;
                  }
                  const result = await change<Workflow>(
                    `/projects/${projectId}/workflows`,
                    { ...body, preview_hash: setupResult?.preview_hash },
                  );
                  flows.refresh();
                  tasks.refresh();
                  select(result.id);
                  setCreating(false);
                  setSetupResult(undefined);
                  setEditor(true);
                })
              }
            >
              {!setupResult && setup.mode !== "empty" ? "预览创建" : "确认创建"}
            </button>
            <button className="button" onClick={() => setCreating(false)}>
              关闭
            </button>
          </div>
        </section>
      )}
      {flow && (
        <>
          <div className="workflow-actions">
            <h3>{flow.title}</h3>
            <button
              className="button"
              onClick={() => {
                setEditor(!editor);
                setLaunch(false);
              }}
            >
              编辑流程
            </button>
            <button
              className="button primary"
              onClick={() => {
                setLaunch(!launch);
                setEditor(false);
                setPreview(undefined);
                setPredecessor("");
              }}
            >
              运行流程
            </button>
          </div>
          {editor && (
            <WorkflowEditor
              key={flow.id + flow.draft_revision}
              flow={flow}
              agents={agents}
              tasks={tasks.data?.items || []}
              busy={busy}
              save={async (draft) => {
                const undo = await perform(async () => {
                  const {
                    title,
                    definition,
                    role_bindings,
                    mapping,
                    draft_revision,
                  } = draft;
                  await request(`/project-workflows/${draft.id}`, {
                    method: "PUT",
                    body: JSON.stringify({
                      title,
                      definition,
                      role_bindings,
                      mapping,
                      expected_revision: draft_revision,
                    }),
                  });
                  await flows.refreshNow();
                  tasks.refresh();
                  setEditor(false);
                  return true;
                });
                if (!undo) return;
              }}
            />
          )}
          <details>
            <summary>保存为可复用模板</summary>
            <div className="workflow-actions">
              <input
                aria-label="新模板名称"
                placeholder={flow.title}
                value={templateTitle}
                onChange={(event) => setTemplateTitle(event.target.value)}
              />
              <button
                className="button"
                disabled={busy}
                onClick={() =>
                  void perform(async () => {
                    const item = await change<Template>("/workflow-templates", {
                      title: templateTitle.trim() || flow.title,
                      definition: flow.definition,
                    });
                    await change(`/workflow-templates/${item.id}/versions`, {
                      expected_revision: item.draft_revision,
                    });
                    templates.refresh();
                    setNotice("已保存并发布模板");
                  })
                }
              >
                发布模板
              </button>
            </div>
          </details>
          {launch && runParameters && (
            <section
              className="workflow-card workflow-stack"
              aria-label="运行预检"
            >
              <strong>{predecessor ? "预检修订批次" : "运行预检"}</strong>
              {flow.definition.sources
                .filter((source) =>
                  flow.definition.nodes.some((node) =>
                    Object.values(node.inputs).some(
                      (input) =>
                        "source_key" in input &&
                        input.source_key === source.key,
                    ),
                  ),
                )
                .map((source) => (
                  <SourcePicker
                    key={source.key}
                    source={source}
                    flow={flow}
                    tasks={tasks.data?.items || []}
                    value={bindings[source.key]}
                    onChange={(value) => {
                      const changed = { ...bindings };
                      if (value) changed[source.key] = value;
                      else delete changed[source.key];
                      setBindings(changed);
                      setPreview(undefined);
                    }}
                  />
                ))}
              <details>
                <summary>一次性权限</summary>
                {flow.definition.nodes
                  .filter((node) => node.kind === "agent")
                  .map((node) => (
                    <label className="workflow-check" key={node.key}>
                      <input
                        type="checkbox"
                        checked={nextAuthorizations.includes(node.key)}
                        onChange={(event) => {
                          setNextAuthorizations(
                            event.target.checked
                              ? [...nextAuthorizations, node.key]
                              : nextAuthorizations.filter(
                                  (key) => key !== node.key,
                                ),
                          );
                          setPreview(undefined);
                        }}
                      />
                      {node.title}
                    </label>
                  ))}
              </details>
              {preview && (
                <>
                  <strong>
                    {preview.valid ? "预检通过" : "请先处理以下问题"}
                  </strong>
                  {[...preview.errors, ...preview.warnings].map(
                    (item, index) => (
                      <div key={index}>
                        {item.node_key
                          ? `${flow.definition.nodes.find((node) => node.key === item.node_key)?.title || item.node_key} · `
                          : ""}
                        {item.message}
                      </div>
                    ),
                  )}
                </>
              )}
              <div className="workflow-actions">
                <button
                  className="button"
                  disabled={busy}
                  onClick={() =>
                    void perform(async () =>
                      setPreview(
                        await post<Preview>(
                          `/project-workflows/${flow.id}/run-preview`,
                          runParameters,
                        ),
                      ),
                    )
                  }
                >
                  检查运行条件
                </button>
                {preview?.valid && (
                  <button
                    className="button primary"
                    disabled={busy}
                    onClick={() =>
                      void perform(async () => {
                        const result = await change<{ run_id: string }>(
                          `/project-workflows/${flow.id}/runs`,
                          {
                            ...runParameters,
                            preview_hash: preview.preview_hash,
                          },
                        );
                        select(flow.id, result.run_id);
                        setLaunch(false);
                        history.refresh();
                      })
                    }
                  >
                    开始本轮
                  </button>
                )}
              </div>
            </section>
          )}
          {!!history.data?.length && (
            <label>
              运行历史
              <select
                value={runId}
                onChange={(event) => select(flow.id, event.target.value)}
              >
                <option value="">选择一次运行</option>
                {history.data.map((item) => (
                  <option value={item.id} key={item.id}>
                    {new Date(item.created_at * 1000).toLocaleString()} ·{" "}
                    {labels[item.status] || item.status}
                    {item.predecessor_run_id && " · 修订"}
                  </option>
                ))}
              </select>
            </label>
          )}
          {runId && (
            <WorkflowRun
              key={runId}
              id={runId}
              openTask={openTask}
              onChange={history.refresh}
              onRevise={(run) => {
                setPredecessor(run);
                setLaunch(true);
                setEditor(false);
                setPreview(undefined);
              }}
            />
          )}
        </>
      )}
    </div>
  );
}
