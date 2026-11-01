import { BookOpen, Fingerprint, Pencil, Trash2, Users } from "lucide-react";
import type { Skill } from "../types";
import { DateText } from "../components/ui";
import { useItemActions } from "../components/ItemActions";

export function SkillCard({
  skill,
  sameNameCount = 1,
  onOpen,
  onRename,
  onDelete,
  onBind,
}: {
  skill: Skill;
  sameNameCount?: number;
  onOpen: () => void;
  onRename: () => void;
  onDelete: () => void;
  onBind: () => void;
}) {
  const actions = useItemActions(skill.name, [
    { label: "查看内容", icon: <BookOpen size={15} />, onSelect: onOpen },
    { label: "重命名", icon: <Pencil size={15} />, onSelect: onRename },
    {
      label: "删除",
      icon: <Trash2 size={15} />,
      danger: true,
      onSelect: onDelete,
    },
  ]);
  return (
    <article
      className="skill-card"
      data-skill-id={skill.id}
      onContextMenu={actions.onContextMenu}
      onClick={onOpen}
    >
      <button
        className="skill-card-open"
        aria-label={"查看 " + skill.name}
        type="button"
      >
        <div className="skill-card-heading">
          <span className="agent-icon color-1">
            <BookOpen size={23} />
          </span>
          <span className="quiet-tag">
            {skill.files.length ? skill.files.length + " 个文件" : "方法指令"}
          </span>
        </div>
        <h3>{skill.name}</h3>
        {sameNameCount > 1 && (
          <span className="quiet-tag">
            同名 {sameNameCount} 项 · 查看包指纹与来源
          </span>
        )}
        <p>{skill.description}</p>
        <footer>
          {sameNameCount > 1 ? (
            <span
              title={
                skill.package_hash
                  ? "完整包指纹：" + skill.package_hash
                  : "正文指纹：" + skill.content_hash
              }
            >
              <Fingerprint size={13} />
              {skill.package_hash
                ? "包 " + skill.package_hash.slice(0, 10)
                : "正文 " + skill.content_hash.slice(0, 10)}
            </span>
          ) : (
            <span>
              {skill.source.kind === "github"
                ? "GitHub"
                : skill.files.length
                  ? "文件包"
                  : "自定义方法"}
            </span>
          )}
          <DateText value={skill.created_at} />
        </footer>
      </button>
      <button
        className="skill-binding-button"
        aria-label={"绑定智能体：" + skill.name}
        onClick={(e) => {
          e.stopPropagation();
          onBind();
        }}
      >
        <Users size={15} />
        {skill.binding_count
          ? `管理绑定 · ${skill.binding_count} 个智能体`
          : "绑定智能体"}
      </button>
      {actions.button}
      {actions.popup}
    </article>
  );
}
