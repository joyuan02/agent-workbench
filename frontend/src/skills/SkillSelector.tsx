import { useState } from "react";
import type { Skill } from "../types";

export function SkillSelector({
  skills,
  value,
  onChange,
}: {
  skills: Skill[];
  value: string[];
  onChange: (ids: string[]) => void;
}) {
  const [search, setSearch] = useState("");
  const counts = new Map<string, number>();
  for (const s of skills) counts.set(s.name, (counts.get(s.name) || 0) + 1);
  return (
    <div className="field skill-selector">
      <div className="field-heading">
        <span>绑定 Skills</span>
        <small>已选 {value.length} 个</small>
      </div>
      <input
        aria-label="搜索 Skills"
        placeholder="搜索方法名称或用途"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      <div className="checkbox-list">
        {skills
          .filter((s) =>
            (s.name + s.description)
              .toLowerCase()
              .includes(search.trim().toLowerCase()),
          )
          .map((skill) => (
            <label key={skill.id}>
              <input
                type="checkbox"
                checked={value.includes(skill.id)}
                onChange={(e) =>
                  onChange(
                    e.target.checked
                      ? [...value, skill.id]
                      : value.filter((id) => id !== skill.id),
                  )
                }
              />
              <span>
                {skill.name}
                {(counts.get(skill.name) || 0) > 1 && (
                  <code>
                    {" "}
                    · 包{" "}
                    {skill.package_hash?.slice(0, 10) || skill.id.slice(0, 8)}
                  </code>
                )}
                <small>{skill.description}</small>
              </span>
            </label>
          ))}
        {!skills.length && (
          <small>可先创建角色，稍后在 Skill 库添加方法。</small>
        )}
        {!!skills.length &&
          !skills.some((s) =>
            (s.name + s.description)
              .toLowerCase()
              .includes(search.trim().toLowerCase()),
          ) && <small>没有匹配的方法</small>}
      </div>
      {Array.from(counts).some(
        ([name]) =>
          skills.filter((s) => s.name === name && value.includes(s.id)).length >
          1,
      ) && (
        <p className="notice">
          已选择同名的多个包，请按短包指纹确认需要保留的版本。
        </p>
      )}
    </div>
  );
}
