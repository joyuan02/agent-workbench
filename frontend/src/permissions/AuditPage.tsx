import type { Agent } from "../types";
import { useQuery } from "../hooks";
import { DateText, Empty, ErrorNote } from "../components/ui";
import { useState } from "react";
import { OperationDialog } from "./OperationDialog";

type Entry = {
  id: string;
  actor_type: string;
  actor_id: string | null;
  action: string;
  summary: string;
  details: {
    operation_id?: string;
    agent_id?: string;
    status?: string;
    before_revision?: number;
    after_revision?: number;
  };
  created_at: number;
};
export function AuditPage({ agents }: { agents: Agent[] }) {
  const audit = useQuery<Entry[]>("/permissions/audit", 3000);
  const [selected, setSelected] = useState<string>();
  return (
    <>
      <ErrorNote message={audit.error} />
      <div className="access-audit">
        {audit.data?.map((entry) => (
          <article key={entry.id}>
            <div>
              <strong>{entry.summary}</strong>
              <time>
                <DateText value={entry.created_at} />
              </time>
            </div>
            <p>
              {entry.actor_type === "owner"
                ? "我"
                : agents.find((a) => a.id === entry.actor_id)?.name || "智能体"}
              {entry.details.agent_id
                ? " · " +
                  (agents.find((a) => a.id === entry.details.agent_id)?.name ||
                    "指定角色")
                : ""}
              {entry.details.after_revision
                ? " · v" +
                  entry.details.before_revision +
                  " → v" +
                  entry.details.after_revision
                : ""}
            </p>
            {entry.details.operation_id && (
              <button
                className="button ghost"
                onClick={() => setSelected(entry.details.operation_id)}
              >
                查看操作
              </button>
            )}
          </article>
        ))}
      </div>
      {audit.data?.length === 0 && <Empty title="暂无操作记录" />}
      {selected && (
        <OperationDialog
          id={selected}
          onClose={() => setSelected(undefined)}
          onChanged={audit.refresh}
        />
      )}
    </>
  );
}
