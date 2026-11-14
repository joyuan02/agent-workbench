import { useState } from "react";
import { post } from "../../api";
import { ErrorNote, Field, Modal } from "../../components/ui";
import type { Agent } from "../../types";
import type { Bot } from "./types";

export function BotForm({
  bot,
  agents,
  onClose,
  onSaved,
}: {
  bot?: Bot;
  agents: Agent[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [appId, setAppId] = useState(bot?.app_id ?? "");
  const [label, setLabel] = useState(bot?.label ?? "");
  const [mode, setMode] = useState<Bot["mode"]>(bot?.mode ?? "master");
  const [enabled, setEnabled] = useState(bot?.enabled ?? false);
  const [agent, setAgent] = useState(bot?.agent_version_id ?? "");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  async function save() {
    setBusy(true);
    setError(undefined);
    try {
      await post("/qq/bots", {
        app_id: appId.trim(),
        label: label.trim(),
        mode,
        enabled,
        agent_version_id: mode === "agent" ? agent : null,
        ...(secret.trim() ? { client_secret: secret.trim() } : {}),
      });
      setSecret("");
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      title={bot ? "编辑 QQ 机器人" : "添加 QQ 机器人"}
      onClose={() => !busy && onClose()}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <Field label="机器人名称">
          <input
            required
            maxLength={80}
            value={label}
            onChange={(event) => setLabel(event.target.value)}
          />
        </Field>
        <Field
          label="AppID"
          help="从 QQ 开放平台的机器人应用配置中复制 AppID。"
        >
          <input
            required
            readOnly={!!bot}
            inputMode="numeric"
            maxLength={32}
            pattern="[0-9]+"
            value={appId}
            onChange={(event) => setAppId(event.target.value)}
          />
        </Field>
        <Field
          label="AppSecret"
          help="填写此机器人的 AppSecret。编辑时留空保留原密钥。"
        >
          <input
            type="password"
            autoComplete="new-password"
            maxLength={512}
            required={!bot?.has_secret}
            value={secret}
            onChange={(event) => setSecret(event.target.value)}
          />
        </Field>
        <Field
          label="机器人用途"
          help="总控机器人用于查询项目或启动已授权流程。智能体机器人对应一个指定的智能体版本。"
        >
          <select
            value={mode}
            onChange={(event) => setMode(event.target.value as Bot["mode"])}
          >
            <option value="master">总控机器人</option>
            <option value="agent">智能体机器人</option>
          </select>
        </Field>
        {mode === "agent" && (
          <Field label="智能体版本">
            <select
              required
              value={agent}
              onChange={(event) => setAgent(event.target.value)}
            >
              <option value="">选择智能体</option>
              {agent && !agents.some((item) => item.version_id === agent) && (
                <option value={agent}>保留当前绑定的版本</option>
              )}
              {agents.map((item) => (
                <option key={item.id} value={item.version_id}>
                  {item.name} v{item.revision}
                </option>
              ))}
            </select>
          </Field>
        )}
        <label className="check-row">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(event) => setEnabled(event.target.checked)}
          />
          启用此机器人
        </label>
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button
            type="submit"
            className="button primary"
            disabled={
              busy ||
              !label.trim() ||
              !appId.trim() ||
              (mode === "agent" && !agent)
            }
          >
            保存机器人
          </button>
        </div>
      </form>
    </Modal>
  );
}
