import { useState } from "react";
import { useQuery } from "../hooks";
import { post } from "../api";
import { Modal, Field, ErrorNote } from "../components/ui";
import {
  memoryKinds,
  memoryStatuses,
  type TaskMemory,
  type MemoryEntry,
} from "./memoryTypes";
import type { Message } from "./types";
export function AdoptMemory({
  id,
  message,
  onClose,
}: {
  id: string;
  message: Message;
  onClose: () => void;
}) {
  const query = useQuery<TaskMemory>("/conversations/" + id + "/memory");
  const [text, setText] = useState(
    message.content.length <= 8000 ? message.content : "",
  );
  const [kind, setKind] = useState<MemoryEntry["kind"]>(
    message.role === "user" ? "user_given" : "agent_opinion",
  );
  const [status, setStatus] = useState("unverified");
  const [scope, setScope] = useState("task");
  const [supersedes, setSupersedes] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const save = async () => {
    if (!query.data) return;
    setBusy(true);
    try {
      await post("/conversations/" + id + "/memory/entries/adopt", {
        expected_revision: query.data.revision,
        expected_epoch: query.data.epoch,
        message_id: message.id,
        text,
        kind,
        status,
        scope,
        supersedes: supersedes || null,
      });
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "采纳失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="采纳到任务记忆" onClose={onClose} wide>
      <p className="muted">
        来源：{message.author_name}
        。保留完整原文和来源关系；采纳不会自动验证主张。任务共享会让本任务后续成员读取这段内容。
      </p>
      <Field
        label="采纳原文"
        help="可选择完整段落，最多 8000 字符；必须与来源原文一致。"
      >
        <textarea
          rows={8}
          value={text}
          maxLength={8000}
          onChange={(e) => setText(e.target.value)}
        />
      </Field>
      <div className="form-grid">
        <Field label="类型">
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value as MemoryEntry["kind"])}
          >
            {Object.entries(memoryKinds)
              .filter(([k]) => k !== "calculation")
              .map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
          </select>
        </Field>
        <Field label="状态">
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            {Object.entries(memoryStatuses)
              .filter(([k]) => ["valid", "unverified", "disputed"].includes(k))
              .map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
          </select>
        </Field>
        <Field label="可见范围">
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="task">本任务共享</option>
            {message.step_id && <option value="branch">来源分支私有</option>}
          </select>
        </Field>
        <Field label="取代条目（可选）">
          <select
            value={supersedes}
            onChange={(e) => setSupersedes(e.target.value)}
          >
            <option value="">不取代</option>
            {query.data?.document.entries?.map((e) => (
              <option key={e.id} value={e.id}>
                {e.text.slice(0, 50)}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <ErrorNote message={error || query.error} />
      <div className="modal-actions">
        <button className="button secondary" onClick={onClose}>
          取消
        </button>
        <button
          className="button primary"
          disabled={busy || !text || !query.data}
          onClick={() => void save()}
        >
          采纳
        </button>
      </div>
    </Modal>
  );
}
