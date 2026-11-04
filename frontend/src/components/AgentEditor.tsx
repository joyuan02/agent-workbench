import { SkillSelector } from "../skills/SkillSelector";
import { ContractEditor } from "../assurance/ContractEditor";
import { LearnedRules } from "../assurance/LearnedRules";
import { DeliveryRules } from "./DeliveryRules";
import { AgentHistory } from "../agents/AgentHistory";
import type { TaskLocation } from "../conversations/types";
import { MarkdownEditor } from "./MarkdownEditor";
import { CapabilitySelector } from "../framework/CapabilitySelector";
import { SchemaFields } from "../framework/SchemaFields";
import type { RuntimeAdapters } from "../framework/types";
import {
  backendUpgradeMessage,
  supportsAgentCapabilities,
} from "../permissions/configuration";
import { useState, type FormEvent } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import type {
  Agent,
  AgentConfig,
  Channel,
  Skill,
  ModelProfile,
  Health,
} from "../types";
import { ErrorNote, Field, Modal } from "./ui";

const emptyConfig: AgentConfig = {
  work_contract: { version: 1, mode: "adaptive", checkpoints: [] },
  instructions: "",
  sop: [],
  skill_version_ids: [],
  model: {
    provider: "demo",
    model: "",
    temperature: 0.3,
    max_output_tokens: 2000,
  },
};

export function AgentEditor({
  agent,
  onClose,
  onSaved,
  liveReady,
  initialTab = "config",
  onOpenTask,
  onOpenRun,
}: {
  agent?: Agent;
  onClose: () => void;
  onSaved: () => void;
  liveReady: boolean;
  initialTab?: "config" | "history";
  onOpenTask: (location: TaskLocation) => void;
  onOpenRun: (id: string) => void;
}) {
  const [tab, setTab] = useState(initialTab);
  const [name, setName] = useState(agent?.name ?? "");
  const [description, setDescription] = useState(agent?.description ?? "");
  const [config, setConfig] = useState<AgentConfig>(
    agent?.config ?? structuredClone(emptyConfig),
  );
  const [sop, setSop] = useState(config.sop.join("\n"));
  const [requirements, setRequirements] = useState(
    (config.output_requirements ?? []).join("\n"),
  );
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const skills = useQuery<Skill[]>("/skills");
  const channels = useQuery<Channel[]>("/channels");
  const adapters = useQuery<RuntimeAdapters>("/runtime-adapters");
  const authority = useQuery<Health>("/health");
  const featureAuthorityReady = supportsAgentCapabilities(authority.data);
  const driver = adapters.data?.execution_drivers.find(
    (d) => d.id === config.model.provider,
  );
  const selectedChannel = channels.data?.find(
    (item) => item.id === config.model.channel_id,
  );
  const profile = useQuery<ModelProfile>(
    selectedChannel
      ? `/channels/${selectedChannel.id}/model-profile?model=${encodeURIComponent(config.model.model || selectedChannel.config.default_model)}`
      : null,
  );
  const outputMaximum = profile.data?.max_output_tokens ?? 1048576;
  const outputTooLarge = config.model.max_output_tokens > outputMaximum;
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!featureAuthorityReady || authority.error) {
      setError(backendUpgradeMessage);
      return;
    }
    if (outputTooLarge) {
      setError("请先调整输出目标，当前模型的配置上限更小");
      return;
    }
    setSaving(true);
    setError(undefined);
    const body = {
      name,
      description,
      config: {
        ...config,
        output_requirements: requirements
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
        sop:
          sop === config.sop.join("\n") ? config.sop : sop.trim() ? [sop] : [],
      },
    };
    try {
      if (agent)
        await post(`/agents/${agent.id}/versions`, {
          ...body,
          expected_revision: agent.revision,
        });
      else await post("/agents", body);
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal title={agent ? agent.name : "创建智能体"} onClose={onClose} wide>
      {agent && (
        <div
          className="inline-tabs agent-detail-tabs"
          role="tablist"
          aria-label="智能体详情"
        >
          <button
            role="tab"
            aria-selected={tab === "config"}
            className={tab === "config" ? "active" : ""}
            onClick={() => setTab("config")}
          >
            配置
          </button>
          <button
            role="tab"
            aria-selected={tab === "history"}
            className={tab === "history" ? "active" : ""}
            onClick={() => setTab("history")}
          >
            运行历史
          </button>
        </div>
      )}
      {agent && tab === "history" ? (
        <AgentHistory
          agentId={agent.id}
          onOpenTask={(location) => {
            onClose();
            onOpenTask(location);
          }}
          onOpenRun={(id) => {
            onClose();
            onOpenRun(id);
          }}
        />
      ) : (
        <form onSubmit={submit} className="agent-config-form">
          <nav className="agent-section-nav" aria-label="智能体配置分区">
            {[
              ["basic", "基本信息"],
              ["instructions", "指令与 SOP"],
              ["skills", "Skills"],
              ["capabilities", "能力与模型"],
            ].map(([id, label]) => (
              <button
                type="button"
                key={id}
                onClick={() =>
                  document
                    .getElementById("agent-editor-" + id)
                    ?.scrollIntoView({
                      block: "start",
                      behavior: window.matchMedia(
                        "(prefers-reduced-motion: reduce)",
                      ).matches
                        ? "auto"
                        : "smooth",
                    })
                }
              >
                {label}
              </button>
            ))}
          </nav>
          <section id="agent-editor-basic" className="agent-editor-section">
            <h3>基本信息</h3>
            <div className="form-grid">
              <Field label="角色名称">
                <input
                  required
                  maxLength={100}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="例如：反驳专家"
                />
              </Field>
              <Field label="职责简述">
                <input
                  maxLength={2000}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="这个角色负责解决什么问题"
                />
              </Field>
            </div>
          </section>
          <section
            id="agent-editor-instructions"
            className="agent-editor-section"
          >
            <h3>指令与 SOP</h3>
            <Field label="角色指令" help="定义职责、判断方法、输出要求与边界。">
              <MarkdownEditor
                required
                rows={6}
                maxLength={20000}
                value={config.instructions}
                onChange={(value) =>
                  setConfig({ ...config, instructions: value })
                }
                placeholder="你负责……在证据不足时明确说明……"
              />
            </Field>
            <Field
              label="SOP"
              help="支持 Markdown 步骤和多行说明；协作顺序由任务安排控制。"
            >
              <MarkdownEditor
                rows={3}
                maxLength={20000}
                value={sop}
                onChange={(value) => setSop(value)}
              />
            </Field>
            <details className="channel-advanced">
              <summary>交付检查（可选）</summary>
              <Field
                label="必须出现的关键词"
                help="每行一个，最多12个；只检查文字是否出现，不校验真实性。不填写时仅检查是否有正文。"
              >
                <textarea
                  rows={3}
                  value={requirements}
                  onChange={(e) => setRequirements(e.target.value)}
                />
              </Field>
            </details>
            <ContractEditor
              value={config.work_contract}
              sop={sop}
              unsupported={driver?.kind === "agent_executor"}
              onChange={(work_contract) =>
                setConfig({ ...config, work_contract })
              }
            />
            <LearnedRules
              value={config.learned_rules ?? []}
              onChange={(learned_rules) =>
                setConfig({ ...config, learned_rules })
              }
              onOpenTask={onOpenTask}
            />
            <DeliveryRules
              rules={config.delivery_checks ?? []}
              onChange={(delivery_checks) =>
                setConfig({ ...config, delivery_checks })
              }
            />
          </section>
          <section id="agent-editor-skills" className="agent-editor-section">
            <h3>Skills</h3>
            <SkillSelector
              skills={skills.data ?? []}
              value={config.skill_version_ids}
              onChange={(skill_version_ids) =>
                setConfig({ ...config, skill_version_ids })
              }
            />
          </section>
          <section
            id="agent-editor-capabilities"
            className="agent-editor-section"
          >
            <h3>能力与模型</h3>
            <div className="form-grid">
              <Field
                label="模型连接"
                help="在“运行时”添加模型 API，再为角色选择。"
              >
                <select
                  value={
                    config.model.provider === "channel"
                      ? "channel:" + config.model.channel_id
                      : config.model.provider
                  }
                  onChange={(event) => {
                    const value = event.target.value;
                    setConfig({
                      ...config,
                      model: {
                        ...config.model,
                        provider: value.startsWith("channel:")
                          ? "channel"
                          : (value as "demo" | "configured"),
                        channel_id: value.startsWith("channel:")
                          ? value.slice(8)
                          : null,
                        driver_version: null,
                        driver_options: {},
                        model: "",
                      },
                    });
                  }}
                >
                  <option value="demo">演示模型 · 不产生模型费用</option>
                  {(liveReady || config.model.provider === "configured") && (
                    <option value="configured">
                      环境变量中的真实模型{liveReady ? "" : "（尚未配置）"}
                    </option>
                  )}
                  {adapters.data?.execution_drivers
                    .filter(
                      (d) => !["demo", "configured", "channel"].includes(d.id),
                    )
                    .map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  {channels.data?.map((channel) => (
                    <option
                      key={channel.id}
                      value={"channel:" + channel.id}
                      disabled={!channel.enabled}
                    >
                      {channel.name} · {channel.config.default_model}
                      {channel.enabled ? "" : "（已停用）"}
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="模型名称"
                help={
                  selectedChannel
                    ? "留空使用通道默认模型：" +
                      selectedChannel.config.default_model
                    : "留空使用连接的默认模型。"
                }
              >
                <input
                  value={config.model.model}
                  onChange={(e) =>
                    setConfig({
                      ...config,
                      model: { ...config.model, model: e.target.value },
                    })
                  }
                  placeholder="可选"
                />
              </Field>
            </div>
            {driver && (
              <>
                <SchemaFields
                  schema={driver.config_schema}
                  value={config.model.driver_options ?? {}}
                  onChange={(driver_options) =>
                    setConfig({
                      ...config,
                      model: { ...config.model, driver_options },
                    })
                  }
                />
                {driver.kind === "agent_executor" && (
                  <p className="notice">
                    完整执行器独立管理局部调用。
                    {driver.controls?.output_limit !== true
                      ? "不实施平台 Token 目标硬上限；"
                      : ""}
                    {driver.controls?.streaming !== true
                      ? "当前返回完整事件回执；"
                      : ""}
                    {driver.controls?.platform_tools !== true
                      ? "不接入平台工具，请清空已启用功能；"
                      : ""}
                    {driver.controls?.session_resume !== true
                      ? "恢复仅保留文件与回执，重新调用建立新会话。"
                      : ""}
                  </p>
                )}
              </>
            )}
            <Field
              label="启用功能"
              help="勾选即允许智能体调用；任务只能选择其中的子集，仍需满足运行时和所需资源条件。"
            >
              <CapabilitySelector
                showRequirements
                value={config.capability_ids ?? []}
                onChange={(capability_ids) =>
                  setConfig({ ...config, capability_ids })
                }
              />
            </Field>
            <ErrorNote
              message={
                authority.data && !featureAuthorityReady
                  ? backendUpgradeMessage
                  : undefined
              }
            />
            {authority.error && (
              <button
                type="button"
                className="button secondary"
                onClick={authority.refresh}
              >
                重试读取服务状态
              </button>
            )}
            <details className="channel-advanced">
              <summary>模型高级参数</summary>
              <div className="form-grid">
                <Field
                  label="生成 Token 目标"
                  help={
                    profile.data?.max_output_tokens
                      ? `模型上限 ${outputMaximum} · 上下文 ${profile.data.context_tokens ?? "未知"} · ${profile.data.source ?? "未知来源"}。推理模型的生成额度可能同时涵盖思考与正文。`
                      : "模型上限尚未配置；平台资源上限为 1,048,576 Token，实际仍受服务限制。"
                  }
                >
                  <input
                    type="number"
                    min={100}
                    max={outputMaximum}
                    required
                    disabled={driver?.controls?.output_limit === false}
                    value={config.model.max_output_tokens}
                    onChange={(event) =>
                      setConfig({
                        ...config,
                        model: {
                          ...config.model,
                          max_output_tokens: Number(event.target.value),
                        },
                      })
                    }
                  />
                </Field>
                <Field
                  label="Temperature"
                  help="仅在通道允许发送该参数时生效。"
                >
                  <input
                    type="number"
                    min={0}
                    max={2}
                    step={0.1}
                    required
                    value={config.model.temperature}
                    onChange={(event) =>
                      setConfig({
                        ...config,
                        model: {
                          ...config.model,
                          temperature: Number(event.target.value),
                        },
                      })
                    }
                  />
                </Field>
              </div>
            </details>
            {outputTooLarge && (
              <div className="notice">
                当前目标 {config.model.max_output_tokens} 超过模型上限{" "}
                {outputMaximum}。
                <button
                  type="button"
                  className="button secondary"
                  onClick={() =>
                    setConfig({
                      ...config,
                      model: {
                        ...config.model,
                        max_output_tokens: outputMaximum,
                      },
                    })
                  }
                >
                  调整为 {outputMaximum}
                </button>
              </div>
            )}
            <ErrorNote
              message={
                channels.error ||
                skills.error ||
                profile.error ||
                authority.error
              }
            />
          </section>
          {agent && (
            <div className="notice">
              保存后发布 v{agent.revision + 1}
              。关联工作区和私聊的后续任务自动使用新版；已提交和正在运行的任务保留原快照。
            </div>
          )}
          <ErrorNote message={error} />
          <div className="modal-actions">
            <button
              type="button"
              className="button secondary"
              onClick={onClose}
            >
              取消
            </button>
            <button
              className="button primary"
              disabled={saving || !featureAuthorityReady || !!authority.error}
            >
              {saving ? "保存中…" : agent ? "发布新版本" : "创建智能体"}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
