import { useState } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Field } from "../components/ui";
import type { Agent } from "../types";
import type { WorkSummary } from "./types";

export function ImprovementEditor({
  conversationId,
  notebook,
  disabled,
  onChanged,
}: {
  conversationId: string;
  notebook: WorkSummary["notebook"];
  disabled: boolean;
  onChanged: () => void;
}) {
  const agents = useQuery<Agent[]>("/agents");
  const [agent, setAgent] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const act = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(undefined);
    try {
      await action();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <details open={!!notebook.data.improvements?.length}>
      <summary>
        经验改进草案（{notebook.data.improvements?.length ?? 0}）
      </summary>
      <p className="muted">
        先保存并采纳经验，再生成改进草案。发布会创建角色新版本；经验按所选范围装载，撤回后新执行停用。
      </p>
      {disabled && <p className="muted">请先保存上方工作记录。</p>}
      <Field label="应用到哪个智能体">
        <select value={agent} onChange={(e) => setAgent(e.target.value)}>
          <option value="">请选择</option>
          {agents.data?.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </select>
      </Field>
      {notebook.data.experiences
        .filter((e) => e.status === "adopted")
        .map((e) => (
          <label className="work-choice" key={e.key}>
            <input
              type="checkbox"
              checked={selected.includes(e.key)}
              disabled={!selected.includes(e.key) && selected.length >= 8}
              onChange={(event) =>
                setSelected(
                  event.target.checked
                    ? [...selected, e.key]
                    : selected.filter((k) => k !== e.key),
                )
              }
            />
            {e.lesson} · {e.scope}
          </label>
        ))}
      <button
        type="button"
        className="button secondary small"
        disabled={disabled || busy || !agent || !selected.length}
        onClick={() =>
          void act(() =>
            post(`/assurance/conversations/${conversationId}/improvements`, {
              expected_revision: notebook.revision,
              agent_id: agent,
              experience_keys: selected,
            }),
          )
        }
      >
        生成改进草案
      </button>
      {notebook.data.improvements?.map((d) => (
        <div className="work-entry" key={d.id}>
          <strong>
            {agents.data?.find((a) => a.id === d.agent_id)?.name ?? "智能体"} ·{" "}
            {d.status === "published" ? "已发布新版本" : "待审阅草案"}
          </strong>
          <p className="muted">
            适用范围：
            {
              {
                task: "原任务",
                project: "该角色在本项目的任务",
                role: "该角色的后续任务",
              }[d.scope_kind]
            }
          </p>
          <textarea
            aria-label="经验改进草案正文"
            rows={7}
            maxLength={10000}
            disabled={d.status === "published"}
            value={texts[d.id] ?? d.additional_sop}
            onChange={(e) => setTexts({ ...texts, [d.id]: e.target.value })}
          />
          {d.status === "draft" && (
            <button
              type="button"
              className="button primary small"
              disabled={disabled || busy}
              onClick={() =>
                void act(() =>
                  post(
                    `/assurance/conversations/${conversationId}/improvements/${d.id}/publish`,
                    {
                      expected_revision: notebook.revision,
                      additional_sop: texts[d.id] ?? d.additional_sop,
                    },
                  ),
                )
              }
            >
              采纳草案并发布角色新版本
            </button>
          )}
        </div>
      ))}
      <ErrorNote message={error ?? agents.error} />
    </details>
  );
}
