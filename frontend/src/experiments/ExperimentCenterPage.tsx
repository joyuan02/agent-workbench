import { useEffect, useRef, useState } from "react";
import { ArrowLeft, FlaskConical, Plus, ScanLine } from "lucide-react";
import { post } from "../api";
import { useQuery } from "../hooks";
import {
  DateText,
  Empty,
  ErrorNote,
  Loading,
  Modal,
  Status,
} from "../components/ui";
import type { Conversation, TaskLocation } from "../conversations/types";
import type { SearchPage } from "../projects/types";
import { ExperimentWizard } from "./ExperimentWizard";
import {
  clone,
  type CenterRecord,
  type RuleEnvironment,
  type Template,
  type Trial,
} from "./types";

export type ExperimentFocus = { kind: string; id: string };
const terminal = new Set([
  "succeeded",
  "failed",
  "partial",
  "cancelled",
  "skipped",
]);
export function ExperimentCenterPage({
  projectId,
  onOpenTask,
  focus,
  embedded = false,
  createRequest = 0,
  onReady,
}: {
  projectId: string;
  onOpenTask: (location: TaskLocation) => void;
  focus?: ExperimentFocus;
  embedded?: boolean;
  createRequest?: number;
  onReady?: (ready: boolean) => void;
}) {
  const templates = useQuery<Template[]>("/experiment-templates");
  const records = useQuery<CenterRecord[]>(
    "/experiment-center?project_id=" + encodeURIComponent(projectId),
    3000,
  );
  const [tab, setTab] = useState("records");
  const [selected, setSelected] = useState<ExperimentFocus>();
  const [creating, setCreating] = useState<{
    initial?: CenterRecord;
    templateId?: string;
    editTemplate?: Template;
  }>();
  const [search, setSearch] = useState("");
  const requested = useRef(createRequest);
  useEffect(() => {
    onReady?.(!!templates.data);
  }, [templates.data, onReady]);
  useEffect(() => {
    if (requested.current !== createRequest) {
      requested.current = createRequest;
      setCreating({});
    }
  }, [createRequest]);
  useEffect(() => {
    setSelected(undefined);
    setSearch("");
  }, [projectId]);
  useEffect(() => {
    if (focus) {
      setSelected(focus);
      setTab("records");
    }
  }, [focus]);
  return (
    <div className="experiment-center">
      {!embedded && (
        <div className="page-heading">
          <div>
            <h1>场景实验</h1>
            <p>
              从模板配置规则，比较预设方案或智能体表现，并查看每一步的原因。
            </p>
          </div>
          <button
            className="button primary"
            disabled={!templates.data}
            onClick={() => setCreating({})}
          >
            <Plus size={17} />
            新建实验
          </button>
        </div>
      )}
      <div className="inline-tabs">
        <button
          className={tab === "records" ? "active" : ""}
          onClick={() => {
            setTab("records");
            setSelected(undefined);
          }}
        >
          我的实验
        </button>
        <button
          className={tab === "templates" ? "active" : ""}
          onClick={() => {
            setTab("templates");
            setSelected(undefined);
          }}
        >
          场景模板
        </button>
      </div>
      <ErrorNote message={templates.error ?? records.error} />
      {selected ? (
        <ExperimentDetail
          kind={selected.kind}
          id={selected.id}
          onBack={() => setSelected(undefined)}
          onOpenTask={onOpenTask}
          onCopy={(record) => setCreating({ initial: record })}
          onSavedTemplate={templates.refresh}
        />
      ) : tab === "templates" ? (
        <div className="experiment-template-grid">
          {templates.data
            ?.filter(
              (t) =>
                !t.project_id ||
                projectId === "all" ||
                t.project_id === projectId,
            )
            .map((t) => (
              <section className="template-card" key={t.id}>
                <FlaskConical size={24} />
                <h3>{t.title}</h3>
                <p>{t.description ?? "已保存的场景规则和默认方案。"}</p>
                <small>
                  {t.kind === "negotiation"
                    ? "规则谈判环境 · v1"
                    : "整数状态与有限动作"}{" "}
                  · {t.builtin ? "内置模板" : `自定义 v${t.revision}`}
                </small>
                <button
                  className="button secondary"
                  onClick={() => setCreating({ templateId: t.id })}
                >
                  使用模板
                </button>
                {!t.builtin && (
                  <button
                    className="text-button"
                    onClick={() => setCreating({ editTemplate: t })}
                  >
                    编辑模板
                  </button>
                )}
              </section>
            ))}
        </div>
      ) : (
        <>
          <label className="experiment-search">
            查找实验
            <input
              aria-label="搜索实验"
              placeholder="实验名称、场景模板"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          {records.loading && <Loading />}
          <div className="run-list">
            {records.data
              ?.filter((r) =>
                (r.title + r.template_title)
                  .toLowerCase()
                  .includes(search.toLowerCase()),
              )
              .map((r) => (
                <button
                  className="run-list-row"
                  key={r.kind + r.id}
                  onClick={() => setSelected({ kind: r.kind, id: r.id })}
                >
                  <span className="run-list-icon teal">
                    <FlaskConical size={22} />
                  </span>
                  <div>
                    <strong>{r.title}</strong>
                    <small>
                      {r.template_title} · {r.mode} · {r.independent_cases}{" "}
                      个案例 · <DateText value={r.created_at} />
                    </small>
                    <small>{r.model_cost}</small>
                  </div>
                  <span className="run-call-count">
                    {r.completed_episodes}／{r.total_episodes} 局
                  </span>
                  <Status value={r.status} />
                </button>
              ))}
          </div>
          {!records.loading && !records.data?.length && (
            <Empty title="这个项目还没有实验">
              使用采购谈判、项目交付或库存补货模板，先运行一次规则对照。
            </Empty>
          )}
          <p className="notice">
            规则分数与结果只适用于所给假设。相同确定性案例重复运行不增加独立样本；“已完成”表示运行结束，目标是否达到另行检查。
          </p>
        </>
      )}
      {creating && templates.data && (
        <ExperimentWizard
          projectId={projectId}
          templates={templates.data}
          initial={creating.initial}
          templateId={creating.templateId}
          editTemplate={creating.editTemplate}
          onClose={() => setCreating(undefined)}
          onCreated={(record) => {
            setCreating(undefined);
            setTab("records");
            setSelected({ kind: record.kind, id: record.id });
            records.refresh();
          }}
          onTemplateSaved={templates.refresh}
        />
      )}
    </div>
  );
}

type EpisodeDetail = {
  trajectory: {
    round: number;
    buyer_action: { kind: string; amount: number };
    seller_counter?: number | null;
    deal: boolean;
    deal_price?: number | null;
    event?: string;
  }[];
  result: Record<string, unknown>;
};
function ExperimentDetail({
  kind,
  id,
  onBack,
  onOpenTask,
  onCopy,
  onSavedTemplate,
}: {
  kind: string;
  id: string;
  onBack: () => void;
  onOpenTask: (location: TaskLocation) => void;
  onCopy: (record: CenterRecord) => void;
  onSavedTemplate: () => void;
}) {
  const detail = useQuery<CenterRecord>(
    `/experiment-center/${kind}/${id}`,
    2000,
  );
  const value = detail.data;
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [trial, setTrial] = useState<Trial>();
  const [episodeId, setEpisodeId] = useState<string>();
  const episode = useQuery<EpisodeDetail>(
    episodeId ? "/episodes/" + episodeId : null,
  );
  const [target, setTarget] = useState("");
  const tasks = useQuery<SearchPage>(
    "/task-search?limit=100&project_id=" + (value?.project_id ?? "all"),
  );
  const action = async (action: "cancel" | "link" | "adopt" | "template") => {
    if (!value) return;
    setBusy(true);
    setError(undefined);
    try {
      const path = `/experiment-center/${kind}/${id}`;
      if (action === "cancel") await post(path + "/cancel", {});
      if (action === "link")
        await post(path + "/links", { conversation_id: target });
      if (action === "adopt") {
        await post(path + "/adopt", {
          conversation_id: target,
          expected_hash: value.result_hash,
        });
        setNotice(
          "已保存为目标任务的实验材料。在该任务的输入选择中引用后才会进入执行。",
        );
      }
      if (action === "template") {
        const cfg = value.config ?? {};
        const cases = (cfg.cases ?? []) as RuleEnvironment[];
        const definition =
          kind === "negotiation"
            ? {
                scenario: cfg.scenario,
                cases: cfg.cases,
                policies: cfg.policies,
                initial_fraction: 0.55,
                concession_step: 0.07,
              }
            : {
                environment: clone(cases[0]),
                positions: cfg.positions ?? {
                  planner: {
                    observed_keys: Object.keys(cases[0].initial),
                    action_names: cases[0].actions.map((a) => a.name),
                  },
                },
                strategies: cfg.strategies ?? [],
              };
        await post("/experiment-templates", {
          title: value.title + "模板",
          kind: kind === "negotiation" ? "negotiation" : "rules",
          project_id: value.project_id,
          definition,
        });
        onSavedTemplate();
        setNotice("已另存为模板。新模板与原实验结果分别保存。");
      }
      detail.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  const trialRows = value?.trials ?? [];
  return (
    <>
      <button className="back-button" onClick={onBack}>
        <ArrowLeft size={15} />
        所有实验
      </button>
      <ErrorNote message={detail.error ?? error} />
      {notice && <p className="notice">{notice}</p>}
      {!value ? (
        <Loading />
      ) : (
        <>
          <div className="experiment-title">
            <div>
              <h2>{value.title}</h2>
              <p>
                {value.template_title} · {value.mode} ·{" "}
                {value.independent_cases} 个独立配置案例
              </p>
              <small>
                {value.completed_episodes}／{value.total_episodes} 局已保存 ·{" "}
                {value.model_cost}
              </small>
            </div>
            <div className="button-group">
              <Status value={value.status} />
              {!terminal.has(value.status) && (
                <button
                  className="button secondary small"
                  disabled={busy || value.status === "cancel_requested"}
                  onClick={() => void action("cancel")}
                >
                  {value.status === "cancel_requested"
                    ? "正在停止…"
                    : "停止实验"}
                </button>
              )}
              <button
                className="button secondary small"
                onClick={() => onCopy(value)}
              >
                复制实验并修改
              </button>
              <button
                className="button secondary small"
                disabled={busy}
                onClick={() => void action("template")}
              >
                另存为模板
              </button>
            </div>
          </div>
          <p className="muted">
            执行结束、规则检查通过、目标达到分别记录。下方的分母是各方案已运行案例次数；确定性重复不增加独立样本。
          </p>
          <ResultTable results={value.results} />
          {!!value.baseline_results?.length && (
            <>
              <h3>相同案例的规则基线</h3>
              <ResultTable results={value.baseline_results} />
            </>
          )}
          <div className="section-title">
            <h3>逐局结果与轨迹</h3>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>案例</th>
                  <th>方案</th>
                  <th>规则检查</th>
                  <th>目标结果</th>
                  <th>关键状态／指标</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {kind === "negotiation"
                  ? value.episodes?.map((e) => (
                      <tr key={e.id}>
                        <td>#{e.case_index + 1}</td>
                        <td>
                          {value.results.find((r) => r.key === e.policy_key)
                            ?.name ?? e.policy_key}
                        </td>
                        <td>
                          {e.business_outcome === "constraint_violation"
                            ? "动作违规"
                            : "通过"}
                        </td>
                        <td>
                          {e.business_outcome === "success"
                            ? "已成交"
                            : "未成交"}
                        </td>
                        <td>
                          成交价 {String(e.result.deal_price ?? "—")} · 买方效用{" "}
                          {String(e.result.buyer_utility)} ·{" "}
                          {String(e.result.rounds)} 回合
                        </td>
                        <td>
                          <button
                            className="text-button"
                            onClick={() => setEpisodeId(e.id)}
                          >
                            <ScanLine size={14} />
                            轨迹
                          </button>
                        </td>
                      </tr>
                    ))
                  : trialRows.map((t, index) => (
                      <tr key={index}>
                        <td>
                          #{t.case_index + 1}
                          {t.repetition !== undefined
                            ? ` · 第${t.repetition + 1}次`
                            : ""}
                        </td>
                        <td>{t.plan_name ?? t.plan_key}</td>
                        <td>
                          {t.legal === null
                            ? "待结算"
                            : t.legal
                              ? "通过"
                              : "未通过"}
                        </td>
                        <td>
                          {t.goal_met === null
                            ? "待结算"
                            : t.goal_met
                              ? "已达到"
                              : "未达到"}
                          {t.missing_goals?.map((g) => (
                            <small className="goal-miss" key={g.name}>
                              {g.name} {g.actual}／至少 {g.required}
                            </small>
                          ))}
                        </td>
                        <td>
                          {Object.entries(t.state ?? {}).map(([name, v]) => (
                            <span className="state-value" key={name}>
                              {name} {v}
                            </span>
                          ))}
                        </td>
                        <td>
                          <button
                            className="text-button"
                            onClick={() => setTrial(t)}
                          >
                            <ScanLine size={14} />
                            轨迹
                          </button>
                          {t.conversation_id && (
                            <button
                              className="text-button"
                              onClick={() =>
                                onOpenTask({
                                  kind: "workspace",
                                  conversation_id: t.conversation_id!,
                                })
                              }
                            >
                              执行任务
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
              </tbody>
            </table>
          </div>
          <section className="experiment-task-link">
            <h3>任务关联与结果引用</h3>
            <p className="muted">
              关联只建立导航；引用结果会保存一份材料，由任务明确选择使用。
            </p>
            <div className="button-group">
              <select
                aria-label="关联实验到任务"
                value={target}
                onChange={(e) => setTarget(e.target.value)}
              >
                <option value="">请选择任务</option>
                {tasks.data?.items.map((task: Conversation) => (
                  <option key={task.id} value={task.id}>
                    {task.task_code} {task.title}
                  </option>
                ))}
              </select>
              <button
                className="button secondary small"
                disabled={!target || busy}
                onClick={() => void action("link")}
              >
                关联任务
              </button>
              <button
                className="button primary small"
                disabled={!target || busy || !terminal.has(value.status)}
                onClick={() => void action("adopt")}
              >
                引用结果到任务
              </button>
            </div>
            {value.linked_tasks?.map((t) => (
              <button
                className="text-button"
                key={t.id}
                onClick={() =>
                  onOpenTask({ kind: "workspace", conversation_id: t.id })
                }
              >
                {t.title} ↗
              </button>
            ))}
          </section>
          <details className="advanced">
            <summary>规则、版本与复现配置</summary>
            <p>
              环境与评分版本随配置保存；规则对照可用相同案例复现，模型输出可能不同。
            </p>
            <small>配置校验值：{value.config_hash}</small>
            <pre className="json-view">
              {JSON.stringify(value.config, null, 2)}
            </pre>
          </details>
        </>
      )}
      {trial && (
        <Modal
          title={`案例 #${trial.case_index + 1} · ${trial.plan_name ?? trial.plan_key}`}
          onClose={() => setTrial(undefined)}
          wide
        >
          <p className="notice">
            用户可查看完整状态；智能体输入仅包含获准位置的观察和动作。
          </p>
          <ErrorNote message={trial.error} />
          {trial.missing_goals?.map((g) => (
            <p className="goal-miss" key={g.name}>
              尚未达标：{g.name} 为 {g.actual}，要求至少 {g.required}。
            </p>
          ))}
          {trial.legal === false && (
            <p className="notice">
              动作序列未通过规则检查，即使部分状态达到目标，也不会标为合法达成。
            </p>
          )}
          {trial.trajectory?.map((step, index) => (
            <section className="trace-state-step" key={index}>
              <h4>
                第 {index + 1} 步 · {step.action}
              </h4>
              <p>
                {(
                  {
                    accepted: "动作已执行",
                    precondition_failed: "前置条件不满足，动作未执行",
                    constraint_violation: "超出状态边界，动作未执行",
                    unknown_action: "动作名称不存在，动作未执行",
                  } as Record<string, string>
                )[step.status ?? ""] ?? step.status}
              </p>
              <div className="trace-state-grid">
                {Object.entries(step.after ?? {}).map(([name, v]) => (
                  <span key={name}>
                    {name}：{step.before?.[name] ?? "—"} → {v}
                  </span>
                ))}
              </div>
            </section>
          ))}
          {!trial.trajectory?.length && (
            <p className="muted">尚未记录场景动作。</p>
          )}
          {trial.execution && (
            <details>
              <summary>本轮步骤与实际用量</summary>
              <pre className="json-view">
                {JSON.stringify(trial.execution, null, 2)}
              </pre>
            </details>
          )}
        </Modal>
      )}
      {episodeId && (
        <Modal
          title="谈判运行轨迹"
          onClose={() => setEpisodeId(undefined)}
          wide
        >
          <ErrorNote message={episode.error} />
          {episode.data?.trajectory.map((t) => (
            <section className="trace-state-step" key={t.round}>
              <h4>第 {t.round} 轮</h4>
              <p>
                买方{t.buyer_action.kind === "accept" ? "接受报价" : "报价"}{" "}
                {t.buyer_action.amount}
              </p>
              <p>
                {t.deal
                  ? `已成交，价格 ${t.deal_price}`
                  : t.event
                    ? "动作违反规则约束"
                    : `卖方反报价 ${t.seller_counter}，尚未成交`}
              </p>
            </section>
          ))}
        </Modal>
      )}
    </>
  );
}

function ResultTable({ results }: { results: CenterRecord["results"] }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>方案</th>
            <th>规则检查通过</th>
            <th>达到目标</th>
            <th>已运行</th>
            <th>其他指标</th>
          </tr>
        </thead>
        <tbody>
          {results.map((r) => (
            <tr key={r.key}>
              <td>{r.name ?? r.key}</td>
              <td>
                {r.legal}／{r.total} 个案例
              </td>
              <td>
                {r.goal_met}／{r.total} 个案例
              </td>
              <td>{r.completed ?? r.total}</td>
              <td>
                {r.mean_buyer_utility != null
                  ? `平均买方效用 ${r.mean_buyer_utility.toFixed(1)} · 平均 ${r.mean_rounds?.toFixed(1)} 回合`
                  : "查看逐局状态"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
