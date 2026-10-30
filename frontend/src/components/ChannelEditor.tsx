import { ModelCapabilities } from "./ModelCapabilities";
import { useState, type FormEvent } from "react";
import { post } from "../api";
import { channelDefaults, vendorLabels } from "../channels";
import type { Channel, ConnectionConfig } from "../types";
import { ErrorNote, Field, Modal } from "./ui";
import { useQuery } from "../hooks";
import { SchemaFields } from "../framework/SchemaFields";
import type { RuntimeAdapters } from "../framework/types";

export function ChannelEditor({
  channel,
  onClose,
  onSaved,
}: {
  channel?: Channel;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(channel?.name ?? "");
  const [config, setConfig] = useState<ConnectionConfig>(
    channel?.config ?? channelDefaults("openai"),
  );
  const [apiKey, setApiKey] = useState("");
  const [enabled, setEnabled] = useState(channel?.enabled ?? true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string>();
  const adapters = useQuery<RuntimeAdapters>("/runtime-adapters");
  const adapter = adapters.data?.model_transports.find(
    (a) =>
      a.id === (config.adapter_id ?? "native-text") &&
      a.version === (config.adapter_version ?? "2"),
  );
  const change = <K extends keyof ConnectionConfig>(
    key: K,
    value: ConnectionConfig[K],
  ) => setConfig((previous) => ({ ...previous, [key]: value }));
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(undefined);
    try {
      const body = {
        name,
        config,
        enabled,
        ...(apiKey ? { api_key: apiKey } : {}),
      };
      if (channel)
        await post("/channels/" + channel.id + "/versions", {
          ...body,
          expected_revision: channel.revision,
        });
      else await post("/channels", body);
      setApiKey("");
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title={channel ? "编辑连接通道" : "创建连接通道"}
      onClose={onClose}
      wide
    >
      <form onSubmit={submit}>
        <div className="form-grid">
          <Field label="通道名称">
            <input
              required
              maxLength={100}
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="例如：策略组 · Qwen"
            />
          </Field>
          <Field label="服务类型">
            <select
              value={config.vendor}
              onChange={(event) => {
                setConfig(
                  channelDefaults(
                    event.target.value as ConnectionConfig["vendor"],
                  ),
                );
                setApiKey("");
              }}
            >
              {Object.entries(vendorLabels).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
              {!vendorLabels[config.vendor] && (
                <option value={config.vendor}>{config.vendor}</option>
              )}
            </select>
          </Field>
        </div>
        <details className="channel-advanced">
          <summary>连接适配</summary>
          <Field label="服务标识">
            <input
              required
              maxLength={64}
              pattern="[a-zA-Z0-9_.-]+"
              value={config.vendor}
              onChange={(e) => change("vendor", e.target.value)}
            />
          </Field>
          <Field label="适配器">
            <select
              value={
                (config.adapter_id ?? "native-text") +
                "@" +
                (config.adapter_version ?? "2")
              }
              onChange={(e) => {
                const selected = adapters.data?.model_transports.find(
                  (a) => a.id + "@" + a.version === e.target.value,
                );
                if (selected)
                  setConfig({
                    ...config,
                    adapter_id: selected.id,
                    adapter_version: selected.version,
                    adapter_options: {},
                    protocol: selected.protocols?.[0] ?? "",
                  });
              }}
            >
              {adapters.data?.model_transports.map((a) => (
                <option key={a.id + a.version} value={a.id + "@" + a.version}>
                  {a.name} · v{a.version}
                </option>
              ))}
            </select>
          </Field>
          {adapter && (
            <SchemaFields
              schema={adapter.config_schema}
              value={config.adapter_options ?? {}}
              onChange={(adapter_options) =>
                change("adapter_options", adapter_options)
              }
            />
          )}
        </details>
        <Field
          label="API 基础地址"
          help={
            config.vendor === "kimi"
              ? "中国站：https://api.moonshot.cn/v1；国际站：https://api.moonshot.ai/v1。地址需与密钥所属站点一致。"
              : config.vendor === "qwen"
                ? "按百炼控制台填写与你的地域、业务空间及 API Key 匹配的基础地址。"
                : "填写基础地址，例如 https://api.openai.com/v1。本机服务可使用 http://127.0.0.1:端口/v1。"
          }
        >
          <input
            required
            type="url"
            maxLength={500}
            value={config.base_url}
            onChange={(event) => change("base_url", event.target.value)}
            placeholder="https://服务地址/v1"
          />
        </Field>
        <div className="form-grid">
          <Field
            label="默认模型"
            help="填写服务中真实可用的模型 ID；角色可以单独覆盖。"
          >
            <input
              required
              maxLength={150}
              value={config.default_model}
              onChange={(event) => change("default_model", event.target.value)}
              placeholder="填写账号可用的模型 ID"
            />
          </Field>
          <Field label="接口协议">
            <select
              disabled={config.vendor === "kimi"}
              value={config.protocol}
              onChange={(event) =>
                setConfig({
                  ...config,
                  protocol: event.target.value as ConnectionConfig["protocol"],
                  enable_thinking: null,
                })
              }
            >
              {(adapter?.protocols ?? ["responses", "chat_completions"]).map(
                (protocol) => (
                  <option key={protocol} value={protocol}>
                    {protocol === "responses"
                      ? "Responses API"
                      : protocol === "chat_completions"
                        ? "Chat Completions"
                        : protocol}
                  </option>
                ),
              )}
            </select>
          </Field>
        </div>
        <div className="channel-switches">
          <label>
            <input
              type="checkbox"
              checked={config.streaming ?? true}
              onChange={(e) => change("streaming", e.target.checked)}
            />
            流式接收
          </label>
          <label>
            <input
              type="checkbox"
              checked={config.requires_api_key}
              onChange={(event) => {
                change("requires_api_key", event.target.checked);
                setApiKey("");
              }}
            />
            需要 API Key
          </label>
          <label>
            <input
              type="checkbox"
              checked={enabled}
              onChange={(event) => setEnabled(event.target.checked)}
            />
            启用这个通道
          </label>
        </div>
        {config.requires_api_key && (
          <Field
            label="API Key"
            help={
              channel?.has_credential
                ? "已保存凭据。留空保留当前密钥；修改 API 地址时需重新填写。"
                : "仅提交到本机后端加密保存，保存后不再回显。"
            }
          >
            <input
              type="password"
              autoComplete="new-password"
              required={!channel?.has_credential}
              maxLength={4096}
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
              placeholder={
                channel?.has_credential
                  ? "留空保留已保存的密钥"
                  : "输入 API Key"
              }
            />
          </Field>
        )}
        <details className="channel-advanced">
          <summary>请求参数</summary>
          <div className="form-grid">
            <Field label="非流式等待超时（秒）">
              <input
                type="number"
                min={1}
                max={600}
                required
                value={config.timeout_seconds}
                onChange={(event) =>
                  change("timeout_seconds", Number(event.target.value))
                }
              />
            </Field>
            {config.protocol === "chat_completions" && (
              <Field label="输出额度参数">
                <select
                  value={config.token_parameter}
                  onChange={(event) =>
                    change(
                      "token_parameter",
                      event.target.value as ConnectionConfig["token_parameter"],
                    )
                  }
                >
                  <option value="max_tokens">max_tokens</option>
                  <option value="max_completion_tokens">
                    max_completion_tokens
                  </option>
                </select>
              </Field>
            )}
            {config.protocol === "chat_completions" && (
              <Field
                label="思考模式参数"
                help={
                  config.vendor === "kimi"
                    ? "K2.5/2.6可开关。K3、K2.7 Code必须使用服务默认值或开启；K3可另外设置推理强度。"
                    : "仅对支持 enable_thinking 的服务设置。"
                }
              >
                <select
                  value={
                    config.enable_thinking === null
                      ? "default"
                      : String(config.enable_thinking)
                  }
                  onChange={(event) =>
                    change(
                      "enable_thinking",
                      event.target.value === "default"
                        ? null
                        : event.target.value === "true",
                    )
                  }
                >
                  <option value="default">使用服务默认值</option>
                  <option value="false">关闭思考模式</option>
                  <option value="true">开启思考模式</option>
                </select>
              </Field>
            )}
            {(config.vendor === "kimi" ||
              config.protocol === "responses" ||
              config.model_profiles?.some(
                (p) => p.reasoning_efforts?.length,
              )) && (
              <Field
                label="推理强度"
                help="依照所选模型能力档案校验；留空使用默认值。"
              >
                <select
                  value={config.reasoning_effort ?? ""}
                  onChange={(e) =>
                    change(
                      "reasoning_effort",
                      (e.target.value ||
                        null) as ConnectionConfig["reasoning_effort"],
                    )
                  }
                >
                  <option value="">服务默认值</option>
                  <option value="low">low</option>
                  <option value="medium">medium</option>
                  <option value="high">high</option>
                  <option value="xhigh">xhigh</option>
                  <option value="max">max</option>
                </select>
              </Field>
            )}
          </div>
          <div className="form-grid">
            {(
              [
                ["connect_timeout_seconds", "连接超时（秒）", 20, 120],
                [
                  "first_response_timeout_seconds",
                  "首个响应等待（秒）",
                  180,
                  900,
                ],
                ["idle_timeout_seconds", "流式空闲超时（秒）", 90, 600],
                ["total_timeout_seconds", "单次总时限（秒）", 900, 3600],
              ] as const
            ).map(([key, label, fallback, max]) => (
              <Field key={key} label={label}>
                <input
                  type="number"
                  required
                  min={1}
                  max={max}
                  value={config[key] ?? fallback}
                  onChange={(e) => change(key, Number(e.target.value))}
                />
              </Field>
            ))}
          </div>
          <p className="muted">
            上下文容量按实际模型填写；平台会预留输出和工具空间。关闭流式后使用非流式等待超时，不会自动重复请求。
          </p>
          <label className="inline-check">
            <input
              type="checkbox"
              disabled={config.vendor === "kimi"}
              checked={config.send_temperature}
              onChange={(event) =>
                change("send_temperature", event.target.checked)
              }
            />
            发送角色的 temperature 参数
          </label>
          <p className="muted">
            部分推理模型不接受 temperature，可在这里关闭发送。
          </p>
        </details>
        <ModelCapabilities config={config} onChange={setConfig} />
        {channel && (
          <div className="notice">
            保存将产生新通道版本。已有运行继续使用原版本的地址、参数和凭据；停用通道会阻止后续调用。正在发送的请求可能仍会完成。
          </div>
        )}
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button type="button" className="button secondary" onClick={onClose}>
            取消
          </button>
          <button className="button primary" disabled={saving}>
            {saving ? "保存中…" : "保存通道"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
