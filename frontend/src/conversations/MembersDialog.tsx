import { MentionEditor } from "./MentionEditor";
import { useState } from "react";
import { patch, post, request } from "../api";
import { useQuery } from "../hooks";
import type { Agent, Channel } from "../types";
import { ErrorNote, Field, Modal } from "../components/ui";
import type { Conversation, Member, Mention } from "./types";

export function MembersDialog({
  conversation,
  agents,
  onClose,
  onChanged,
}: {
  conversation: Conversation;
  agents: Agent[];
  onClose: () => void;
  onChanged: () => void | Promise<void>;
}) {
  const channels = useQuery<Channel[]>("/channels");
  const [editing, setEditing] = useState<Member>();
  const [version, setVersion] = useState(agents[0]?.version_id ?? "");
  const [alias, setAlias] = useState("");
  const [instructions, setInstructions] = useState("");
  const [mentions, setMentions] = useState<Mention[]>([]);
  const [channel, setChannel] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const start = (member?: Member) => {
    setEditing(member);
    setVersion(member?.agent_version_id ?? agents[0]?.version_id ?? "");
    setAlias(member?.alias ?? "");
    setInstructions(member?.instructions ?? "");
    setMentions(member?.instruction_mentions ?? []);
    setChannel(member?.channel_id ?? "");
  };
  const save = async (active = true) => {
    setBusy(true);
    setError(undefined);
    try {
      const value = {
        agent_version_id: version,
        alias,
        instructions,
        instruction_mentions: mentions,
        channel_id: channel || null,
      };
      if (editing) {
        const current = await request<Conversation>(
          "/conversations/" + conversation.id,
        );
        const latest = current.members.find((m) => m.id === editing.id);
        const identity = (member: Member) =>
          JSON.stringify([
            member.agent_version_id,
            member.alias,
            member.instructions,
            member.instruction_mentions,
            member.channel_id,
            member.active,
          ]);
        if (!latest || identity(latest) !== identity(editing))
          throw new Error(
            "此成员已在其他位置修改，本次编辑已保留。请重新打开成员设置后核对。",
          );
        await patch(
          "/conversations/" + conversation.id + "/members/" + editing.id,
          { ...value, active, expected_revision: current.revision },
        );
      } else
        await post("/conversations/" + conversation.id + "/members", value);
      await onChanged();
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="成员" onClose={onClose}>
      <div className="member-roster">
        {conversation.members.map((m) => (
          <button
            key={m.id}
            className={editing?.id === m.id ? "selected" : ""}
            onClick={() => start(m)}
          >
            <strong>{m.alias}</strong>
            <small>
              {m.agent_name} · v{m.version}
            </small>
            <span>编辑</span>
          </button>
        ))}
      </div>
      {conversation.kind === "workspace" && (
        <button className="button ghost" onClick={() => start()}>
          ＋ 添加成员
        </button>
      )}
      {(conversation.kind === "workspace" || editing) && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <Field
            label="智能体版本"
            help="自动跟随智能体库最新发布版本；已提交任务保留提交时的配置。"
          >
            <select
              value={version}
              onChange={(e) => setVersion(e.target.value)}
              required
            >
              {editing && !agents.some((a) => a.version_id === version) && (
                <option value={version}>
                  {editing.agent_name} · v{editing.version}
                </option>
              )}
              {agents.map((a) => (
                <option key={a.id} value={a.version_id}>
                  {a.name} · v{a.revision}
                </option>
              ))}
            </select>
          </Field>
          <Field label="成员别名">
            <input
              value={alias}
              maxLength={100}
              onChange={(e) => setAlias(e.target.value)}
              placeholder="默认使用智能体名称，用于 @"
            />
          </Field>
          <Field label="本次职责">
            <MentionEditor
              agents={agents}
              members={conversation.members}
              mentions={mentions}
              rows={3}
              maxLength={10000}
              value={instructions}
              onChange={(value, refs) => {
                setInstructions(value);
                setMentions(refs);
              }}
              placeholder="仅对当前会话生效"
            />
          </Field>
          <Field label="运行时">
            <select
              value={channel}
              onChange={(e) => setChannel(e.target.value)}
            >
              <option value="">沿用智能体配置</option>
              {channels.data
                ?.filter((c) => c.enabled)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} · {c.config.default_model}
                  </option>
                ))}
            </select>
          </Field>
          <ErrorNote message={error || channels.error} />
          <div className="modal-actions">
            {editing && conversation.kind === "workspace" && (
              <button
                type="button"
                className="button ghost"
                disabled={busy}
                onClick={() => void save(false)}
              >
                移除成员
              </button>
            )}
            <button className="button primary" disabled={busy || !version}>
              {busy ? "保存中…" : "保存成员"}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
