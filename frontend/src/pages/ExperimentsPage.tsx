import { useCallback, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  FlaskConical,
  Plus,
  ScanLine,
  Square,
} from "lucide-react";
import { post } from "../api";
import { useQuery } from "../hooks";
import type { Episode, Experiment } from "../types";
import {
  DateText,
  Empty,
  ErrorNote,
  Loading,
  Modal,
  Status,
} from "../components/ui";
import { ExperimentEditor } from "../components/ExperimentEditor";

export function ExperimentsPage() {
  const experiments = useQuery<Experiment[]>("/experiments", 2000);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const close = useCallback(() => setCreating(false), []);
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>场景实验</h1>
          <p>在同一组场景中比较策略，观察行动、状态变化与失败边界。</p>
        </div>
        <button className="button primary" onClick={() => setCreating(true)}>
          <Plus size={17} />
          新建实验
        </button>
      </div>
      <div className="simulation-banner">
        <span className="simulation-icon">
          <FlaskConical size={22} />
        </span>
        <div>
          <strong>规则谈判环境 · v1</strong>
          <p>
            人工规则与合成参数。成功比例仅描述当前环境，不预测真实谈判、转化或留存。
          </p>
        </div>
        <span className="quiet-tag">独立程序结算</span>
      </div>
      {selectedId ? (
        <ExperimentDetail id={selectedId} onBack={() => setSelectedId(null)} />
      ) : (
        <>
          <ErrorNote message={experiments.error} />
          {experiments.loading && <Loading />}
          <div className="run-list">
            {experiments.data?.map((experiment) => (
              <button
                className="run-list-row"
                key={experiment.id}
                onClick={() => setSelectedId(experiment.id)}
              >
                <span className="run-list-icon teal">
                  <FlaskConical size={23} />
                </span>
                <div>
                  <strong>{experiment.title}</strong>
                  <small>
                    {experiment.config.cases} 个成对场景 ·{" "}
                    {experiment.config.policies.length} 个策略 ·{" "}
                    <DateText value={experiment.created_at} />
                  </small>
                </div>
                <span className="run-call-count">
                  {experiment.completed_episodes} / {experiment.total_episodes}{" "}
                  局
                </span>
                <Status value={experiment.status} />
                <ArrowRight size={18} />
              </button>
            ))}
          </div>
          {!experiments.loading && !experiments.data?.length && (
            <Empty title="还没有实验">
              从固定报价与逐步让步两种策略开始，查看各自在哪些场景下达成协议。
            </Empty>
          )}
        </>
      )}
      {creating && (
        <ExperimentEditor
          onClose={close}
          onCreated={(id) => {
            setSelectedId(id);
            experiments.refresh();
            close();
          }}
        />
      )}
    </>
  );
}

function ExperimentDetail({ id, onBack }: { id: string; onBack: () => void }) {
  const experiment = useQuery<Experiment>(`/experiments/${id}`, 1500);
  const [episodeId, setEpisodeId] = useState<string | null>(null);
  const [error, setError] = useState<string>();
  const [policyFilter, setPolicyFilter] = useState("");
  const closeEpisode = useCallback(() => setEpisodeId(null), []);
  const value = experiment.data;
  const cancel = async () => {
    try {
      await post(`/experiments/${id}/cancel`, {});
      experiment.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "取消失败");
    }
  };
  return (
    <>
      <button className="back-button" onClick={onBack}>
        <ArrowLeft size={15} />
        所有实验
      </button>
      <ErrorNote message={experiment.error || error} />
      {experiment.loading && <Loading />}
      {value && (
        <>
          <div className="experiment-title">
            <div>
              <h2>{value.title}</h2>
              <p>
                {value.completed_episodes} / {value.total_episodes} 局已保存 ·
                seed {value.config.scenario.seed} · 环境与评分规则已固定
              </p>
            </div>
            <div className="button-group">
              <Status value={value.status} />
              {["running", "queued"].includes(value.status) && (
                <button
                  className="button secondary small"
                  onClick={() => {
                    void cancel();
                  }}
                >
                  <Square size={13} />
                  取消后续
                </button>
              )}
            </div>
          </div>
          <div className="comparison-grid">
            {value.statistics.map((stat, index) => (
              <div className="comparison-card" key={stat.key}>
                <span className="eyebrow">
                  {index === 0 ? "BASELINE · 基线" : "CANDIDATE · 被测策略"}
                </span>
                <h3>{stat.name}</h3>
                <div className="rate-number">
                  {stat.success_rate === null
                    ? "—"
                    : (stat.success_rate * 100).toFixed(1)}
                  <span>%</span>
                </div>
                <div className="rate-bar">
                  <span
                    style={{ width: `${(stat.success_rate ?? 0) * 100}%` }}
                  />
                </div>
                <p>
                  {stat.successes} 次成功 / {stat.completed} 次可评分运行
                </p>
                <div className="comparison-metrics">
                  <div>
                    <small>平均买方效用</small>
                    <strong>
                      {stat.mean_buyer_utility?.toFixed(1) ?? "—"}
                    </strong>
                  </div>
                  <div>
                    <small>平均回合</small>
                    <strong>{stat.mean_rounds?.toFixed(1) ?? "—"}</strong>
                  </div>
                </div>
                <div className="outcome-tags">
                  {Object.entries(stat.outcomes).map(([outcome, count]) => (
                    <span key={outcome}>
                      {outcomeLabel(outcome)} {count}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>
          <div className="section-title">
            <h3>逐局结果与轨迹</h3>
            <select
              aria-label="筛选策略"
              className="compact-select"
              value={policyFilter}
              onChange={(e) => setPolicyFilter(e.target.value)}
            >
              <option value="">全部策略</option>
              {value.config.policies.map((policy) => (
                <option key={policy.key} value={policy.key}>
                  {policy.name}
                </option>
              ))}
            </select>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>场景</th>
                  <th>策略</th>
                  <th>业务结果</th>
                  <th>成交价</th>
                  <th>买方效用</th>
                  <th>回合</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {value.episodes
                  ?.filter(
                    (episode) =>
                      !policyFilter || episode.policy_key === policyFilter,
                  )
                  .map((episode) => (
                    <tr key={episode.id}>
                      <td>#{episode.case_index + 1}</td>
                      <td>
                        {
                          value.config.policies.find(
                            (p) => p.key === episode.policy_key,
                          )?.name
                        }
                      </td>
                      <td>
                        <span
                          className={
                            episode.business_outcome === "success"
                              ? "business-outcome success"
                              : "business-outcome"
                          }
                        >
                          {outcomeLabel(episode.business_outcome)}
                        </span>
                      </td>
                      <td>{episode.result.deal_price ?? "—"}</td>
                      <td>{episode.result.buyer_utility}</td>
                      <td>{episode.result.rounds}</td>
                      <td>
                        <button
                          className="text-button"
                          onClick={() => setEpisodeId(episode.id)}
                        >
                          <ScanLine size={14} />
                          轨迹
                        </button>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
            {!value.episodes?.length && (
              <div className="quiet-empty">等待 Worker 执行第一局。</div>
            )}
          </div>
          <div className="notice">
            一次正常完成的实验可以得出策略失败。这里的效用单位是合成资源点；零成交与达到回合上限都保留在结果中。
          </div>
        </>
      )}
      {episodeId && <EpisodeModal id={episodeId} onClose={closeEpisode} />}
    </>
  );
}

function EpisodeModal({ id, onClose }: { id: string; onClose: () => void }) {
  const episode = useQuery<Episode>(`/episodes/${id}`);
  const value = episode.data;
  return (
    <Modal
      title={
        value
          ? `场景 #${value.case_index + 1} · ${outcomeLabel(value.business_outcome)}`
          : "运行轨迹"
      }
      onClose={onClose}
      wide
    >
      {episode.loading && <Loading />}
      <ErrorNote message={episode.error} />
      {value && (
        <>
          <div className="notice">
            被测策略只获得买方自身信息和公开报价；以下全局状态供你调试查看。
          </div>
          <details className="advanced">
            <summary>真实环境状态（仅供调试）</summary>
            <pre className="json-view">
              {JSON.stringify(value.result.case, null, 2)}
            </pre>
          </details>
          <div className="trajectory">
            {value.trajectory?.map((step) => (
              <div className="trajectory-step" key={step.round}>
                <span className="step-number">{step.round}</span>
                <div>
                  <strong>
                    买方{step.buyer_action.kind === "accept" ? "接受" : "报价"}{" "}
                    {step.buyer_action.amount}
                  </strong>
                  <p>
                    {step.deal
                      ? `双方达成协议，成交价 ${step.deal_price}`
                      : step.event
                        ? "动作违反场景约束"
                        : `卖方反报价 ${step.seller_counter}`}
                  </p>
                </div>
                <span className={step.deal ? "quiet-tag success" : "quiet-tag"}>
                  {step.deal ? "成交" : "继续 / 终局"}
                </span>
              </div>
            ))}
          </div>
          <p className="muted">{value.result.assumptions}</p>
        </>
      )}
    </Modal>
  );
}

function outcomeLabel(value: string) {
  return (
    (
      {
        success: "成功达成",
        round_limit: "到限未达成",
        constraint_violation: "约束违规",
      } as Record<string, string>
    )[value] ?? value
  );
}
