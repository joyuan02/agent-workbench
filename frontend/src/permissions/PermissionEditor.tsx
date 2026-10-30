import { useEffect, useRef, useState } from "react";
import type { Agent } from "../types";
import { useQuery } from "../hooks";
import { Empty, ErrorNote, Loading } from "../components/ui";
import { PolicyForm } from "./PolicyForm";
import type { Policy } from "./types";

function Editor({
  agent,
  agents,
  onSaved,
}: {
  agent: Agent;
  agents: Agent[];
  onSaved: () => void;
}) {
  const policy = useQuery<Policy>("/permissions/agents/" + agent.id);
  if (!policy.data)
    return (
      <>
        <ErrorNote message={policy.error} />
        <Loading />
      </>
    );
  return (
    <div className="access-editor">
      <h2>{agent.name}</h2>
      <PolicyForm policy={policy.data} agents={agents} onSaved={onSaved} />
    </div>
  );
}
export function PermissionEditor({
  agents,
  onSaved,
  focusAgentId,
}: {
  agents: Agent[];
  onSaved: () => void;
  focusAgentId?: string;
}) {
  const [selected, setSelected] = useState(agents[0]?.id ?? "");
  const [search, setSearch] = useState("");
  const focusedAgent = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (
      focusAgentId &&
      focusedAgent.current !== focusAgentId &&
      agents.some((agent) => agent.id === focusAgentId)
    ) {
      setSelected(focusAgentId);
      setSearch("");
      focusedAgent.current = focusAgentId;
    }
  }, [focusAgentId, agents]);
  const agent = agents.find((a) => a.id === selected);
  if (!agents.length)
    return <Empty title="还没有智能体">先创建角色，再为它设置权限。</Empty>;
  return (
    <div className="access-layout">
      <div className="access-subjects">
        <input
          type="search"
          aria-label="搜索智能体"
          placeholder="搜索智能体"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        {agents
          .filter((a) => a.name.toLowerCase().includes(search.toLowerCase()))
          .map((a) => (
            <button
              key={a.id}
              className={selected === a.id ? "active" : ""}
              onClick={() => setSelected(a.id)}
            >
              {a.name}
            </button>
          ))}
      </div>
      {agent && (
        <Editor
          key={agent.id}
          agent={agent}
          agents={agents}
          onSaved={onSaved}
        />
      )}
    </div>
  );
}
