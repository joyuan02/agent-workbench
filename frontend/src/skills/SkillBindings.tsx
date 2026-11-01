import { useEffect, useRef, useState } from "react";
import { Search, Users, ArrowUpRight } from "lucide-react";
import { request } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Loading, Modal } from "../components/ui";
import type { Health, Skill } from "../types";

type Row = {
  id: string;
  name: string;
  description: string;
  revision: number;
  bound: boolean;
  same_name_skills: { id: string; package_hash: string | null }[];
  missing_capabilities: string[];
};
type Bindings = { skill_revision: number; agents: Row[] };
type Change = {
  agent_id: string;
  expected_revision: number;
  bound: boolean;
  same_name_action?: "keep" | "replace";
};

export function SkillBindings({
  skill,
  onClose,
  onSaved,
}: {
  skill: Skill;
  onClose: () => void;
  onSaved: () => void;
}) {
  const authority = useQuery<Health>("/health");
  const ready = authority.data?.capabilities?.skill_agent_bindings;
  const query = useQuery<Bindings>(
    ready ? `/skills/${skill.id}/bindings` : null,
  );
  const [baseline, setBaseline] = useState<Bindings>();
  const [draft, setDraft] = useState<Record<string, boolean>>({});
  const [actions, setActions] = useState<
    Record<string, "keep" | "replace" | "">
  >({});
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const pending = useRef<{ key: string; body: unknown } | null>(null);
  useEffect(() => {
    if (query.data && !baseline) {
      setBaseline(query.data);
      setDraft(
        Object.fromEntries(query.data.agents.map((a) => [a.id, a.bound])),
      );
    }
  }, [query.data, baseline]);
  const rows = baseline?.agents ?? [];
  const changes: Change[] = rows
    .filter(
      (a) =>
        draft[a.id] !== a.bound || (draft[a.id] && actions[a.id] === "replace"),
    )
    .map((a) => ({
      agent_id: a.id,
      expected_revision: a.revision,
      bound: draft[a.id],
      ...(actions[a.id]
        ? { same_name_action: actions[a.id] as "keep" | "replace" }
        : {}),
    }));
  const unresolved = changes.some(
    (c) =>
      c.bound &&
      rows.find((a) => a.id === c.agent_id)?.same_name_skills.length &&
      !c.same_name_action,
  );
  const reload = async () => {
    setBusy(true);
    setError(undefined);
    try {
      const fresh = await request<Bindings>(`/skills/${skill.id}/bindings`);
      pending.current = null;
      setBaseline(fresh);
      setDraft(Object.fromEntries(fresh.agents.map((a) => [a.id, a.bound])));
      setActions({});
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "读取失败");
    } finally {
      setBusy(false);
    }
  };
  const save = async () => {
    if (!baseline || !changes.length || unresolved || busy) return;
    setBusy(true);
    setError(undefined);
    if (!pending.current)
      pending.current = {
        key: crypto.randomUUID(),
        body: { expected_skill_revision: baseline.skill_revision, changes },
      };
    try {
      await request(`/skills/${skill.id}/bindings`, {
        method: "PUT",
        body: JSON.stringify(pending.current.body),
        headers: { "Idempotency-Key": pending.current.key },
      });
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title="绑定智能体"
      side
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <div className="binding-intro">
        <Users size={18} />
        <div>
          <strong>{skill.name}</strong>
          <small className="skill-source">
            {skill.package_hash
              ? "包 " + skill.package_hash.slice(0, 10)
              : "正文 " + skill.content_hash.slice(0, 10)}
          </small>
          <p>用于之后提交的执行；已提交执行保持原版本。</p>
        </div>
      </div>
      {authority.data && !ready && (
        <ErrorNote message="当前后台尚不支持双向绑定，请更新后台后重试。" />
      )}
      <ErrorNote message={authority.error || query.error || error} />
      {authority.error && (
        <button className="button secondary" onClick={authority.refresh}>
          重试读取后台状态
        </button>
      )}
      {(authority.loading || (ready && !baseline && !query.error)) && (
        <Loading />
      )}
      {!baseline && query.error && (
        <button
          className="button secondary"
          disabled={busy}
          onClick={() => void reload()}
        >
          重试读取绑定关系
        </button>
      )}
      {baseline && (
        <>
          <label className="binding-search">
            <Search size={16} />
            <input
              aria-label="搜索可绑定智能体"
              placeholder="搜索智能体名称或职责"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          <div className="binding-list">
            {rows
              .filter((a) =>
                (a.name + a.description)
                  .toLowerCase()
                  .includes(search.trim().toLowerCase()),
              )
              .map((a) => (
                <div className="binding-row" key={a.id}>
                  <label className="binding-choice">
                    <input
                      type="checkbox"
                      checked={draft[a.id] ?? a.bound}
                      disabled={busy}
                      onChange={(e) => {
                        pending.current = null;
                        setDraft({ ...draft, [a.id]: e.target.checked });
                        setActions({ ...actions, [a.id]: "" });
                      }}
                    />
                    <span>
                      <strong>{a.name}</strong>
                      <small>{a.description || "未填写职责"}</small>
                    </span>
                    <span className="quiet-tag">
                      {a.bound ? "已绑定" : "未绑定"}
                    </span>
                  </label>
                  {draft[a.id] && a.same_name_skills.length > 0 && (
                    <label className="binding-version-choice">
                      已绑定同名其他版本
                      <select
                        aria-label={a.name + "的同名版本处理"}
                        value={actions[a.id] || ""}
                        disabled={busy}
                        onChange={(e) => {
                          pending.current = null;
                          setActions({
                            ...actions,
                            [a.id]: e.target.value as "keep" | "replace",
                          });
                        }}
                      >
                        <option value="">请选择处理方式</option>
                        <option value="keep">同时保留已有版本</option>
                        <option value="replace">替换已绑定的同名版本</option>
                      </select>
                      <small>
                        已有包：
                        {a.same_name_skills
                          .map(
                            (s) =>
                              s.package_hash?.slice(0, 10) || s.id.slice(0, 8),
                          )
                          .join("、")}
                      </small>
                    </label>
                  )}
                  {draft[a.id] && a.missing_capabilities.length > 0 && (
                    <div className="binding-dependency">
                      <span>此智能体尚未开启方法所需的全部能力。</span>
                      <button
                        className="text-button"
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          if (changes.length) {
                            setError(
                              "请先保存或取消本次绑定修改，再打开智能体配置。",
                            );
                            return;
                          }
                          onClose();
                          window.dispatchEvent(
                            new CustomEvent("workbench-configure-agent", {
                              detail: { agentId: a.id },
                            }),
                          );
                        }}
                      >
                        配置能力 <ArrowUpRight size={12} />
                      </button>
                    </div>
                  )}
                </div>
              ))}
            {!rows.length && (
              <p className="quiet-empty">先创建一个智能体，再绑定此方法。</p>
            )}
            {!!rows.length &&
              !rows.some((a) =>
                (a.name + a.description)
                  .toLowerCase()
                  .includes(search.trim().toLowerCase()),
              ) && <p className="quiet-empty">没有匹配的智能体</p>}
          </div>
          <div className="binding-save-summary" aria-live="polite">
            新增绑定{" "}
            {
              changes.filter(
                (c) => c.bound && !rows.find((a) => a.id === c.agent_id)?.bound,
              ).length
            }{" "}
            个 · 解除绑定 {changes.filter((c) => !c.bound).length} 个
            {changes.some(
              (c) => c.bound && c.same_name_action === "replace",
            ) && (
              <>
                {" "}
                · 替换同名旧版本{" "}
                {
                  changes.filter(
                    (c) => c.bound && c.same_name_action === "replace",
                  ).length
                }{" "}
                个
              </>
            )}
          </div>
          {unresolved && (
            <p className="notice">请为同名其他版本选择保留或替换方式。</p>
          )}
          {error && (
            <button
              className="button secondary"
              disabled={busy}
              onClick={() => void reload()}
            >
              重新读取绑定关系
            </button>
          )}
        </>
      )}
      <div className="modal-actions">
        <button className="button secondary" disabled={busy} onClick={onClose}>
          取消
        </button>
        <button
          className="button primary"
          disabled={
            !ready || !baseline || !changes.length || unresolved || busy
          }
          onClick={() => void save()}
        >
          {busy ? "保存中…" : "保存绑定"}
        </button>
      </div>
    </Modal>
  );
}
