import { useState } from "react";
import { patch, post } from "../api";
import type { Agent } from "../types";
import { ErrorNote, Field, Modal } from "../components/ui";
import { MentionEditor } from "./MentionEditor";
import type { Conversation, Mention, RunSettings } from "./types";
import { ExecutionOptionsEditor } from "../framework/ExecutionOptionsEditor";
import { TaskStepsEditor } from "../framework/TaskStepsEditor";
import { ResourceOptionsEditor } from "../resources/ResourceOptionsEditor";
import { ExecutionPolicyEditor, executionMode } from "./ExecutionPolicy";
import { useQuery } from "../hooks";
import type { Project } from "../projects/types";

export function ConversationEditor({
  kind,
  agents,
  conversations,
  editing,
  onClose,
  onSaved,
  initialProjectId,
  initialParentIssueId,
}: {
  kind: "workspace" | "private";
  agents: Agent[];
  conversations: Conversation[];
  editing?: Conversation;
  onClose: () => void;
  onSaved: (item: Conversation) => void | Promise<void>;
  initialProjectId?: string | null;
  initialParentIssueId?: string | null;
}) {
  const projects = useQuery<Project[]>(
    kind === "workspace" ? "/projects" : null,
  );
  const [projectId, setProjectId] = useState(
    editing?.project_id ?? initialProjectId ?? "",
  );
  const [useBackground, setUseBackground] = useState(
    editing?.use_project_background ?? false,
  );
  const [title, setTitle] = useState(editing?.title ?? "");
  const [description, setDescription] = useState(editing?.description ?? "");
  const [mentions, setMentions] = useState<Mention[]>(
    editing?.description_mentions ?? [],
  );
  const [parent, setParent] = useState(
    editing?.parent_issue_id ?? initialParentIssueId ?? "",
  );
  const [owner, setOwner] = useState(editing?.owner_agent_id ?? "");
  const [selected, setSelected] = useState<string[]>([]);
  const [settings, setSettings] = useState<RunSettings>({
    execution_mode: editing ? executionMode(editing.run_settings) : "auto",
    max_calls: 12,
    context_mode: "independent",
    allow_delegation: false,
    delegate_agent_ids: [],
    ...editing?.run_settings,
  });
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    setError(undefined);
    try {
      if (
        settings.research?.mode &&
        settings.research.mode !== "off" &&
        !settings.research.connection_id
      )
        throw new Error(
          "已允许联网，但尚未选择联网服务。请在“输入范围与工具环境”中选择连接后保存。",
        );
      const resolvedTitle =
        title.trim() ||
        (kind === "private"
          ? agents.find((a) => selected.includes(a.id))?.name
          : "");
      if (!resolvedTitle) throw new Error("请填写名称");
      if (kind === "private" && !editing && selected.length !== 1)
        throw new Error("请选择一个智能体");
      const values = {
        ...(!editing && kind === "workspace"
          ? { project_id: projectId || null }
          : {}),
        ...(kind === "workspace"
          ? { use_project_background: useBackground }
          : {}),
        title: resolvedTitle,
        description,
        description_mentions: mentions,
        parent_issue_id: parent || null,
        run_settings: settings,
        ...(kind === "workspace"
          ? { owner_agent_id: owner || null, run_settings: settings }
          : {}),
      };
      const item = editing
        ? await patch<Conversation>("/conversations/" + editing.id, {
            ...values,
            expected_revision: editing.revision,
            archived: editing.archived,
          })
        : await post<Conversation>("/conversations", {
            ...values,
            kind,
            members: selected
              .filter((id) => agents.some((a) => a.id === id))
              .map((id) => ({
                agent_version_id: agents.find((a) => a.id === id)!.version_id,
              })),
          });
      await onSaved(item);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  const choices = (
    <div className="member-choices">
      {agents.map((agent) => (
        <label key={agent.id}>
          <input
            type={kind === "private" ? "radio" : "checkbox"}
            name="members"
            checked={selected.includes(agent.id)}
            onChange={(e) =>
              setSelected(
                kind === "private"
                  ? [agent.id]
                  : e.target.checked
                    ? [...selected, agent.id]
                    : selected.filter((id) => id !== agent.id),
              )
            }
          />
          <span>
            {agent.name}
            <small>
              {agent.config.model.provider === "demo"
                ? "演示"
                : agent.config.model.model || "模型 API"}
            </small>
          </span>
        </label>
      ))}
    </div>
  );
  return (
    <Modal
      title={
        editing ? "编辑" : kind === "workspace" ? "新建工作区" : "新建私聊"
      }
      onClose={onClose}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Field label="名称">
          <input
            autoFocus
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={200}
            placeholder={
              kind === "private" ? "可选，默认使用智能体名称" : "任务名称"
            }
          />
        </Field>
        {kind === "workspace" && (
          <Field label="负责人">
            <select value={owner} onChange={(e) => setOwner(e.target.value)}>
              <option value="">稍后选择</option>
              {agents.map((a) => (
                <option value={a.id} key={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </Field>
        )}
        {kind === "workspace" && (
          <>
            <Field
              label="归属项目"
              help="用于归类与筛选。修改已有任务的归属，请使用任务顶部的移动入口；父子任务保持同一项目。"
            >
              <select
                value={projectId}
                disabled={!!editing}
                onChange={(e) => {
                  setProjectId(e.target.value);
                  setParent("");
                }}
              >
                <option value="">未归类</option>
                {projects.data
                  ?.filter((p) => !p.archived || p.id === projectId)
                  .map((p) => (
                    <option value={p.id} key={p.id}>
                      {p.title}
                      {p.archived ? " · 已归档" : ""}
                    </option>
                  ))}
              </select>
            </Field>
            <label className="check-row">
              <input
                type="checkbox"
                checked={useBackground}
                disabled={!projectId}
                onChange={(e) => setUseBackground(e.target.checked)}
              />
              使用项目背景（执行时固定版本，严格独立步骤除外）
            </label>
          </>
        )}
        <Field label={kind === "workspace" ? "任务描述" : "会话说明"}>
          <MentionEditor
            agents={
              kind === "private"
                ? agents.filter(
                    (a) =>
                      selected.includes(a.id) ||
                      editing?.members.some((m) => m.agent_id === a.id),
                  )
                : agents
            }
            members={editing?.members}
            mentions={mentions}
            value={description}
            onChange={(text, refs) => {
              setDescription(text);
              setMentions(refs);
            }}
            rows={5}
            maxLength={10000}
            placeholder="目标、资料、约束；输入 @ 安排后续协作"
          />
        </Field>
        {!editing && kind === "private" && (
          <Field label="成员">{choices}</Field>
        )}
        <ExecutionOptionsEditor
          value={settings.execution ?? {}}
          onChange={(execution) => setSettings({ ...settings, execution })}
        />
        <ResourceOptionsEditor
          value={settings}
          onChange={(next) => {
            setSettings(next);
            setError(undefined);
          }}
          agents={agents}
          actorIds={[
            ...new Set([
              ...selected,
              ...(editing?.members.map((m) => m.agent_id) ?? []),
              ...(owner ? [owner] : []),
            ]),
          ]}
        />
        {kind === "workspace" && (
          <TaskStepsEditor
            value={settings.steps ?? []}
            agents={agents}
            onChange={(steps) => setSettings({ ...settings, steps })}
          />
        )}
        {kind === "workspace" && (
          <details className="advanced">
            <summary>更多设置</summary>
            {!editing && <Field label="预先添加成员（可选）">{choices}</Field>}
            <Field label="父 Issue（可选）">
              <select
                value={parent}
                onChange={(e) => setParent(e.target.value)}
              >
                <option value="">无</option>
                {conversations
                  .filter(
                    (c) =>
                      c.issue_id &&
                      c.id !== editing?.id &&
                      (c.project_id ?? "") === projectId,
                  )
                  .map((c) => (
                    <option key={c.id} value={c.issue_id!}>
                      {c.title}
                    </option>
                  ))}
              </select>
            </Field>
            <ExecutionPolicyEditor
              value={settings}
              onChange={(value) => setSettings({ ...settings, ...value })}
            />
            <Field
              label="累计运行时限（秒）"
              help="排队和执行计入任务时限，暂停与离线期间不计入。"
            >
              <input
                type="number"
                min={30}
                max={86400}
                value={settings.total_timeout_seconds ?? 3600}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    total_timeout_seconds: Number(e.target.value),
                  })
                }
              />
            </Field>
            <Field label="上下文">
              <select
                value={settings.context_mode}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    context_mode: e.target.value as RunSettings["context_mode"],
                  })
                }
              >
                <option value="independent">必要背景与明确的上游成果</option>
                <option value="discussion">当前讨论快照与上游成果</option>
              </select>
            </Field>
            <label className="check-row">
              <input
                type="checkbox"
                checked={settings.allow_delegation}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    allow_delegation: e.target.checked,
                  })
                }
              />
              允许智能体自主指派
            </label>
            {settings.allow_delegation && (
              <Field label="可自主调用的智能体">
                <div className="member-choices">
                  {agents.map((a) => (
                    <label key={a.id}>
                      <input
                        type="checkbox"
                        checked={settings.delegate_agent_ids.includes(a.id)}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            delegate_agent_ids: e.target.checked
                              ? [...settings.delegate_agent_ids, a.id]
                              : settings.delegate_agent_ids.filter(
                                  (id) => id !== a.id,
                                ),
                          })
                        }
                      />
                      {a.name}
                    </label>
                  ))}
                </div>
              </Field>
            )}
          </details>
        )}
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button type="button" className="button secondary" onClick={onClose}>
            取消
          </button>
          <button disabled={busy} className="button primary">
            {busy ? "保存中…" : "保存"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
