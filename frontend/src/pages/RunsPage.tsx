import { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Download,
  FileText,
  Fingerprint,
  ListChecks,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  Square,
} from "lucide-react";
import { downloadArtifact, post } from "../api";
import { useQuery } from "../hooks";
import { ContextModal } from "../components/ContextModal";
import type { Artifact, IssueRun, Workflow, WorkflowDetail } from "../types";
import {
  DateText,
  Empty,
  ErrorNote,
  Loading,
  Markdown,
  Status,
} from "../components/ui";

export function RunsPage({
  selectedId,
  onSelect,
}: {
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}) {
  const history = useQuery<Workflow[]>("/workflow-runs", 2500);
  if (selectedId)
    return <RunDetail id={selectedId} onBack={() => onSelect(null)} />;
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>执行记录</h1>
          <p>查看执行状态、阶段成果与输入版本，随时暂停或恢复。</p>
        </div>
      </div>
      <ErrorNote message={history.error} />
      {history.loading && <Loading />}
      <div className="run-list">
        {history.data?.map((run) => (
          <button
            className="run-list-row"
            key={run.id}
            onClick={() => onSelect(run.id)}
          >
            <span className="run-list-icon">
              <ListChecks size={23} />
            </span>
            <div>
              <strong>{run.title}</strong>
              <small>
                RUN · {run.id.slice(0, 8)} <span>·</span>{" "}
                <DateText value={run.created_at} />
              </small>
            </div>
            <span className="run-call-count">
              {run.execution_mode === "auto"
                ? `已请求 ${run.used_calls} 次`
                : `${run.used_calls} / ${run.max_calls} 次请求`}
            </span>
            <Status value={run.status} />
            <ArrowRight size={18} />
          </button>
        ))}
      </div>
      {!history.loading && !history.data?.length && (
        <Empty title="还没有运行记录">
          在任务工作台开始一次协作，执行记录会保存在这里。
        </Empty>
      )}
    </>
  );
}

function RunDetail({ id, onBack }: { id: string; onBack: () => void }) {
  const run = useQuery<WorkflowDetail>(`/workflow-runs/${id}`, 1500);
  const [tab, setTab] = useState<"artifacts" | "events">("artifacts");
  const [selectedArtifact, setSelectedArtifact] = useState<string | null>(null);
  const [manuallySelected, setManuallySelected] = useState(false);
  const [contextId, setContextId] = useState<string | null>(null);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const artifact = useQuery<Artifact>(
    selectedArtifact ? `/artifacts/${selectedArtifact}` : null,
  );
  const closeContext = useCallback(() => setContextId(null), []);
  useEffect(() => {
    if (!manuallySelected && run.data?.artifacts.length) {
      const finals = run.data.artifacts.filter(
        (value) => value.output_slot === "result",
      );
      setSelectedArtifact((finals.at(-1) ?? run.data.artifacts.at(-1))!.id);
    }
  }, [run.data, manuallySelected]);
  const action = async (value: IssueRun, actionName: string) => {
    setError(undefined);
    setBusy(true);
    try {
      await post(`/issue-runs/${value.id}/actions`, { action: actionName });
      run.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  const value = run.data;
  return (
    <>
      <button className="back-button" onClick={onBack}>
        <ArrowLeft size={15} />
        所有运行
      </button>
      {run.loading && <Loading />}
      <ErrorNote message={run.error || error} />
      {value && (
        <>
          <div className="page-heading compact">
            <div>
              <span className="eyebrow">
                RUN · {id.slice(0, 8).toUpperCase()}
              </span>
              <h1>{value.title}</h1>
              <p>
                <DateText value={value.created_at} /> ·{" "}
                {value.execution_mode === "auto"
                  ? `自动执行 · 已请求 ${value.used_calls} 次`
                  : `${value.used_calls} / ${value.max_calls} 次模型请求`}
              </p>
            </div>
            <Status value={value.status} />
          </div>
          <div className="run-node-grid">
            {value.runs.map((node, index) => (
              <div className="run-node-card" key={node.id}>
                <div className="run-node-heading">
                  <span className="step-number">{index + 1}</span>
                  <Status value={node.status} />
                </div>
                <h3>{node.title.split(" · ")[0]}</h3>
                <p>
                  {node.execution_policy?.mode === "auto"
                    ? `已请求 ${node.used_calls} 次`
                    : `${node.used_calls} / ${node.max_calls} 次请求`}{" "}
                  · {node.bound_input_ids.length} 份指定输入
                </p>
                {node.error && <div className="node-error">{node.error}</div>}
                <div className="run-node-actions">
                  <button onClick={() => setContextId(node.id)}>
                    <ShieldCheck size={13} />
                    输入清单
                  </button>
                  <div>
                    {["queued", "running", "waiting_dependencies"].includes(
                      node.status,
                    ) && (
                      <button
                        aria-label={`暂停 ${node.title}`}
                        title="暂停"
                        disabled={busy}
                        onClick={() => {
                          void action(node, "pause");
                        }}
                      >
                        <Pause size={14} />
                      </button>
                    )}
                    {node.status === "paused" && (
                      <button
                        title="恢复"
                        disabled={busy}
                        onClick={() => {
                          void action(node, "resume");
                        }}
                      >
                        <Play size={14} />
                      </button>
                    )}
                    {node.status === "failed" && (
                      <button
                        title="技术重试"
                        disabled={busy}
                        onClick={() => {
                          void action(node, "retry");
                        }}
                      >
                        <RotateCcw size={14} />
                      </button>
                    )}
                    {[
                      "queued",
                      "running",
                      "paused",
                      "waiting_dependencies",
                      "pause_requested",
                    ].includes(node.status) && (
                      <button
                        title="取消"
                        disabled={busy}
                        onClick={() => {
                          void action(node, "cancel");
                        }}
                      >
                        <Square size={13} />
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
          <div className="detail-tabs">
            <button
              className={tab === "artifacts" ? "active" : ""}
              onClick={() => setTab("artifacts")}
            >
              成果与版本 <span>{value.artifacts.length}</span>
            </button>
            <button
              className={tab === "events" ? "active" : ""}
              onClick={() => setTab("events")}
            >
              执行记录 <span>{value.events.length}</span>
            </button>
          </div>
          {tab === "artifacts" ? (
            <div className="artifact-workspace">
              <aside className="artifact-list">
                {value.artifacts.map((item) => (
                  <button
                    key={item.id}
                    className={selectedArtifact === item.id ? "selected" : ""}
                    onClick={() => {
                      setManuallySelected(true);
                      setSelectedArtifact(item.id);
                    }}
                  >
                    <FileText size={16} />
                    <span>
                      <strong>{item.title}</strong>
                      <small>
                        {item.output_slot === "result"
                          ? "正式输出"
                          : "阶段成果"}{" "}
                        · {item.content_hash.slice(0, 8)}
                      </small>
                    </span>
                  </button>
                ))}
                {!value.artifacts.length && (
                  <p className="muted">阶段完成后，成果会出现在这里。</p>
                )}
              </aside>
              <section className="artifact-content">
                {artifact.loading && selectedArtifact && <Loading />}
                <ErrorNote message={artifact.error} />
                {artifact.data ? (
                  <>
                    <div className="artifact-toolbar">
                      <span>
                        <Fingerprint size={14} />
                        {artifact.data.content_hash.slice(0, 14)}
                      </span>
                      <button
                        className="button small secondary"
                        onClick={() => {
                          void downloadArtifact(artifact.data!.id).catch(
                            (cause) => setError(String(cause)),
                          );
                        }}
                      >
                        <Download size={14} />
                        下载 Markdown
                      </button>
                    </div>
                    {artifact.data.validation.provider === "demo" && (
                      <div className="notice">
                        演示成果：未调用真实模型，不构成任务分析结论。
                      </div>
                    )}
                    <Markdown content={artifact.data.content ?? ""} />
                    <div className="artifact-provenance">
                      <ShieldCheck size={15} />
                      <span>
                        内容哈希已记录 · {artifact.data.input_refs.length}{" "}
                        份来源引用 · 当前校验范围为结构与完整性
                      </span>
                    </div>
                  </>
                ) : (
                  !artifact.loading && (
                    <Empty title="等待第一份成果">
                      执行过程保存在后台，你可以离开后再回来查看。
                    </Empty>
                  )
                )}
              </section>
            </div>
          ) : (
            <div className="event-list">
              {value.events.map((event) => (
                <div className="event-row" key={event.id}>
                  <span className="event-dot" />
                  <time>
                    <DateText value={event.created_at} />
                  </time>
                  <strong>{eventNames[event.kind] ?? event.kind}</strong>
                  <span>
                    {String(
                      event.payload.title ??
                        event.payload.step ??
                        event.payload.status ??
                        "",
                    )}
                  </span>
                  <small>#{event.id}</small>
                </div>
              ))}
            </div>
          )}
        </>
      )}
      {contextId && <ContextModal runId={contextId} onClose={closeContext} />}
    </>
  );
}

const eventNames: Record<string, string> = {
  run_created: "运行已创建",
  lease_acquired: "Worker 已领取",
  step_started: "阶段开始",
  step_failed: "阶段失败",
  artifact_published: "成果已发布",
  dependencies_bound: "上游版本已绑定",
  run_finished: "执行结束",
  action_pause: "请求暂停",
  action_resume: "请求恢复",
  action_cancel: "请求取消",
  action_retry: "技术重试",
  paused: "已暂停",
  cancelled: "已取消",
};
