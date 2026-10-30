import { useState, type FormEvent } from "react";
import { request } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Field } from "../components/ui";
import type { Agent, Channel, Skill } from "../types";
import type { Conversation } from "../conversations/types";
import { Selections } from "./Selections";
import { actionLabels, type Policy, type Rule } from "./types";
import {
  backendUpgradeMessage,
  supportsAgentCapabilities,
  readManagementConfig,
  emptyManagementConfig,
} from "./configuration";

const emptyRule = (): Rule => ({
  mode: "deny",
  scope: "selected",
  agent_ids: [],
  allow_protected: false,
});
const localDate = (value: number | null) => {
  if (!value) return "";
  const date = new Date(value * 1000);
  if (!Number.isFinite(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16);
};

export function PolicyForm({
  policy,
  agents,
  onSaved,
}: {
  policy: Policy;
  agents: Agent[];
  onSaved: () => void;
}) {
  const [config, setConfig] = useState(
    () => readManagementConfig(policy.config) ?? emptyManagementConfig(),
  );
  const [revision, setRevision] = useState(policy.revision);
  const [authorityReady, setAuthorityReady] = useState(
    () =>
      supportsAgentCapabilities(policy) &&
      readManagementConfig(policy.config) !== null,
  );
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const skills = useQuery<Skill[]>("/skills");
  const channels = useQuery<Channel[]>("/channels");
  const rooms = useQuery<Conversation[]>("/conversations");
  const privateRooms = useQuery<Conversation[]>("/conversations?kind=private");
  const setRule = (action: string, update: Partial<Rule>) => {
    setSaved(false);
    setConfig((c) => ({
      ...c,
      rules: {
        ...c.rules,
        [action]: { ...(c.rules[action] ?? emptyRule()), ...update },
      },
    }));
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!authorityReady) {
      setError(backendUpgradeMessage);
      return;
    }
    setBusy(true);
    setError(undefined);
    setSaved(false);
    try {
      const result = await request<Policy>(
        "/permissions/agents/" + policy.agent_id,
        {
          method: "PUT",
          body: JSON.stringify({
            expected_revision: revision,
            config,
          }),
        },
      );
      const savedConfig = readManagementConfig(result.config);
      if (!supportsAgentCapabilities(result) || !savedConfig) {
        setAuthorityReady(false);
        throw new Error(
          "服务返回的管理权限信息不完整，请刷新页面核对保存结果。",
        );
      }
      setConfig(savedConfig);
      setRevision(result.revision);
      setSaved(true);
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="access-policy-form" onSubmit={submit}>
      <p className="muted">
        这里只管理对其他智能体的查看、创建与维护权限。搜索、规划和代码执行等功能在智能体页面设置。
      </p>
      <p className="access-permission-help">
        完善已有角色还需“发布新版本”权限。为新角色配置 Skill
        或模型时，对应范围请选择“自己创建的智能体”或“全部智能体”。
      </p>
      <ErrorNote
        message={!authorityReady ? backendUpgradeMessage : undefined}
      />
      <fieldset
        disabled={busy || !authorityReady}
        className="access-rule-fieldset"
      >
        {Object.entries(actionLabels).map(([action, label]) => {
          const rule = config.rules[action] ?? emptyRule();
          const scoped =
            action.startsWith("agents.") && action !== "agents.create";
          const readonly = ["agents.read", "skills.read"].includes(action);
          return (
            <div className="access-rule" key={action}>
              <div className="access-rule-heading">
                <strong>{label}</strong>
                <select
                  aria-label={label + "权限"}
                  value={rule.mode}
                  onChange={(e) =>
                    setRule(action, { mode: e.target.value as Rule["mode"] })
                  }
                >
                  <option value="deny">禁止</option>
                  {!readonly && <option value="ask">确认后执行</option>}
                  <option value="allow">直接执行</option>
                </select>
              </div>
              {scoped && rule.mode !== "deny" && (
                <details>
                  <summary>
                    对象范围
                    {rule.scope === "selected"
                      ? " · 已选 " + rule.agent_ids.length + " 个"
                      : rule.scope === "created"
                        ? " · 自己创建的角色"
                        : " · 全部角色"}
                  </summary>
                  <Field label={label + "范围"}>
                    <select
                      value={rule.scope}
                      onChange={(e) =>
                        setRule(action, {
                          scope: e.target.value as Rule["scope"],
                        })
                      }
                    >
                      <option value="selected">指定智能体</option>
                      <option value="created">自己创建的智能体</option>
                      <option value="all">全部智能体（包括以后新增）</option>
                    </select>
                  </Field>
                  {rule.scope === "selected" && (
                    <Selections
                      label={label + "目标"}
                      options={agents.filter(
                        (a) => readonly || a.id !== policy.agent_id,
                      )}
                      selected={rule.agent_ids}
                      onChange={(ids) => setRule(action, { agent_ids: ids })}
                    />
                  )}
                  {!readonly && (
                    <label className="access-check">
                      <input
                        type="checkbox"
                        checked={rule.allow_protected}
                        onChange={(e) =>
                          setRule(action, { allow_protected: e.target.checked })
                        }
                      />
                      允许修改有管理权限或受保护的目标
                    </label>
                  )}
                </details>
              )}
            </div>
          );
        })}
        <details className="access-section">
          <summary>允许分配给其他智能体的 Skills 与运行时</summary>
          <Field label="可分配的 Skill 范围">
            <select
              value={config.skill_scope}
              onChange={(e) =>
                setConfig((c) => ({
                  ...c,
                  skill_scope: e.target.value as "selected" | "all",
                }))
              }
            >
              <option value="selected">指定 Skill 版本</option>
              <option value="all">全部 Skills（包括以后新增）</option>
            </select>
          </Field>
          {config.skill_scope === "selected" && (
            <Selections
              label="允许分配的 Skills"
              options={skills.data ?? []}
              selected={config.skill_ids}
              onChange={(ids) => setConfig((c) => ({ ...c, skill_ids: ids }))}
            />
          )}
          <Selections
            label="允许分配的运行时"
            options={channels.data?.filter((c) => c.enabled) ?? []}
            selected={config.channel_ids}
            onChange={(ids) => setConfig((c) => ({ ...c, channel_ids: ids }))}
          />
          <small>
            这些范围仅用于管理工具为其他角色分配 Skill
            或运行时；自身绑定在智能体页面设置，不向模型提供密钥。
          </small>
        </details>
        <details className="access-section">
          <summary>有效范围与使用限制</summary>
          <Selections
            label="限定工作区或私聊（留空为全部）"
            options={[...(rooms.data ?? []), ...(privateRooms.data ?? [])].map(
              (c) => ({
                id: c.id,
                name:
                  (c.kind === "private" ? "私聊 · " : "工作区 · ") + c.title,
              }),
            )}
            selected={config.conversation_ids}
            onChange={(ids) =>
              setConfig((c) => ({ ...c, conversation_ids: ids }))
            }
          />
          <Field label="仅限指定任务">
            <select
              value={config.execution_id ?? ""}
              onChange={(e) =>
                setConfig((c) => ({
                  ...c,
                  execution_id: e.target.value || null,
                }))
              }
            >
              <option value="">不限任务</option>
              {config.execution_id && config.execution_id !== "next" && (
                <option value={config.execution_id}>已绑定的一次任务</option>
              )}
              <option value="next">下一次提交给此智能体的任务（仅一次）</option>
            </select>
          </Field>
          <Field
            label="授权截止时间"
            help="留空为长期有效。撤权会阻止后续操作，新增授权适用于新提交的任务。"
          >
            <input
              type="datetime-local"
              value={localDate(config.expires_at)}
              onChange={(e) =>
                setConfig((c) => ({
                  ...c,
                  expires_at: e.target.value
                    ? new Date(e.target.value).getTime() / 1000
                    : null,
                }))
              }
            />
          </Field>
          <div className="form-grid">
            <Field label="每个任务最多角色变更次数">
              <input
                type="number"
                min={1}
                max={30}
                required
                value={config.max_changes_per_task}
                onChange={(e) =>
                  setConfig((c) => ({
                    ...c,
                    max_changes_per_task: Number(e.target.value),
                  }))
                }
              />
            </Field>
            <Field label="每个任务最多管理工具调用">
              <input
                type="number"
                min={1}
                max={100}
                required
                value={config.max_tool_calls_per_task}
                onChange={(e) =>
                  setConfig((c) => ({
                    ...c,
                    max_tool_calls_per_task: Number(e.target.value),
                  }))
                }
              />
            </Field>
          </div>
          <label className="access-check">
            <input
              type="checkbox"
              checked={config.protected}
              onChange={(e) =>
                setConfig((c) => ({ ...c, protected: e.target.checked }))
              }
            />
            将此智能体标为受保护
          </label>
          <small>
            获得管理权限的角色自动受保护。智能体不能修改自身配置或权限；新建角色默认没有管理权限。
          </small>
        </details>
      </fieldset>
      <ErrorNote
        message={
          error ||
          skills.error ||
          channels.error ||
          rooms.error ||
          privateRooms.error
        }
      />
      <div className="access-save">
        <span role="status">{saved ? "权限已保存" : ""}</span>
        <button className="button primary" disabled={busy || !authorityReady}>
          {busy ? "保存中…" : "保存权限"}
        </button>
      </div>
    </form>
  );
}
