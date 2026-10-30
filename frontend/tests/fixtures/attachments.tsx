import { useState } from "react";
import { createRoot } from "react-dom/client";
import { Composer } from "../../src/conversations/Composer";
import type { ConversationDetail } from "../../src/conversations/types";
import type { Agent } from "../../src/types";
import "../../src/styles.css";

const first = "11111111-1111-4111-8111-111111111111";
const second = "22222222-2222-4222-8222-222222222222";
const agent: Agent = {
  id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  name: "附件测试角色",
  description: "",
  revision: 1,
  version_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  created_at: 0,
  config: {
    instructions: "使用明确输入",
    sop: [],
    skill_version_ids: [],
    model: {
      provider: "demo",
      model: "demo",
      temperature: 0,
      max_output_tokens: 1000,
    },
  },
};

function conversation(id: string): ConversationDetail {
  return {
    id,
    kind: "private",
    issue_id: null,
    title: id === first ? "会话 A" : "会话 B",
    task_code: null,
    deleted_at: null,
    description: "",
    parent_issue_id: null,
    revision: 1,
    archived: false,
    stage: "prepare",
    active_task_execution_id: null,
    owner_agent_id: null,
    description_mentions: [],
    run_settings: { max_calls: 12 },
    call_budget: null,
    execution_status: null,
    execution_error: null,
    created_at: 0,
    members: [
      {
        id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        alias: agent.name,
        agent_name: agent.name,
        agent_id: agent.id,
        agent_version_id: agent.version_id,
        version: 1,
        instructions: "",
        instruction_mentions: [],
        channel_id: null,
        active: true,
        model: agent.config.model,
      },
    ],
    stream_drafts: [],
    messages: [],
    has_more: false,
    executions: [],
    materials: [],
    legacy_workflow_ids: [],
    participants: [],
    task_progress: { delivered: 0, total: 0 },
  };
}

function Fixture() {
  const [id, setId] = useState(first);
  const [sent, setSent] = useState(0);
  const legacy = new URLSearchParams(location.search).has("legacy");
  return (
    <main style={{ maxWidth: 900, margin: "20px auto", padding: 16 }}>
      <h1>附件组件回归</h1>
      <p aria-label="当前会话">{id === first ? "会话 A" : "会话 B"}</p>
      <button
        onClick={() => setId((value) => (value === first ? second : first))}
      >
        切换会话
      </button>
      <span aria-label="已发送数量">{sent}</span>
      <Composer
        conversation={conversation(id)}
        agents={[agent]}
        quote={
          legacy
            ? {
                id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
                kind: "material",
                name: "旧文本材料",
              }
            : undefined
        }
        onQuoteUsed={() => undefined}
        onInitialUsed={() => undefined}
        onSent={() => setSent((value) => value + 1)}
      />
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<Fixture />);
