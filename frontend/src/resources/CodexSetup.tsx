import { useEffect, useState } from "react";
import { post, request } from "../api";
import { ErrorNote, Field, Modal } from "../components/ui";
import { isRecord } from "../attachments/types";

type Setup = {
  configured: boolean;
  runtime_ready: boolean;
  revision: string;
  model: string;
};
function parse(value: unknown): Setup {
  if (
    !isRecord(value) ||
    typeof value.configured !== "boolean" ||
    typeof value.runtime_ready !== "boolean" ||
    typeof value.revision !== "string" ||
    typeof value.model !== "string"
  )
    throw new Error("编码环境配置回执不完整，请先检查执行服务");
  return value as Setup;
}
export function CodexSetup({
  connectionId,
  onClose,
}: {
  connectionId: string;
  onClose: () => void;
}) {
  const [setup, setSetup] = useState<Setup>(),
    [key, setKey] = useState(""),
    [model, setModel] = useState("");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState<string>(),
    [saved, setSaved] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    void request<unknown>(
      `/service-connections/${connectionId}/agent-configuration`,
      { signal: abort.signal },
    )
      .then((value) => {
        if (abort.signal.aborted) return;
        const current = parse(value);
        setSetup(current);
        setModel(current.model);
      })
      .catch((cause) => {
        if (!abort.signal.aborted)
          setError(cause instanceof Error ? cause.message : "读取编码配置失败");
      });
    return () => abort.abort();
  }, [connectionId]);
  const save = async () => {
    if (!setup || busy) return;
    setBusy(true);
    setError(undefined);
    setSaved(false);
    try {
      const result = parse(
        await post(`/service-connections/${connectionId}/agent-configuration`, {
          ...(key ? { api_key: key } : {}),
          model,
          expected_revision: setup.revision,
        }),
      );
      setSetup(result);
      setKey("");
      setSaved(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="配置完整编码 Agent" onClose={onClose}>
      <p>
        该配置用于独立环境中的完整 Codex。模型连接、Tavily
        搜索连接和这里的编码密钥分别配置。
      </p>
      <ErrorNote message={error} />
      {setup && (
        <p className="notice">
          执行工具：
          {setup.runtime_ready
            ? "内层隔离已实测通过"
            : "内层隔离尚未通过，请先检查执行环境"}
          。OpenAI 密钥：
          {setup.configured ? "已配置，未自动验证账号" : "尚未配置"}。
        </p>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          e.stopPropagation();
          void save();
        }}
      >
        <Field
          label="OpenAI API Key（完整编码 Agent）"
          help="填写从 OpenAI API 账号后台创建、用于此工程环境的 API Key。执行服务加密保存密钥；工程内的编码工具使用临时代理令牌。保存不调用模型。编辑已有配置时留空保留原密钥。"
        >
          <input
            type="password"
            autoComplete="new-password"
            required={!setup?.configured}
            maxLength={4096}
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder={
              setup?.configured ? "留空保留已配置密钥" : "填写 OpenAI API Key"
            }
          />
        </Field>
        <Field
          label="编码模型（可选）"
          help="填写 OpenAI API 账号可用的实际模型标识。留空使用编码工具默认模型；角色明确指定模型时优先使用角色设置。模型权限和费用由该 OpenAI API 账号决定。"
        >
          <input
            value={model}
            maxLength={150}
            onChange={(e) => setModel(e.target.value)}
            placeholder="留空使用编码工具默认模型"
          />
        </Field>
        <p>
          <a
            href="https://learn.chatgpt.com/docs/auth"
            target="_blank"
            rel="noreferrer"
          >
            查看 OpenAI 官方鉴权说明
          </a>
        </p>
        {saved && (
          <p role="status">
            配置已加密保存，未调用模型。为角色选择“Codex ·
            隔离执行服务”，并在新任务中选择本执行环境，配置名使用
            codex。已有执行不会热换环境。
          </p>
        )}
        <button className="button primary" disabled={!setup || busy}>
          {busy ? "正在保存…" : "保存编码配置"}
        </button>
      </form>
    </Modal>
  );
}
