import { useEffect, useState } from "react";
import { post, request } from "../api";
import { useQuery } from "../hooks";
import {
  DateText,
  ErrorNote,
  Field,
  Loading,
  Markdown,
  Modal,
} from "../components/ui";
import {
  memoryKinds,
  memoryStatuses,
  type MemoryEntry,
  type TaskMemory,
} from "./memoryTypes";

type Source = {
  id: string;
  source_id: string;
  title: string;
  kind: string;
  scope: string;
  hash: string;
};
export function MemoryDrawer({
  id,
  onClose,
}: {
  id: string;
  onClose: () => void;
}) {
  const query = useQuery<TaskMemory>("/conversations/" + id + "/memory");
  const [entries, setEntries] = useState<MemoryEntry[]>([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [confirmForget, setConfirmForget] = useState(false);
  const [search, setSearch] = useState("");
  const [sources, setSources] = useState<Source[]>();
  const [selectedSource, setSelectedSource] = useState<Source>();
  const [past, setPast] = useState<{
    revision: number;
    document: TaskMemory["document"];
  }>();
  const [sourceText, setSourceText] = useState<string>();
  useEffect(() => {
    if (query.data && !dirty)
      setEntries(
        (query.data.document.entries ?? []).map(
          ({
            id,
            text,
            kind,
            status,
            scope,
            branch_id,
            sources,
            supersedes,
            basis,
            valid_until,
            applicability,
          }) => ({
            id,
            text,
            kind,
            status,
            scope,
            branch_id,
            sources,
            supersedes,
            basis,
            valid_until,
            applicability,
          }),
        ),
      );
  }, [query.data, dirty]);
  const value = query.data;
  const update = (index: number, patch: Partial<MemoryEntry>) => {
    setDirty(true);
    setEntries((old) =>
      old.map((e, i) => (i === index ? { ...e, ...patch } : e)),
    );
  };
  const action = async (kind: "save" | "forget" | "rebuild") => {
    if (!value) return;
    setBusy(true);
    setError(undefined);
    const guard = {
      expected_revision: value.revision,
      expected_epoch: value.epoch,
    };
    try {
      if (kind === "save")
        await request("/conversations/" + id + "/memory", {
          method: "PUT",
          body: JSON.stringify({ ...guard, entries }),
        });
      else await post("/conversations/" + id + "/memory/" + kind, guard);
      setDirty(false);
      setConfirmForget(false);
      setSources(undefined);
      setSourceText(undefined);
      await query.refreshNow();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="任务记忆" onClose={onClose} wide>
      {!value && <Loading />}
      <ErrorNote message={query.error || error} />
      {value && (
        <>
          <p className="muted">
            v{value.revision} · 七天未唤醒后清空 · 有效至{" "}
            <DateText value={value.expires_at} />
          </p>
          <p className="muted">
            保存本任务要求、决策及来源。智能体成果保留为意见；并行分支不会自动互相读取。历史聊天和正式成果另行保留。
          </p>
          <div className="memory-entries">
            {entries.map((entry, index) => (
              <section className="memory-entry" key={entry.id}>
                <div className="form-grid">
                  <Field label="类型">
                    <select
                      value={entry.kind}
                      onChange={(e) =>
                        update(index, {
                          kind: e.target.value as MemoryEntry["kind"],
                        })
                      }
                    >
                      {Object.entries(memoryKinds).map(([key, label]) => (
                        <option key={key} value={key}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="状态">
                    <select
                      value={entry.status}
                      onChange={(e) =>
                        update(index, {
                          status: e.target.value as MemoryEntry["status"],
                        })
                      }
                    >
                      {Object.entries(memoryStatuses).map(([key, label]) => (
                        <option key={key} value={key}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </Field>
                </div>
                <Field label="内容">
                  <textarea
                    rows={3}
                    maxLength={8000}
                    value={entry.text}
                    onChange={(e) => update(index, { text: e.target.value })}
                  />
                </Field>
                <Field label="依据或取代原因">
                  <input
                    maxLength={4000}
                    value={entry.basis}
                    onChange={(e) => update(index, { basis: e.target.value })}
                  />
                </Field>
                <div className="form-grid">
                  <Field label="范围">
                    <select
                      value={entry.scope}
                      onChange={(e) =>
                        update(index, {
                          scope: e.target.value as MemoryEntry["scope"],
                          branch_id:
                            e.target.value === "task" ? null : entry.branch_id,
                        })
                      }
                    >
                      <option value="task">本任务共享</option>
                      <option value="branch">分支私有</option>
                    </select>
                  </Field>
                  <Field label="有效截止（可选）">
                    <input
                      type="datetime-local"
                      value={
                        entry.valid_until
                          ? new Date(
                              entry.valid_until * 1000 -
                                new Date(
                                  entry.valid_until * 1000,
                                ).getTimezoneOffset() *
                                  60000,
                            )
                              .toISOString()
                              .slice(0, 16)
                          : ""
                      }
                      onChange={(e) =>
                        update(index, {
                          valid_until: e.target.value
                            ? new Date(e.target.value).getTime() / 1000
                            : null,
                        })
                      }
                    />
                  </Field>
                  {entry.scope === "branch" && (
                    <Field label="分支步骤 ID">
                      <input
                        value={entry.branch_id ?? ""}
                        onChange={(e) =>
                          update(index, { branch_id: e.target.value })
                        }
                      />
                    </Field>
                  )}
                  <Field label="取代条目">
                    <select
                      value={entry.supersedes ?? ""}
                      onChange={(e) =>
                        update(index, { supersedes: e.target.value || null })
                      }
                    >
                      <option value="">无</option>
                      {entries
                        .filter((e) => e.id !== entry.id)
                        .map((e) => (
                          <option key={e.id} value={e.id}>
                            {e.text.slice(0, 40)}
                          </option>
                        ))}
                    </select>
                  </Field>
                </div>
                <Field label="适用条件（可选）">
                  <input
                    maxLength={2000}
                    value={entry.applicability ?? ""}
                    onChange={(e) =>
                      update(index, { applicability: e.target.value })
                    }
                  />
                </Field>
                <Field label="已关联来源">
                  <input
                    value={entry.sources.join(", ")}
                    onChange={(e) =>
                      update(index, {
                        sources: e.target.value
                          .split(",")
                          .map((v) => v.trim())
                          .filter(Boolean),
                      })
                    }
                    placeholder="从下方来源检索选择，或填写来源 ID"
                  />
                </Field>
                {selectedSource && (
                  <button
                    className="button ghost"
                    onClick={() =>
                      update(index, {
                        sources: [
                          ...new Set([...entry.sources, selectedSource.id]),
                        ],
                      })
                    }
                  >
                    关联来源：{selectedSource.title}
                  </button>
                )}
                <small className="muted">
                  {entry.scope === "branch" ? "分支私有" : "本任务共享"} · 来源{" "}
                  {entry.sources.length}
                </small>
                <button
                  className="button ghost"
                  onClick={() => {
                    setDirty(true);
                    setEntries((old) => old.filter((_, i) => i !== index));
                  }}
                >
                  移除条目
                </button>
              </section>
            ))}
          </div>
          <button
            className="button secondary"
            onClick={() => {
              setDirty(true);
              setEntries((old) => [
                ...old,
                {
                  id: crypto.randomUUID(),
                  text: "",
                  kind: "user_given",
                  status: "unverified",
                  scope: "task",
                  branch_id: null,
                  sources: [],
                  supersedes: null,
                  basis: "",
                },
              ]);
            }}
          >
            添加记忆
          </button>
          <details className="advanced">
            <summary>
              用户要求原文（{value.document.requirements?.length ?? 0}）
            </summary>
            {value.document.requirements?.map((r) => (
              <section className="memory-entry" key={r.id}>
                <small>
                  {r.kind === "task_description" ? "当前任务描述" : "用户输入"}
                </small>
                <Markdown content={r.text} />
              </section>
            ))}
          </details>
          <details className="advanced">
            <summary>
              正式成果索引（{value.document.artifacts?.length ?? 0}）
            </summary>
            {value.document.artifacts?.map((a) => (
              <p key={a.id}>
                {a.title} · v{a.version} · 未验证意见 · 分支私有
              </p>
            ))}
          </details>
          <details className="advanced">
            <summary>来源检索（{value.source_count}）</summary>
            <div className="memory-search">
              <input
                aria-label="检索记忆来源"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                maxLength={200}
              />
              <button
                className="button secondary"
                onClick={() =>
                  void request<Source[]>(
                    "/conversations/" +
                      id +
                      "/memory/sources?q=" +
                      encodeURIComponent(search),
                  )
                    .then(setSources)
                    .catch((e) => setError(e.message))
                }
              >
                检索
              </button>
            </div>
            {sources?.map((s) => (
              <p key={s.id}>
                <button
                  className="button ghost"
                  onClick={() =>
                    void request<{ text: string }>(
                      "/conversations/" + id + "/memory/sources/" + s.id,
                    )
                      .then((r) => {
                        setSourceText(r.text);
                        setSelectedSource(s);
                      })
                      .catch((e) => setError(e.message))
                  }
                >
                  {s.title} · {s.kind} ·{" "}
                  {s.scope === "branch" ? "分支" : "任务"}
                </button>
              </p>
            ))}
            {sourceText && (
              <div className="memory-source">
                <Markdown content={sourceText} />
              </div>
            )}
          </details>
          <details className="advanced">
            <summary>修订记录</summary>
            {value.revisions.map((r) => (
              <p key={r.revision}>
                v{r.revision} · {r.reason} · <DateText value={r.created_at} />
                {r.cleared ? (
                  " · 已清空"
                ) : (
                  <button
                    className="button ghost"
                    onClick={() =>
                      void request<{
                        revision: number;
                        document: TaskMemory["document"];
                      }>(
                        "/conversations/" +
                          id +
                          "/memory/revisions/" +
                          r.revision,
                      )
                        .then(setPast)
                        .catch((e) => setError(e.message))
                    }
                  >
                    查看版本
                  </button>
                )}
              </p>
            ))}
          </details>
          {past && (
            <section className="memory-entry">
              <strong>记忆 v{past.revision}</strong>
              {past.document.entries?.map((e) => (
                <p key={e.id}>
                  {e.text} · {memoryStatuses[e.status]}
                </p>
              ))}
              <button
                className="button secondary"
                disabled={busy || dirty}
                onClick={() => {
                  setBusy(true);
                  void post(
                    "/conversations/" +
                      id +
                      "/memory/revisions/" +
                      past.revision +
                      "/restore",
                    {
                      expected_revision: value.revision,
                      expected_epoch: value.epoch,
                    },
                  )
                    .then(async () => {
                      setPast(undefined);
                      await query.refreshNow();
                    })
                    .catch((e) => setError(e.message))
                    .finally(() => setBusy(false));
                }}
              >
                恢复为新版本
              </button>
              <button
                className="button ghost"
                onClick={() => setPast(undefined)}
              >
                关闭版本
              </button>
            </section>
          )}
          <div className="modal-actions memory-actions">
            <button
              className="button secondary"
              disabled={busy || dirty}
              onClick={() => void action("rebuild")}
            >
              从历史重新整理来源
            </button>
            <button
              className="button ghost danger-text"
              disabled={busy}
              onClick={() => setConfirmForget(!confirmForget)}
            >
              清空记忆
            </button>
            <button
              className="button primary"
              disabled={!dirty || busy || entries.some((e) => !e.text.trim())}
              onClick={() => void action("save")}
            >
              {busy ? "处理中…" : "保存记忆"}
            </button>
          </div>
          {confirmForget && (
            <div className="notice">
              清空派生记忆和检索索引，保留聊天、材料、成果及已经冻结的运行输入。
              <button
                className="button danger"
                disabled={busy}
                onClick={() => void action("forget")}
              >
                确认清空
              </button>
            </div>
          )}
        </>
      )}
    </Modal>
  );
}
