import { useState } from "react";
import { request } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Field } from "../components/ui";
import type { Profile } from "./types";

export function ProfileEditor({ skillId }: { skillId: string }) {
  const profile = useQuery<{ revision: number; origin: string; data: Profile }>(
    `/assurance/skills/${skillId}`,
  );
  return (
    <details className="work-profile">
      <summary>适用场景与方法选择</summary>
      <p className="muted">
        用途卡用于判断何时使用此 Skill；修改会生成独立版本。
      </p>
      <ErrorNote message={profile.error} />
      {profile.data && (
        <Edit
          key={`${skillId}-${profile.data.revision}`}
          skillId={skillId}
          initial={profile.data}
          onSaved={profile.refresh}
        />
      )}
    </details>
  );
}
function Edit({
  skillId,
  initial,
  onSaved,
}: {
  skillId: string;
  initial: { revision: number; data: Profile };
  onSaved: () => void;
}) {
  const [data, setData] = useState(initial.data);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const save = async () => {
    setBusy(true);
    setError(undefined);
    try {
      await request(`/assurance/skills/${skillId}`, {
        method: "PUT",
        body: JSON.stringify({ expected_revision: initial.revision, data }),
      });
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="work-form">
      {(
        Object.entries({
          purpose: "用途",
          use_when: "什么时候使用",
          avoid_when: "什么时候跳过",
          inputs: "需要哪些输入",
          output: "应交付什么",
          dependencies: "工具或能力依赖说明",
          verification: "如何检查方法是否用对",
        }) as [keyof Profile, string][]
      ).map(([key, label]) => (
        <Field label={label} key={key}>
          <textarea
            rows={2}
            maxLength={2000}
            value={data[key]}
            onChange={(e) => setData({ ...data, [key]: e.target.value })}
          />
        </Field>
      ))}
      <p className="muted">
        依赖说明不会授予联网、文件执行或其他权限。v{initial.revision} ·
        原始包指纹保持不变。
      </p>
      <ErrorNote message={error} />
      <button
        type="button"
        className="button secondary"
        disabled={busy}
        onClick={() => void save()}
      >
        {busy ? "保存中…" : "保存用途卡"}
      </button>
    </div>
  );
}
