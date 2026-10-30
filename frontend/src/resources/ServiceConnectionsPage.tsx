import { useState } from "react";
import { patch, post } from "../api";
import { useQuery } from "../hooks";
import { DateText, ErrorNote, Field, Modal } from "../components/ui";
import { HelpTip } from "../components/HelpTip";
import { SchemaFields } from "../framework/SchemaFields";
import type { JsonSchema } from "../framework/types";
import type { ServiceConnection } from "./types";
import { CodexSetup } from "./CodexSetup";

export function ServiceConnectionsPage({
  kind,
  onChanged,
  onUse,
}: {
  kind?: string;
  onChanged?: () => void;
  onUse?: (connection: ServiceConnection) => void;
}) {
  const connections = useQuery<ServiceConnection[]>("/service-connections");
  const providers =
    useQuery<
      { id: string; name: string; kind: string; config_schema: JsonSchema }[]
    >("/service-providers");
  const [editing, setEditing] = useState<ServiceConnection | null>();
  const [provider, setProvider] = useState(
    kind === "environment" ? "sandbox-gateway" : "tavily",
  );
  const [name, setName] = useState("");
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [key, setKey] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [receipt, setReceipt] = useState<Record<string, unknown>>();
  const [saved, setSaved] = useState(false);
  const [agentSetup, setAgentSetup] = useState<string>();
  const open = (item: ServiceConnection | null) => {
    setSaved(false);
    setEditing(item);
    setProvider(
      item?.provider ?? (kind === "environment" ? "sandbox-gateway" : "tavily"),
    );
    setName(item?.name ?? "");
    setConfig(item?.config ?? {});
    setKey("");
    setEnabled(item?.enabled ?? true);
    setError(undefined);
  };
  const save = async () => {
    setBusy(true);
    setError(undefined);
    try {
      const value = {
        name,
        provider,
        config,
        enabled,
        ...(key ? { api_key: key } : {}),
      };
      if (editing)
        await patch("/service-connections/" + editing.id, {
          ...value,
          expected_revision: editing.revision,
        });
      else await post("/service-connections", value);
      setEditing(undefined);
      connections.refresh();
      onChanged?.();
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="text-section">
      <div className="page-heading">
        <h2>
          {kind === "environment"
            ? "执行环境"
            : kind === "research"
              ? "联网搜索服务：Tavily"
              : "服务连接"}
          <HelpTip label="服务连接">
            {kind === "environment"
              ? "独立工程服务负责隔离执行、文件和测试回执。先部署服务，再填写地址及其专用令牌。"
              : "网页搜索目前接入 Tavily，需单独填写 Tavily API Key；聊天模型的 API Key 在运行时的模型连接中配置。保存后还需为角色及本次任务开放联网。"}
          </HelpTip>
        </h2>
        <button
          type="button"
          className="button primary"
          onClick={() => open(null)}
        >
          添加连接
        </button>
      </div>
      <ErrorNote message={error || connections.error || providers.error} />
      {agentSetup && (
        <CodexSetup
          connectionId={agentSetup}
          onClose={() => setAgentSetup(undefined)}
        />
      )}
      {saved && (
        <p role="status" className="notice">
          {provider === "tavily"
            ? "连接已保存，尚未自动测试。使用联网时，还需开启智能体功能并在任务或私聊中选择该服务。"
            : "执行环境连接已保存，尚未自动检查。请检查环境，并在新任务或私聊中选择该连接；完整编码 Agent 还需单独配置 OpenAI API Key。"}
        </p>
      )}
      {!connections.loading &&
        !connections.error &&
        connections.data?.filter((c) => !kind || c.kind === kind).length ===
          0 && (
          <p className="notice">
            {kind === "environment"
              ? "尚未配置执行环境。"
              : "尚未配置联网搜索连接。添加 Tavily 并填写 Tavily API Key 后，可测试搜索。"}
          </p>
        )}
      {connections.data
        ?.filter((c) => !kind || c.kind === kind)
        .map((c) => (
          <div className="memory-entry" key={c.id}>
            <strong>{c.name}</strong>
            <span className="muted">
              {" "}
              ·{" "}
              {providers.data?.find((p) => p.id === c.provider)?.name ??
                c.provider}{" "}
              · {c.enabled ? "已启用" : "已停用"}
            </span>
            {c.available === false && (
              <p className="notice">{c.unavailable_reason}</p>
            )}
            <p className="muted">
              {!c.has_credential
                ? c.provider === "tavily"
                  ? "缺少 Tavily API Key"
                  : "缺少执行服务令牌"
                : !c.last_test?.checked_at ||
                    c.last_test.revision !== c.revision
                  ? "已保存配置，尚未测试"
                  : c.last_test.state === "connected"
                    ? "最近测试通过"
                    : "最近测试未通过"}
              {c.last_test?.checked_at && (
                <>
                  {" "}
                  · <DateText value={c.last_test.checked_at} />
                </>
              )}
              {c.last_test?.message ? ` · ${c.last_test.message}` : ""}
            </p>
            <div className="modal-actions">
              {onUse && c.kind === "research" && (
                <button
                  type="button"
                  className="button primary"
                  disabled={
                    !c.enabled || !c.has_credential || c.available === false
                  }
                  onClick={() => onUse(c)}
                >
                  用于当前会话
                </button>
              )}
              {c.kind === "environment" && (
                <button
                  type="button"
                  className="button secondary"
                  disabled={!c.enabled || !c.has_credential}
                  onClick={() => setAgentSetup(c.id)}
                >
                  配置完整编码 Agent
                </button>
              )}
              <button
                type="button"
                className="button secondary"
                onClick={() => open(c)}
              >
                编辑
              </button>
              <button
                className="button secondary"
                type="button"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  setError(undefined);
                  try {
                    setReceipt(
                      await post<Record<string, unknown>>(
                        "/service-connections/" + c.id + "/test",
                        {},
                      ),
                    );
                    connections.refresh();
                    onChanged?.();
                  } catch (e) {
                    setError(e instanceof Error ? e.message : "测试失败");
                    connections.refresh();
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {c.kind === "research" ? "测试搜索（1 次请求）" : "检查环境"}
              </button>
            </div>
          </div>
        ))}
      {receipt && (
        <details>
          <summary>查看本次检查回执</summary>
          <pre className="json-view" role="status">
            {JSON.stringify(receipt, null, 2)}
          </pre>
        </details>
      )}
      {editing !== undefined && (
        <Modal
          title={editing ? "编辑服务连接" : "添加服务连接"}
          onClose={() => setEditing(undefined)}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              e.stopPropagation();
              void save();
            }}
          >
            <Field label="名称">
              <input
                required
                value={name}
                maxLength={100}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            <Field label="服务">
              <select
                value={provider}
                onChange={(e) => {
                  setProvider(e.target.value);
                  setConfig({});
                }}
              >
                {providers.data
                  ?.filter((p) => !kind || p.kind === kind)
                  .map((p) => (
                    <option value={p.id} key={p.id}>
                      {p.name}
                    </option>
                  ))}
              </select>
            </Field>
            <SchemaFields
              schema={
                providers.data?.find((p) => p.id === provider)?.config_schema ??
                {}
              }
              value={config}
              onChange={setConfig}
            />
            <Field
              label={provider === "tavily" ? "Tavily API Key" : "执行服务令牌"}
              help={
                provider === "tavily"
                  ? "填写在 Tavily 账号后台获取的 API Key，用于网页搜索和正文提取。聊天模型的密钥在运行时的模型连接中配置。编辑已有连接时留空保留原密钥；测试搜索会发送一次请求并可能消耗 Tavily 服务额度。"
                  : "填写独立执行服务配置的专用访问令牌，需与该服务一致。编辑已有连接时留空保留；更换地址时需重新填写。"
              }
            >
              <input
                type="password"
                required={!editing?.has_credential}
                maxLength={4096}
                autoComplete="new-password"
                value={key}
                onChange={(e) => setKey(e.target.value)}
              />
            </Field>
            <label className="check-row">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
              />
              启用
            </label>
            <ErrorNote message={error} />
            <div className="modal-actions">
              <button className="button primary" disabled={busy}>
                保存
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
