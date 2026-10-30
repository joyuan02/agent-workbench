import { useQuery } from "../hooks";
import { Field, ErrorNote } from "../components/ui";
import type { Channel, Skill } from "../types";
import { CapabilitySelector } from "./CapabilitySelector";
import type { ExecutionOptions } from "./types";

export function ExecutionOptionsEditor({
  value,
  onChange,
}: {
  value: ExecutionOptions;
  onChange: (v: ExecutionOptions) => void;
}) {
  const channels = useQuery<Channel[]>("/channels");
  const skills = useQuery<Skill[]>("/skills");
  const update = (next: Partial<ExecutionOptions>) =>
    onChange({ ...value, ...next });
  return (
    <details className="advanced execution-options">
      <summary>本任务的运行配置</summary>
      <ErrorNote message={channels.error || skills.error} />
      <Field label="模型通道">
        <select
          value={value.channel_id ?? ""}
          onChange={(e) =>
            update({ channel_id: e.target.value || null, model: null })
          }
        >
          <option value="">沿用各智能体的选择</option>
          {channels.data?.map((c) => (
            <option key={c.id} value={c.id} disabled={!c.enabled}>
              {c.name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="模型名称（可选）">
        <input
          value={value.model ?? ""}
          maxLength={150}
          onChange={(e) => update({ model: e.target.value || null })}
        />
      </Field>
      <Field label="输出 Token 目标（可选）">
        <input
          type="number"
          min={100}
          max={1048576}
          value={value.max_output_tokens ?? ""}
          onChange={(e) =>
            update({
              max_output_tokens: e.target.value ? Number(e.target.value) : null,
            })
          }
        />
      </Field>
      <label className="check-row">
        <input
          type="checkbox"
          checked={value.capability_ids != null}
          onChange={(e) =>
            update({ capability_ids: e.target.checked ? [] : null })
          }
        />
        限定本任务使用的功能
      </label>
      {value.capability_ids != null && (
        <CapabilitySelector
          value={value.capability_ids}
          onChange={(capability_ids) => update({ capability_ids })}
        />
      )}
      <small className="muted">
        只能选择各智能体已启用功能的子集，不会增加权限；开始执行时固定配置与版本。
      </small>
      {skills.data && skills.data.length > 0 && (
        <details>
          <summary>临时使用或排除 Skill</summary>
          {skills.data.map((skill) => (
            <div className="skill-override" key={skill.id}>
              <span>{skill.name}</span>
              <select
                aria-label={skill.name + "任务用法"}
                value={
                  value.exclude_skill_ids?.includes(skill.id)
                    ? "exclude"
                    : value.add_skill_ids?.includes(skill.id)
                      ? "add"
                      : "inherit"
                }
                onChange={(e) =>
                  update({
                    add_skill_ids: [
                      ...(value.add_skill_ids ?? []).filter(
                        (id) => id !== skill.id,
                      ),
                      ...(e.target.value === "add" ? [skill.id] : []),
                    ],
                    exclude_skill_ids: [
                      ...(value.exclude_skill_ids ?? []).filter(
                        (id) => id !== skill.id,
                      ),
                      ...(e.target.value === "exclude" ? [skill.id] : []),
                    ],
                  })
                }
              >
                <option value="inherit">沿用</option>
                <option value="add">本任务使用</option>
                <option value="exclude">本任务排除</option>
              </select>
            </div>
          ))}
        </details>
      )}
    </details>
  );
}
