import { useState } from "react";
import { createPortal } from "react-dom";
import { ErrorNote, Field, Modal } from "../components/ui";
import { ServiceConnectionsPage } from "./ServiceConnectionsPage";
import { useQuery } from "../hooks";
import { ScenarioSelector } from "./ScenarioSelector";
import type { Agent } from "../types";
import type {
  ContextPolicy,
  EnvironmentPolicy,
  ResearchPolicy,
  ServiceConnection,
  ScenarioPolicy,
} from "./types";

type Options = {
  context_policy?: ContextPolicy;
  research?: ResearchPolicy;
  environment?: EnvironmentPolicy;
  max_active_steps?: number;
  scenario?: ScenarioPolicy;
};
export function ResourceOptionsEditor<T extends Options>({
  value,
  onChange,
  agents = [],
  actorIds = [],
}: {
  value: T;
  onChange: (v: T) => void;
  agents?: Agent[];
  actorIds?: string[];
}) {
  const connections = useQuery<ServiceConnection[]>("/service-connections");
  const [manageResearch, setManageResearch] = useState(false);
  const research = value.research ?? { mode: "off" };
  const environment = value.environment ?? {};
  const budgetMode =
    research.budget_mode ??
    ([
      ["max_searches", 8],
      ["max_reads", 12],
      ["max_searches_per_step", 3],
      ["max_reads_per_step", 5],
    ].some(
      ([key, fallback]) =>
        research[key as keyof ResearchPolicy] !== undefined &&
        research[key as keyof ResearchPolicy] !== fallback,
    )
      ? "custom"
      : "auto");
  const updateResearch = (change: Partial<ResearchPolicy>) =>
    onChange({ ...value, research: { ...research, ...change } });
  return (
    <details className="advanced">
      <summary>输入范围与工具环境</summary>
      {manageResearch &&
        createPortal(
          <Modal
            title="配置 Tavily 连接"
            onClose={() => setManageResearch(false)}
            wide
          >
            <ServiceConnectionsPage
              kind="research"
              onChanged={connections.refresh}
              onUse={(connection) => {
                updateResearch({ connection_id: connection.id });
                connections.refresh();
                setManageResearch(false);
              }}
            />
          </Modal>,
          document.body,
        )}
      <Field label="输入范围">
        <select
          value={value.context_policy?.mode ?? "dependencies"}
          onChange={(e) =>
            onChange({
              ...value,
              context_policy: { mode: e.target.value as ContextPolicy["mode"] },
            })
          }
        >
          <option value="strict">严格独立</option>
          <option value="dependencies">指定输入与任务共享资料</option>
          <option value="shared">共享讨论</option>
        </select>
      </Field>
      <Field label="同时运行的步骤">
        <input
          type="number"
          min={1}
          max={12}
          value={value.max_active_steps ?? 3}
          onChange={(e) =>
            onChange({ ...value, max_active_steps: Number(e.target.value) })
          }
        />
      </Field>
      <Field label="联网">
        <select
          value={research.mode}
          onChange={(e) =>
            updateResearch({ mode: e.target.value as ResearchPolicy["mode"] })
          }
        >
          <option value="off">关闭</option>
          <option value="urls">只读指定网址</option>
          <option value="search">允许搜索</option>
        </select>
      </Field>
      {research.mode !== "off" && (
        <>
          <Field
            label="联网服务"
            help="为当前会话选择实际使用的 Tavily 连接。添加或测试连接后仍需选用；保存会话后，新提交的执行使用此设置。"
          >
            <select
              value={research.connection_id ?? ""}
              onChange={(e) =>
                updateResearch({ connection_id: e.target.value || null })
              }
            >
              <option value="">请选择</option>
              {connections.data
                ?.filter((c) => c.kind === "research" && c.enabled)
                .map((c) => (
                  <option
                    key={c.id}
                    value={c.id}
                    disabled={!c.has_credential || c.available === false}
                  >
                    {c.name}
                    {!c.has_credential ? "（缺少密钥）" : ""}
                  </option>
                ))}
            </select>
          </Field>
          <div className="research-readiness">
            <p>联网搜索服务：Tavily</p>
            <p>
              {connections.loading
                ? "正在读取连接状态"
                : !connections.data?.some(
                      (c) => c.kind === "research" && c.enabled,
                    )
                  ? "尚未添加可用的 Tavily 连接"
                  : !research.connection_id
                    ? "请为本次会话选择 Tavily 连接"
                    : !connections.data?.find(
                          (c) => c.id === research.connection_id,
                        )?.enabled
                      ? "所选连接已停用或不存在"
                      : !connections.data?.find(
                            (c) => c.id === research.connection_id,
                          )?.has_credential
                        ? "所选连接缺少 Tavily API Key"
                        : "已选择连接；参与智能体仍需开启联网搜索或网页读取功能。"}
            </p>
            {agents
              .filter((a) => actorIds.includes(a.id))
              .map((a) => (
                <p key={a.id}>
                  {a.name}：
                  {research.mode === "search" &&
                  !a.config.capability_ids?.includes("web.search")
                    ? "未启用联网搜索"
                    : !a.config.capability_ids?.includes("web.read")
                      ? "未启用网页正文读取"
                      : "相关功能已启用，实际调用仍以启动校验为准"}
                </p>
              ))}
            {!actorIds.length && (
              <p>请先选择参与智能体，并在智能体编辑页开启需要的联网功能。</p>
            )}
            <button
              type="button"
              className="button secondary"
              onClick={() => setManageResearch(true)}
            >
              配置 Tavily 连接
            </button>
            <small>
              可在配置窗口点击“用于当前会话”，再保存本表单；不会开启其他会话的联网。
            </small>
            <ErrorNote message={connections.error} />
          </div>
          <Field
            label="联网执行方式"
            help="自动搜索不使用旧的3次搜索、5次读取隐藏上限；仍受并发、限流、重复操作和运行保护约束。只有选择自定义时，下面的次数限制才生效。"
          >
            <select
              value={budgetMode}
              onChange={(e) =>
                updateResearch({
                  budget_mode: e.target.value as "auto" | "custom",
                })
              }
            >
              <option value="auto">自动搜索</option>
              <option value="custom">自定义保护</option>
            </select>
          </Field>
          {budgetMode === "custom" && (
            <div className="research-custom-limits">
              {(
                [
                  ["max_searches", "整次搜索请求保护", 8, 30],
                  ["max_reads", "整次网页读取保护", 12, 40],
                  ["max_searches_per_step", "每步骤搜索请求保护", 3, 30],
                  ["max_reads_per_step", "每步骤网页读取保护", 5, 40],
                ] as const
              ).map(([key, label, fallback, max]) => (
                <Field
                  key={key}
                  label={label}
                  help="只统计发送前实际取得执行名额的请求；缓存复用不占联网次数。发送失败或结果未知仍需保留记录。达到保护后保存进度，可显式继续；这不是Tavily账号余额。"
                >
                  <input
                    type="number"
                    min={0}
                    max={max}
                    required
                    value={research[key] ?? fallback}
                    onChange={(e) =>
                      updateResearch({ [key]: Number(e.target.value) })
                    }
                  />
                </Field>
              ))}
            </div>
          )}
          {research.mode === "urls" && (
            <Field label="指定网址（每行一个）">
              <textarea
                rows={3}
                value={(research.allowed_urls ?? []).join("\n")}
                onChange={(e) =>
                  updateResearch({
                    allowed_urls: e.target.value.split("\n").filter(Boolean),
                  })
                }
              />
            </Field>
          )}
          <Field label="允许域名（每行一个，留空不限定）">
            <textarea
              rows={2}
              value={(research.allowed_domains ?? []).join("\n")}
              onChange={(e) =>
                updateResearch({
                  allowed_domains: e.target.value.split("\n").filter(Boolean),
                })
              }
            />
          </Field>
          <label className="check-row">
            <input
              type="checkbox"
              checked={research.require_evidence ?? false}
              onChange={(e) =>
                updateResearch({ require_evidence: e.target.checked })
              }
            />
            交付必须引用已读取正文
          </label>
          <label className="check-row">
            <input
              type="checkbox"
              checked={research.allow_task_egress ?? false}
              onChange={(e) =>
                updateResearch({ allow_task_egress: e.target.checked })
              }
            />
            允许将本次获准诊断资料用于外部查询（还需诊断授权允许）
          </label>
        </>
      )}
      <label className="check-row">
        <input
          type="checkbox"
          checked={research.historical ?? false}
          onChange={(e) =>
            updateResearch({
              historical: e.target.checked,
              ...(e.target.checked ? { mode: "off" } : {}),
            })
          }
        />
        历史冻结资料模式
      </label>
      <Field label="代码与执行环境">
        <select
          value={environment.connection_id ?? ""}
          onChange={(e) =>
            onChange({
              ...value,
              environment: {
                ...environment,
                connection_id: e.target.value || null,
              },
            })
          }
        >
          <option value="">未配置</option>
          {connections.data
            ?.filter((c) => c.kind === "environment" && c.enabled)
            .map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
        </select>
      </Field>
      {environment.connection_id && (
        <>
          <Field label="命令环境配置名（可选）">
            <input
              value={environment.command_profile ?? ""}
              maxLength={80}
              onChange={(e) =>
                onChange({
                  ...value,
                  environment: {
                    ...environment,
                    command_profile: e.target.value,
                  },
                })
              }
            />
          </Field>
          <Field label="完整 Agent 配置名（可选）">
            <input
              value={environment.agent_profile ?? ""}
              onChange={(e) =>
                onChange({
                  ...value,
                  environment: {
                    ...environment,
                    agent_profile: e.target.value,
                  },
                })
              }
              maxLength={80}
            />
          </Field>
        </>
      )}
      <ScenarioSelector
        value={value.scenario}
        onChange={(scenario) => onChange({ ...value, scenario })}
      />
    </details>
  );
}
