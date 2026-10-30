import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, ChevronDown, SlidersHorizontal } from "lucide-react";
import { request } from "../api";
import { useQuery } from "../hooks";
import { Empty, ErrorNote, Loading, Modal } from "../components/ui";
import type { TaskLocation } from "../conversations/types";
import { InvocationDetails } from "./InvocationDetails";
import {
  historyStatuses,
  type HistoryPage,
  type Invocation,
} from "./historyTypes";

function localDay(timestamp: number) {
  return new Date(timestamp * 1000).toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}
function dateEpoch(day: string, next = false) {
  const value = new Date(day + "T00:00:00");
  if (next) value.setDate(value.getDate() + 1);
  return value.getTime() / 1000;
}
function InvocationCard({
  item,
  agentId,
  onOpenTask,
  onOpenRun,
}: {
  item: Invocation;
  agentId: string;
  onOpenTask: (location: TaskLocation) => void;
  onOpenRun: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  return (
    <li className="invocation-card" data-status={item.status}>
      <div className="history-time">
        <time dateTime={new Date(item.started_at * 1000).toISOString()}>
          {new Date(item.started_at * 1000).toLocaleTimeString("zh-CN", {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
          })}
        </time>
      </div>
      <div className="invocation-content">
        <div className="invocation-heading">
          <button
            className="history-task-link"
            onClick={() =>
              item.conversation_id
                ? onOpenTask({
                    conversation_id: item.conversation_id,
                    kind: item.kind,
                    step_id: item.id,
                    run_id: item.run_id,
                  })
                : onOpenRun(item.workflow_id)
            }
          >
            {item.task_code && <code>{item.task_code}</code>}
            <span>{item.task_title}</span>
            <ArrowUpRight size={13} />
          </button>
          <span className="history-status">
            {historyStatuses[item.status] ?? item.status}
          </span>
        </div>
        <p className="history-source">
          {item.source.kind === "user"
            ? "用户启动"
            : item.source.names.join("、") +
              (item.source.kind === "agent_handoff" ? " 调动" : " 完成后调动")}
          {item.task_deleted && (
            <span className="deleted-task-label">已删除任务</span>
          )}
          {item.kind === "private" && <span>私聊</span>}
        </p>
        <button
          className="history-detail-toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded((value) => !value)}
        >
          <ChevronDown size={12} />
          {expanded ? "收起记录" : "运行详情"}
          {item.call_count > 1 ? " · " + item.call_count + " 次调用" : ""}
        </button>
        {expanded && (
          <InvocationDetails
            agentId={agentId}
            stepId={item.id}
            runId={item.run_id}
          />
        )}
      </div>
    </li>
  );
}
function HistoryResults({
  agentId,
  query,
  onOpenTask,
  onOpenRun,
}: {
  agentId: string;
  query: string;
  onOpenTask: (location: TaskLocation) => void;
  onOpenRun: (id: string) => void;
}) {
  const endpoint = "/agents/" + agentId + "/history?" + query;
  const first = useQuery<HistoryPage>(endpoint, 5000);
  const [pages, setPages] = useState<HistoryPage[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const items = [
    ...(first.data?.items ?? []),
    ...pages.flatMap((page) => page.items),
  ].filter(
    (item, index, all) =>
      all.findIndex((other) => other.id === item.id) === index,
  );
  const cursor = pages.length
    ? pages[pages.length - 1].next_cursor
    : first.data?.next_cursor;
  const groups = new Map<string, Invocation[]>();
  for (const item of items) {
    const day = localDay(item.started_at);
    groups.set(day, [...(groups.get(day) ?? []), item]);
  }
  const more = async () => {
    if (!cursor || busy) return;
    setBusy(true);
    setError(undefined);
    try {
      const page = await request<HistoryPage>(
        endpoint + "&cursor=" + encodeURIComponent(cursor),
      );
      if (alive.current) setPages((previous) => [...previous, page]);
    } catch (cause) {
      if (alive.current)
        setError(cause instanceof Error ? cause.message : "加载失败");
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  return (
    <>
      <ErrorNote message={first.error || error} />
      {first.loading && !first.data ? (
        <Loading />
      ) : (
        !items.length && (
          <Empty title="没有运行记录">实际调用后会显示在这里。</Empty>
        )
      )}
      {first.data?.agent_deleted && (
        <p className="muted">此智能体已删除，历史记录保留。</p>
      )}
      <div className="agent-timeline">
        {[...groups].map(([day, rows]) => (
          <section key={day}>
            <h3>{day}</h3>
            <ol>
              {rows.map((item) => (
                <InvocationCard
                  key={item.id}
                  item={item}
                  agentId={agentId}
                  onOpenTask={onOpenTask}
                  onOpenRun={onOpenRun}
                />
              ))}
            </ol>
          </section>
        ))}
      </div>
      {cursor && (
        <button
          className="button secondary history-load-more"
          disabled={busy}
          onClick={() => void more()}
        >
          {busy ? "加载中…" : "加载更多"}
        </button>
      )}
    </>
  );
}
export function AgentHistory({
  agentId,
  onOpenTask,
  onOpenRun,
}: {
  agentId: string;
  onOpenTask: (location: TaskLocation) => void;
  onOpenRun: (id: string) => void;
}) {
  const [task, setTask] = useState("");
  const [filterTask, setFilterTask] = useState("");
  const [filters, setFilters] = useState(false);
  const [status, setStatus] = useState("");
  const [after, setAfter] = useState("");
  const [until, setUntil] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setFilterTask(task.trim()), 250);
    return () => clearTimeout(timer);
  }, [task]);
  const params = new URLSearchParams({ task: filterTask, limit: "30" });
  if (status) params.set("status", status);
  if (after) params.set("after", String(dateEpoch(after)));
  if (until) params.set("until", String(dateEpoch(until, true)));
  const query = params.toString();
  return (
    <div className="agent-history">
      <div className="history-toolbar">
        <input
          aria-label="筛选历史任务"
          placeholder="搜索任务或 MAC 编号"
          type="search"
          value={task}
          onChange={(e) => setTask(e.target.value)}
        />
        <button
          className={"icon-button" + (filters ? " active" : "")}
          aria-label="历史筛选"
          aria-expanded={filters}
          onClick={() => setFilters((value) => !value)}
        >
          <SlidersHorizontal size={16} />
        </button>
      </div>
      {filters && (
        <div className="history-filters">
          <label>
            状态
            <select
              aria-label="历史状态"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">全部</option>
              {Object.entries(historyStatuses).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            开始日期
            <input
              type="date"
              aria-label="历史开始日期"
              max={until || undefined}
              value={after}
              onChange={(e) => setAfter(e.target.value)}
            />
          </label>
          <label>
            结束日期
            <input
              type="date"
              aria-label="历史结束日期"
              min={after || undefined}
              value={until}
              onChange={(e) => setUntil(e.target.value)}
            />
          </label>
        </div>
      )}
      <HistoryResults
        key={agentId + query}
        agentId={agentId}
        query={query}
        onOpenTask={onOpenTask}
        onOpenRun={onOpenRun}
      />
    </div>
  );
}
export function AgentHistoryDialog({
  agentId,
  name,
  onClose,
  onOpenTask,
  onOpenRun,
}: {
  agentId: string;
  name: string;
  onClose: () => void;
  onOpenTask: (location: TaskLocation) => void;
  onOpenRun: (id: string) => void;
}) {
  return (
    <Modal title={name + " · 运行历史"} onClose={onClose} wide>
      <AgentHistory
        agentId={agentId}
        onOpenTask={(location) => {
          onClose();
          onOpenTask(location);
        }}
        onOpenRun={(id) => {
          onClose();
          onOpenRun(id);
        }}
      />
    </Modal>
  );
}
