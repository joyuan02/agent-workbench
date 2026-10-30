import { MessageSquare, Pencil, Trash2 } from "lucide-react";
import type { Agent, Channel } from "../types";
import { useItemActions } from "./ItemActions";

export function AgentRow({
  agent,
  channels,
  onEdit,
  onPrivate,
  onDelete,
}: {
  agent: Agent;
  channels: Channel[];
  onEdit: () => void;
  onPrivate: () => void;
  onDelete: () => void;
}) {
  const actions = useItemActions(agent.name, [
    { label: "编辑", icon: <Pencil size={15} />, onSelect: onEdit },
    { label: "私聊", icon: <MessageSquare size={15} />, onSelect: onPrivate },
    {
      label: "删除",
      icon: <Trash2 size={15} />,
      danger: true,
      onSelect: onDelete,
    },
  ]);
  return (
    <article className="role-row" onContextMenu={actions.onContextMenu}>
      <span className="role-avatar">{agent.name.slice(0, 1)}</span>
      <button className="role-info" onClick={onEdit}>
        <strong>
          {agent.name}
          <small>v{agent.revision}</small>
        </strong>
        <p>{agent.description || agent.config.instructions.slice(0, 100)}</p>
        <span>
          {agent.config.model.provider === "demo"
            ? "演示模型"
            : agent.config.model.model ||
              channels.find((c) => c.id === agent.config.model.channel_id)
                ?.config.default_model ||
              "模型 API"}{" "}
          · {agent.config.skill_version_ids.length} Skills
        </span>
      </button>
      <button className="button ghost" onClick={onPrivate}>
        <MessageSquare size={15} />
        私聊
      </button>
      <button className="button secondary" onClick={onEdit}>
        编辑
      </button>
      {actions.button}
      {actions.popup}
    </article>
  );
}
