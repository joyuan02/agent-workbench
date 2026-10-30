export type Manifest = {
  policy: { mode: string };
  sources: {
    id: string;
    kind: string;
    name: string;
    hash?: string;
    access: string;
  }[];
  loaded: Record<string, string[]>;
};
export function InputManifest({
  manifest,
  unavailable = [],
}: {
  manifest?: Manifest;
  unavailable?: { id: string; reason: string }[];
}) {
  if (!manifest) return null;
  return (
    <details className="advanced">
      <summary>
        本步输入清单 ·{" "}
        {manifest.policy.mode === "strict"
          ? "严格独立"
          : manifest.policy.mode === "shared"
            ? "共享讨论"
            : "指定输入"}
      </summary>
      {Object.entries(manifest.loaded).map(([kind, ids]) => (
        <p key={kind}>
          {(
            {
              message_ids: "讨论消息",
              reference_ids: "选定引用",
              artifact_ids: "上游成果",
              memory_entry_ids: "任务记忆",
            } as Record<string, string>
          )[kind] ?? kind}
          ：{ids.length}
        </p>
      ))}
      {manifest.sources.map((s) => (
        <p key={s.id}>
          {s.name || s.id}{" "}
          <small>
            {s.kind} ·{" "}
            {s.access === "loaded"
              ? "已载入"
              : s.access === "read"
                ? "已按需读取"
                : "可按需读取"}{" "}
            · {s.hash?.slice(0, 12)}
          </small>
        </p>
      ))}
      {unavailable.map((c) => (
        <p key={c.id} className="muted">
          {c.id}：{c.reason}
        </p>
      ))}
    </details>
  );
}
