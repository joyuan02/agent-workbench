import type { TaskLocation } from "../conversations/types";
import { useCallback, useEffect, useState } from "react";
import { Plus } from "lucide-react";
import type { Agent, Channel } from "../types";
import { useQuery } from "../hooks";
import { Empty, ErrorNote } from "../components/ui";
import { AgentEditor } from "../components/AgentEditor";
import { AgentRow } from "../components/AgentRow";
import { CatalogDeleteDialog } from "../components/CatalogDeleteDialog";

export function AgentsPage({
  agents,
  onRefresh,
  liveReady,
  onPrivate,
  onOpenTask,
  onOpenRun,
  configureAgentId,
  onConfigured,
}: {
  agents: Agent[];
  onRefresh: () => void;
  liveReady: boolean;
  onPrivate: (agent: Agent) => void;
  onOpenTask: (location: TaskLocation) => void;
  onOpenRun: (id: string) => void;
  configureAgentId?: string | null;
  onConfigured?: () => void;
}) {
  const [editing, setEditing] = useState<Agent | "new" | null>(null);
  const [deleting, setDeleting] = useState<Agent | null>(null);
  const close = useCallback(() => setEditing(null), []);
  const channels = useQuery<Channel[]>("/channels");
  useEffect(() => {
    const target = agents.find((a) => a.id === configureAgentId);
    if (target) {
      setEditing(target);
      onConfigured?.();
    }
  }, [agents, configureAgentId, onConfigured]);
  return (
    <>
      <div className="page-heading">
        <h1>智能体</h1>
        <button className="button primary" onClick={() => setEditing("new")}>
          <Plus size={16} />
          创建智能体
        </button>
      </div>
      <ErrorNote message={channels.error} />
      <div className="role-list">
        {agents.map((agent) => (
          <AgentRow
            key={agent.id}
            agent={agent}
            channels={channels.data ?? []}
            onEdit={() => setEditing(agent)}
            onPrivate={() => onPrivate(agent)}
            onDelete={() => setDeleting(agent)}
          />
        ))}
      </div>
      {!agents.length && (
        <Empty title="还没有智能体">
          创建角色后，可以加入工作区或开始私聊。
        </Empty>
      )}
      {deleting && (
        <CatalogDeleteDialog
          kind="agents"
          id={deleting.id}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            onRefresh();
          }}
        />
      )}
      {editing && (
        <AgentEditor
          agent={editing === "new" ? undefined : editing}
          liveReady={liveReady}
          onOpenTask={onOpenTask}
          onOpenRun={onOpenRun}
          onClose={close}
          onSaved={() => {
            onRefresh();
            close();
          }}
        />
      )}
    </>
  );
}
