import { useRef, useState } from "react";
import { post } from "../api";
import { ErrorNote, Field } from "../components/ui";
import type { WorkSummary } from "./types";

export function FinalizeRevision({
  conversationId,
  data,
  onChanged,
}: {
  conversationId: string;
  data: WorkSummary;
  onChanged: () => void;
}) {
  const [artifact, setArtifact] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const keys = useRef<Record<string, string>>({});
  if (!data.revision_choices?.length) return null;
  const start = async () => {
    setBusy(true);
    setError(undefined);
    try {
      keys.current[artifact] ??= crypto.randomUUID();
      await post(
        `/assurance/conversations/${conversationId}/finalize-revision`,
        { artifact_id: artifact, expected_revision: data.notebook.revision },
        { "Idempotency-Key": keys.current[artifact] },
      );
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "整理失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <details className="work-entry">
      <summary>将修订稿整理为父任务新成果</summary>
      <p className="muted">
        重新核对原始要求、指定修订与复核问题，形成父任务自己的成果版本；完成后由你验收。此操作调用模型，并保留全部历史。
      </p>
      <Field label="选择修订成果">
        <select value={artifact} onChange={(e) => setArtifact(e.target.value)}>
          <option value="">请选择</option>
          {data.revision_choices.map((c) => (
            <option value={c.id} key={c.id}>
              {c.label}
            </option>
          ))}
        </select>
      </Field>
      <ErrorNote message={error} />
      <button
        className="button secondary"
        disabled={busy || !artifact}
        onClick={() => void start()}
      >
        {busy ? "准备整理…" : "整理为父任务新成果（调用模型）"}
      </button>
    </details>
  );
}
