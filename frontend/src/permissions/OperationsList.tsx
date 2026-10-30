import { useState } from "react";
import { DateText } from "../components/ui";
import { OperationDialog } from "./OperationDialog";
import { toolLabels, type Operation } from "./types";

const statuses: Record<string, string> = {
  pending: "等待确认",
  applied: "已执行",
  rejected: "已拒绝",
  denied: "未获授权或已失效",
  failed: "未执行",
};
export function OperationsList({
  operations,
  onChanged,
}: {
  operations: Operation[];
  onChanged: () => void;
}) {
  const [selected, setSelected] = useState<string>();
  return (
    <div className="access-operations">
      {operations.map((op) => (
        <div
          className={"access-operation state-" + op.status}
          key={op.id}
          data-testid="management-operation"
        >
          <div>
            <strong>{toolLabels[op.tool_name] || "平台操作"}</strong>
            <span>{statuses[op.status] || op.status}</span>
          </div>
          <p>
            {op.result.agents
              ?.map((a) => a.name + " v" + a.revision)
              .join("、") ||
              op.plan?.reason ||
              op.result.message ||
              op.agent_name}
          </p>
          <footer>
            <small>
              {op.agent_name} · <DateText value={op.created_at} />
            </small>
            <button
              className={
                op.status === "pending" ? "button primary" : "button ghost"
              }
              onClick={() => setSelected(op.id)}
            >
              {op.status === "pending" ? "查看并确认" : "查看详情"}
            </button>
          </footer>
        </div>
      ))}
      {selected && (
        <OperationDialog
          id={selected}
          onClose={() => setSelected(undefined)}
          onChanged={onChanged}
        />
      )}
    </div>
  );
}
