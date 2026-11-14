import { useEffect, useState } from "react";
import { post, request } from "../../api";
import { DateText, ErrorNote, Field, Modal } from "../../components/ui";
import {
  isTargetBound,
  type Bot,
  type Destination,
  type PairCode,
} from "./types";

export function PairForm({
  item,
  bots,
  onClose,
  onChanged,
}: {
  item: Destination;
  bots: Bot[];
  onClose: () => void;
  onChanged: () => void;
}) {
  const available = bots.filter((bot) => bot.enabled && bot.has_secret);
  const [appId, setAppId] = useState(
    () =>
      item.targets.find(
        (target) =>
          target.pending_id &&
          available.some((bot) => bot.app_id === target.app_id),
      )?.app_id ?? (available.length === 1 ? available[0].app_id : ""),
  );
  const [grantAccess, setGrantAccess] = useState(true);
  const [publishPolicy, setPublishPolicy] = useState("keep");
  const [code, setCode] = useState<PairCode>();
  const [copyState, setCopyState] = useState("");
  const [busy, setBusy] = useState(false);
  const [proofMatches, setProofMatches] = useState(false);
  const [error, setError] = useState<string>();
  const target = item.targets.find((entry) => entry.app_id === appId);
  const canPair = available.some((bot) => bot.app_id === appId);

  useEffect(() => setProofMatches(false), [target?.pending_id]);

  async function generate() {
    if (!canPair) return;
    setBusy(true);
    setError(undefined);
    setCode(undefined);
    setCopyState("");
    setProofMatches(false);
    try {
      setCode(
        await post<PairCode>(`/qq/destinations/${item.id}/pair`, {
          app_id: appId,
          grant_access: grantAccess,
          allow_publish:
            item.chat_scope !== "group" || publishPolicy === "keep"
              ? null
              : publishPolicy === "allow",
        }),
      );
      onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "生成绑定码失败");
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (!canPair || !target?.pending_id || !proofMatches) return;
    setBusy(true);
    setError(undefined);
    try {
      await request(`/qq/destinations/${item.id}/confirm`, {
        method: "POST",
        body: JSON.stringify({ pending_id: target.pending_id }),
      });
      onChanged();
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "确认绑定失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title="绑定 QQ 机器人" onClose={() => !busy && onClose()}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void generate();
        }}
      >
        <Field label="选择机器人">
          <select
            required
            value={appId}
            onChange={(event) => {
              setAppId(event.target.value);
              setPublishPolicy("keep");
              setCode(undefined);
              setCopyState("");
            }}
          >
            <option value="">请选择</option>
            {available.map((bot) => (
              <option key={bot.app_id} value={bot.app_id}>
                {bot.label}
              </option>
            ))}
          </select>
        </Field>
        {item.chat_scope === "group" && (
          <p className="muted">
            先在 QQ 开放平台将机器人添加到目标群。首次绑定由 QQ
            群主或管理员在群里 @ 该机器人，已绑定群可用新绑定码授权指定成员。
          </p>
        )}
        <label className="check-row">
          <input
            type="checkbox"
            checked={grantAccess}
            onChange={(event) => setGrantAccess(event.target.checked)}
          />
          授权发送绑定命令的 QQ 账号在此会话使用机器人
        </label>
        {item.chat_scope === "group" && (
          <Field
            label="公开摘要权限"
            help="授予或撤回群发布权限时，由群主或管理员发送绑定命令。"
          >
            <select
              value={publishPolicy}
              onChange={(event) => setPublishPolicy(event.target.value)}
            >
              <option value="keep">
                {isTargetBound(target) ? "保留现有发布权限" : "默认关闭群发布"}
              </option>
              <option value="allow">允许发布经 MAC 确认的公开摘要</option>
              {isTargetBound(target) && (
                <option value="deny">撤回群发布权限</option>
              )}
            </select>
          </Field>
        )}
        <div className="qq-line">
          <button
            type="submit"
            className="button primary"
            disabled={busy || !canPair}
          >
            生成绑定码
          </button>
        </div>
      </form>
      {code && (
        <div className="notice">
          <Field
            label="绑定命令"
            help={
              item.chat_scope === "group"
                ? "将命令发送给对应的群机器人，等待 QQ 返回核对码。"
                : "打开该机器人私聊并发送命令，等待 QQ 返回核对码。"
            }
          >
            <input value={`/绑定 ${code.code}`} readOnly />
          </Field>
          <div className="qq-line">
            <button
              type="button"
              className="button secondary"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(`/绑定 ${code.code}`);
                  setCopyState("已复制绑定命令");
                } catch {
                  setCopyState("可手动复制上方绑定命令");
                }
              }}
            >
              复制绑定命令
            </button>
            <span>
              到期时间 <DateText value={code.expires_at} />
            </span>
          </div>
          {copyState && <p role="status">{copyState}</p>}
        </div>
      )}
      {target?.pending_id && (
        <div className="notice">
          <p>
            请核对 QQ 回复中的核对码。MAC 当前收到的核对码为{" "}
            <code>{target.pending_proof}</code>。
          </p>
          <label className="check-row">
            <input
              type="checkbox"
              checked={proofMatches}
              onChange={(event) => setProofMatches(event.target.checked)}
            />
            我在目标 QQ 会话中看到了相同的核对码
          </label>
          <button
            type="button"
            className="button primary"
            disabled={
              busy || !canPair || !proofMatches || !target.pending_proof
            }
            onClick={() => void confirm()}
          >
            确认绑定
          </button>
        </div>
      )}
      <ErrorNote message={error} />
    </Modal>
  );
}
