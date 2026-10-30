import { AdoptMemory } from "./AdoptMemory";
import { useState } from "react";
import type { Agent } from "../types";
import type { ConversationDetail, Message } from "./types";
import type { ReviewNote } from "./deliveryTypes";
import { MessageContent } from "./MessageContent";
import { ForwardNoteDialog } from "./ForwardNoteDialog";
import { DeliveryDialog } from "./DeliveryDialog";
import { NoteReceipts } from "./NoteReceipts";
import { MessageAttachments } from "../attachments/MessageAttachments";
import {
  parseCitations,
  citationLabel,
  ReadingDialog,
  CitationDialog,
  type Citation,
} from "../attachments/ReadingEvidence";
export function MessageBody({
  task,
  message,
  agents,
  notes,
  onChanged,
}: {
  task: ConversationDetail;
  message: Message;
  agents: Agent[];
  notes: ReviewNote[];
  onChanged: () => void;
}) {
  const [adopt, setAdopt] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [reading, setReading] = useState(false),
    [citation, setCitation] = useState<Citation>();
  const citations = parseCitations(message.attachment_citations);
  const rendered =
    message.content.length > 32000 && !expanded
      ? message.content.slice(0, 32000)
      : message.content;
  const [forward, setForward] = useState<{ agent?: string }>(),
    [delivery, setDelivery] = useState(false);
  const candidates = [
    ...agents.map((a) => ({ id: a.id, name: a.name })),
    ...task.members.map((m) => ({ id: m.agent_id, name: m.alias })),
  ];
  const targets = candidates.filter(
    (t, i) =>
      candidates.findIndex((v) => v.id === t.id && v.name === t.name) === i &&
      !candidates.some((v) => v.name === t.name && v.id !== t.id),
  );
  const d = message.delivery;
  return (
    <>
      {d && (
        <small className="delivery-label">
          v{d.version} ·{" "}
          {d.is_current
            ? d.receipt_only
              ? "缺少正式正文"
              : "正式正文"
            : "历史版本"}
          {d.stale_inputs.length ? " · 上游已更新，待复核" : ""}
        </small>
      )}
      {d?.receipt_only && !d.is_current ? (
        <details>
          <summary>历史交接确认</summary>
          <MessageContent
            citations={citations}
            onCitation={setCitation}
            content={rendered}
            targets={targets}
            onMention={(agent) => !task.deleted_at && setForward({ agent })}
          />
        </details>
      ) : (
        <MessageContent
          citations={citations}
          onCitation={setCitation}
          content={rendered}
          targets={targets}
          onMention={(agent) => !task.deleted_at && setForward({ agent })}
        />
      )}
      {message.content.length > 32000 && !expanded && (
        <p className="muted">
          当前显示前 32000 字符。
          <button className="button ghost" onClick={() => setExpanded(true)}>
            展开完整正文
          </button>
        </p>
      )}
      <MessageAttachments
        value={message.attachment_refs}
        readingAvailable={message.has_attachment_evidence}
      />
      {citations.length > 0 && (
        <details className="message-citation-sources">
          <summary>引用来源 · {citations.length}</summary>
          {citations.map((c) => (
            <button
              className="button ghost"
              key={c.id}
              onClick={() => setCitation(c)}
            >
              {citationLabel(c)}
            </button>
          ))}
        </details>
      )}
      {message.has_attachment_evidence && (
        <button
          className="button ghost reading-open"
          onClick={() => setReading(true)}
        >
          资料阅读记录
        </button>
      )}
      {reading && (
        <ReadingDialog
          key={message.id}
          messageId={message.id}
          onClose={() => setReading(false)}
        />
      )}
      {citation && (
        <CitationDialog
          key={message.id + ":" + citation.id}
          messageId={message.id}
          citation={citation}
          onClose={() => setCitation(undefined)}
        />
      )}
      <div className="delivery-actions">
        {task.kind === "workspace" && !task.deleted_at && (
          <button onClick={() => setAdopt(true)}>采纳到记忆</button>
        )}
        {message.step_id && (
          <button onClick={() => setDelivery(true)}>正文与版本</button>
        )}
        {!task.deleted_at && agents.length > 0 && (
          <button onClick={() => setForward({})}>转交意见</button>
        )}
      </div>
      <NoteReceipts
        notes={notes}
        conversationId={task.id}
        onChanged={onChanged}
        readOnly={!!task.deleted_at}
      />
      {adopt && (
        <AdoptMemory
          id={task.id}
          message={message}
          onClose={() => setAdopt(false)}
        />
      )}
      {delivery && message.step_id && (
        <DeliveryDialog
          stepId={message.step_id}
          readOnly={!!task.deleted_at}
          onClose={() => setDelivery(false)}
          onChanged={onChanged}
        />
      )}{" "}
      {forward && (
        <ForwardNoteDialog
          task={task}
          message={message}
          agents={agents}
          initialAgent={forward.agent}
          onClose={() => setForward(undefined)}
          onSent={onChanged}
        />
      )}
    </>
  );
}
