import type { ChangePlan } from "./types";

const changeLabels: Record<ChangePlan["nodes"][number]["status"], string> = {
  rerun: "需要复审",
  unchanged: "未发现变化",
  needs_confirmation: "待确认影响",
};

export function WorkflowChangePlan({
  plan,
  titles,
}: {
  plan: ChangePlan;
  titles: Map<string, string>;
}) {
  const counts = plan.nodes.reduce(
    (summary, node) => ({
      ...summary,
      [node.status]: summary[node.status] + 1,
    }),
    { rerun: 0, unchanged: 0, needs_confirmation: 0 },
  );
  const affectedOnly = plan.execution_mode === "affected_only";
  const reuseCount = plan.nodes.filter(
    (node) => node.execution === "reuse",
  ).length;
  return (
    <section
      className="workflow-change-plan workflow-stack"
      aria-label="变更影响"
    >
      <div>
        <h3>变更影响</h3>
        <p className="muted">
          {affectedOnly
            ? `本轮安排 ${plan.nodes.length - reuseCount} 个步骤重新执行或提交，${reuseCount} 个步骤沿用既有成果。人工确认仍在本轮进行。`
            : "本轮会运行全部当前步骤。下列分类用来核对影响范围。"}
        </p>
      </div>
      <ul className="workflow-change-counts">
        {Object.entries(changeLabels).map(([status, label]) => (
          <li key={status} className="quiet-tag">
            {label} {counts[status as keyof typeof counts]}
          </li>
        ))}
      </ul>
      <ul className="workflow-change-list">
        {plan.nodes.map((node) => (
          <li key={node.key}>
            <div className="workflow-actions">
              <strong>{titles.get(node.key) ?? node.key}</strong>
              <span className="workflow-status">
                {changeLabels[node.status]}
              </span>
              {affectedOnly && (
                <span
                  className={
                    node.execution === "reuse"
                      ? "quiet-tag success"
                      : "quiet-tag"
                  }
                >
                  {node.execution === "reuse" ? "沿用既有成果" : "本轮重新处理"}
                </span>
              )}
            </div>
            {!!node.reasons.length && (
              <ul>
                {node.reasons.map((reason, index) => (
                  <li key={`${reason.code}-${index}`}>
                    {reason.message}
                    {reason.input_key ? ` · ${reason.input_key}` : ""}
                    {reason.upstream_node_key
                      ? ` · ${titles.get(reason.upstream_node_key) ?? reason.upstream_node_key}`
                      : ""}
                  </li>
                ))}
              </ul>
            )}
            {affectedOnly && node.reuse_reason && (
              <p className="muted workflow-reuse-reason">
                {node.reuse_reason.message}
              </p>
            )}
          </li>
        ))}
      </ul>
      {!!plan.removed_node_keys.length && (
        <p className="muted">
          已移除步骤{" "}
          {plan.removed_node_keys
            .map((key) => titles.get(key) ?? key)
            .join("、")}
        </p>
      )}
    </section>
  );
}
