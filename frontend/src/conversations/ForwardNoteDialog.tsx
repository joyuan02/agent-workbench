import { useRef, useState, type FormEvent } from "react";
import { post } from "../api";
import { ErrorNote, Field, Modal } from "../components/ui";
import type { Agent } from "../types";
import type { ConversationDetail, Message } from "./types";
export function ForwardNoteDialog({
  task,
  message,
  agents,
  initialAgent,
  onClose,
  onSent,
}: {
  task: ConversationDetail;
  message: Message;
  agents: Agent[];
  initialAgent?: string;
  onClose: () => void;
  onSent: () => void;
}) {
  const selectableAgents =
    task.kind === "private"
      ? agents.filter((a) => task.members.some((m) => m.agent_id === a.id))
      : agents;
  const [agentId, setAgent] = useState(
      initialAgent ?? selectableAgents[0]?.id ?? "",
    ),
    [stepId, setStep] = useState("");
  const [body, setBody] = useState(() => {
    const selection = window.getSelection()?.toString().trim();
    return (
      selection && message.content.includes(selection)
        ? selection
        : message.content
    ).slice(0, 8000);
  });
  const [busy, setBusy] = useState(false),
    [error, setError] = useState<string>();
  const key = useRef(crypto.randomUUID());
  const pending = task.executions
    .filter(
      (e) =>
        ["queued", "running", "paused", "pause_requested"].includes(e.status) &&
        !e.superseded_by,
    )
    .flatMap((e) => e.steps)
    .filter(
      (s) =>
        s.id &&
        s.status === "pending" &&
        !s.attempt_count &&
        (s.agent_id ??
          task.members.find((m) => m.id === s.member_id)?.agent_id) === agentId,
    );
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      await post(
        "/conversations/" + task.id + "/notes",
        {
          source_message_id: message.id,
          source_hash: message.source_hash,
          target_agent_id: agentId,
          target_step_id: stepId || null,
          body,
        },
        { "Idempotency-Key": key.current },
      );
      onSent();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "转交失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="转交意见" onClose={onClose}>
      <form onSubmit={submit}>
        <p className="muted">
          来源：{message.author_name}
          {message.delivery ? " · v" + message.delivery.version : ""}
          。仅将以下文字加入目标的一次输入，不会新建执行，也不会改变正在运行的上下文。
        </p>
        <Field label="接收智能体">
          <select
            required
            value={agentId}
            onChange={(e) => {
              setAgent(e.target.value);
              setStep("");
              key.current = crypto.randomUUID();
            }}
          >
            {selectableAgents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="投递时机">
          <select
            value={stepId}
            onChange={(e) => {
              setStep(e.target.value);
              key.current = crypto.randomUUID();
            }}
          >
            <option value="">该智能体在本任务的下次新执行</option>
            {pending.map((s) => (
              <option key={s.id} value={s.id}>
                已排定、尚未启动：{s.name} · {s.key}
              </option>
            ))}
          </select>
        </Field>
        <Field label="转交内容">
          <textarea
            required
            rows={8}
            maxLength={8000}
            value={body}
            onChange={(e) => {
              setBody(e.target.value);
              key.current = crypto.randomUUID();
            }}
          />
        </Field>
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button type="button" className="button secondary" onClick={onClose}>
            取消
          </button>
          <button className="button primary" disabled={busy || !body.trim()}>
            确认转交
          </button>
        </div>
      </form>
    </Modal>
  );
}
