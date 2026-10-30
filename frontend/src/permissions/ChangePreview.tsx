import { useQuery } from "../hooks";
import type { Channel, Skill } from "../types";
import type { Change } from "./types";
import type { AgentCreateValue } from "./values";

const fields = [
  "name",
  "description",
  "instructions",
  "sop",
  "skill_version_ids",
  "model",
] as const;
const labels = {
  name: "名称",
  description: "用途",
  instructions: "角色指令",
  sop: "SOP",
  skill_version_ids: "绑定 Skills",
  model: "模型与运行时",
};
function value(
  config: AgentCreateValue | null,
  key: (typeof fields)[number],
  skills: Skill[],
  channels: Channel[],
) {
  if (!config) return "（新建）";
  if (key === "name" || key === "description") return config[key] || "（空）";
  if (key === "sop") return config.config.sop.join("\n") || "（空）";
  if (key === "skill_version_ids")
    return (
      config.config.skill_version_ids
        .map((id) => skills.find((s) => s.id === id)?.name || id)
        .join("\n") || "（无）"
    );
  if (key === "model") {
    const model = config.config.model;
    return (
      (model.provider === "demo"
        ? "演示模型"
        : model.provider === "configured"
          ? "环境变量模型"
          : channels.find((c) => c.id === model.channel_id)?.name ||
            "指定模型通道") +
      "\n模型：" +
      (model.model || "沿用通道默认") +
      "\n输出额度：" +
      model.max_output_tokens +
      "\nTemperature：" +
      model.temperature
    );
  }
  return config.config.instructions;
}
export function ChangePreview({ change }: { change: Change }) {
  const skills = useQuery<Skill[]>("/skills");
  const channels = useQuery<Channel[]>("/channels");
  return (
    <article className="access-change">
      <h3>
        {change.after.name} ·{" "}
        {change.kind === "create"
          ? "新建"
          : "v" + change.base_revision + " → v" + (change.base_revision! + 1)}
      </h3>
      <p className="muted">
        {change.kind === "create"
          ? "创建后不自动启动任务，也不继承创建者的管理权限。"
          : "影响 " +
            change.impact.workspaces +
            " 个工作区、" +
            change.impact.private_sessions +
            " 段私聊的后续任务；成员别名、本次职责和单独指定的运行时保持原设置。"}
      </p>
      {fields.map((key) => {
        const before = value(
          change.before,
          key,
          skills.data ?? [],
          channels.data ?? [],
        );
        const after = value(
          change.after,
          key,
          skills.data ?? [],
          channels.data ?? [],
        );
        if (change.before && before === after) return null;
        return (
          <details key={key} open={key === "name" || key === "description"}>
            <summary>{labels[key]}</summary>
            <div className="access-diff">
              {change.before && (
                <div>
                  <small>修改前</small>
                  <pre>{before}</pre>
                </div>
              )}
              <div>
                <small>{change.before ? "修改后" : "配置内容"}</small>
                <pre>{after}</pre>
              </div>
            </div>
          </details>
        );
      })}
    </article>
  );
}
