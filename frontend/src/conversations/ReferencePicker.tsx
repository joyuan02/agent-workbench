import { useState } from "react";
import { useQuery } from "../hooks";
import { ErrorNote, Loading, Modal, Status } from "../components/ui";
import type { Conversation, ConversationDetail, Reference } from "./types";

export function ReferencePicker({
  onClose,
  onSelect,
  onWait,
}: {
  onClose: () => void;
  onSelect: (ref: Reference) => void;
  onWait: (id: string, title: string) => void;
}) {
  const [kind, setKind] = useState<"workspace" | "private">("workspace");
  const [selected, setSelected] = useState("");
  const spaces = useQuery<Conversation[]>("/conversations?kind=" + kind);
  const detail = useQuery<ConversationDetail>(
    selected ? "/conversations/" + selected : null,
  );
  return (
    <Modal title="引用材料或等待执行" onClose={onClose} wide>
      <div className="inline-tabs">
        <button
          className={kind === "workspace" ? "active" : ""}
          onClick={() => {
            setKind("workspace");
            setSelected("");
          }}
        >
          工作区
        </button>
        <button
          className={kind === "private" ? "active" : ""}
          onClick={() => {
            setKind("private");
            setSelected("");
          }}
        >
          私聊
        </button>
      </div>
      <select
        aria-label="来源会话"
        value={selected}
        onChange={(e) => setSelected(e.target.value)}
      >
        <option value="">选择来源</option>
        {spaces.data?.map((c) => (
          <option value={c.id} key={c.id}>
            {c.title}
          </option>
        ))}
      </select>
      <ErrorNote message={spaces.error || detail.error} />
      {selected && detail.loading && <Loading />}
      {detail.data && (
        <div className="reference-results">
          <h3>消息</h3>
          {detail.data.messages.map((m) => (
            <button
              key={m.id}
              onClick={() => {
                onSelect({
                  id: m.id,
                  kind: "message",
                  author: m.author_name,
                  content: m.content,
                  conversation_id: selected,
                });
                onClose();
              }}
            >
              <strong>{m.author_name}</strong>
              <span>{m.content.slice(0, 180)}</span>
            </button>
          ))}
          {detail.data.materials.length > 0 && (
            <>
              <h3>文件</h3>
              {detail.data.materials.map((m) => (
                <button
                  key={m.id}
                  onClick={() => {
                    onSelect({ id: m.id, kind: "material", name: m.name });
                    onClose();
                  }}
                >
                  {m.name}
                </button>
              ))}
            </>
          )}
          {detail.data.executions.some((e) => e.steps.length > 0) && (
            <>
              <h3>执行依赖</h3>
              <p className="muted">
                等待所选执行成功后启动，并只读取其已提交成果。
              </p>
              {detail.data.executions
                .filter((e) => e.steps.length > 0)
                .map((e) => (
                  <button
                    key={e.id}
                    onClick={() => {
                      onWait(
                        e.id,
                        detail
                          .data!.messages.find(
                            (m) => m.id === e.source_message_id,
                          )
                          ?.content.slice(0, 50) || e.id.slice(0, 8),
                      );
                      onClose();
                    }}
                  >
                    <Status value={e.status} />
                    <span>
                      {detail
                        .data!.messages.find(
                          (m) => m.id === e.source_message_id,
                        )
                        ?.content.slice(0, 120) || e.id}
                    </span>
                  </button>
                ))}
            </>
          )}
        </div>
      )}
    </Modal>
  );
}
