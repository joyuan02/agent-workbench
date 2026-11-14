import { useState } from "react";
import { post } from "../../api";
import { ErrorNote, Field, Modal } from "../../components/ui";
import { useQuery } from "../../hooks";
import type { Project, SearchPage } from "../../projects/types";
import { SourcePicker } from "../../projects/workflows/ProjectWorkflows";
import type { Binding, Workflow } from "../../projects/workflows/types";
import { isTargetBound, type Destination } from "./types";

export function DestinationForm({
  item,
  onClose,
  onSaved,
}: {
  item?: Destination;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [label, setLabel] = useState(item?.label ?? "");
  const [scope, setScope] = useState<Destination["chat_scope"]>(
    item?.chat_scope ?? "group",
  );
  const [project, setProject] = useState(item?.project_id ?? "");
  const [active, setActive] = useState(item?.active ?? true);
  const [allowStart, setAllowStart] = useState(item?.allow_start ?? false);
  const [aliases, setAliases] = useState(item?.workflow_aliases ?? {});
  const [aliasName, setAliasName] = useState("");
  const [workflowId, setWorkflowId] = useState("");
  const [bindings, setBindings] = useState<Record<string, Binding>>({});
  const [editingAlias, setEditingAlias] = useState<string>();
  const projects = useQuery<Project[]>("/projects");
  const workflows = useQuery<Workflow[]>(
    project ? `/projects/${project}/workflows` : null,
  );
  const tasks = useQuery<SearchPage>(
    project ? `/task-search?project_id=${project}&limit=100` : null,
  );
  const selectedWorkflow = workflows.data?.find(
    (workflow) => workflow.id === workflowId,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  function resetAlias() {
    setEditingAlias(undefined);
    setAliasName("");
    setWorkflowId("");
    setBindings({});
  }

  function addAlias() {
    const name = aliasName.trim();
    if (!selectedWorkflow || !name) return;
    if (
      !/^[\p{Script=Han}A-Za-z0-9_-][\p{Script=Han}A-Za-z0-9_ -]{0,39}$/u.test(
        name,
      )
    ) {
      setError(
        "简称须为 1 到 40 个汉字、字母、数字、下划线、连字符或中间空格。",
      );
      return;
    }
    if (Object.hasOwn(aliases, name) && editingAlias !== name) {
      setError("这个简称已分配，请使用另一个名称。");
      return;
    }
    if (Object.keys(aliases).length >= 30 && !editingAlias) {
      setError("每个 QQ 入口最多可以设置 30 个流程简称。");
      return;
    }
    const missing = selectedWorkflow.definition.sources.filter(
      (source) =>
        bindings[source.key]?.kind !== source.kind &&
        selectedWorkflow.definition.nodes.some((node) =>
          Object.values(node.inputs).some(
            (link) => "source_key" in link && link.source_key === source.key,
          ),
        ),
    );
    if (missing.length > 0) {
      setError(
        `请先选择流程需要的固定输入（${missing.map((source) => source.key).join("、")}）。`,
      );
      return;
    }
    const updated = { ...aliases };
    if (editingAlias) delete updated[editingAlias];
    const binding = {
      workflow_id: selectedWorkflow.id,
      revision: selectedWorkflow.draft_revision,
      static_bindings: Object.fromEntries(
        selectedWorkflow.definition.sources
          .filter((source) => bindings[source.key]?.kind === source.kind)
          .map((source) => [source.key, bindings[source.key]]),
      ),
    };
    setAliases({ ...updated, [name]: binding });
    resetAlias();
    setError(undefined);
  }

  async function save() {
    if (editingAlias || aliasName.trim() || workflowId) {
      setError("请先添加或取消正在编辑的流程简称。");
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      await post("/qq/destinations", {
        ...(item ? { id: item.id } : {}),
        label: label.trim(),
        chat_scope: scope,
        project_id: project || null,
        allow_start: allowStart,
        workflow_aliases: aliases,
        active,
      });
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      title={item ? "编辑 QQ 入口" : "添加 QQ 入口"}
      onClose={() => !busy && onClose()}
      wide
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <Field
          label="入口名称"
          help="用于在 MAC 中识别对应的群聊或私聊。保存后选择机器人并生成绑定码。"
        >
          <input
            value={label}
            required
            maxLength={80}
            onChange={(event) => setLabel(event.target.value)}
          />
        </Field>
        <Field label="会话范围">
          <select
            value={scope}
            disabled={
              !!item?.targets.some(
                (target) => isTargetBound(target) || target.pending_id,
              )
            }
            onChange={(event) =>
              setScope(event.target.value as Destination["chat_scope"])
            }
          >
            <option value="group">QQ群</option>
            <option value="c2c">好友私聊</option>
          </select>
        </Field>
        <Field
          label="关联项目"
          help="选择此入口可以查询的项目。可用命令仍取决于机器人和绑定时的授权。"
        >
          <select
            value={project}
            disabled={
              !!item?.targets.some(
                (target) => isTargetBound(target) || target.pending_id,
              )
            }
            onChange={(event) => {
              setProject(event.target.value);
              setAliases({});
              setAllowStart(false);
              resetAlias();
            }}
          >
            <option value="">未关联项目</option>
            {project &&
              !projects.data?.some(
                (entry) => entry.id === project && !entry.archived,
              ) && <option value={project}>保留当前项目</option>}
            {projects.data
              ?.filter((entry) => !entry.archived)
              .map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.title}
                </option>
              ))}
          </select>
        </Field>
        <label className="check-row">
          <input
            type="checkbox"
            checked={active}
            onChange={(event) => setActive(event.target.checked)}
          />
          启用此入口
        </label>
        <label className="check-row">
          <input
            type="checkbox"
            checked={allowStart}
            disabled={!project}
            onChange={(event) => setAllowStart(event.target.checked)}
          />
          允许授权成员从此入口启动流程
        </label>
        {project && (allowStart || Object.keys(aliases).length > 0) && (
          <div className="qq-aliases">
            <h4>可启动的项目流程</h4>
            {Object.entries(aliases).map(([name, alias]) => {
              const workflow = workflows.data?.find(
                (entry) => entry.id === alias.workflow_id,
              );
              return (
                <div className="qq-line" key={name}>
                  <strong>{name}</strong>
                  <span>
                    {workflow?.title ?? "已保存流程"} · 修订 {alias.revision}
                  </span>
                  {workflow && workflow.draft_revision !== alias.revision && (
                    <span>流程已更新，请重新确认版本</span>
                  )}
                  <button
                    type="button"
                    className="button secondary"
                    onClick={() => {
                      setEditingAlias(name);
                      setAliasName(name);
                      setWorkflowId(alias.workflow_id);
                      setBindings(alias.static_bindings);
                    }}
                  >
                    编辑简称
                  </button>
                  <button
                    type="button"
                    className="button secondary"
                    onClick={() => {
                      const updated = { ...aliases };
                      delete updated[name];
                      if (editingAlias === name) resetAlias();
                      setAliases(updated);
                    }}
                  >
                    移除简称
                  </button>
                </div>
              );
            })}
            <div className="qq-form-grid">
              <Field label="流程简称">
                <input
                  value={aliasName}
                  maxLength={40}
                  onChange={(event) => setAliasName(event.target.value)}
                />
              </Field>
              <Field label="项目流程">
                <select
                  value={workflowId}
                  onChange={(event) => {
                    setWorkflowId(event.target.value);
                    setBindings({});
                  }}
                >
                  <option value="">选择流程</option>
                  {workflows.data?.map((workflow) => (
                    <option key={workflow.id} value={workflow.id}>
                      {workflow.title} · 修订 {workflow.draft_revision}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            {selectedWorkflow?.definition.sources.map((source) => (
              <div
                key={`${selectedWorkflow.id}/${source.key}`}
                className="qq-static-source"
              >
                {bindings[source.key] && (
                  <p className="muted">
                    已选择「{source.key}」输入，可重新选择。
                  </p>
                )}
                <SourcePicker
                  source={source}
                  flow={selectedWorkflow}
                  tasks={tasks.data?.items ?? []}
                  value={bindings[source.key]}
                  onChange={(value) =>
                    setBindings((current) => {
                      const next = { ...current };
                      if (value) next[source.key] = value;
                      else delete next[source.key];
                      return next;
                    })
                  }
                />
              </div>
            ))}
            <div className="qq-line">
              <button
                type="button"
                className="button secondary"
                disabled={!aliasName.trim() || !selectedWorkflow}
                onClick={addAlias}
              >
                {editingAlias ? "更新简称与版本" : "添加简称"}
              </button>
              {(editingAlias || aliasName || workflowId) && (
                <button
                  type="button"
                  className="button secondary"
                  onClick={resetAlias}
                >
                  取消编辑简称
                </button>
              )}
            </div>
          </div>
        )}
        <ErrorNote
          message={error || projects.error || workflows.error || tasks.error}
        />
        <div className="modal-actions">
          <button
            type="submit"
            className="button primary"
            disabled={busy || !label.trim()}
          >
            保存入口
          </button>
        </div>
      </form>
    </Modal>
  );
}
