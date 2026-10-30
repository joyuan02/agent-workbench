import { Trash2 } from "lucide-react";
import { useItemActions } from "../components/ItemActions";
import type { Conversation } from "./types";
export function TaskListItem({
  task,
  selected,
  onOpen,
  onDelete,
}: {
  task: Conversation;
  selected: boolean;
  onOpen: () => void;
  onDelete: () => void;
}) {
  const actions = useItemActions(task.title, [
    { label: "打开", onSelect: onOpen },
    ...(task.kind === "workspace" && !task.deleted_at
      ? [
          {
            label: "删除任务",
            onSelect: onDelete,
            danger: true,
            icon: <Trash2 size={14} />,
          },
        ]
      : []),
  ]);
  return (
    <article
      className={"conversation-list-row" + (selected ? " selected" : "")}
      onContextMenu={actions.onContextMenu}
    >
      <button className="conversation-list-open" onClick={onOpen}>
        <strong>
          {task.parent_issue_id && <span className="child-marker">↳ </span>}
          {task.title}
        </strong>
        <small>
          {task.task_code ? (
            <code>{task.task_code}</code>
          ) : (
            task.members.map((member) => member.alias).join("、") ||
            "未添加成员"
          )}
        </small>
      </button>
      {task.kind === "workspace" && actions.button}
      {actions.popup}
    </article>
  );
}
