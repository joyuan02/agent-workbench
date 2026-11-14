import { useState } from "react";
import { request } from "../../api";
import { ErrorNote, Modal } from "../../components/ui";
import { useQuery } from "../../hooks";
import type { Agent } from "../../types";
import { BotForm } from "./BotForm";
import { DestinationForm } from "./DestinationForm";
import { PairForm } from "./PairForm";
import { PublicationForm } from "./PublicationForm";
import {
  botStatuses,
  isTargetBound,
  type Bot,
  type Destination,
  type Settings,
} from "./types";
import "./qq.css";

type Removal = { title: string; details: string; path: string };

export function QqConnections({ agents }: { agents: Agent[] }) {
  const settings = useQuery<Settings>("/qq/settings", 5000);
  const [bot, setBot] = useState<Bot | "new">();
  const [destination, setDestination] = useState<Destination | "new">();
  const [pairId, setPairId] = useState<string>();
  const [publicationId, setPublicationId] = useState<string>();
  const [removal, setRemoval] = useState<Removal>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const destinations = settings.data?.destinations ?? [];
  const bots = settings.data?.bots ?? [];
  const pairTarget = destinations.find((item) => item.id === pairId);
  const publicationTarget = destinations.find(
    (item) => item.id === publicationId,
  );
  const botLabels = Object.fromEntries(
    bots.map((item) => [item.app_id, item.label]),
  );

  async function remove(item: Removal) {
    setBusy(true);
    setError(undefined);
    try {
      await request(item.path, { method: "DELETE" });
      setRemoval(undefined);
      settings.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "移除失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="text-section qq-connections" aria-label="QQ 连接">
      <div className="page-heading">
        <h2>QQ 连接</h2>
      </div>
      <ErrorNote message={settings.error} />
      {settings.data && (
        <>
          <div className="qq-heading">
            <h3>机器人</h3>
            <button
              type="button"
              className="button primary"
              onClick={() => setBot("new")}
            >
              添加 QQ 机器人
            </button>
          </div>
          {!bots.length && (
            <p className="muted">
              从 QQ 开放平台获取机器人 AppID 和 AppSecret 后添加连接。
            </p>
          )}
          {bots.map((item) => (
            <article
              className="memory-entry"
              key={item.app_id}
              aria-label={item.label}
            >
              <strong>{item.label}</strong>
              <span className="muted">
                {" "}
                · {item.mode === "master"
                  ? "总控机器人"
                  : "智能体机器人"} · {botStatuses[item.status] ?? item.status}
              </span>
              <p className="muted">
                AppID {item.app_id}
                {!item.has_secret && " · 尚未保存密钥"}
              </p>
              {item.mode === "agent" && (
                <p className="muted">
                  {agents.find(
                    (agent) => agent.version_id === item.agent_version_id,
                  )?.name ?? "已绑定智能体版本"}
                </p>
              )}
              <div className="qq-line">
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => setBot(item)}
                >
                  编辑机器人
                </button>
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => {
                    setError(undefined);
                    setRemoval({
                      title: "移除 QQ 机器人",
                      details: `移除「${item.label}」将使它无法继续接收或发送 QQ 消息。`,
                      path: `/qq/bots/${encodeURIComponent(item.app_id)}`,
                    });
                  }}
                >
                  移除机器人
                </button>
              </div>
            </article>
          ))}
          <div className="qq-heading">
            <h3>群聊与私聊入口</h3>
            <button
              type="button"
              className="button secondary"
              onClick={() => setDestination("new")}
            >
              添加 QQ 入口
            </button>
          </div>
          {!destinations.length && (
            <p className="muted">
              添加入口并选择机器人，通过绑定码关联 QQ 群或私聊。
            </p>
          )}
          {destinations.map((item) => (
            <article
              className="memory-entry"
              key={item.id}
              aria-label={item.label}
            >
              <strong>{item.label}</strong>
              <span className="muted">
                {" "}
                · {item.chat_scope === "group" ? "QQ群" : "好友私聊"} ·{" "}
                {item.active ? "已启用" : "已停用"}
              </span>
              {!item.targets.length && <p className="muted">尚未绑定机器人</p>}
              {item.targets.map((target) => {
                const bound = isTargetBound(target);
                const pending = !!target.pending_id;
                return (
                  <div className="qq-line qq-target" key={target.app_id}>
                    <span>{botLabels[target.app_id] ?? target.app_id}</span>
                    <span className="muted">
                      {bound ? "已绑定" : "尚未绑定"}
                      {pending && " · 等待在 MAC 中核对"}
                    </span>
                    {typeof target.grant_count === "number" && (
                      <span className="muted">
                        {target.grant_count} 个已授权账号
                      </span>
                    )}
                    {target.allow_publish && (
                      <span className="muted">可发布公开摘要</span>
                    )}
                    {(bound || pending) && (
                      <button
                        type="button"
                        className="button secondary"
                        onClick={() => {
                          setError(undefined);
                          setRemoval({
                            title: bound
                              ? "解除 QQ 绑定"
                              : "取消待确认的 QQ 绑定",
                            details: bound
                              ? `撤销「${botLabels[target.app_id] ?? target.app_id}」在「${item.label}」的会话权限。`
                              : `取消「${botLabels[target.app_id] ?? target.app_id}」在「${item.label}」的待确认绑定。`,
                            path: `/qq/destinations/${item.id}/targets/${encodeURIComponent(target.app_id)}`,
                          });
                        }}
                      >
                        {bound ? "解除绑定" : "取消待确认绑定"}
                      </button>
                    )}
                  </div>
                );
              })}
              {item.allow_start && (
                <p className="muted">
                  允许启动的流程
                  {Object.keys(item.workflow_aliases).length
                    ? ` · ${Object.keys(item.workflow_aliases).join("、")}`
                    : " · 尚未配置"}
                </p>
              )}
              <div className="qq-line">
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => setDestination(item)}
                >
                  编辑入口
                </button>
                <button
                  type="button"
                  className="button secondary"
                  disabled={
                    !item.active ||
                    !bots.some((entry) => entry.enabled && entry.has_secret)
                  }
                  onClick={() => setPairId(item.id)}
                >
                  绑定 / 授权
                </button>
                {item.chat_scope === "group" &&
                  !!item.project_id &&
                  item.active &&
                  item.targets.some((target) => target.allow_publish) && (
                    <button
                      type="button"
                      className="button secondary"
                      onClick={() => setPublicationId(item.id)}
                    >
                      发布公开摘要
                    </button>
                  )}
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => {
                    setError(undefined);
                    setRemoval({
                      title: "移除 QQ 入口",
                      details: `移除「${item.label}」将撤销该入口下的机器人绑定和 QQ 会话权限。`,
                      path: `/qq/destinations/${item.id}`,
                    });
                  }}
                >
                  移除入口
                </button>
              </div>
            </article>
          ))}
        </>
      )}
      {bot && (
        <BotForm
          bot={bot === "new" ? undefined : bot}
          agents={agents}
          onClose={() => setBot(undefined)}
          onSaved={() => {
            setBot(undefined);
            settings.refresh();
          }}
        />
      )}
      {destination && (
        <DestinationForm
          item={destination === "new" ? undefined : destination}
          onClose={() => setDestination(undefined)}
          onSaved={() => {
            setDestination(undefined);
            settings.refresh();
          }}
        />
      )}
      {pairTarget && (
        <PairForm
          item={pairTarget}
          bots={bots}
          onClose={() => setPairId(undefined)}
          onChanged={settings.refresh}
        />
      )}
      {publicationTarget && (
        <PublicationForm
          item={publicationTarget}
          bots={bots}
          onClose={() => setPublicationId(undefined)}
        />
      )}
      {removal && (
        <Modal
          title={removal.title}
          onClose={() => !busy && setRemoval(undefined)}
        >
          <p>{removal.details}</p>
          <ErrorNote message={error} />
          <div className="modal-actions">
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() => setRemoval(undefined)}
            >
              取消
            </button>
            <button
              type="button"
              className="button primary"
              disabled={busy}
              onClick={() => void remove(removal)}
            >
              确认移除
            </button>
          </div>
        </Modal>
      )}
    </section>
  );
}
