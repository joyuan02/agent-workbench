import { useCallback, useState } from "react";
import {
  ArrowUpRight,
  Cable,
  CheckCircle2,
  Loader2,
  Plus,
  Radio,
  Settings2,
  XCircle,
} from "lucide-react";
import { post } from "../api";
import { vendorLabels } from "../channels";
import { useQuery } from "../hooks";
import type { Channel, ChannelTestResult } from "../types";
import { ChannelEditor } from "../components/ChannelEditor";
import { DateText, Empty, ErrorNote, Loading } from "../components/ui";
import { ServiceConnectionsPage } from "../resources/ServiceConnectionsPage";

export function ChannelsPage({ onChanged }: { onChanged: () => void }) {
  const [section, setSection] = useState("models");
  const channels = useQuery<Channel[]>("/channels");
  const [editing, setEditing] = useState<Channel | "new" | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const [error, setError] = useState<string>();
  const close = useCallback(() => setEditing(null), []);
  const check = async (
    channel: Channel,
    feature: "text" | "streaming" | "tools" = "text",
  ) => {
    setTesting(channel.id);
    setError(undefined);
    try {
      await post<ChannelTestResult>("/channels/" + channel.id + "/test", {
        expected_revision: channel.revision,
        feature,
      });
      channels.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "测试失败");
    } finally {
      setTesting(null);
    }
  };
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>运行时</h1>
          <p>模型 API · 用于对话和角色接力</p>
        </div>
        <button className="button primary" onClick={() => setEditing("new")}>
          <Plus size={17} />
          添加运行时
        </button>
      </div>
      <div className="inline-tabs" role="tablist" aria-label="运行时分区">
        {[
          ["models", "模型连接"],
          ["environments", "执行环境"],
        ].map(([id, label]) => (
          <button
            key={id}
            role="tab"
            aria-selected={section === id}
            className={section === id ? "active" : ""}
            onClick={() => setSection(id)}
          >
            {label}
          </button>
        ))}
      </div>
      {section === "environments" && (
        <ServiceConnectionsPage kind="environment" />
      )}
      <div hidden={section !== "models"}>
        <ErrorNote message={channels.error || error} />
        {channels.loading ? (
          <Loading />
        ) : (
          <div className="channel-grid">
            {channels.data?.map((channel) => (
              <article className="channel-card" key={channel.id}>
                <div className="channel-card-heading">
                  <span className={"channel-logo " + channel.config.vendor}>
                    <Radio size={23} />
                  </span>
                  <span
                    className={
                      "channel-enabled " + (channel.enabled ? "enabled" : "")
                    }
                  >
                    {channel.enabled ? "已启用" : "已停用"}
                  </span>
                  <span className="quiet-tag">v{channel.revision}</span>
                </div>
                <h3>{channel.name}</h3>
                <p className="muted">
                  {vendorLabels[channel.config.vendor] ?? channel.config.vendor}
                </p>
                <dl className="channel-facts">
                  <div>
                    <dt>默认模型</dt>
                    <dd>{channel.config.default_model}</dd>
                  </div>
                  <div>
                    <dt>接口协议</dt>
                    <dd>
                      {channel.config.protocol === "responses"
                        ? "Responses API"
                        : channel.config.protocol === "chat_completions"
                          ? "Chat Completions"
                          : channel.config.protocol}
                    </dd>
                  </div>
                  <div>
                    <dt>凭据</dt>
                    <dd>
                      {!channel.config.requires_api_key
                        ? "无需密钥"
                        : channel.has_credential
                          ? "已加密保存"
                          : "缺少密钥"}
                    </dd>
                  </div>
                </dl>
                <p className="channel-endpoint" title={channel.config.base_url}>
                  {channel.config.base_url}
                </p>
                <div
                  className={
                    "channel-test-result " +
                    (channel.last_test?.ok ? "passed" : "")
                  }
                >
                  {channel.last_test ? (
                    <>
                      {channel.last_test.ok ? (
                        <CheckCircle2 size={16} />
                      ) : (
                        <XCircle size={16} />
                      )}
                      <span>
                        {channel.last_test.message}
                        <small>
                          <DateText value={channel.last_test.checked_at} /> ·{" "}
                          {channel.last_test.elapsed_ms} ms
                        </small>
                      </span>
                    </>
                  ) : (
                    <span className="muted">尚未测试连接</span>
                  )}
                </div>
                <details className="advanced">
                  <summary>分项能力测试</summary>
                  <p className="muted">
                    点击会发起一次模型请求，按服务规则计费；文件和代码执行不属于文本接口能力。
                  </p>
                  <button
                    className="button ghost"
                    disabled={testing !== null || !channel.enabled}
                    onClick={() => void check(channel, "streaming")}
                  >
                    测试流式
                  </button>
                  <button
                    className="button ghost"
                    disabled={testing !== null || !channel.enabled}
                    onClick={() => void check(channel, "tools")}
                  >
                    测试原生工具
                  </button>
                </details>
                <div className="channel-card-actions">
                  <button
                    className="button secondary"
                    disabled={!channel.enabled || testing !== null}
                    onClick={() => void check(channel)}
                  >
                    {testing === channel.id ? (
                      <Loader2 className="spin" size={15} />
                    ) : (
                      <Cable size={15} />
                    )}
                    {testing === channel.id ? "测试中…" : "测试连接"}
                  </button>
                  <button
                    className="button ghost"
                    onClick={() => setEditing(channel)}
                  >
                    <Settings2 size={15} />
                    编辑
                    <ArrowUpRight size={13} />
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
        {!channels.loading && !channels.data?.length && (
          <Empty title="还没有运行时">
            填写服务地址、API Key 和模型名称，在智能体或成员设置中选用。
          </Empty>
        )}
      </div>
      {editing && (
        <ChannelEditor
          channel={editing === "new" ? undefined : editing}
          onClose={close}
          onSaved={() => {
            close();
            channels.refresh();
            onChanged();
          }}
        />
      )}
    </>
  );
}
